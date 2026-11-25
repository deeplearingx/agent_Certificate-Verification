#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Sync API — 知识库增量同步编排器。

串联 change_detector → incremental_indexer → version_manager 全流程。
使用蓝绿（blue/green）双集合切换实现 staging → active 原子切换：

  1. 读取 _active_pointer.json 确定当前 active 集合（蓝/绿）
  2. 将另一槽（绿/蓝）作为 staging，写入所有变更
  3. 校验 staging 集合
  4. 更新指针 → staging 变为 active（原子切换）
  5. 清理旧 active 集合

可被 FastAPI 端点、定时任务或 CLI 调用。

Usage:
    result = run_sync(config, db_dir, collection, source_records)
"""

from __future__ import annotations

import argparse
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple
from zipfile import BadZipFile

from langchain_app.retrieval.sync.change_detector import (
    ChangeSet,
    compute_source_hash,
    detect_from_collection,
    generate_record_id,
    parse_record_id,
)
from langchain_app.retrieval.sync.incremental_indexer import (
    IncrementalIndexer,
    IndexResult,
)
from langchain_app.retrieval.sync.version_manager import (
    VersionManager,
    ValidationError,
    read_active_pointer,
    write_active_pointer,
    clear_old_collection,
)

logger = logging.getLogger(__name__)


class SchemaValidationError(ValueError):
    """源记录不符合预期 schema。"""


# 各 source_type 的必填 metadata 字段（空列表 = 不校验 metadata）
SOURCE_SCHEMAS: Dict[str, List[str]] = {
    "temperature": ["仪器名称", "依据", "温度要求", "相对湿度要求", "FILE_CODE"],
    "address": ["校准地址", "专业室"],
    "general_cycle": ["仪器名称", "依据", "建议校准周期"],
    "huawei_cycle": ["仪器名称", "依据", "建议校准周期"],
    "cnas": ["仪器名称", "校准依据", "file_code", "被测量", "测量范围", "不确定度"],
}


def validate_source_records(
    source_records: List[Tuple[str, str, Dict[str, Any]]],
    source_type: str = "",
) -> List[str]:
    """校验 source_records 的结构完整性和必填字段。

    Args:
        source_records: (business_key, text, metadata) 元组列表。
        source_type: 数据源类型（如 "temperature"）。空则不校验 metadata 字段。

    Returns:
        校验警告列表（空列表 = 全部通过）。

    Raises:
        SchemaValidationError: 记录结构不完整（空 key/空 text/非 dict metadata）。
    """
    warnings: List[str] = []

    for i, record in enumerate(source_records):
        idx = f"[{i}]"

        # 结构校验
        if not isinstance(record, tuple) or len(record) != 3:
            raise SchemaValidationError(
                f"{idx} 记录不是 (str, str, dict) 三元组: {type(record)}"
            )

        key, text, metadata = record

        if not isinstance(key, str) or not key.strip():
            raise SchemaValidationError(f"{idx} business_key 为空或非字符串: {key!r}")
        if not isinstance(text, str) or not text.strip():
            raise SchemaValidationError(
                f"{idx} text 为空或非字符串 (key={key!r})"
            )
        if not isinstance(metadata, dict):
            raise SchemaValidationError(
                f"{idx} metadata 不是 dict (key={key!r}): {type(metadata)}"
            )

    # 按 source_type 校验必填 metadata 字段
    required = SOURCE_SCHEMAS.get(source_type, [])
    if required:
        for i, (key, text, metadata) in enumerate(source_records):
            missing = [f for f in required if not metadata.get(f)]
            if missing:
                warnings.append(
                    f"[{i}] (key={key!r}) metadata 缺少必填字段: {', '.join(missing)}"
                )

    return warnings


def _resolve_blue_green(logical_collection: str) -> tuple[str, str]:
    """返回 (slot_a_name, slot_b_name) 两个蓝绿槽位名。"""
    return (
        f"{logical_collection}_a",
        f"{logical_collection}_b",
    )


def resolve_active_and_staging(
    db_dir: str,
    logical_collection: str,
) -> tuple[str, str]:
    """解析当前 active 集合名和应写入的 staging 集合名。

    Args:
        db_dir: Chroma 数据库目录。
        logical_collection: 逻辑集合名（如 "temperature_data"）。

    Returns:
        (active_collection, staging_collection) — staging 用于本次写入。
    """
    slot_a, slot_b = _resolve_blue_green(logical_collection)
    active = read_active_pointer(db_dir, slot_a)
    staging = slot_b if active == slot_a else slot_a
    return active, staging


def normalize_record_ids(
    source_records: List[Tuple[str, str, Dict[str, Any]]],
    source_type: str,
    source_file: str,
) -> List[Tuple[str, str, Dict[str, Any]]]:
    """将 source_records 中的 stable_id 转换为规范 record_id。

    规范 record_id = source_type || source_file || business_key。

    Args:
        source_records: [(business_key, text, metadata), ...]。
        source_type: 数据源类型（如 "temperature", "cnas"）。
        source_file: 源文件名或标识。

    Returns:
        转换后的 [(record_id, text, enriched_metadata), ...]，
        其中 metadata 中包含原始 business_key、source_type、source_file。
    """
    result: List[Tuple[str, str, Dict[str, Any]]] = []
    for business_key, text, metadata in source_records:
        record_id = generate_record_id(source_type, source_file, business_key)
        meta = dict(metadata or {})
        meta["record_id"] = record_id
        meta["business_key"] = str(business_key).strip()
        meta["source_type"] = source_type
        meta["source_file"] = source_file
        result.append((record_id, text, meta))
    return result


_HASH_EXCLUDED = frozenset({"source_updated_at", "indexed_at", "kb_version", "record_id"})


def enrich_records_with_hash(
    source_records: List[Tuple[str, str, Dict[str, Any]]],
) -> List[Tuple[str, str, Dict[str, Any]]]:
    """为 source_records 的 metadata 计算并写入 source_hash。

    正常增量路径由 detect_changes 自动计算 hash 并写入 changes.adds/updates，
    但 rebuild_all 直接使用原始 source_records，需要在这里补充。
    """
    enriched = []
    for rid, text, meta in source_records:
        m = dict(meta or {})
        hash_meta = {k: v for k, v in m.items() if k not in _HASH_EXCLUDED}
        m["source_hash"] = compute_source_hash(text, hash_meta)
        enriched.append((rid, text, m))
    return enriched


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
    needs_rebuild: bool = False
    switched_staging_to_active: bool = False
    active_collection: str = ""
    staging_collection: str = ""
    source_type: str = ""
    source_file: str = ""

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
            "switched_staging_to_active": self.switched_staging_to_active,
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
    source_type: str = "",
    source_file: str = "",
) -> SyncResult:
    """执行一次完整的增量同步。

    流程：
        1. 通过 _active_pointer.json 解析 active / staging 槽位
        2. 从 active 集合读取现有 hash 状态进行变更检测
        3. 将变更写入 staging 集合
        4. 校验 staging 集合
        5. 更新指针，staging → active（原子切换）
        6. 清理旧 active 集合

    Args:
        config: 应用配置，至少提供 embed_model_path。
        db_dir: Chroma 数据库目录。
        collection: 逻辑集合名称。
        source_records: (business_key, text, metadata) 元组列表。
                        若 source_type 和 source_file 非空，stable_id 将被
                        自动转换为 record_id = source_type||source_file||business_key。
        kb_version: 本次版本号（默认 config.sync_kb_version）。
        sample_queries: 校验阶段的抽样查询。
        batch_size: 每批写入记录数。
        max_deletion_ratio: 允许的最大删除比例。
        force_rebuild: 全量重建（清空 staging 后重新写入）。
        source_type: 数据源类型（如 "temperature"、"cnas"）。用于 record_id 生成。
        source_file: 源文件名或标识。用于 record_id 生成。

    Returns:
        SyncResult: 同步结果。
    """
    start = time.time()
    result = SyncResult()
    result.source_type = source_type
    result.source_file = source_file

    if not source_records:
        result.success = True
        result.duration_seconds = time.time() - start
        result.error_message = "No source records provided — nothing to sync."
        logger.warning(result.error_message)
        return result

    # 0. Schema 校验
    try:
        schema_warnings = validate_source_records(source_records, source_type)
        result.validation_warnings.extend(schema_warnings)
        if schema_warnings:
            logger.warning(
                "Schema validation found %d field issues: %s",
                len(schema_warnings), "; ".join(schema_warnings[:3]),
            )
    except SchemaValidationError as e:
        result.success = False
        result.error_message = f"Schema validation failed: {e}"
        result.duration_seconds = time.time() - start
        logger.error(result.error_message)
        return result

    try:
        embed_model = getattr(config, "embed_model_path", "BAAI/bge-m3")
        _kb_version = kb_version or getattr(config, "sync_kb_version", "1.0")
        _max_del_ratio = max_deletion_ratio or getattr(config, "sync_max_deletion_ratio", 0.3)

        # 0. 将 source_type/source_file 写入 record_id（若提供了这两个参数）
        if source_type and source_file:
            source_records = normalize_record_ids(source_records, source_type, source_file)
            logger.info(
                "Normalized %d records with record_id pattern: %s||%s||<key>",
                len(source_records), source_type, source_file,
            )

        # 1. 解析蓝绿槽位
        active_coll, staging_coll = resolve_active_and_staging(db_dir, collection)
        result.active_collection = active_coll
        result.staging_collection = staging_coll
        logger.info(
            "Sync slots: active=%s, staging=%s (logical=%s)",
            active_coll, staging_coll, collection,
        )

        # 2. 打开 active 集合（只读变更检测）
        from langchain_app.core import VectorDatabase

        db_active = VectorDatabase(
            collection_name=active_coll,
            persist_directory=db_dir,
            embedding_model=embed_model,
        )
        collection_raw = db_active.vector_store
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

        if old_style_db and changes.total_changes >= len(existing_ids) * 0.5:
            logger.warning(
                "Existing records lack source_hash metadata — "
                "every record appears as 'add'. Use force_rebuild=True "
                "for initial migration, or re-run to proceed incrementally."
            )

        # 4. 打开 staging 集合（读写）
        db_staging = VectorDatabase(
            collection_name=staging_coll,
            persist_directory=db_dir,
            embedding_model=embed_model,
        )
        version_mgr = VersionManager(db_staging, db_dir, staging_coll)

        if force_rebuild or not changes.has_changes:
            if force_rebuild:
                logger.info("Force rebuild: writing all %d records to staging '%s'", len(source_records), staging_coll)
                # 为所有记录添加 source_hash（增量路径由 detect_changes 添加，force_rebuild 需要自行补充）
                enriched_records = enrich_records_with_hash(source_records)
                indexer = IncrementalIndexer(db_staging, batch_size=batch_size, kb_version=_kb_version)
                index_result = indexer.rebuild_all(enriched_records)
                result.index_result = index_result
                changes.adds = []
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
            else:
                # 无变更：保持 staging 为空，跳过 indexer
                index_result = IndexResult()
                result.index_result = index_result
                result.success = True
                result.kb_version = _kb_version
                result.duration_seconds = time.time() - start
                logger.info("No changes detected — nothing to sync.")
                return result
        else:
            # 5. 增量索引 → staging 集合
            indexer = IncrementalIndexer(db_staging, batch_size=batch_size, kb_version=_kb_version)
            # 全量写入 staging（不是只写 diff — 因为 staging 是空集合，需要完整数据）
            # 为所有记录添加 source_hash（detect_changes 在内存中计算但未回写 source_records）
            enriched_records = enrich_records_with_hash(source_records)
            index_result = indexer.rebuild_all(enriched_records)
            result.index_result = index_result
            logger.info(
                "Staging index result: +%d, errors=%d",
                index_result.added,
                len(index_result.errors),
            )

            if index_result.errors:
                error_msg = "; ".join(index_result.errors[:3])
                version_mgr.fail_sync(
                    f"Index errors: {error_msg}",
                    change_info={"added": index_result.added},
                )
                result.success = False
                result.error_message = f"Index errors: {error_msg}"
                result.duration_seconds = time.time() - start
                return result

        # 6. 校验 staging 集合
        try:
            warnings = version_mgr.validate(
                expected_adds=len(source_records),
                expected_updates=0,
                expected_deletes=0,
                max_deletion_ratio=_max_del_ratio,
                sample_queries=sample_queries,
            )
            result.validation_warnings.extend(warnings)
        except ValidationError as e:
            version_mgr.fail_sync(
                str(e),
                change_info={"added": len(source_records)},
            )
            result.success = False
            result.error_message = str(e)
            result.duration_seconds = time.time() - start
            return result

        # 7. 切换指针：staging → active
        sync_record = version_mgr.switch_active(
            _kb_version,
            change_info={
                "added": index_result.added,
                "updated": index_result.updated,
                "deleted": index_result.deleted,
            },
        )
        result.kb_version = _kb_version
        result.total_after_sync = sync_record.total_after_sync

        # 写入指针文件（原子切换的关键：后续查询将读到 staging 作为 active）
        write_active_pointer(
            db_dir=db_dir,
            active_collection=staging_coll,
            kb_version=_kb_version,
            previous_collection=active_coll,
        )
        result.switched_staging_to_active = True

        # 8. 清理旧的 active 集合（异步/尽力而为）
        clear_old_collection(db_dir, active_coll, staging_coll)

        result.success = True
        result.duration_seconds = time.time() - start
        logger.info(
            "Sync completed: version=%s, active=%s, total=%d, %.1fs",
            _kb_version, staging_coll, result.total_after_sync, result.duration_seconds,
        )

    except Exception as e:
        logger.exception("Sync failed unexpectedly")
        result.success = False
        result.error_message = str(e)

    return result


def build_from_excel(
    filepath: str,
    sheet_name: str = "Sheet1",
    id_column: str = "id",
    text_column: str = "content",
    metadata_columns: Optional[List[str]] = None,
) -> Optional[List[Tuple[str, str, Dict[str, Any]]]]:
    """从 Excel 文件构建 source_records。"""
    try:
        records, _ = read_excel_records(filepath, sheet_name, id_column, text_column, metadata_columns=metadata_columns)
    except Exception as e:
        logger.error("Failed to read Excel %s: %s", filepath, e)
        return None
    return records


def read_excel_records(
    filepath: str,
    sheet_name: str,
    id_column: str,
    text_column: str,
    *,
    metadata_columns: Optional[List[str]] = None,
    kb_type: str = "",
) -> tuple[List[Tuple[str, str, Dict[str, Any]]], str]:
    """Read a mapped sheet or the selected knowledge base's original layout."""
    import pandas as pd

    sheet = sheet_name.strip()
    sheet_label = f"工作表“{sheet}”" if sheet else "第一张工作表"
    try:
        df = pd.read_excel(filepath, sheet_name=sheet or 0, dtype=str)
    except (ValueError, OSError, ImportError, BadZipFile) as exc:
        raise ValueError(f"无法读取 Excel 的{sheet_label}：{exc}") from exc

    missing = [column for column in dict.fromkeys((id_column, text_column)) if column not in df.columns]
    if missing:
        if kb_type and (id_column, text_column) == ("id", "content"):
            from langchain_app.retrieval.sync.excel_layouts import EXCEL_LAYOUTS

            layout = EXCEL_LAYOUTS.get(kb_type)
            if layout is not None:
                missing_native = [column for column in layout.required_columns if column not in df.columns]
                if not missing_native:
                    records = layout.build_records(df)
                    if len({key for key, _, _ in records}) != len(records):
                        raise ValueError(f"{sheet_label}有重复的记录标识，请检查源表数据。")
                    return records, layout.source_file
                required = "、".join(layout.required_columns)
                raise ValueError(f"{sheet_label}需要 id 和 content 列，或包含{layout.source_file}的原表列：{required}。")
        raise ValueError(f"{sheet_label}缺少列：{'、'.join(missing)}。请检查工作表与字段映射。")

    if metadata_columns is None:
        metadata_columns = [c for c in df.columns if c not in (id_column, text_column)]

    records: List[Tuple[str, str, Dict[str, Any]]] = []
    for _, row in df.iterrows():
        # 先检查 NaN/空值，避免 str(nan) → "nan" 导致重复 ID
        stable_id_val = row.get(id_column)
        if pd.isna(stable_id_val):
            continue
        stable_id = str(stable_id_val).strip()
        text_val = row.get(text_column)
        text = str(text_val).strip() if pd.notna(text_val) else ""
        if not stable_id or not text:
            continue
        metadata = {}
        for col in metadata_columns:
            val = row.get(col)
            if pd.notna(val):
                metadata[col] = str(val).strip()
        records.append((stable_id, text, metadata))

    return records, ""


# ── CLI ──────────────────────────────────────────────

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Knowledge base incremental sync")
    parser.add_argument("--db-dir", required=True, help="Chroma database directory")
    parser.add_argument("--collection", required=True, help="Logical collection name")
    parser.add_argument("--source", required=True, help="Source file (Excel)")
    parser.add_argument("--sheet", default="Sheet1", help="Excel sheet name")
    parser.add_argument("--id-column", default="id", help="Column used as stable_id")
    parser.add_argument("--text-column", default="content", help="Column used as text")
    parser.add_argument("--kb-version", default=None, help="Knowledge base version tag")
    parser.add_argument("--batch-size", type=int, default=100, help="Write batch size")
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
