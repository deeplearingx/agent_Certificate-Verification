"""Compatibility for reference-table metadata already stored in knowledge bases.

Only map known columns; never infer requirements from similar instruments.
"""

import re
from typing import Any, Dict


def _first(metadata: Dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = str(metadata.get(key, "") or "").strip()
        if value and value.lower() not in {"nan", "none"} and value not in {"/", "—"}:
            return value
    return ""


def normalize_reference_metadata(metadata: Dict[str, Any], page_content: str = "") -> Dict[str, Any]:
    """Preserve source columns and expose canonical fields for checks/retrieval."""
    result = dict(metadata)
    instrument = _first(metadata, "仪器名称", "INSTRUMENT_NAME", "细类名称")
    if not instrument:
        # Legacy table imports stored only the instrument name as document text.
        content = str(page_content or "").strip()
        labeled = re.match(r"^仪器名称\s*[:：]?\s*(.*?)(?:[，,\n]|$)", content)
        if labeled:
            instrument = labeled.group(1).strip()
        elif content and not re.search(r"[，,\n|：:]|依据|温度要求|建议校准周期|JJ[FG]|GJB", content):
            instrument = content
    result.update({
        "仪器名称": instrument,
        "INSTRUMENT_NAME": instrument,
        "型号规格": _first(metadata, "型号规格", "型号", "MODEL_TYPE"),
        "依据": _first(metadata, "依据", "FILE_CODE", "依据编号", "文件编号", "FILE_NAME", "文件名称"),
        "FILE_CODE": _first(metadata, "FILE_CODE", "文件编号", "依据编号", "依据"),
        "FILE_NAME": _first(metadata, "FILE_NAME", "文件名称", "依据"),
        "温度要求": _first(metadata, "温度要求", "温度"),
        "相对湿度要求": _first(metadata, "相对湿度要求", "湿度要求", "相对湿度"),
        "最大温度变化范围": _first(metadata, "最大温度变化范围", "最大温差", "温度变化", "温差"),
        "备注": _first(metadata, "备注", "NOTE", "remark"),
    })
    # This unnamed column is the temperature-change column in the legacy table.
    # Require its semantic label so unrelated unnamed columns cannot become limits.
    legacy_delta = _first(metadata, "Unnamed: 6")
    if not result["最大温度变化范围"] and re.search(r"温度变化|温差", legacy_delta):
        result["最大温度变化范围"] = legacy_delta
    return result
