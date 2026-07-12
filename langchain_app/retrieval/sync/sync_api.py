#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Sync API — 知识库增量同步编排器。

串联 change_detector → incremental_indexer → version_manager 全流程。
可被 FastAPI 端点、定时任务或 CLI 调用。

Usage:
    # 编程调用
    result = run_sync(config, db_dir, collection, source_records)

    # CLI
    python -m langchain_app.retrieval.sync.sync_api \\
        --db-dir vector_db/temperature --collection temperature_data \\
        --source data/temperature.xlsx
"""

from __future__ import annotations

import argparse
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from langchain_app.core import VectorDatabase
from langchain_app.retrieval.sync.change_detector import (
    ChangeSet,
    detect_from_collection,
)
from langchain_app.retrieval.sync.incremental_indexer import (
    IncrementalIndexer,
    IndexResult,
)
from langchain_app.retrieval.sync.version_manager import (
    VersionManager,
    ValidationError,
)

logger = logging.getLogger(__name__)


@dataclass
class SyncResult:
    """一次同步运行的综合结果。"""

    success: bool = False
    kb_version: str = ""
    changes: ChangeSet = field(default_factory=ChangeSet)
    index_result: Optional[IndexResult] = None
    validation_warnings: List[str] = field(default_factory=list)
    error_message: str = ""
    duration_seconds: float = 0.0
    total_after_sync: int = 0
    needs_rebuild: bool = False  # True when old records lack source_hash

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "kb_version": self.kb_version,
            "changes": self.changes.to_dict() if self.changes else {},
            "index_result": {
                "added": self.index_result.added if self.index_result else 0,
                "updated": self.index_result.updated if self.index_result else 0,
                "deleted": self.index_result.deleted if self.index_result else 0,
                "errors": self.index_result.errors if self.index_result else [],
            },
            "validation_warnings": self.validation_warnings,
            "error_message": self.error_message,
            "duration_seconds": self.duration_seconds,
            "total_after_sync": self.total_after_sync,
            "needs_rebuild": self.needs_rebuild,
        }


def run_sync(
    config: Any,
    db_dir: str,
    collection: str,
    source_records: List[Tuple[str, str, Dict[str, Any]]],
    *,
    kb_version: Optional[str] = None,
    sample_queries: Optional[List[str]] = None,
    batch_size: int = 100,
    max_deletion_ratio: Optional[float] = None,
    force_rebuild: bool = False,
) -> SyncResult:
    """执行一次完整的增量同步。

    Args:
        config: 应用配置（AppConfig），至少提供 embed_model_path。
        db_dir: Chroma 数据库目录。
        collection: Chroma 集合名称。
        source_records: 知识源全部有效记录列表，
                       每个元素为 (stable_id, text, metadata)。
        kb_version: 本次同步的知识库版本号（默认取自 config.sync_kb_version）。
        sample_queries: 校验阶段的抽样查询列表。
        batch_size: 每批写入记录数。
        max_deletion_ratio: 允许的最大删除比例。
        force_rebuild: 全量重建（清空后重新写入全部记录）。

    Returns:
        SyncResult: 同步结果。
    """
    start = time.time()
    result = SyncResult()

    if not source_records:
        result.success = True
        result.duration_seconds = time.time() - start
        result.error_message = "No source records provided — nothing to sync."
        logger.warning(result.error_message)
        return result

    try:
        embed_model = getattr(config, "embed_model_path", "BAAI/bge-m3")

        # 1. 打开数据库
        db = VectorDatabase(
            collection_name=collection,
            persist_directory=db_dir,
            embedding_model=embed_model,
        )
        version_mgr = VersionManager(db, db_dir, collection)
        _kb_version = kb_version or getattr(config, "sync_kb_version", "1.0")
        _max_del_ratio = max_deletion_ratio or getattr(
            config, "sync_max_deletion_ratio", 0.3
        )

        # 2. 读取当前 Chroma 中的 hash 状态
        collection_raw = db.vector_store
        if collection_raw is not None:
            existing_data = collection_raw.get(include=["metadatas"])
        else:
            existing_data = {"ids": [], "metadatas": []}

        existing_ids = existing_data.get("ids") or []
        existing_metadatas = existing_data.get("metadatas") or []

        # 检查是否存在无 source_hash 的旧数据
        has_any_hash = any(
            (meta or {}).get("source_hash") for meta in existing_metadatas
        )
        old_style_db = bool(existing_ids) and not has_any_hash
        result.needs_rebuild = old_style_db

        # 3. 变更检测
        changes = detect_from_collection(existing_data, source_records)
        result.changes = changes
        logger.info("Detected changes: %s", changes.to_dict())

        # 如果是旧式库（无 hash），所有记录都会显示为新增，提示重建
        if old_style_db and changes.total_changes >= len(existing_ids) * 0.5:
            logger.warning(
                "Existing records lack source_hash metadata — "
                "every record appears as 'add'. Use force_rebuild=True "
                "for initial migration, or re-run with the same Excel "
                "to proceed incrementally."
            )

        # 如果强制全量重建
        if force_rebuild:
            logger.info("Force rebuild: clearing collection and re-adding all records")
            indexer = IncrementalIndexer(db, batch_size=batch_size)
            index_result = indexer.rebuild_all(source_records)
            result.index_result = index_result
            # 将全量写入作为 adds 统计
            changes.adds = source_records
            changes.updates = []
            changes.deletes = []
            if index_result.errors:
                version_mgr.fail_sync(
                    f"Rebuild errors: {'; '.join(index_result.errors[:3])}",
                    change_info={"added": index_result.added},
                )
                result.success = False
                result.error_message = f"Rebuild errors: {'; '.join(index_result.errors[:3])}"
                result.duration_seconds = time.time() - start
                return result
            # 跳过后面的增量索引，直接去校验+版本切换
            result.index_result = index_result
            logger.info("Rebuild result: added %d, errors %d", index_result.added, len(index_result.errors))
        elif not changes.has_changes:
            result.success = True
            result.kb_version = _kb_version
            result.duration_seconds = time.time() - start
            logger.info("No changes detected — nothing to sync.")
            return result
        else:
            # 4. 增量索引（非重建模式）
            indexer = IncrementalIndexer(db, batch_size=batch_size)
            index_result = indexer.apply_changes(changes)
            result.index_result = index_result
            logger.info(
                "Index result: +%d/~%d/-%d, errors=%d",
                index_result.added,
                index_result.updated,
                index_result.deleted,
                len(index_result.errors),
            )

            if index_result.errors:
                error_msg = "; ".join(index_result.errors[:3])
                version_mgr.fail_sync(
                    f"Index errors: {error_msg}",
                    change_info={
                        "added": index_result.added,
                        "updated": index_result.updated,
                        "deleted": index_result.deleted,
                    },
                )
                result.success = False
                result.error_message = f"Index errors: {error_msg}"
                result.duration_seconds = time.time() - start
                return result

        # 5. 校验
        try:
            warnings = version_mgr.validate(
                expected_adds=len(changes.adds),
                expected_updates=len(changes.updates),
                expected_deletes=len(changes.deletes),
                max_deletion_ratio=_max_del_ratio,
                sample_queries=sample_queries,
            )
            result.validation_warnings = warnings
        except ValidationError as e:
            version_mgr.fail_sync(
                str(e),
                change_info={
                    "added": index_result.added,
                    "updated": index_result.updated,
                    "deleted": index_result.deleted,
                },
            )
            result.success = False
            result.error_message = str(e)
            result.duration_seconds = time.time() - start
            return result

        # 6. 版本切换
        sync_record = version_mgr.switch_active(
            _kb_version,
            change_info={
                "added": index_result.added,
                "updated": index_result.updated,
                "deleted": index_result.deleted,
            },
        )

        result.success = True
        result.kb_version = _kb_version
        result.total_after_sync = sync_record.total_after_sync
        result.duration_seconds = time.time() - start

        logger.info(
            "Sync completed: version=%s, total=%d, warnings=%d, %.1fs",
            _kb_version,
            result.total_after_sync,
            len(warnings),
            result.duration_seconds,
        )

    except Exception as e:
        logger.exception("Sync failed unexpectedly")
        result.success = False
        result.error_message = str(e)
        result.duration_seconds = time.time() - start

    return result


def build_from_excel(
    filepath: str,
    sheet_name: str = "Sheet1",
    id_column: str = "id",
    text_column: str = "content",
    metadata_columns: Optional[List[str]] = None,
) -> Optional[List[Tuple[str, str, Dict[str, Any]]]]:
    """从 Excel 文件构建 source_records（便捷工具函数）。

    Args:
        filepath: Excel 文件路径。
        sheet_name: 工作表名。
        id_column: 用作 stable_id 的列名。
        text_column: 用作正文的列名。
        metadata_columns: 列入 metadata 的列名（None=除 id/text 外的所有列）。

    Returns:
        List[(stable_id, text, metadata)] 或 None（解析失败时）。
    """
    try:
        import pandas as pd
    except ImportError:
        logger.error("pandas is required for build_from_excel")
        return None

    try:
        df = pd.read_excel(filepath, sheet_name=sheet_name, dtype=str)
    except Exception as e:
        logger.error("Failed to read Excel %s: %s", filepath, e)
        return None

    if id_column not in df.columns:
        logger.error("ID column '%s' not found in %s", id_column, filepath)
        return None
    if text_column not in df.columns:
        logger.error("Text column '%s' not found in %s", text_column, filepath)
        return None

    if metadata_columns is None:
        metadata_columns = [c for c in df.columns if c not in (id_column, text_column)]

    records: List[Tuple[str, str, Dict[str, Any]]] = []
    for _, row in df.iterrows():
        stable_id = str(row[id_column]).strip()
        text = str(row[text_column]).strip()
        if not stable_id or not text:
            continue
        metadata = {}
        for col in metadata_columns:
            val = row.get(col)
            if pd.notna(val):
                metadata[col] = str(val).strip()
        records.append((stable_id, text, metadata))

    return records


# ── CLI ──────────────────────────────────────────────

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Knowledge base incremental sync")
    parser.add_argument("--db-dir", required=True, help="Chroma database directory")
    parser.add_argument("--collection", required=True, help="Chroma collection name")
    parser.add_argument("--source", required=True, help="Source file (Excel)")
    parser.add_argument("--sheet", default="Sheet1", help="Excel sheet name")
    parser.add_argument("--id-column", default="id", help="Column used as stable_id")
    parser.add_argument("--text-column", default="content", help="Column used as text")
    parser.add_argument(
        "--kb-version", default=None, help="Knowledge base version tag"
    )
    parser.add_argument(
        "--batch-size", type=int, default=100, help="Write batch size"
    )
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    args = _parse_args()
    records = build_from_excel(
        args.source,
        sheet_name=args.sheet,
        id_column=args.id_column,
        text_column=args.text_column,
    )
    if records is None:
        logger.error("Failed to build records from %s", args.source)
        return

    logger.info("Loaded %d records from %s", len(records), args.source)

    # 构建最小配置
    from types import SimpleNamespace

    config = SimpleNamespace(
        embed_model_path="BAAI/bge-m3",
        sync_kb_version=args.kb_version or "1.0",
        sync_max_deletion_ratio=0.3,
    )

    result = run_sync(
        config,
        db_dir=args.db_dir,
        collection=args.collection,
        source_records=records,
        batch_size=args.batch_size,
    )

    import json

    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))

    if not result.success:
        exit(1)


if __name__ == "__main__":
    main()
