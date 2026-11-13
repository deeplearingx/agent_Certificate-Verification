# -*- coding: utf-8 -*-
"""基础核验参考表匹配规则。

参考表的“备注”字段用于声明该行应按哪些证书字段命中，例如：
- 字段：依据
- 字段：型号
- 字段：仪器名称
- 字段：型号且依据
"""

from __future__ import annotations

import re
from typing import Any, Dict


_TRAILING_LABELS = (
    "Description",
    "Model/Type",
    "Manufacturer",
    "Client",
    "Reference Cal. Period",
    "App. Date",
)


def clean_match_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    for label in _TRAILING_LABELS:
        text = re.sub(rf"\s*{re.escape(label)}\s*$", "", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", "", text).upper()


def basis_codes(value: Any) -> set[str]:
    text = str(value or "").upper()
    codes: set[str] = set()
    pattern = r"\b(JJG|JJF|GJB)\s*(?:[（(]([^）)]*)[）)])?\s*(\d+(?:\.\d+)?)"
    for match in re.finditer(pattern, text):
        region = clean_match_text(match.group(2))
        qualifier = f"({region})" if region else ""
        codes.add(f"{match.group(1)}{qualifier}{match.group(3)}")
    return codes


def basis_matches(cert_basis: Any, kb_basis: Any) -> bool:
    cert_codes = basis_codes(cert_basis)
    kb_codes = basis_codes(kb_basis)
    return bool(cert_codes and kb_codes and cert_codes.intersection(kb_codes))


def model_matches(cert_model: Any, kb_model: Any) -> bool:
    cert = clean_match_text(cert_model)
    kb = clean_match_text(kb_model)
    if not cert or not kb:
        return False
    if kb in {"所有型号", "ALL", "/"}:
        return True
    # A model token must not match merely because it is a numeric prefix of
    # another model (e.g. OLP1 versus OLP15).
    return cert == kb or any(
        re.search(rf"(?<![A-Z0-9]){re.escape(needle)}(?![A-Z0-9])", haystack)
        for needle, haystack in ((kb, cert), (cert, kb))
    )


def instrument_matches(cert_instrument: Any, kb_instrument: Any) -> bool:
    cert = clean_match_text(cert_instrument)
    kb = clean_match_text(kb_instrument)
    if not cert or not kb or kb in {"/", "所有型号", "ALL"}:
        return False
    return cert == kb or kb in cert or cert in kb


def pick_first(entry: Dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = entry.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def entry_matches_note(
    entry: Dict[str, Any],
    *,
    instrument_name: Any = "",
    model_name: Any = "",
    criterion: Any = "",
) -> bool:
    """根据参考表备注判断条目是否真正适用于当前证书。"""
    if entry.get("policy_fallback"):
        return True

    note = pick_first(entry, "备注", "NOTE", "remark")
    kb_model = pick_first(entry, "型号规格", "型号", "MODEL_TYPE")
    kb_basis = pick_first(entry, "依据", "FILE_NAME", "FILE_CODE", "依据编号", "文件编号", "文件名称")
    kb_instrument = pick_first(entry, "仪器名称", "INSTRUMENT_NAME")

    model_ok = model_matches(model_name, kb_model)
    basis_ok = basis_matches(criterion, kb_basis)
    instrument_ok = instrument_matches(instrument_name, kb_instrument)

    if "型号且依据" in note:
        return model_ok and basis_ok
    if "型号" in note:
        return model_ok
    if "仪器名称" in note:
        return instrument_ok
    if "依据" in note:
        return basis_ok

    return model_ok or (instrument_ok and basis_ok)
