#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Change Detector — source_hash 变更检测模块。

针对 Excel/TXT 知识源，计算稳定 source_hash 并与 Chroma 集合中
已存储的 hash 比对，识别新增/修改/删除条目。

Usage:
    detector = ChangeDetector()
    changes = detector.detect(source_records, stored_hashes)
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple


# 计算 source_hash 时排除的字段（时间戳变化不应触发重索引）
HASH_EXCLUDED_FIELDS = frozenset({
    "source_updated_at",
    "indexed_at",
    "kb_version",
})

# record_id 字段分隔符（确保不会出现在各组成部分中）
_RECORD_ID_SEP = "||"


def generate_record_id(
    source_type: str,
    source_file: str,
    business_key: str,
) -> str:
    """按规范生成稳定主键 record_id = source_type + source_file + business_primary_key。

    分隔符使用 '||'（双竖线），避免与业务键中的 "-"、"_"、":" 等冲突。

    Args:
        source_type: 数据源类型，如 "temperature"、"cnas"、"address"、"cycle"。
        source_file: 源文件名或标识，如 "temperature_requirements.xlsx"。
        business_key: 业务主键，如记录 ID 或行号。

    Returns:
        唯一 record_id 字符串，可用于 Chroma upsert/delete。
    """
    # 将 None 或 nan 转为空字符串，避免 "nan" 成为重复 ID
    if business_key is None or (isinstance(business_key, float) and str(business_key) == "nan"):
        business_key = ""
    return _RECORD_ID_SEP.join([
        str(source_type or "").strip(),
        str(source_file or "").strip(),
        str(business_key).strip(),
    ])


def parse_record_id(record_id: str) -> dict:
    """将 record_id 拆回组成部分。"""
    parts = record_id.split(_RECORD_ID_SEP, 2)
    return {
        "source_type": parts[0] if len(parts) > 0 else "",
        "source_file": parts[1] if len(parts) > 1 else "",
        "business_key": parts[2] if len(parts) > 2 else "",
    }


def compute_source_hash(
    text: str,
    metadata: Optional[Dict[str, Any]] = None,
    *,
    key_fields: Optional[List[str]] = None,
) -> str:
    """为单条知识记录计算稳定的 source_hash。

    Args:
        text: 文档正文。
        metadata: 元数据字典（排序后参与 hash）。
        key_fields: 仅使用 metadata 中的这些字段参与 hash；
                    为 None 则使用全部字段。

    Returns:
        十六进制 MD5 摘要（32 字符）。
    """
    hasher = hashlib.md5(usedforsecurity=False)
    hasher.update((text or "").encode("utf-8"))

    if metadata:
        meta_slice = {}
        if key_fields is not None:
            for k in key_fields:
                if k in metadata:
                    meta_slice[k] = metadata[k]
        else:
            meta_slice = dict(metadata)
        # 稳定序列化：按键排序
        meta_json = json.dumps(meta_slice, sort_keys=True, ensure_ascii=False, default=str)
        hasher.update(meta_json.encode("utf-8"))

    return hasher.hexdigest()


@dataclass
class ChangeSet:
    """变更集：描述自上次同步以来知识源的变化。"""

    adds: List[Tuple[str, str, Dict[str, Any]]] = field(default_factory=list)
    """新增条目：(stable_id, text, metadata) 元组列表。stable_id 用于 Chroma upsert。"""

    updates: List[Tuple[str, str, Dict[str, Any]]] = field(default_factory=list)
    """修改条目：(stable_id, text, metadata) 元组列表。"""

    deletes: List[str] = field(default_factory=list)
    """删除条目的 stable_id 列表。"""

    @property
    def total_changes(self) -> int:
        return len(self.adds) + len(self.updates) + len(self.deletes)

    @property
    def has_changes(self) -> bool:
        return self.total_changes > 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "adds": len(self.adds),
            "updates": len(self.updates),
            "deletes": len(self.deletes),
            "total": self.total_changes,
        }


