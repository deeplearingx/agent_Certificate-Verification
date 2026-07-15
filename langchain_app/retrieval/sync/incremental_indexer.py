#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Incremental Indexer — 增量索引模块。

仅对 ChangeSet 中的新增/修改记录生成 embedding 并写入暂存集合，
按 stable_id 从集合中删除已删除记录。

Usage:
    indexer = IncrementalIndexer(db_dir, collection_name)
    indexer.apply_changes(changes)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from langchain_app.retrieval.types import CURRENT_SCHEMA_VERSION

if TYPE_CHECKING:
    from langchain_app.core import VectorDatabase

logger = logging.getLogger(__name__)


@dataclass
class IndexResult:
    """单次索引操作的结果。"""

    added: int = 0
    updated: int = 0
    deleted: int = 0
    errors: List[str] = field(default_factory=list)

    @property
    def total_processed(self) -> int:
        return self.added + self.updated + self.deleted

    def merge(self, other: IndexResult) -> None:
        self.added += other.added
        self.updated += other.updated
        self.deleted += other.deleted
        self.errors.extend(other.errors)


class IncrementalIndexer:
    """增量索引器：将变更集应用到 Chroma 集合。"""

    def __init__(
        self,
        db: "VectorDatabase",
        batch_size: int = 100,
        kb_version: str = "",
    ):
        """
        Args:
            db: VectorDatabase 实例（目标集合）。
            batch_size: 每批写入的记录数。
            kb_version: 当前正在同步的知识库版本号（写入每条记录的 metadata）。
        """
        self.db = db
        self.batch_size = batch_size
        self.kb_version = kb_version

    def _enrich_metadata(
        self, items: list[tuple[str, str, dict]]
    ) -> list[tuple[str, str, dict]]:
        """为每条记录的 metadata 补充 indexed_at 和 kb_version。"""
        now = datetime.now().isoformat() + "Z"
        enriched: list[tuple[str, str, dict]] = []
        for stable_id, text, meta in items:
            meta = dict(meta)  # 不修改原对象
            meta["indexed_at"] = now
            if self.kb_version:
                meta["kb_version"] = self.kb_version
            meta["schema_version"] = CURRENT_SCHEMA_VERSION
            enriched.append((stable_id, text, meta))
        return enriched

    def apply_changes(self, changes: Any) -> IndexResult:
        """将 ChangeSet 应用到目标集合。

        Args:
            changes: ChangeSet 对象（含 adds, updates, deletes）。

        Returns:
            IndexResult: 操作统计。
        """
        result = IndexResult()

        # 1. 批量 upsert 新增+修改（补充 indexed_at / kb_version）
        enriched_adds = self._enrich_metadata(list(changes.adds))
        enriched_updates = self._enrich_metadata(list(changes.updates))
        upsert_items = enriched_adds + enriched_updates
        add_count = len(enriched_adds)
        for i in range(0, len(upsert_items), self.batch_size):
            batch = upsert_items[i : i + self.batch_size]
            try:
                ids = [item[0] for item in batch]
                texts = [item[1] for item in batch]
                metadatas = [item[2] for item in batch]
                self.db.upsert_documents(ids, texts, metadatas)
                # 根据 enrich 后的顺序推断：前半段是 adds，后半段是 updates
                batch_start = i
                batch_end = i + len(batch)
                if batch_start < add_count:
                    result.added += min(len(batch), add_count - batch_start)
                if batch_end > add_count:
                    result.updated += min(len(batch), batch_end - add_count)
            except Exception as e:
                error_msg = f"Upsert batch {i // self.batch_size} failed: {e}"
                logger.error(error_msg)
                result.errors.append(error_msg)

        # 2. 批量删除
        for i in range(0, len(changes.deletes), self.batch_size):
            batch = changes.deletes[i : i + self.batch_size]
            try:
                self.db.delete_documents(batch)
                result.deleted += len(batch)
            except Exception as e:
                error_msg = f"Delete batch {i // self.batch_size} failed: {e}"
                logger.error(error_msg)
                result.errors.append(error_msg)

        return result

    def rebuild_all(
        self,
        records: List[tuple[str, str, Dict[str, Any]]],
    ) -> IndexResult:
        """全量重建：清空集合后重新写入所有记录。

        Args:
            records: (stable_id, text, metadata) 元组列表。

        Returns:
            IndexResult: 操作统计。
        """
        result = IndexResult()
        try:
            self.db.clear()
        except Exception as e:
            result.errors.append(f"Clear failed: {e}")
            return result

        enriched = self._enrich_metadata(list(records))
        for i in range(0, len(enriched), self.batch_size):
            batch = enriched[i : i + self.batch_size]
            try:
                ids = [r[0] for r in batch]
                texts = [r[1] for r in batch]
                metadatas = [r[2] for r in batch]
                self.db.upsert_documents(ids, texts, metadatas)
                result.added += len(batch)
            except Exception as e:
                error_msg = f"Rebuild batch {i // self.batch_size} failed: {e}"
                logger.error(error_msg)
                result.errors.append(error_msg)

        return result


__all__ = [
    "IncrementalIndexer",
    "IndexResult",
]
