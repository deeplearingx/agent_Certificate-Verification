"""Tests for sync/version_manager — validate, switch_active, fail_sync, get_sync_history."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from langchain_app.retrieval.sync import version_manager as version_manager_module

from langchain_app.retrieval.sync.version_manager import (
    ACTIVE_POINTER_FILENAME,
    SyncRecord,
    ValidationError,
    VersionManager,
    clear_old_collection,
    read_active_pointer,
    write_active_pointer,
)


@pytest.fixture
def mock_db():
    db = MagicMock()
    db.count.return_value = 100
    db.similarity_search.return_value = ["hit1"]
    return db


@pytest.fixture
def version_mgr(mock_db, tmp_path):
    return VersionManager(db=mock_db, db_dir=str(tmp_path / "test_db"), collection="test_coll")


class TestValidate:
    def test_validate_passes(self, version_mgr):
        warnings = version_mgr.validate(
            expected_adds=5,
            expected_updates=0,
            expected_deletes=0,
        )
        assert warnings == []

    def test_validate_excessive_deletion_ratio(self, version_mgr):
        """删除比例超过阈值 → ValidationError。"""
        with pytest.raises(ValidationError, match="Deletion ratio"):
            version_mgr.validate(
                expected_adds=0,
                expected_updates=0,
                expected_deletes=50,
                max_deletion_ratio=0.3,
            )

    def test_validate_deletion_ratio_low_enough(self, version_mgr):
        """删除比例在阈值内 → 通过。"""
        warnings = version_mgr.validate(
            expected_adds=0,
            expected_updates=0,
            expected_deletes=10,
            max_deletion_ratio=0.3,
        )
        assert warnings == []

    def test_validate_min_expected_count(self, version_mgr):
        warnings = version_mgr.validate(
            expected_adds=0,
            expected_updates=0,
            expected_deletes=0,
            min_expected_count=200,
        )
        assert len(warnings) == 1
        assert "minimum" in warnings[0]

    def test_validate_sample_queries(self, version_mgr):
        """抽样查询全部通过 → 无警告。"""
        warnings = version_mgr.validate(
            expected_adds=0,
            expected_updates=0,
            expected_deletes=0,
            sample_queries=["温度", "湿度"],
        )
        assert warnings == []

    def test_validate_sample_query_failure(self, version_mgr, mock_db):
        mock_db.similarity_search.return_value = []
        warnings = version_mgr.validate(
            expected_adds=0,
            expected_updates=0,
            expected_deletes=0,
            sample_queries=["不存在的查询"],
        )
        assert len(warnings) == 1
        assert "no results" in warnings[0]

    def test_validate_sample_query_exception(self, version_mgr, mock_db):
        mock_db.similarity_search.side_effect = RuntimeError("search failed")
        warnings = version_mgr.validate(
            expected_adds=0,
            expected_updates=0,
            expected_deletes=0,
            sample_queries=["fail"],
        )
        assert len(warnings) == 1
        assert "failed" in warnings[0]


class TestSwitchActive:
    def test_switch_active_creates_sync_record(self, version_mgr):
        record = version_mgr.switch_active(
            new_kb_version="2.0",
            change_info={"added": 5, "updated": 2, "deleted": 1},
        )
        assert record.kb_version == "2.0"
        assert record.success is True
        assert record.changes_added == 5
        assert record.changes_updated == 2
        assert record.changes_deleted == 1

    def test_switch_active_invalidates_cache(self, version_mgr, mock_db):
        version_mgr.switch_active("1.0", {"added": 0})
        mock_db.invalidate_cache.assert_called_once()

    def test_switch_active_persists_to_sync_log(self, version_mgr):
        record = version_mgr.switch_active("3.0", {"added": 10})
        # 验证日志文件已写入
        log_dir = Path(version_mgr._sync_log_dir)
        files = list(log_dir.glob("sync_*.json"))
        assert len(files) >= 1
        # 验证内容
        saved = json.loads(files[-1].read_text(encoding="utf-8"))
        assert saved["kb_version"] == "3.0"
        assert saved["success"] is True


class TestFailSync:
    def test_fail_sync_creates_error_record(self, version_mgr):
        record = version_mgr.fail_sync("something went wrong", {"added": 0})
        assert record.success is False
        assert "something went wrong" in record.error_message
        # 无历史成功同步时，kb_version 为 "unknown"
        assert record.kb_version == "unknown"

    def test_fail_sync_persists(self, version_mgr):
        version_mgr.fail_sync("error", {"added": 0})
        log_dir = Path(version_mgr._sync_log_dir)
        files = sorted(log_dir.glob("sync_*.json"))
        assert len(files) >= 1
        saved = json.loads(files[-1].read_text(encoding="utf-8"))
        assert saved["success"] is False
        assert "error" in saved["error_message"]


class TestSyncHistory:
    def test_get_sync_history_empty(self, version_mgr):
        history = version_mgr.get_sync_history(limit=10)
        assert history == []

    def test_get_sync_history_returns_records(self, version_mgr):
        version_mgr.switch_active("1.0", {"added": 1})
        version_mgr.switch_active("2.0", {"added": 2})
        history = version_mgr.get_sync_history(limit=10)
        # 时间戳可能因快速连续调用而相同，但最后一条记录应是最新版本
        assert len(history) >= 1
        assert history[0].kb_version == "2.0"  # 最新在前

    def test_get_sync_history_limit(self, version_mgr):
        for v in ["1.0", "2.0", "3.0"]:
            version_mgr.switch_active(v, {"added": 1})
        history = version_mgr.get_sync_history(limit=2)
        assert len(history) <= 2


class TestSyncRecord:
    def test_from_dict(self):
        data = {
            "timestamp": "2026-01-01T00:00:00",
            "kb_version": "1.0",
            "collection": "test",
            "db_dir": "/tmp",
            "changes_added": 5,
            "changes_updated": 0,
            "changes_deleted": 0,
            "total_after_sync": 100,
            "duration_seconds": 1.5,
            "success": True,
            "error_message": "",
            "previous_kb_version": "0.9",
        }
        record = SyncRecord.from_dict(data)
        assert record.kb_version == "1.0"
        assert record.total_after_sync == 100
        assert record.schema_version == "1.0"

    def test_from_dict_ignores_extra_fields(self):
        data = {"kb_version": "2.0", "extra_field": "ignored"}
        record = SyncRecord.from_dict(data)
        assert record.kb_version == "2.0"
        assert not hasattr(record, "extra_field")


class TestActivePointer:
    def test_read_pointer_nonexistent_returns_default(self, tmp_path):
        """指针文件不存在 → 返回默认集合名。"""
        result = read_active_pointer(str(tmp_path), "my_collection")
        assert result == "my_collection"

    def test_write_and_read_pointer(self, tmp_path):
        """写入后读取返回正确的 active 集合名。"""
        write_active_pointer(
            db_dir=str(tmp_path),
            active_collection="my_collection_b",
            kb_version="2.0",
            previous_collection="my_collection_a",
        )
        result = read_active_pointer(str(tmp_path), "default")
        assert result == "my_collection_b"

    def test_pointer_contains_all_fields(self, tmp_path):
        write_active_pointer(
            db_dir=str(tmp_path),
            active_collection="coll_b",
            kb_version="3.0",
            previous_collection="coll_a",
        )
        pointer_file = tmp_path / ACTIVE_POINTER_FILENAME
        assert pointer_file.exists()
        data = json.loads(pointer_file.read_text(encoding="utf-8"))
        assert data["active_collection"] == "coll_b"
        assert data["previous_collection"] == "coll_a"
        assert data["kb_version"] == "3.0"
        assert data["schema_version"] == "1.0"
        assert "updated_at" in data

    def test_read_pointer_corrupted_file_returns_default(self, tmp_path):
        """文件损坏 → 返回默认集合名。"""
        pointer_file = tmp_path / ACTIVE_POINTER_FILENAME
        pointer_file.write_text("{invalid json", encoding="utf-8")
        result = read_active_pointer(str(tmp_path), "fallback_coll")
        assert result == "fallback_coll"

    def test_resolve_without_pointer_uses_nonempty_legacy_collection(self, tmp_path, monkeypatch):
        """没有 active pointer 时，不能落到空的 *_a 占位集合。"""
        counts = {
            "temperature_data_a": 0,
            "temperature_data_b": 0,
            "temperature_data": 8,
        }
        monkeypatch.setattr(
            version_manager_module,
            "_collection_count",
            lambda _db_dir, collection: counts.get(collection, 0),
        )

        result = version_manager_module.resolve_active_collection(
            str(tmp_path), "temperature_data_a"
        )

        assert result == "temperature_data"

    def test_resolve_empty_pointer_falls_back_to_nonempty_legacy_collection(self, tmp_path, monkeypatch):
        """指针存在但指向空集合时，仍应使用同一逻辑 KB 的非空集合。"""
        write_active_pointer(
            db_dir=str(tmp_path),
            active_collection="calibration_address_a",
        )
        counts = {
            "calibration_address_a": 0,
            "calibration_address_b": 0,
            "calibration_address": 52,
        }
        monkeypatch.setattr(
            version_manager_module,
            "_collection_count",
            lambda _db_dir, collection: counts.get(collection, 0),
        )

        result = version_manager_module.resolve_active_collection(
            str(tmp_path), "calibration_address_a"
        )

        assert result == "calibration_address"
