#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""参考振荡器 / 频标（reference_oscillator）语义目标的可执行规则。

从 parameter.py 抽出，集中承载该语义目标的仪器专属判定：
- 频标参数名识别、内晶振/参考频率值探针；
- 频点是否为合理 MHz/GHz 量级；
- 探针歧义检测与范围结论 override（证书仅给低频显示时降为 REVIEW）。

依赖均来自底层模块（text_utils / param_access / contracts / semantic），不反向 import
parameter.py，避免循环依赖。parameter.py 主流程通过 import 调用。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..foundation.text_utils import coerce_text as _coerce_text
from ..foundation.param_access import (
    _get_parameter_contract,
    _get_detail_mapping,
    _get_parser_meta,
    _extract_alias_value,
    _is_point_only_value,
    _normalize_key_for_match,
)
from ..foundation.contracts import contract_source_value
from ..knowledge.semantic import KbCapability, _extract_frequency_hz_from_text


def _is_structured_flat_reference_oscillator_param(param: Dict[str, Any]) -> bool:
    parser_meta = _get_parser_meta(param)
    if _coerce_text(parser_meta.get("parse_source")) != "flat_text_reference_oscillator":
        return False
    if _coerce_text(parser_meta.get("section_rule")).lower() != "reference_oscillator":
        return False

    normalized = param.get("__normalized_fields")
    if not isinstance(normalized, dict):
        return False

    error_value = _coerce_text(normalized.get("error_value"))
    if not error_value:
        return False

    support_value = any(
        _coerce_text(normalized.get(field_name))
        for field_name in ("limit_value", "cert_u", "result_flag")
    )
    if not support_value:
        return False

    nominal_like = any(
        _coerce_text(normalized.get(field_name))
        for field_name in ("measure_value", "reference_value", "nominal_value")
    )
    point_like = _coerce_text(normalized.get("point_value"))
    param_name = _normalize_key_for_match(param.get("测量值") or param.get("项目名称") or "")

    if "开机特性" in param_name or "warmup" in param_name:
        return nominal_like
    if "相对频率偏差" in param_name or "relativefrequencydeviation" in param_name:
        return nominal_like
    if "短期频率稳定度" in param_name or "shortterm" in param_name or "stability" in param_name:
        return bool(point_like or nominal_like)
    return bool(point_like or nominal_like)


def _is_reference_oscillator_param_name(param_name: str) -> bool:
    text = _coerce_text(param_name).lower()
    if not text:
        return False
    tokens = (
        "时基",
        "time base",
        "timebase",
        "reference oscillator",
        "reference",
        "warm-up",
        "warm up",
        "开机特性",
        "frequency stability",
        "short-term stability",
        "relative frequency deviation",
        "相对频率偏差",
        "频率稳定度",
        "短期频率稳定度",
        "日老化率",
        "日频率波动",
        "日频率漂移率",
        "频率复现性",
        "内时基",
        "晶振",
        "内晶振",
        "内部晶振",
        "oscillator",
    )
    return any(token in text for token in tokens)


def _is_plausible_reference_oscillator_frequency(text: str) -> bool:
    """Reference oscillator values should usually be in MHz/GHz class, not plain 1 Hz noise."""
    freq_hz = _extract_frequency_hz_from_text(text)
    if freq_hz is None:
        return False
    return abs(freq_hz) >= 1e5


def _extract_reference_oscillator_frequency_value(source: Dict[str, Any]) -> str:
    if not isinstance(source, dict):
        return ""

    explicit_alias_groups = (
        ([
            "内晶振输出频率",
            "内部晶振输出频率",
            "晶振频率",
            "内部晶振频率",
            "输出频率",
            "频率输出",
            "时基频率",
            "internal crystal output frequency",
            "internal crystal frequency",
            "reference oscillator frequency",
        ], True),
        ([
            "标准值",
            "Reference",
            "reference",
            "标称值",
            "Nominal",
            "nominal",
            "Nominal Value",
        ], True),
        ([
            "指示值",
            "Indicated",
            "indicated",
            "显示值",
            "示值",
        ], False),
        ([
            "测量值",
            "Measurement Value",
            "measured",
            "Measured",
            "测量结果",
            "结果",
            "输出",
            "读数",
        ], False),
        ([
            "频率",
            "Frequency",
            "测试频率",
            "测量频率",
        ], True),
    )

    for aliases, require_plausible in explicit_alias_groups:
        value = _extract_alias_value(
            source,
            aliases,
            excludes=["limit", "range", "uncert", "u(", "channel", "band", "点位", "通道"],
        )
        if value and not _is_point_only_value(value):
            if require_plausible and not _is_plausible_reference_oscillator_frequency(value):
                continue
            return value
    return ""


def _is_reference_frequency_param(param_name: str, point_text: str, cert_u: str = "") -> bool:
    text = " ".join(part for part in [str(param_name or ""), str(point_text or ""), str(cert_u or "")] if part).lower()
    keywords = [
        "relative frequency deviation",
        "相对频率偏差",
        "warm-up",
        "warm up",
        "开机特性",
        "frequency stability",
        "short-term stability",
        "频率稳定度",
        "短期频率稳定度",
        "crystal",
        "晶振",
        "晶振频率",
        "internal crystal",
        "internal crystal output frequency",
        "internal crystal frequency",
        "内晶振",
        "内部晶振",
        "reference oscillator",
    ]
    return any(keyword in text for keyword in keywords)


