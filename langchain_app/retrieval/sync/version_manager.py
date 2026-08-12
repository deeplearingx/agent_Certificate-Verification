#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Version Manager — 版本管理器。

在增量索引完成后执行校验，确认数据质量后切换 active_version，
并记录同步日志（支持可回滚追溯）。

流程:
    validate(staging_db) ✓ → switch_active(staging_db) → log_sync()
    validate(staging_db) ✗ → log_sync(failed=True)     → raise ValidationError
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from langchain_app.retrieval.types import CURRENT_SCHEMA_VERSION

if TYPE_CHECKING:
    from langchain_app.core import VectorDatabase

logger = logging.getLogger(__name__)

# 同步日志文件存放在 db_dir 下的 _sync_log/ 目录
SYNC_LOG_DIR_NAME = "_sync_log"

# active 版本指针文件名（位于 db_dir 下）
ACTIVE_POINTER_FILENAME = "_active_pointer.json"


# ── 版本指针管理 ──────────────────────────────────────

def read_active_pointer(db_dir: str, default_collection: str) -> str:
    """读取 db_dir 下的 _active_pointer.json，返回当前 active 集合名。

    若指针文件不存在或不可读，返回 default_collection（首次使用）。
    """
    pointer_path = Path(db_dir) / ACTIVE_POINTER_FILENAME
    if not pointer_path.exists():
        return default_collection
    try:
        data = json.loads(pointer_path.read_text(encoding="utf-8"))
        active = str(data.get("active_collection", "") or "")
        if active:
            return active
    except Exception as exc:
        logger.warning("Cannot read active pointer %s: %s", pointer_path, exc)
    return default_collection


def write_active_pointer(
    db_dir: str,
    active_collection: str,
    kb_version: str = "",
    previous_collection: str = "",
) -> dict:
    """写入 _active_pointer.json，标记当前 active 集合。

    Returns:
        写入的 dict 内容。
    """
    pointer_path = Path(db_dir) / ACTIVE_POINTER_FILENAME
    data = {
        "active_collection": active_collection,
        "previous_collection": previous_collection,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "kb_version": kb_version,
        "schema_version": CURRENT_SCHEMA_VERSION,
    }
    try:
        pointer_path.parent.mkdir(parents=True, exist_ok=True)
        pointer_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
    except OSError as exc:
        logger.error("Cannot write active pointer %s: %s", pointer_path, exc)
    return data


def resolve_active_collection(
    db_dir: str,
    default_collection: str,
) -> str:
    """供检索服务使用的便捷函数：解析实际应查询的 active 集合名。

    读取 _active_pointer.json，若存在则返回指针指向的集合，
    否则优先返回非空的兼容历史集合。

    旧版知识库已经存在单集合（例如 ``temperature_data``）或蓝绿槽位
    （例如 ``temperature_data_b``），但没有写入 active pointer。此前直接
    返回 ``temperature_data_a`` 会让检索服务打开一个空的占位集合，并把
    “KB 未命中”误报成 ``EMPTY_COLLECTION``。这里仅在 active 集合不存在
    或为空时回退到同一逻辑集合的非空候选，不会跨逻辑 KB 猜测。

    用法:
        from langchain_app.retrieval.sync.version_manager import resolve_active_collection
        coll = resolve_active_collection(cfg.temperature_db_dir, "temperature_data_a")
    """
    active = read_active_pointer(db_dir, default_collection)
    if _collection_count(db_dir, active) > 0:
        return active

    for candidate in _compatible_collection_candidates(default_collection):
        if candidate == active:
            continue
        if _collection_count(db_dir, candidate) > 0:
            logger.warning(
                "Active collection '%s' is missing/empty; using non-empty compatible "
                "collection '%s' in %s",
                active,
                candidate,
                db_dir,
            )
            return candidate

    # 保持历史行为：没有任何可用集合时仍返回默认槽位，让上层产生
    # 可诊断的 EMPTY_COLLECTION，而不是在版本解析阶段抛出异常。
    return active or default_collection


def _compatible_collection_candidates(default_collection: str) -> tuple[str, ...]:
    """Return collection names belonging to the same logical KB.

    The first name is always the caller's default.  For a blue/green default
    (``*_a``/``*_b``), the unsuffixed legacy collection and the other slot are
    safe fallbacks.  No arbitrary collection listing is used, preventing one
    KB from silently being used for another.
    """
    default = str(default_collection or "").strip()
    if not default:
        return ()

    names: list[str] = [default]
    if default.endswith(("_a", "_b")):
        logical = default[:-2]
        other_slot = "_b" if default.endswith("_a") else "_a"
        names.extend((f"{logical}{other_slot}", logical))
    else:
        names.extend((f"{default}_b", f"{default}_a"))

    # Preserve order while removing duplicates.
    return tuple(dict.fromkeys(names))


