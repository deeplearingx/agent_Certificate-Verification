#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""参数行字段访问原语（共享低层）。

从 parameter.py 抽出，集中承载对单条参数 dict 的通用读取：
- 取 contract / 明细 / normalized / parser_meta 子映射；
- 别名匹配、键归一化、点位归一化等通用字段提取助手。

放在参数核验包低层，供 parameter.py 主流程与 rule_sets/ 下的仪器/语义规则模块共用，
避免规则模块反向 import parameter.py 造成循环依赖。依赖仅来自 text_utils 与 contracts。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .text_utils import coerce_text as _coerce_text
from .contracts import normalize_parameter_contract


def _normalize_key_for_match(text: Any) -> str:
    return re.sub(r"\s+", "", _coerce_text(text).lower())


def _extract_alias_value(
    mapping: Dict[str, Any],
    aliases: List[str],
    *,
    contains_all: Optional[List[str]] = None,
    excludes: Optional[List[str]] = None,
) -> str:
    if not isinstance(mapping, dict):
        return ""

    for alias in aliases:
        text = _coerce_text(mapping.get(alias))
        if text:
            return text

    alias_norms = [_normalize_key_for_match(alias) for alias in aliases if alias]
    contains_all = [token.lower() for token in (contains_all or []) if token]
    excludes = [token.lower() for token in (excludes or []) if token]

    for key, value in mapping.items():
        key_norm = _normalize_key_for_match(key)
        if excludes and any(token in key_norm for token in excludes):
            continue
        if contains_all and not all(token in key_norm for token in contains_all):
            continue
        if alias_norms and any(alias_norm and alias_norm in key_norm for alias_norm in alias_norms):
            text = _coerce_text(value)
            if text:
                return text
    return ""


def _get_detail_mapping(param: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(param, dict):
        return {}
    for key in ("数据明细", "明细", "detail", "details", "测量明细"):
        value = param.get(key)
        if isinstance(value, dict):
            return value
    return {}


def _get_normalized_mapping(param: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(param, dict):
        return {}
    for key in ("__normalized_fields", "normalized_fields"):
        value = param.get(key)
        if isinstance(value, dict):
            return value
    return {}


def _sanitize_cert_u_text(value: Any) -> str:
    text = _coerce_text(value)
    if not text:
        return ""
    stripped = re.sub(r"^\s*(?:P|F|PASS|FAIL|--)\b[:：]?\s*", "", text, flags=re.IGNORECASE).strip()
    return stripped or text


def _repair_legacy_reference_oscillator_contract(contract: Dict[str, Any]) -> Dict[str, Any]:
    normalized = normalize_parameter_contract(contract)
    semantic_target = _coerce_text(normalized.get("semantic_target")).lower()
    semantic_subtype = _coerce_text(normalized.get("semantic_subtype")).lower()
    unit_family = _coerce_text(normalized.get("unit_family")).lower()
    if (
        semantic_target == "reference_oscillator"
        and semantic_subtype == "frequency_stability"
        and unit_family == "time"
        and _coerce_text(normalized.get("error_value"))
    ):
        normalized["unit_family"] = "frequency"
    cert_u = _sanitize_cert_u_text(normalized.get("cert_u"))
    if cert_u:
        normalized["cert_u"] = cert_u
    return normalized


def _repair_legacy_measurement_accuracy_contract(
    param: Dict[str, Any],
    contract: Dict[str, Any],
) -> Dict[str, Any]:
    """Repair cached frequency/period measurement contracts made by old rules.

    Old JSON used range targets for every ``Frequency/Period Measurement``
    section.  This migration only reclassifies rows that contain the complete
    reference, indicated value, error and uncertainty evidence required for an
    accuracy comparison, so it cannot turn a genuine range row into a match.
    """
    normalized = normalize_parameter_contract(contract)
    target = _coerce_text(normalized.get("semantic_target")).lower()
    family = _coerce_text(normalized.get("unit_family")).lower()
    title = " ".join(
        _coerce_text(param.get(key))
        for key in ("项目名称", "param_name", "参数名称", "项目")
        if _coerce_text(param.get(key))
    ).lower()
    has_accuracy_evidence = all(
        _coerce_text(normalized.get(key))
        for key in ("reference_value", "measure_value", "error_value", "cert_u")
    )
    if not has_accuracy_evidence:
        return normalized
    if (
        target == "frequency_range"
        and family == "frequency"
        and ("frequency measurement" in title or "频率测量" in title)
    ):
        normalized["semantic_target"] = "frequency_accuracy"
    elif (
        target == "period_range"
        and family == "time"
        and ("period measurement" in title or "周期测量" in title)
    ):
        normalized["semantic_target"] = "period_accuracy"
    return normalized


def _get_parameter_contract(param: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(param, dict):
        return {}
    for key in ("__parameter_contract", "parameter_contract"):
        value = param.get(key)
        if isinstance(value, dict):
            normalized = _repair_legacy_reference_oscillator_contract(value)
            return _repair_legacy_measurement_accuracy_contract(param, normalized)
    return {}


def _get_parser_meta(param: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(param, dict):
        return {}
    value = param.get("__parser_meta")
    return value if isinstance(value, dict) else {}


def _normalize_point_value(value: Any) -> str:
    text = _coerce_text(value)
    if not text:
        return ""
    ch_match = re.search(r"\bCH\s*([0-9]+)\b", text, flags=re.IGNORECASE)
    if ch_match:
        return f"CH{ch_match.group(1)}"
    return text


def _is_point_only_value(value: Any) -> bool:
    text = _normalize_point_value(value)
    if not text:
        return False
    normalized = _normalize_key_for_match(text)
    if normalized in {"a", "b", "c", "d", "e", "lower", "upper", "high", "low"}:
        return True
    if re.fullmatch(r"(ch|channel|band)\d*", normalized):
        return True
    if normalized in {"通道", "channel", "band", "点位", "point"}:
        return True
    return False
