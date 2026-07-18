"""
retrieval.sync — 知识库增量同步管道。

提供知识库增量新增/修改/删除、source_hash 变更检测、
版本切换与同步日志记录的完整管道。

惰性导入避免在包初始化时触发 chromadb 等重型依赖。

快速开始:
    from langchain_app.retrieval.sync.sync_api import run_sync

    # 构建 source_records: [(stable_id, text, metadata), ...]
    result = run_sync(config, db_dir, collection, source_records)
    if result.success:
        print(f"Synced to version {result.kb_version}")
"""

from __future__ import annotations

from typing import Any


def __getattr__(name: str) -> Any:
    if name in {"ChangeSet", "compute_source_hash", "detect_changes", "detect_from_collection"}:
        from langchain_app.retrieval.sync.change_detector import (
            ChangeSet,
            compute_source_hash,
            detect_changes,
            detect_from_collection,
        )
        _locals = {
            "ChangeSet": ChangeSet,
            "compute_source_hash": compute_source_hash,
            "detect_changes": detect_changes,
            "detect_from_collection": detect_from_collection,
        }
        return _locals[name]

    if name in {"IncrementalIndexer", "IndexResult"}:
        from langchain_app.retrieval.sync.incremental_indexer import (
            IncrementalIndexer,
            IndexResult,
        )
        _locals = {
            "IncrementalIndexer": IncrementalIndexer,
            "IndexResult": IndexResult,
        }
        return _locals[name]

    if name in {"SyncRecord", "ValidationError", "VersionManager"}:
        from langchain_app.retrieval.sync.version_manager import (
            SyncRecord,
            ValidationError,
            VersionManager,
        )
        _locals = {
            "SyncRecord": SyncRecord,
            "ValidationError": ValidationError,
            "VersionManager": VersionManager,
        }
        return _locals[name]

    if name in {"SyncResult", "run_sync", "build_from_excel", "SchemaValidationError", "validate_source_records"}:
        from langchain_app.retrieval.sync.sync_api import (
            SchemaValidationError,
            SyncResult,
            build_from_excel,
            run_sync,
            validate_source_records,
        )
        _locals = {
            "SchemaValidationError": SchemaValidationError,
            "SyncResult": SyncResult,
            "build_from_excel": build_from_excel,
            "run_sync": run_sync,
            "validate_source_records": validate_source_records,
        }
        return _locals[name]

    raise AttributeError(f"module 'langchain_app.retrieval.sync' has no attribute '{name}'")


__all__ = [
    # change_detector
    "ChangeSet",
    "compute_source_hash",
    "detect_changes",
    "detect_from_collection",
    # incremental_indexer
    "IncrementalIndexer",
    "IndexResult",
    # version_manager
    "SyncRecord",
    "ValidationError",
    "VersionManager",
    # sync_api
    "SyncResult",
    "run_sync",
    "build_from_excel",
    "SchemaValidationError",
    "validate_source_records",
]
