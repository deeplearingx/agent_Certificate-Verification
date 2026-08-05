#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CNAS PDF 解析中间文件（.cnas.json）的保存与读取。

将 parse_cnas_pdf 的解析结果持久化为独立中间文件，
入库时直接从中间文件加载，避免反复解析大 PDF。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from langchain_app.utils.config import AppConfig

# 中间文件格式版本。修改 records/provenance 结构时递增。
CNAS_INTERMEDIATE_FORMAT_VERSION = 1

# cnas_parser_version() 纳入哈希的源文件（相对项目根目录）。
_CNAS_PARSER_SOURCE_FILES = (
    "langchain_app/services/cnas_parser.py",
    "langchain_app/services/parsing.py",
)


def _sha256_file(path: Path) -> str:
    """计算文件 SHA256（分块读取，固定内存占用）。"""
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cnas_parser_version() -> str:
    """
    根据 CNAS 解析相关源代码计算解析器版本。

    纳入版本计算的文件：
    1. langchain_app/services/cnas_parser.py（表格抽取/修复/记录构建）
    2. langchain_app/services/parsing.py（PDF → Markdown 层）

    任一文件变化都会让旧 .cnas.json 被判为过期（提示重新解析）。
    """
    root_dir = Path(__file__).resolve().parents[2]
    digest = hashlib.sha256()
    for rel in _CNAS_PARSER_SOURCE_FILES:
        source_path = root_dir / rel
        try:
            digest.update(source_path.read_bytes())
        except Exception:
            # 极端情况下源文件不可读，仍把路径信息纳入哈希。
            digest.update(rel.encode("utf-8"))
    return digest.hexdigest()[:16]


@dataclass(frozen=True)
class CnasIntermediateFile:
    """一个 CNAS 中间文件的解析结果。"""

    records: List[Tuple[str, str, Dict[str, Any]]]
    provenance: Dict[str, Any]


def default_cnas_intermediate_path(config: AppConfig, pdf_path: Path) -> Path:
    """中间文件的默认保存路径：<cnas_intermediate_dir>/<pdf_stem>.cnas.json。

    cnas_intermediate_dir 未配置（None）时回退到 <local_json_dir>/cnas。
    """
    base = config.cnas_intermediate_dir or (config.local_json_dir / "cnas")
    return Path(base) / f"{Path(pdf_path).stem}.cnas.json"


def build_cnas_provenance(records, *, pdf_path: Path) -> Dict[str, Any]:
    """构造中间文件的溯源信息。"""
    pdf_path = Path(pdf_path)
    return {
        "format_version": CNAS_INTERMEDIATE_FORMAT_VERSION,
        "source_pdf_name": pdf_path.name,
        "source_pdf_sha256": _sha256_file(pdf_path),
        "source_pdf_size": int(pdf_path.stat().st_size),
        "parser_version": cnas_parser_version(),
        "parser_inputs": list(_CNAS_PARSER_SOURCE_FILES),
        "parsed_at": datetime.now(timezone.utc).isoformat(),
        "record_count": len(records),
    }


def save_cnas_records(
    records: List[Tuple[str, str, Dict[str, Any]]],
    *,
    pdf_path: Path,
    config: Optional[AppConfig] = None,
    out_path: Optional[Path] = None,
    parser_version: Optional[str] = None,
) -> Path:
    """
    把解析结果保存为 .cnas.json 中间文件（原子写入）。

    Args:
        records: parse_cnas_pdf 返回的 (business_key, text, metadata) 列表
        pdf_path: 来源 PDF 路径（用于溯源）
        config: 应用配置；out_path 未指定时用于推导默认路径
        out_path: 目标文件路径；未指定时使用 default_cnas_intermediate_path
        parser_version: 覆盖解析器版本哈希（测试用）；默认 cnas_parser_version()

    Returns:
        保存后的文件路径
    """
    pdf_path = Path(pdf_path)
    if out_path is None:
        if config is None:
            raise ValueError("必须提供 config 或 out_path 之一以确定中间文件路径")
        out_path = default_cnas_intermediate_path(config, pdf_path)
    out_path = Path(out_path)

    provenance = build_cnas_provenance(records, pdf_path=pdf_path)
    if parser_version is not None:
        provenance["parser_version"] = parser_version

    payload = {
        "format_version": CNAS_INTERMEDIATE_FORMAT_VERSION,
        "provenance": provenance,
        "records": [
            {"business_key": bk, "text": text, "metadata": meta}
            for bk, text, meta in records
        ],
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=out_path.parent,
            prefix=f".{out_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temp_file:
            json.dump(payload, temp_file, ensure_ascii=False, indent=2)
            temp_file.flush()
            os.fsync(temp_file.fileno())
            temp_path = Path(temp_file.name)
        temp_path.replace(out_path)
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()

    return out_path


def load_cnas_records(path: Path) -> CnasIntermediateFile:
    """
    从 .cnas.json 中间文件加载解析结果。

    Raises:
        ValueError: 文件缺失 / 非 JSON / 格式版本不符 / 结构损坏
    """
    path = Path(path)
    if not path.exists():
        raise ValueError(f"中间文件不存在: {path}")

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        raise ValueError(f"中间文件不是有效 JSON: {path}（{e}）") from e

    if not isinstance(data, dict):
        raise ValueError(f"中间文件格式错误（应为 JSON 对象）: {path}")

    format_version = data.get("format_version")
    if format_version != CNAS_INTERMEDIATE_FORMAT_VERSION:
        raise ValueError(
            f"中间文件格式版本不匹配（文件: {format_version}，当前: {CNAS_INTERMEDIATE_FORMAT_VERSION}）。"
            "文件版本过旧或由更新版程序生成，请重新解析 PDF 或升级程序。"
        )

    provenance = data.get("provenance")
    if not isinstance(provenance, dict):
        raise ValueError("中间文件缺少 provenance 溯源信息")

    records_raw = data.get("records")
    if not isinstance(records_raw, list):
        raise ValueError("中间文件缺少 records 列表")

    record_count = provenance.get("record_count")
    if record_count is not None and record_count != len(records_raw):
        raise ValueError(
            f"中间文件 record_count({record_count}) 与 records 数量({len(records_raw)})不符，文件可能已损坏"
        )

    records: List[Tuple[str, str, Dict[str, Any]]] = []
    for i, item in enumerate(records_raw):
        if not isinstance(item, dict):
            raise ValueError(f"第 {i + 1} 条记录格式错误（应为对象）")
        bk = item.get("business_key")
        text = item.get("text")
        meta = item.get("metadata")
        if not isinstance(bk, str) or not isinstance(text, str) or not isinstance(meta, dict):
            raise ValueError(
                f"第 {i + 1} 条记录缺少 business_key/text/metadata 或类型不正确"
            )
        records.append((bk, text, meta))

    return CnasIntermediateFile(records=records, provenance=provenance)


def cnas_intermediate_is_stale(provenance: Dict[str, Any]) -> Tuple[bool, str]:
    """检查中间文件是否由非当前解析器版本生成（仅提示，不阻断入库）。"""
    stored = provenance.get("parser_version", "")
    if stored and stored == cnas_parser_version():
        return False, ""
    return True, "该中间文件由旧版解析器生成，建议重新解析后再入库"