def _reference_oscillator_explicit_frequency_probes(
    *,
    param: Dict[str, Any],
    reference_val: str,
    measure_val: str,
) -> List[str]:
    contract = _get_parameter_contract(param)
    detail_source = _get_detail_mapping(param) or param
    probes = [
        _coerce_text(contract_source_value(contract, "condition_value")),
        _coerce_text(contract_source_value(contract, "nominal_value")),
        _coerce_text(contract_source_value(contract, "reference_value")) or _coerce_text(reference_val),
        _coerce_text(contract_source_value(contract, "measure_value")) or _coerce_text(measure_val),
        _extract_reference_oscillator_frequency_value(detail_source if isinstance(detail_source, dict) else {}),
    ]
    normalized: List[str] = []
    for probe in probes:
        text = _coerce_text(probe)
        if text and text not in normalized:
            normalized.append(text)
    return normalized


def _evaluate_reference_oscillator_probe_ambiguity(
    *,
    param: Dict[str, Any],
    selected_kb: Optional[KbCapability],
    selected_candidate: Optional[Any],
    range_probe_value: str,
    reference_val: str,
    measure_val: str,
) -> Dict[str, Any]:
    if not selected_kb or selected_kb.capability_target != "reference_oscillator":
        return {"detected": False, "reason": ""}

    source = selected_candidate.source if selected_candidate is not None else (selected_kb.source or {})
    candidate_range = _coerce_text(source.get("measure_range_text") or source.get("measure_range"))
    if not candidate_range or _coerce_text(range_probe_value) != candidate_range:
        return {"detected": False, "reason": ""}

    # Business rule: when the same-basis KB capability exposes exactly one
    # discrete oscillator frequency, it is the only applicable point for this
    # semantic task.  Use it as a traceable KB-side condition completion;
    # do not keep the row in REVIEW merely because the certificate table does
    # not repeat that unique point.
    discrete_points = tuple(getattr(selected_candidate, "discrete_points", ()) or ())
    if len(discrete_points) == 1:
        return {"detected": False, "reason": ""}

    explicit_probes = _reference_oscillator_explicit_frequency_probes(
        param=param,
        reference_val=reference_val,
        measure_val=measure_val,
    )
    if any(_is_plausible_reference_oscillator_frequency(probe) for probe in explicit_probes if probe):
        return {"detected": False, "reason": ""}

    return {
        "detected": True,
        "reason": (
            "reference oscillator frequency point is ambiguous: certificate lacks a plausible MHz/GHz probe, "
            "so range verification cannot safely fall back to KB applicability points"
        ),
    }


def _maybe_override_reference_oscillator_range_result(
    *,
    param: Dict[str, Any],
    selected_kb: Optional[KbCapability],
    selected_candidate: Optional[Any],
    range_probe_value: str,
    range_result: Dict[str, Any],
    semantic_ambiguity: Dict[str, Any],
    reference_val: str,
    measure_val: str,
) -> Dict[str, Any]:
    if not selected_kb or selected_kb.capability_target != "reference_oscillator":
        return range_result
    if not dict(semantic_ambiguity or {}).get("detected"):
        return range_result
    if _coerce_text(range_result.get("status")) != "PASS":
        return range_result

    source = selected_candidate.source if selected_candidate is not None else (selected_kb.source or {})
    candidate_range = _coerce_text(source.get("measure_range_text") or source.get("measure_range"))
    if not candidate_range or _coerce_text(range_probe_value) != candidate_range:
        return range_result

    explicit_probes = _reference_oscillator_explicit_frequency_probes(
        param=param,
        reference_val=reference_val,
        measure_val=measure_val,
    )
    low_freq_probe = next(
        (
            probe
            for probe in explicit_probes
            if probe
            and _extract_frequency_hz_from_text(probe) is not None
            and not _is_plausible_reference_oscillator_frequency(probe)
        ),
        "",
    )
    if not low_freq_probe:
        return range_result

    return {
        "status": "REVIEW",
        "reason": (
            "范围核验:REVIEW("
            f"证书仅给出低频显示/输出 {low_freq_probe}，无法确认其对应的认可晶振输出频点；"
            f"KB适用频点={candidate_range})"
        ),
        "calc_type": "range",
    }


def _is_carrier_frequency_error_capability(selected_kb: Optional[KbCapability]) -> bool:
    if not selected_kb or selected_kb.capability_target != "frequency_accuracy":
        return False
    source = selected_kb.source or {}
    text = " ".join(
        part
        for part in (
            _coerce_text(getattr(selected_kb, "measured", "")),
            _coerce_text(source.get("measure_range_text")),
            _coerce_text(source.get("raw")),
            _coerce_text(source.get("raw_block")),
        )
        if part
    ).lower()
    return any(token in text for token in ("载波频率偏差", "carrier frequency deviation", "carrier_frequency_deviation"))