def extract_stored_hashes(
    collection_get_result: Dict[str, Any],
    hash_field: str = "source_hash",
    id_field: str = "stable_id",
) -> Dict[str, str]:
    """从 Chroma collection.get() 结果中提取 stable_id → source_hash 映射。

    Args:
        collection_get_result: collection.get(include=["metadatas"]) 返回值。
        hash_field: 元数据中存储 hash 的字段名。
        id_field: 元数据中存储 stable_id 的字段名（若 blank 则用 Chroma 自带 id）。

    Returns:
        Dict[str, str]: stable_id → source_hash。
    """
    mapping: Dict[str, str] = {}
    ids = collection_get_result.get("ids") or []
    metadatas = collection_get_result.get("metadatas") or []

    for chroma_id, meta in zip(ids, metadatas):
        meta = meta or {}
        stable = meta.get(id_field) or chroma_id
        stored_hash = meta.get(hash_field)
        if stored_hash:
            mapping[str(stable)] = str(stored_hash)
    return mapping


def detect_changes(
    new_records: List[Tuple[str, str, Dict[str, Any]]],
    stored_hashes: Dict[str, str],
    *,
    stable_id_field: str = "stable_id",
    hash_field: str = "source_hash",
    key_fields: Optional[List[str]] = None,
) -> ChangeSet:
    """比对新旧数据，生成变更集。

    new_records 中的每个元素为 (stable_id, text, metadata) 元组，
    stable_id 是稳定业务主键，用于 upsert/delete。

    Args:
        new_records: 当前知识源的全部有效记录。
        stored_hashes: 从 Chroma 提取的 stable_id → source_hash 映射。
        stable_id_field: metadata 中存储 stable_id 的字段名。
        hash_field: 写入 metadata 的 hash 字段名。
        key_fields: 参与 hash 运算的 metadata 字段（None=全量）。

    Returns:
        ChangeSet: 新增/修改/删除。
    """
    changes = ChangeSet()
    new_ids: Set[str] = set()
    seen_ids: Set[str] = set()

    for stable_id, text, metadata in new_records:
        if stable_id in seen_ids:
            continue  # 去重
        seen_ids.add(stable_id)

        meta = dict(metadata or {})
        meta[stable_id_field] = stable_id
        # 计算 hash 时排除时间戳等非内容字段
        hash_meta = {k: v for k, v in meta.items() if k not in HASH_EXCLUDED_FIELDS}
        new_hash = compute_source_hash(text, hash_meta, key_fields=key_fields)
        meta[hash_field] = new_hash
        new_ids.add(stable_id)

        old_hash = stored_hashes.get(stable_id)
        if old_hash is None:
            changes.adds.append((stable_id, text, meta))
        elif old_hash != new_hash:
            changes.updates.append((stable_id, text, meta))

    # 删除：旧库中有但新源中无的记录
    for old_id in stored_hashes:
        if old_id not in new_ids:
            changes.deletes.append(old_id)

    return changes


def detect_from_collection(
    collection_get_result: Dict[str, Any],
    new_records: List[Tuple[str, str, Dict[str, Any]]],
    *,
    stable_id_field: str = "stable_id",
    hash_field: str = "source_hash",
    key_fields: Optional[List[str]] = None,
) -> ChangeSet:
    """直接从 Chroma collection.get() 结果检出变更。

    便捷函数，内部先调用 extract_stored_hashes() 再调用 detect_changes()。
    """
    stored = extract_stored_hashes(collection_get_result, hash_field, stable_id_field)
    return detect_changes(
        new_records,
        stored,
        stable_id_field=stable_id_field,
        hash_field=hash_field,
        key_fields=key_fields,
    )


__all__ = [
    "ChangeSet",
    "compute_source_hash",
    "detect_changes",
    "detect_from_collection",
    "extract_stored_hashes",
    "generate_record_id",
    "parse_record_id",
]