def _collection_count(db_dir: str, collection_name: str) -> int:
    """Read a persisted Chroma collection count without creating it.

    ``VectorDatabase`` creates a collection when ``get_collection`` fails;
    active-pointer resolution must not do that because an absent collection
    should remain absent.  Any unavailable/invalid collection is treated as
    empty so normal retrieval diagnostics can handle the final outcome.
    """
    if not collection_name:
        return 0
    db_path = Path(db_dir)
    if not db_path.exists():
        return 0
    try:
        import chromadb
        from chromadb.config import Settings as ChromaSettings

        client = chromadb.PersistentClient(
            path=str(db_path.resolve()),
            settings=ChromaSettings(anonymized_telemetry=False),
        )
        try:
            collection = client.get_collection(collection_name)
        except Exception:
            return 0
        count = collection.count()
        return int(count or 0)
    except Exception as exc:
        logger.debug(
            "Cannot inspect collection '%s' in %s while resolving active KB: %s",
            collection_name,
            db_dir,
            exc,
        )
        return 0


def clear_old_collection(
    db_dir: str,
    old_collection_name: str,
    current_active: str,
) -> None:
    """清理旧的 Chroma collection（通过改写其 UUID 标记或由 Chroma 自动清理）。

    Chroma 的 PersistentClient 会在重新打开时自动忽略不存在的 collection，
    所以只需标记指针不再指向它即可。但为了释放磁盘，可以尝试显式删除 collection。
    """
    if not old_collection_name or old_collection_name == current_active:
        return
    try:
        import chromadb
        from chromadb.config import Settings as ChromaSettings

        client = chromadb.PersistentClient(
            path=str(db_dir),
            settings=ChromaSettings(anonymized_telemetry=False),
        )
        try:
            client.delete_collection(old_collection_name)
            logger.info("Cleared old collection '%s' from %s", old_collection_name, db_dir)
        except Exception:
            logger.debug(
                "Old collection '%s' not deletable (may not exist separately), skipping.",
                old_collection_name,
            )
    except Exception as exc:
        logger.warning("Failed to clean old collection '%s': %s", old_collection_name, exc)


@dataclass
class SyncRecord:
    """单次同步操作的持久化记录。"""

    timestamp: str = ""  # ISO-8601
    kb_version: str = ""
    schema_version: str = CURRENT_SCHEMA_VERSION
    collection: str = ""
    db_dir: str = ""
    changes_added: int = 0
    changes_updated: int = 0
    changes_deleted: int = 0
    total_after_sync: int = 0
    duration_seconds: float = 0.0
    success: bool = True
    error_message: str = ""
    previous_kb_version: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> SyncRecord:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


class ValidationError(Exception):
    """同步校验失败。"""


