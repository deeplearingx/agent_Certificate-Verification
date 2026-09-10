#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CNAS 认可范围标记的通用参数核验规则。"""

from __future__ import annotations

import re
from typing import Any, Mapping


CNAS_SCOPE_EXCLUSION_MARK = "▽"
CNAS_SCOPE_MARK_FIELD = "CNAS范围标记"
# PDF/OCR extraction may produce the filled down-triangle glyph instead of
# the hollow glyph used by the certificate convention.  Both represent the
# same user-approved "outside CNAS scope" exception.
CNAS_SCOPE_EXCLUSION_MARKS = frozenset({"▽", "▼", "∇", "▿"})
CNAS_SCOPE_EXCLUSION_RULE_ID = "common.cnas_scope_exclusion_mark"
CNAS_SCOPE_EXCLUSION_REASON = "该项目不在 CNAS 认可范围内，属于专属核验规则"

_TRAILING_SCOPE_EXCLUSION_MARK = re.compile(r"[▽▼∇▿]\s*$")

# 只检查表示“项目/测量点名称”的字段，避免备注、测量值或其他正文中偶然出现
# ▽ 时误触发直接 PASS。
_DIRECT_NAME_FIELDS = (
    "param_name",
    "项目名称",
    "测量点名称",
    "测量点",
    "项目",
    "parameter_name",
    "measurement_point_name",
)
_CONTRACT_NAME_FIELDS = (
    "project_title",
    "item_label",
)


def _has_trailing_scope_exclusion_mark(value: Any) -> bool:
    return bool(_TRAILING_SCOPE_EXCLUSION_MARK.search(str(value or "")))


def contains_cnas_scope_marker(value: Any) -> bool:
    """Return whether a value contains a supported scope marker."""
    text = str(value or "")
    return any(marker in text for marker in CNAS_SCOPE_EXCLUSION_MARKS)


def is_cnas_scope_excluded_parameter(param: Mapping[str, Any] | Any) -> bool:
    """Return whether a parsed parameter's name ends with the ``▽`` mark.

    The mark is a certificate-level declaration that the item is outside the
    CNAS-accredited scope.  Detection is deliberately limited to name fields;
    a mark in notes, values, or conditions must not suppress normal checking.
    """

    if not isinstance(param, Mapping):
        return False

    if str(param.get("__cnas_scope") or "").strip().lower() == "out_of_scope":
        return True

    parser_meta = param.get("__parser_meta")
    if (
        isinstance(parser_meta, Mapping)
        and str(parser_meta.get("cnas_scope_mark") or "").strip()
        in CNAS_SCOPE_EXCLUSION_MARKS
    ):
        return True

    details = param.get("数据明细") or param.get("详细数据")
    if (
        isinstance(details, Mapping)
        and str(details.get(CNAS_SCOPE_MARK_FIELD) or "").strip()
        in CNAS_SCOPE_EXCLUSION_MARKS
    ):
        return True

    for field in _DIRECT_NAME_FIELDS:
        if _has_trailing_scope_exclusion_mark(param.get(field)):
            return True

    contract = param.get("__parameter_contract") or param.get("parameter_contract")
    if isinstance(contract, Mapping):
        for field in _CONTRACT_NAME_FIELDS:
            if _has_trailing_scope_exclusion_mark(contract.get(field)):
                return True

    return False
