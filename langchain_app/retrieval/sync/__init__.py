#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
retrieval.sync — 知识库增量同步管道。

提供知识库增量新增/修改/删除、source_hash 变更检测、
版本切换与同步日志记录的完整管道。

快速开始:
    from langchain_app.retrieval.sync.sync_api import run_sync

    # 构建 source_records: [(stable_id, text, metadata), ...]
    result = run_sync(config, db_dir, collection, source_records)
    if result.success:
        print(f"Synced to version {result.kb_version}")
"""

from langchain_app.retrieval.sync.change_detector import (
    ChangeSet,
    compute_source_hash,
    detect_changes,
    detect_from_collection,
)

from langchain_app.retrieval.sync.incremental_indexer import (
    IncrementalIndexer,
    IndexResult,
)

from langchain_app.retrieval.sync.version_manager import (
    SyncRecord,
    ValidationError,
    VersionManager,
)

from langchain_app.retrieval.sync.sync_api import (
    SyncResult,
    run_sync,
    build_from_excel,
)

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
]
