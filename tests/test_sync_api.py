"""Tests for sync/sync_api — run_sync orchestrator with blue/green staging switch."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from langchain_app.retrieval.sync.sync_api import SyncResult, normalize_record_ids, run_sync


@pytest.fixture
def minimal_config():
    return SimpleNamespace(
        embed_model_path="BAAI/bge-m3",
        sync_kb_version="1.0",
        sync_max_deletion_ratio=0.3,
    )


class TestRunSync:
    def test_empty_source_records(self, minimal_config):
        """空源数据 → 快速返回 success。"""
        result = run_sync(minimal_config, db_dir="/tmp/fake", collection="test", source_records=[])
        assert result.success is True
        assert "No source records" in result.error_message
        assert result.duration_seconds >= 0

    def test_force_rebuild(self, minimal_config, tmp_path):
        """force_rebuild=True → 写入 staging + 指针切换。"""
        source = [("id1", "text1", {"k": "v1"})]

        with patch("langchain_app.core.VectorDatabase") as MockVectorDB, patch(
            "langchain_app.retrieval.sync.sync_api.VersionManager"
        ) as MockVersionMgr:
            mock_db = MagicMock()
            mock_db.vector_store = MagicMock()
            mock_db.vector_store.get.return_value = {"ids": [], "metadatas": []}
            mock_db.count.return_value = 1
            MockVectorDB.return_value = mock_db

            mock_vm = MagicMock()
            mock_vm.validate.return_value = []
            mock_vm.switch_active.return_value = MagicMock(total_after_sync=1)
            MockVersionMgr.return_value = mock_vm

            result = run_sync(
                minimal_config,
                db_dir=str(tmp_path / "db"),
                collection="coll",
                source_records=source,
                force_rebuild=True,
            )
            assert result.success is True
            # staging collection 应被 clear + upsert
            mock_db.clear.assert_called_once()
            mock_db.upsert_documents.assert_called_once()
            mock_vm.switch_active.assert_called_once()
            # 指针文件应被写入
            assert (tmp_path / "db" / "_active_pointer.json").exists()
            assert result.switched_staging_to_active is True

    def test_incremental_no_changes(self, minimal_config, tmp_path):
        """无变更 → 快速返回。"""
        source = [("id1", "same text", {"k": "v"})]

        with patch("langchain_app.core.VectorDatabase") as MockVectorDB:
            mock_db = MagicMock()
            mock_db.vector_store = MagicMock()
            mock_db.vector_store.get.return_value = {
                "ids": ["chroma_1"],
                "metadatas": [{"stable_id": "id1", "source_hash": "any_hash"}],
            }
            MockVectorDB.return_value = mock_db

            with patch(
                "langchain_app.retrieval.sync.sync_api.detect_from_collection"
            ) as mock_detect:
                from langchain_app.retrieval.sync.change_detector import ChangeSet

                mock_detect.return_value = ChangeSet(adds=[], updates=[], deletes=[])

                result = run_sync(
                    minimal_config,
                    db_dir=str(tmp_path / "db"),
                    collection="coll",
                    source_records=source,
                )
                assert result.success is True
                # 无变更时不应创建指针
                pointer_file = tmp_path / "db" / "_active_pointer.json"
                assert not pointer_file.exists()

    def test_incremental_with_changes(self, minimal_config, tmp_path):
        """有新增 → 写入 staging + 校验 + 指针切换。"""
        source = [("id_new", "new text", {"k": "v"})]

        with patch("langchain_app.core.VectorDatabase") as MockVectorDB, patch(
            "langchain_app.retrieval.sync.sync_api.VersionManager"
        ) as MockVersionMgr:
            mock_db = MagicMock()
            mock_db.vector_store = MagicMock()
            mock_db.vector_store.get.return_value = {"ids": [], "metadatas": []}
            mock_db.count.return_value = 1
            MockVectorDB.return_value = mock_db

            mock_vm = MagicMock()
            mock_vm.validate.return_value = []
            mock_vm.switch_active.return_value = MagicMock(total_after_sync=1)
            MockVersionMgr.return_value = mock_vm

            result = run_sync(
                minimal_config,
                db_dir=str(tmp_path / "db"),
                collection="coll",
                source_records=source,
            )
            assert result.success is True
            # 增量模式下 staging 应被全量写入
            assert mock_db.upsert_documents.called
            mock_vm.validate.assert_called_once()
            mock_vm.switch_active.assert_called_once()
            # 指针文件应被写入
            assert (tmp_path / "db" / "_active_pointer.json").exists()
            assert result.switched_staging_to_active is True

    def test_resolves_blue_green_slots(self, minimal_config, tmp_path):
        """第一次 sync → active=slot_a, 第二次 → active=slot_b。"""
        source = [("id1", "text", {"k": "v"})]

        with patch("langchain_app.core.VectorDatabase") as MockVectorDB, patch(
            "langchain_app.retrieval.sync.sync_api.VersionManager"
        ) as MockVersionMgr:
            mock_db = MagicMock()
            mock_db.vector_store = MagicMock()
            mock_db.vector_store.get.return_value = {"ids": [], "metadatas": []}
            mock_db.count.return_value = 1
            MockVectorDB.return_value = mock_db

            mock_vm = MagicMock()
            mock_vm.validate.return_value = []
            mock_vm.switch_active.return_value = MagicMock(total_after_sync=1)
            MockVersionMgr.return_value = mock_vm

            # 第一次 sync
            result1 = run_sync(
                minimal_config,
                db_dir=str(tmp_path / "db2"),
                collection="mydata",
                source_records=source,
            )
            assert result1.success is True
            assert result1.staging_collection == "mydata_b"  # first staging
            assert result1.active_collection == "mydata_a"

            # 第二次 sync（现在 active 是 slot_b）
            result2 = run_sync(
                minimal_config,
                db_dir=str(tmp_path / "db2"),
                collection="mydata",
                source_records=source,
            )
            assert result2.success is True
            assert result2.staging_collection == "mydata_a"  # swaps to slot_a
            assert result2.active_collection == "mydata_b"

    def test_validation_error_aborts(self, minimal_config, tmp_path):
        """validate 失败 → success=False，指针不切换。"""
        source = [("id1", "text", {"k": "v"})]

        with patch("langchain_app.core.VectorDatabase") as MockVectorDB, patch(
            "langchain_app.retrieval.sync.sync_api.VersionManager"
        ) as MockVersionMgr:
            mock_db = MagicMock()
            mock_db.vector_store = MagicMock()
            mock_db.vector_store.get.return_value = {"ids": [], "metadatas": []}
            mock_db.count.return_value = 0
            MockVectorDB.return_value = mock_db

            from langchain_app.retrieval.sync.version_manager import ValidationError

            mock_vm = MagicMock()
            mock_vm.validate.side_effect = ValidationError("too many deletions")
            MockVersionMgr.return_value = mock_vm

            result = run_sync(
                minimal_config,
                db_dir=str(tmp_path / "db3"),
                collection="coll",
                source_records=source,
            )
            assert result.success is False
            assert "too many deletions" in result.error_message
            # 指针文件不应被写入（validate 失败）
            assert not (tmp_path / "db3" / "_active_pointer.json").exists()


class TestResolveActiveAndStaging:
    def test_resolve_blue_green(self):
        from langchain_app.retrieval.sync.sync_api import resolve_active_and_staging

        with patch(
            "langchain_app.retrieval.sync.sync_api.read_active_pointer",
            return_value="mydata_a",
        ):
            active, staging = resolve_active_and_staging("/tmp", "mydata")
            assert active == "mydata_a"
            assert staging == "mydata_b"

    def test_resolve_swapped(self):
        from langchain_app.retrieval.sync.sync_api import resolve_active_and_staging

        with patch(
            "langchain_app.retrieval.sync.sync_api.read_active_pointer",
            return_value="mydata_b",
        ):
            active, staging = resolve_active_and_staging("/tmp", "mydata")
            assert active == "mydata_b"
            assert staging == "mydata_a"


class TestNormalizeRecordIds:
    def test_generates_composite_record_id(self):
        records = [("row_1", "text", {"温度": "20"})]
        result = normalize_record_ids(records, "temperature", "source.xlsx")
        rid, text, meta = result[0]
        assert rid == "temperature||source.xlsx||row_1"
        assert meta["record_id"] == rid
        assert meta["source_type"] == "temperature"
        assert meta["source_file"] == "source.xlsx"
        assert meta["business_key"] == "row_1"

    def test_preserves_text_and_existing_metadata(self):
        records = [("k1", "hello", {"原有字段": "保留"})]
        result = normalize_record_ids(records, "cycle", "cycles.xlsx")
        _, text, meta = result[0]
        assert text == "hello"
        assert meta["原有字段"] == "保留"

    def test_run_sync_with_source_type(self, minimal_config, tmp_path):
        """source_type + source_file → metadata 中包含 record_id。"""
        source = [("id1", "text1", {"k": "v1"})]

        with patch("langchain_app.core.VectorDatabase") as MockVectorDB, patch(
            "langchain_app.retrieval.sync.sync_api.VersionManager"
        ) as MockVersionMgr:
            mock_db = MagicMock()
            mock_db.vector_store = MagicMock()
            mock_db.vector_store.get.return_value = {"ids": [], "metadatas": []}
            mock_db.count.return_value = 1
            MockVectorDB.return_value = mock_db

            mock_vm = MagicMock()
            mock_vm.validate.return_value = []
            mock_vm.switch_active.return_value = MagicMock(total_after_sync=1)
            MockVersionMgr.return_value = mock_vm

            result = run_sync(
                minimal_config,
                db_dir=str(tmp_path / "db_rid"),
                collection="mydata",
                source_records=source,
                source_type="temperature",
                source_file="test.xlsx",
            )
            assert result.success is True
            # 验证 upsert 时用的是 composite record_id
            call_args = mock_db.upsert_documents.call_args
            assert call_args is not None
            args = call_args[0]
            ids = args[0]  # positional arg 0 = ids
            assert len(ids) == 1
            assert ids[0] == "temperature||test.xlsx||id1"
        from langchain_app.retrieval.sync.change_detector import ChangeSet

        result = SyncResult(
            success=True,
            kb_version="2.0",
            changes=ChangeSet(adds=[("id1", "t", {})], updates=[], deletes=[]),
            total_after_sync=50,
        )
        d = result.to_dict()
        assert d["success"] is True
        assert d["kb_version"] == "2.0"
        assert d["changes"]["adds"] == 1
        assert d["total_after_sync"] == 50
