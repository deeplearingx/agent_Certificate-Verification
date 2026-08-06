#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Versioned, content-identified CNAS parse artifacts (``.cnas.json``)."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from langchain_app.utils.config import AppConfig


CNAS_INTERMEDIATE_FORMAT_VERSION = 2

_BASE_PARSER_SOURCE_FILES = (
    "langchain_app/services/cnas_parser.py",
    "langchain_app/services/cnas_pdfplumber_extractor.py",
)
_MINERU_PARSER_SOURCE_FILES = (
    "langchain_app/services/parsing.py",
    "pdf_md.py",
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stable_json_hash(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _requested_backend(config: Any, override: Optional[str] = None) -> str:
    value = override or getattr(config, "cnas_parser_backend", "auto") or "auto"
    value = str(value).strip().lower()
    return value if value in {"auto", "pdfplumber", "mineru"} else "auto"


def cnas_parser_source_files(backend: str = "auto") -> Tuple[str, ...]:
    files = list(_BASE_PARSER_SOURCE_FILES)
    if backend in {"auto", "mineru"}:
        files.extend(_MINERU_PARSER_SOURCE_FILES)
    return tuple(files)


def cnas_parser_version(backend: str = "auto") -> str:
    """Hash only source files that can affect the requested parser backend."""
    root_dir = Path(__file__).resolve().parents[2]
    digest = hashlib.sha256()
    for rel in cnas_parser_source_files(backend):
        source_path = root_dir / rel
        digest.update(rel.encode("utf-8"))
        try:
            digest.update(source_path.read_bytes())
        except Exception:
            digest.update(b"<unreadable>")
    return digest.hexdigest()[:16]


def build_cnas_parser_config(
    config: Any,
    *,
    requested_backend: Optional[str] = None,
    lang: str = "ch",
) -> Dict[str, Any]:
    backend = _requested_backend(config, requested_backend)
    return {
        "requested_backend": backend,
        "allow_mineru_fallback": bool(
            getattr(config, "cnas_allow_mineru_fallback", True)
        ),
        "language": str(lang or "ch"),
        "dynamic_header_mapping": True,
        "preserve_unknown_columns": True,
    }


def build_cnas_cache_identity(
    pdf_path: Path,
    config: Any,
    *,
    requested_backend: Optional[str] = None,
    lang: str = "ch",
) -> Dict[str, Any]:
    pdf_path = Path(pdf_path)
    parser_config = build_cnas_parser_config(
        config, requested_backend=requested_backend, lang=lang
    )
    backend = parser_config["requested_backend"]
    identity = {
        "format_version": CNAS_INTERMEDIATE_FORMAT_VERSION,
        "source_pdf_sha256": _sha256_file(pdf_path),
        "source_pdf_size": int(pdf_path.stat().st_size),
        "parser_version": cnas_parser_version(backend),
        "parser_config": parser_config,
    }
    identity["cache_key"] = _stable_json_hash(identity)
    return identity


@dataclass(frozen=True)
class CnasIntermediateFile:
    records: List[Tuple[str, str, Dict[str, Any]]]
    provenance: Dict[str, Any]
    quality: Dict[str, Any] = field(default_factory=dict)
    raw_records: List[Dict[str, Any]] = field(default_factory=list)


def default_cnas_intermediate_path(
    config: AppConfig,
    pdf_path: Path,
    *,
    cache_identity: Optional[Dict[str, Any]] = None,
    requested_backend: Optional[str] = None,
    lang: str = "ch",
) -> Path:
    """Return a readable path containing a short content/cache identity."""
    base = getattr(config, "cnas_intermediate_dir", None) or (
        Path(getattr(config, "local_json_dir")) / "cnas"
    )
    identity = cache_identity or build_cnas_cache_identity(
        pdf_path, config, requested_backend=requested_backend, lang=lang
    )
    short_key = str(identity["cache_key"])[:12]
    return Path(base) / f"{Path(pdf_path).stem}.{short_key}.cnas.json"


def build_cnas_provenance(
    records: List[Tuple[str, str, Dict[str, Any]]],
    *,
    pdf_path: Path,
    config: Any,
    requested_backend: Optional[str] = None,
    actual_backend: str = "",
    fallback_reason: str = "",
    cache_identity: Optional[Dict[str, Any]] = None,
    lang: str = "ch",
) -> Dict[str, Any]:
    pdf_path = Path(pdf_path)
    identity = cache_identity or build_cnas_cache_identity(
        pdf_path, config, requested_backend=requested_backend, lang=lang
    )
    return {
        **identity,
        "source_pdf_name": pdf_path.name,
        "parser_inputs": list(
            cnas_parser_source_files(
                identity["parser_config"]["requested_backend"]
            )
        ),
        "requested_backend": identity["parser_config"]["requested_backend"],
        "actual_backend": actual_backend or identity["parser_config"]["requested_backend"],
        "fallback_reason": fallback_reason,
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
    requested_backend: Optional[str] = None,
    actual_backend: str = "",
    fallback_reason: str = "",
    quality: Optional[Dict[str, Any]] = None,
    raw_records: Optional[List[Dict[str, Any]]] = None,
    cache_identity: Optional[Dict[str, Any]] = None,
    lang: str = "ch",
) -> Path:
    """Atomically save a complete CNAS parse artifact."""
    pdf_path = Path(pdf_path)
    if config is None and cache_identity is None:
        # Tests and explicit output callers may not have an AppConfig.  A
        # minimal namespace preserves the public helper's usability.
        if out_path is None:
            raise ValueError("必须提供 config 或 out_path 之一以确定中间文件路径")
        from types import SimpleNamespace

        config = SimpleNamespace(
            local_json_dir=Path(out_path).parent,
            cnas_intermediate_dir=Path(out_path).parent,
            cnas_parser_backend=requested_backend or "auto",
            cnas_allow_mineru_fallback=True,
        )
    assert config is not None

    identity = cache_identity or build_cnas_cache_identity(
        pdf_path, config, requested_backend=requested_backend, lang=lang
    )
    if parser_version is not None:
        identity = dict(identity)
        identity["parser_version"] = parser_version
        identity_without_key = {k: v for k, v in identity.items() if k != "cache_key"}
        identity["cache_key"] = _stable_json_hash(identity_without_key)

    if out_path is None:
        out_path = default_cnas_intermediate_path(
            config,
            pdf_path,
            cache_identity=identity,
            requested_backend=requested_backend,
            lang=lang,
        )
    out_path = Path(out_path)

    provenance = build_cnas_provenance(
        records,
        pdf_path=pdf_path,
        config=config,
        requested_backend=requested_backend,
        actual_backend=actual_backend,
        fallback_reason=fallback_reason,
        cache_identity=identity,
        lang=lang,
    )
    record_payload = [
        {"business_key": business_key, "text": text, "metadata": metadata}
        for business_key, text, metadata in records
    ]
    payload_core = {
        "format_version": CNAS_INTERMEDIATE_FORMAT_VERSION,
        "provenance": provenance,
        "quality": dict(quality or {}),
        "raw_records": list(raw_records or []),
        "records": record_payload,
    }
    payload = dict(payload_core)
    payload["payload_sha256"] = _stable_json_hash(payload_core)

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
    path = Path(path)
    if not path.exists():
        raise ValueError(f"中间文件不存在: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"中间文件不是有效 JSON: {path}（{exc}）") from exc
    if not isinstance(data, dict):
        raise ValueError(f"中间文件格式错误（应为 JSON 对象）: {path}")
    if data.get("format_version") != CNAS_INTERMEDIATE_FORMAT_VERSION:
        raise ValueError(
            f"中间文件格式版本不匹配（文件: {data.get('format_version')}，"
            f"当前: {CNAS_INTERMEDIATE_FORMAT_VERSION}）。请重新解析 PDF。"
        )

    payload_hash = data.get("payload_sha256")
    payload_core = {k: v for k, v in data.items() if k != "payload_sha256"}
    if not payload_hash or payload_hash != _stable_json_hash(payload_core):
        raise ValueError("中间文件完整性校验失败，文件可能不完整或已被修改")

    provenance = data.get("provenance")
    quality = data.get("quality", {})
    raw_records = data.get("raw_records", [])
    records_raw = data.get("records")
    if not isinstance(provenance, dict):
        raise ValueError("中间文件缺少 provenance 溯源信息")
    if not isinstance(quality, dict) or not isinstance(raw_records, list):
        raise ValueError("中间文件 quality/raw_records 结构错误")
    if not isinstance(records_raw, list):
        raise ValueError("中间文件缺少 records 列表")
    if provenance.get("record_count") != len(records_raw):
        raise ValueError(
            f"中间文件 record_count({provenance.get('record_count')}) 与 records "
            f"数量({len(records_raw)})不符，文件可能已损坏"
        )

    records: List[Tuple[str, str, Dict[str, Any]]] = []
    for index, item in enumerate(records_raw):
        if not isinstance(item, dict):
            raise ValueError(f"第 {index + 1} 条记录格式错误（应为对象）")
        business_key = item.get("business_key")
        text = item.get("text")
        metadata = item.get("metadata")
        if not isinstance(business_key, str) or not isinstance(text, str) or not isinstance(metadata, dict):
            raise ValueError(
                f"第 {index + 1} 条记录缺少 business_key/text/metadata 或类型不正确"
            )
        records.append((business_key, text, metadata))
    return CnasIntermediateFile(
        records=records,
        provenance=provenance,
        quality=quality,
        raw_records=raw_records,
    )


def load_fresh_cnas_cache(
    pdf_path: Path,
    config: AppConfig,
    *,
    requested_backend: Optional[str] = None,
    lang: str = "ch",
) -> Optional[Tuple[Path, CnasIntermediateFile]]:
    identity = build_cnas_cache_identity(
        pdf_path, config, requested_backend=requested_backend, lang=lang
    )
    path = default_cnas_intermediate_path(
        config,
        pdf_path,
        cache_identity=identity,
        requested_backend=requested_backend,
        lang=lang,
    )
    if not path.exists():
        return None
    try:
        loaded = load_cnas_records(path)
    except ValueError:
        return None
    provenance = loaded.provenance
    for key in (
        "cache_key",
        "source_pdf_sha256",
        "source_pdf_size",
        "parser_version",
        "parser_config",
    ):
        if provenance.get(key) != identity.get(key):
            return None
    return path, loaded


def cnas_intermediate_is_stale(
    provenance: Dict[str, Any],
    config: Optional[Any] = None,
) -> Tuple[bool, str]:
    stored_backend = str(
        provenance.get("requested_backend")
        or (provenance.get("parser_config") or {}).get("requested_backend")
        or "auto"
    )
    backend = _requested_backend(config) if config is not None else stored_backend
    stored = provenance.get("parser_version", "")
    if stored and stored == cnas_parser_version(backend):
        if config is None:
            return False, ""
        language = str((provenance.get("parser_config") or {}).get("language") or "ch")
        expected_config = build_cnas_parser_config(config, lang=language)
        if provenance.get("parser_config") == expected_config:
            return False, ""
    return True, "该中间文件由旧版或不同配置的解析器生成，建议重新解析后再入库"


__all__ = [
    "CNAS_INTERMEDIATE_FORMAT_VERSION",
    "CnasIntermediateFile",
    "build_cnas_cache_identity",
    "build_cnas_parser_config",
    "cnas_intermediate_is_stale",
    "cnas_parser_source_files",
    "cnas_parser_version",
    "default_cnas_intermediate_path",
    "load_cnas_records",
    "load_fresh_cnas_cache",
    "save_cnas_records",
]