class VersionManager:
    """版本管理器：校验、切换、回滚。"""

    def __init__(self, db: "VectorDatabase", db_dir: str, collection: str):
        self.db = db
        self.db_dir = db_dir
        self.collection = collection
        self._sync_log_dir = Path(db_dir) / SYNC_LOG_DIR_NAME

    # ── 校验 ──────────────────────────────────────────────

    def validate(
        self,
        expected_adds: int,
        expected_updates: int,
        expected_deletes: int,
        *,
        max_deletion_ratio: float = 0.3,
        min_expected_count: Optional[int] = None,
        sample_queries: Optional[List[str]] = None,
    ) -> List[str]:
        """校验增量同步结果。

        Args:
            expected_adds: 预期新增数。
            expected_updates: 预期修改数。
            expected_deletes: 预期删除数。
            max_deletion_ratio: 允许的最大删除比例（超过则拒绝切换）。
            min_expected_count: 同步后最少应有条目数（可选）。
            sample_queries: 抽样检索查询列表（可选），每条查询应返回 ≥1 结果。

        Returns:
            校验警告列表（空列表 = 全部通过）。

        Raises:
            ValidationError: 校验未通过（严重问题）。
        """
        warnings: List[str] = []
        actual_count = self.db.count()

        # 1. 大量删除保护
        if expected_deletes > 0 and actual_count > 0:
            deletion_ratio = expected_deletes / (actual_count + expected_deletes)
            if deletion_ratio > max_deletion_ratio:
                raise ValidationError(
                    f"Deletion ratio {deletion_ratio:.1%} exceeds max {max_deletion_ratio:.1%}. "
                    f"Expected deletes: {expected_deletes}, estimated pre-sync count: "
                    f"{actual_count + expected_deletes}. Blocking version switch."
                )

        # 2. 条目数下限检查
        if min_expected_count is not None and actual_count < min_expected_count:
            warnings.append(
                f"Post-sync count ({actual_count}) < minimum ({min_expected_count})"
            )

        # 3. 抽样检索检查
        if sample_queries:
            for q in sample_queries:
                try:
                    results = self.db.similarity_search(q, k=1)
                    if not results:
                        warnings.append(f"Sample query returned no results: '{q}'")
                except Exception as e:
                    warnings.append(f"Sample query '{q}' failed: {e}")

        return warnings

    # ── 版本切换 ──────────────────────────────────────────

    def switch_active(
        self,
        new_kb_version: str,
        change_info: Dict[str, Any],
    ) -> SyncRecord:
        """原子切换 active 版本，记录同步日志。

        实际操作为：
        1. 校验成功后写入集合级元数据（通过每条记录的 kb_version 标记）
        2. 使 fallback 缓存失效
        3. 写入同步日志文件

        Args:
            new_kb_version: 新知识库版本号。
            change_info: 变更统计（added, updated, deleted 等）。

        Returns:
            SyncRecord: 本次同步记录。
        """
        start = time.time()
        count_after = self.db.count()

        # 使 fallback 缓存失效
        self.db.invalidate_cache()

        record = SyncRecord(
            timestamp=datetime.now(timezone.utc).isoformat(),
            kb_version=new_kb_version,
            collection=self.collection,
            db_dir=self.db_dir,
            changes_added=change_info.get("added", 0),
            changes_updated=change_info.get("updated", 0),
            changes_deleted=change_info.get("deleted", 0),
            total_after_sync=count_after,
            duration_seconds=time.time() - start,
            success=True,
            previous_kb_version=self._get_current_kb_version(),
        )

        self._save_sync_record(record)
        logger.info(
            "Version switched to %s: +%d/~%d/-%d = %d total in %.1fs",
            new_kb_version,
            record.changes_added,
            record.changes_updated,
            record.changes_deleted,
            record.total_after_sync,
            record.duration_seconds,
        )
        return record

    def fail_sync(
        self,
        error_message: str,
        change_info: Optional[Dict[str, Any]] = None,
    ) -> SyncRecord:
        """记录同步失败。"""
        if change_info is None:
            change_info = {}
        record = SyncRecord(
            timestamp=datetime.now(timezone.utc).isoformat(),
            kb_version=self._get_current_kb_version(),
            collection=self.collection,
            db_dir=self.db_dir,
            success=False,
            error_message=error_message,
            changes_added=change_info.get("added", 0),
            changes_updated=change_info.get("updated", 0),
            changes_deleted=change_info.get("deleted", 0),
            total_after_sync=self.db.count(),
            previous_kb_version=self._get_current_kb_version(),
        )
        self._save_sync_record(record)
        logger.error("Sync FAILED: %s", error_message)
        return record

    # ── 同步记录查询 ──────────────────────────────────────

    def get_sync_history(self, limit: int = 20) -> List[SyncRecord]:
        """返回最近的同步记录。"""
        if not self._sync_log_dir.exists():
            return []
        files = sorted(self._sync_log_dir.glob("sync_*.json"), reverse=True)
        records: List[SyncRecord] = []
        for f in files[:limit]:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                records.append(SyncRecord.from_dict(data))
            except Exception as e:
                logger.warning("Cannot read sync log %s: %s", f.name, e)
        return records

    def _get_current_kb_version(self) -> str:
        """读取最后一次成功同步的版本号。"""
        records = self.get_sync_history(limit=1)
        if records and records[0].success:
            return records[0].kb_version
        return "unknown"

    def _save_sync_record(self, record: SyncRecord) -> None:
        """将同步记录持久化到 JSON 文件。"""
        self._sync_log_dir.mkdir(parents=True, exist_ok=True)
        # 用时间戳做文件名，便于排序
        safe_ts = record.timestamp.replace(":", "-").replace("+", "Z")
        path = self._sync_log_dir / f"sync_{safe_ts}.json"
        try:
            path.write_text(
                json.dumps(asdict(record), ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
        except OSError as e:
            logger.error("Cannot write sync log %s: %s", path, e)


__all__ = [
    "SyncRecord",
    "ValidationError",
    "VersionManager",
    "read_active_pointer",
    "write_active_pointer",
    "resolve_active_collection",
    "clear_old_collection",
]
