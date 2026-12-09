"""Recover dated capability evidence for an index built from a local CNAS PDF."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import threading
import unicodedata
import uuid

_ROOT = Path(__file__).resolve().parents[2]
_LOCK = threading.Lock()
_MEMORY: dict[str, dict] = {}
_FIELDS = ("仪器名称", "file_code", "被测量", "测量范围", "不确定度")
_VERSION = 2


def _key(record: dict) -> str:
    parts = []
    for field in _FIELDS:
        value = unicodedata.normalize("NFKC", str(record.get(field) or "")).lower()
        if field == "仪器名称":
            # Older text indexes wrap the actual instrument in a narrative.
            # Only unwrap the importer format, never use fuzzy name matching.
            wrapped = re.fullmatch(
                r'关于测量仪器[“"]([^”"]+)[”"]\s*\(序号\s*:\s*\d+\)\s*,\s*其校准能力详情如下\s*:',
                value,
            )
            if wrapped:
                value = wrapped.group(1)
        elif field == "file_code":
            # The PDF extractor sometimes stores the full standard title in
            # file_code, while older indexes store JJF电子0029 without brackets.
            standard = re.search(
                r"\b(jjf|jjg|gjb)\s*(?:\(\s*([a-z\u4e00-\u9fff]{1,8})\s*\)|([a-z\u4e00-\u9fff]{1,8}))?\s*(\d+(?:\.\d+)?)",
                value,
            )
            if standard:
                value = "".join((standard.group(1), standard.group(2) or standard.group(3) or "", standard.group(4)))
        value = value.replace("−", "-").replace("～", "~").replace("×", "x")
        parts.append(re.sub(r"\s+", "", value))
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


def _build_index(pdf_path: Path) -> dict:
    from langchain_app.services.cnas_parser import _build_source_records
    from langchain_app.services.cnas_pdfplumber_extractor import extract_cnas_rows

    extracted = extract_cnas_rows(pdf_path)
    if extracted.quality.get("errors") or extracted.quality.get("pages_with_tables") != extracted.quality.get("pdf_pages"):
        return {}
    records, _ = _build_source_records(extracted.rows, parser_backend="pdfplumber")
    grouped = defaultdict(list)
    for _, _, metadata in records:
        if not all(str(metadata.get(field) or "").strip() for field in _FIELDS):
            continue
        grouped[_key(metadata)].append(metadata)
    return {key: items[0] for key, items in grouped.items() if len(items) == 1}


def find_date_evidence(metadata: dict) -> dict:
    """Match all capability fields to exactly one row in the original local PDF."""
    if metadata.get("source_type") != "cnas":
        return {}
    if not all(str(metadata.get(field) or "").strip() for field in _FIELDS):
        return {}
    source = Path(str(metadata.get("source_file") or "")).name
    if not source or source != str(metadata.get("source_file")):
        return {}
    pdf_path = _ROOT / "CNAS解析" / (Path(source).stem + ".pdf")
    if not pdf_path.is_file():
        return {}
    digest = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    cache_id = f"{_VERSION}-{digest}"
    with _LOCK:
        if cache_id not in _MEMORY:
            cache_path = _ROOT / ".runtime" / f"cnas-date-{cache_id}.json"
            try:
                data = json.loads(cache_path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("invalid cache")
            except (OSError, ValueError):
                data = _build_index(pdf_path)
                if data:
                    cache_path.parent.mkdir(parents=True, exist_ok=True)
                    temporary = cache_path.with_name(f"{cache_path.name}.{uuid.uuid4().hex}.tmp")
                    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                    temporary.replace(cache_path)
            _MEMORY[cache_id] = data
        return dict(_MEMORY[cache_id].get(_key(metadata)) or {})
