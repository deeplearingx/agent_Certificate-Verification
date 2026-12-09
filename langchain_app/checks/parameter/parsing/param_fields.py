#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""参数行字段提取层（field extraction）。

从 parameter.py 抽出，集中承载从单条参数 dict 提取“测量值 / 参考值 / 误差 /
点位 / 限值 / 不确定度 / 条件文本”的业务逻辑，以及功率误差推导。

依赖均来自低层模块（text_utils / param_access / contracts / parser_core / parser_domain）
与已抽出的仪器规则包（reference_oscillator_rules / power_rules），不反向 import
parameter.py，避免循环依赖。parameter.py 主流程通过 import 调用。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from ..foundation.text_utils import coerce_text as _coerce_text
from ..foundation.param_access import (
    _get_parameter_contract,
    _get_detail_mapping,
    _get_normalized_mapping,
    _get_parser_meta,
    _extract_alias_value,
    _normalize_key_for_match,
    _normalize_point_value,
    _is_point_only_value,
    _sanitize_cert_u_text,
)
from ..foundation.contracts import contract_source_value, contract_source_header
from .parser_core import parse_value_with_unit
from .parser_domain import _parse_frequency_range, _parse_frequency_point_list
from ..rule_sets.reference_oscillator_rules import (
    _is_reference_oscillator_param_name,
    _extract_reference_oscillator_frequency_value,
    _is_plausible_reference_oscillator_frequency,
)
from ..rule_sets.power_rules import (
    _is_power_like_param_name,
    _looks_like_power_value,
)


def _build_measure_context_from_detail(detail: Dict[str, Any], param_name: str = "") -> str:
    if not isinstance(detail, dict) or not detail:
        return ""

    primary_tokens = []
    pn = _normalize_key_for_match(param_name)
    if "灵敏度" in pn or "sensitivity" in pn:
        primary_tokens.extend(["灵敏度", "sensitivity"])
    if "偏差" in pn or "deviation" in pn:
        primary_tokens.extend(["偏差", "deviation"])
    if any(token in pn for token in ("功率", "power", "电平", "level")) and not primary_tokens:
        primary_tokens.extend(["功率", "power", "电平", "level"])
    if "频率" in pn and not primary_tokens:
        primary_tokens.extend(["频率", "frequency"])
    if "周期" in pn and not primary_tokens:
        primary_tokens.extend(["周期", "period", "time"])

    support_keys = []
    primary_value = ""
    support_values = []
    for key, value in detail.items():
        text = _coerce_text(value)
        if not text:
            continue
        key_norm = _normalize_key_for_match(key)
        if any(token in key_norm for token in ("limit", "范围", "结论", "passfail", "uncert", "不确定", "u(")):
            continue
        if not primary_value and primary_tokens and any(token in key_norm for token in primary_tokens):
            primary_value = text
            continue
        support_keys.append(key)
        support_values.append(text)

    if not primary_value:
        for key, value in detail.items():
            text = _coerce_text(value)
            if not text:
                continue
            key_norm = _normalize_key_for_match(key)
            if any(token in key_norm for token in ("frequency", "频率", "灵敏度", "sensitivity", "偏差", "deviation", "示值", "测量值", "结果", "输出")):
                primary_value = text
                break

    pieces = [primary_value] if primary_value else []
    pieces.extend(support_values)
    return "; ".join(piece for piece in pieces if piece)


def _extract_param_condition_text(param: Dict[str, Any]) -> str:
    contract = _get_parameter_contract(param)
    contract_condition_value = contract_source_value(contract, "condition_value")
    condition_parts = []
    if contract_condition_value:
        header = contract_source_header(contract, "condition_value")
        label = header or contract_source_value(contract, "condition_axis") or "条件"
        condition_parts.append(f"{label}: {contract_condition_value}")

    normalized = _get_normalized_mapping(param)
    for field_name, label in (
        ("frequency_condition", "频率"),
        ("offset_condition", "偏置"),
        ("signal_condition", "信号"),
        ("modulation_condition", "调制"),
    ):
        value = _coerce_text(normalized.get(field_name))
        if value and not any(value == part.rsplit(": ", 1)[-1] for part in condition_parts):
            condition_parts.append(f"{label}: {value}")
    if condition_parts:
        return "; ".join(condition_parts)

    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict) or not source:
        return ""

    amplitude_header = _coerce_text(_get_parser_meta(param).get("pulse_amplitude_header"))
    if amplitude_header and (amplitude := _coerce_text(source.get(amplitude_header))):
        return f"{amplitude_header}: {amplitude}"

    param_name = _coerce_text(param.get("param_name") or param.get("项目名称") or param.get("测量值") or param.get("name"))
    param_name_norm = _normalize_key_for_match(param_name)
    prefers_condition_display = any(
        token in param_name_norm
        for token in (
            "功率",
            "power",
            "电平",
            "level",
            "灵敏度",
            "sensitivity",
            "调制",
            "modulation",
            "phase noise",
            "相位噪声",
            "dynamic range",
            "动态范围",
            "spurious",
            "杂散",
        )
    )
    if not prefers_condition_display:
        return ""

    point_value = _extract_param_point_value(param)
    match_value = _extract_param_measure_value(param)
    reference_value = _extract_param_reference_value(param)
    error_value = _extract_param_error_value(param)
    cert_u = _extract_param_cert_u(param)
    used_values = {
        _coerce_text(point_value).lower(),
        _coerce_text(match_value).lower(),
        _coerce_text(reference_value).lower(),
        _coerce_text(error_value).lower(),
        _coerce_text(cert_u).lower(),
    }

    candidates: List[Tuple[str, str, str]] = []
    alias_groups = (
        ("信号", ("信号", "Signal", "signal", "系统", "System", "system", "制式", "模式", "Mode", "mode")),
        ("频率", ("频率", "Frequency", "frequency", "输出频率", "测试频率", "测量频率", "载波频率", "Carrier Frequency")),
        ("调制", ("调制", "Modulation", "modulation")),
        ("带宽", ("带宽", "Bandwidth", "bandwidth", "RBW", "VBW")),
        ("载波", ("载波", "Carrier", "carrier")),
    )

    for display_label, aliases in alias_groups:
        value = _extract_alias_value(
            source,
            list(aliases),
            excludes=["limit", "range", "uncert", "u(", "误差", "error", "标准值", "reference", "点位", "point"],
        )
        value_text = _coerce_text(value)
        if not value_text:
            continue
        normalized_value = value_text.lower()
        if normalized_value in used_values:
            if display_label != "频率":
                continue
            if _coerce_text(match_value).lower() != normalized_value:
                continue
        candidates.append((display_label, value_text, _normalize_key_for_match(display_label)))

    seen_labels = set()
    parts: List[str] = []
    for display_label, value_text, label_key in candidates:
        if label_key in seen_labels:
            continue
        seen_labels.add(label_key)
        parts.append(f"{display_label}: {value_text}")
    return "; ".join(parts)


def _extract_param_measure_value(param: Dict[str, Any]) -> str:
    planner_value = _planner_effective_field_value(param, "measure_value")
    if planner_value:
        return planner_value
    contract = _get_parameter_contract(param)
    # Tables headed ``标称值 / 标准值 / 误差`` describe the standard reading
    # against a nominal set point.  Keep that pair distinct so the source
    # consistency guard can verify ``standard - nominal = error``.
    row_shape = _coerce_text(contract.get("row_shape"))
    contract_nominal = contract_source_value(contract, "nominal_value")
    contract_reference = contract_source_value(contract, "reference_value")
    if row_shape in {"nominal_reference_error_u", "item_nominal_reference_error_u"} and contract_nominal and contract_reference:
        return contract_reference
    contract_measure = contract_source_value(contract, "measure_value")
    if contract_measure:
        return contract_measure

    normalized = _get_normalized_mapping(param)
    parser_meta = _get_parser_meta(param)
    section_rule = _coerce_text(parser_meta.get("section_rule"))
    param_name = _coerce_text(param.get("param_name") or param.get("项目名称") or param.get("测量值") or param.get("name"))
    param_name_lower = param_name.lower()
    prefers_metric_as_measure = (
        section_rule in {"modulation_quality", "phase_noise", "spectral_purity"}
        or any(
            token in param_name_lower
            for token in (
                "signal quality",
                "信号质量",
                "phase noise",
                "相位噪声",
                "spectral purity",
                "signal purity",
                "信号纯度",
            )
        )
    )
    is_power_like = _is_power_like_param_name(param_name)

    normalized_reference = _coerce_text(normalized.get("reference_value"))
    normalized_point = _coerce_text(normalized.get("point_value"))
    normalized_measure = _coerce_text(normalized.get("measure_value"))
    if (
        prefers_metric_as_measure
        and normalized_measure
        and normalized_reference
        and _looks_like_condition_frequency_value(normalized_measure)
        and not _looks_like_condition_frequency_value(normalized_reference)
    ):
        return normalized_reference
    if is_power_like:
        if (
            normalized_measure
            and normalized_reference
            and _looks_like_condition_frequency_value(normalized_measure)
            and _looks_like_power_value(normalized_reference)
        ):
            return normalized_reference
        if _looks_like_power_value(normalized_reference):
            return normalized_reference
        if _looks_like_power_value(normalized_point):
            return normalized_point
    if normalized_measure:
        return normalized_measure
    if _point_value_can_serve_as_measure(
        param,
        normalized_point,
        reference_value=normalized_reference,
        error_value=_coerce_text(normalized.get("error_value")),
    ):
        return normalized_point

    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict):
        return ""

    is_reference_like = _is_reference_oscillator_param_name(param_name)

    # 先取“实际被测量值”，不要把点位/通道当作测量值。
    if is_reference_like:
        value = _extract_reference_oscillator_frequency_value(source)
        if not value:
            value = _extract_frequency_token_from_text(param_name)
        if value:
            return value
        preferred_alias_groups = (
            ["指示值", "Indicated", "indicated", "显示值", "示值"],
            ["测量值", "Measurement Value", "measured", "Measured", "测量结果", "结果", "输出", "读数"],
            ["周期", "Period", "时间间隔", "Time Interval"],
            ["值", "Value"],
        )
    else:
        preferred_alias_groups = (
            ["标准值", "Reference", "reference", "Nominal", "Nominal Value", "标称值"],
            ["指示值", "Indicated", "indicated", "显示值", "示值"],
            ["测量值", "Measurement Value", "measured", "Measured", "测量结果", "结果", "输出", "读数"],
            ["频率", "Frequency", "输出频率", "测试频率", "测量频率"],
            ["周期", "Period", "时间间隔", "Time Interval"],
            ["值", "Value"],
        )
    for aliases in preferred_alias_groups:
        value = _extract_alias_value(
            source,
            aliases,
            excludes=["limit", "range", "uncert", "u(", "channel", "band", "点位", "通道"],
        )
        if value and not _is_point_only_value(value):
            if is_reference_like and any(token in aliases for token in ("频率", "Frequency", "测试频率", "测量频率")):
                if not _is_plausible_reference_oscillator_frequency(value):
                    continue
            return value

    return _extract_alias_value(
        source,
        ["测量值", "测量点", "测量结果", "结果", "输出", "值"],
        excludes=["limit", "range", "uncert", "u(", "channel", "band", "点位", "通道"],
    )


def _header_looks_like_condition_axis(header_text: Any) -> bool:
    normalized = _normalize_key_for_match(header_text)
    if not normalized:
        return False
    condition_tokens = (
        "range",
        "量程",
        "频率",
        "frequency",
        "band",
        "channel",
        "通道",
        "point",
        "点位",
        "档位",
        "port",
        "gate time",
        "gatetime",
        "时间",
        "time interval",
        "condition",
        "signal",
        "system",
        "mode",
        "item",
        "项目",
    )
    return any(token in normalized for token in condition_tokens)


def _value_looks_like_condition_axis(text: str) -> bool:
    value = _coerce_text(text)
    if not value:
        return False
    lowered = value.lower()
    if any(marker in value for marker in ("~", "～", "至", "—", "–")):
        return True
    if any(marker in lowered for marker in (">=", "<=", ">", "<", " to ")):
        return True
    if re.search(r"\b(?:ch|channel|band|port)\s*\d+\b", lowered):
        return True
    if any(token in lowered for token in ("gate time", "rbw", "vbw")):
        return True
    if _parse_frequency_range(value) is not None:
        return True
    if re.search(r"\d", value) and any(unit in lowered for unit in ("ps", "ns", "us", "μs", "ms", "min", "h", "hr", "hour")):
        return True
    if len(_parse_frequency_point_list(value)) > 1:
        return True
    return False


def _point_value_can_serve_as_measure(
    param: Dict[str, Any],
    point_value: str,
    *,
    reference_value: str = "",
    error_value: str = "",
) -> bool:
    point_text = _coerce_text(point_value)
    if not point_text or _is_point_only_value(point_text):
        return False
    if _value_looks_like_condition_axis(point_text):
        return False

    parser_meta = _get_parser_meta(param)
    header_rules = parser_meta.get("header_rules") if isinstance(parser_meta, dict) else {}
    point_header = header_rules.get("point_value") if isinstance(header_rules, dict) else ""
    if _header_looks_like_condition_axis(point_header):
        return False

    contract = _get_parameter_contract(param)
    row_shape = _coerce_text(contract.get("row_shape"))
    if (
        row_shape in {"nominal_reference_error_u", "item_nominal_reference_error_u"}
        and _coerce_text(reference_value)
        and _coerce_text(error_value)
    ):
        return False
    return True


def _extract_param_reference_value(param: Dict[str, Any]) -> str:
    planner_value = _planner_effective_field_value(param, "reference_value")
    if planner_value:
        return planner_value
    contract = _get_parameter_contract(param)
    row_shape = _coerce_text(contract.get("row_shape"))
    contract_nominal = contract_source_value(contract, "nominal_value")
    contract_reference = contract_source_value(contract, "reference_value")
    if row_shape in {"nominal_reference_error_u", "item_nominal_reference_error_u"} and contract_nominal and contract_reference:
        return contract_nominal
    contract_reference = contract_source_value(contract, "reference_value")
    if contract_reference:
        return contract_reference

    normalized = _get_normalized_mapping(param)
    normalized_reference = _coerce_text(normalized.get("reference_value"))
    if normalized_reference:
        return normalized_reference

    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict):
        return ""

    param_name = _coerce_text(param.get("param_name") or param.get("项目名称") or param.get("测量值") or param.get("name"))
    is_reference_like = _is_reference_oscillator_param_name(param_name)

    if is_reference_like:
        value = _extract_reference_oscillator_frequency_value(source)
        if not value:
            value = _extract_frequency_token_from_text(param_name)
        if value:
            return value
        preferred_aliases = (
            ["标准值", "Reference", "reference"],
            ["标称值", "Nominal", "nominal", "Nominal Value"],
            ["周期", "Period", "时间间隔", "Time Interval"],
        )
    else:
        preferred_aliases = (
            ["标准值", "Reference", "reference"],
            ["标称值", "Nominal", "nominal", "Nominal Value"],
            ["频率", "Frequency", "输出频率", "测试频率", "测量频率"],
            ["周期", "Period", "时间间隔", "Time Interval"],
        )

    for aliases in preferred_aliases:
        value = _extract_alias_value(
            source,
            aliases,
            excludes=["limit", "range", "uncert", "u(", "channel", "band", "点位", "通道"],
        )
        if value and not _is_point_only_value(value):
            if is_reference_like and any(token in aliases for token in ("频率", "Frequency", "测试频率", "测量频率")):
                if not _is_plausible_reference_oscillator_frequency(value):
                    continue
            return value
    return ""


def _extract_frequency_token_from_text(text: str) -> str:
    raw = _coerce_text(text)
    if not raw:
        return ""
    match = re.search(r"([-+]?\d*\.?\d+\s*(?:THz|GHz|MHz|kHz|Hz))", raw, flags=re.IGNORECASE)
    if not match:
        return ""
    token = match.group(1).strip()
    return token if _is_plausible_reference_oscillator_frequency(token) else ""


def _extract_param_error_value(param: Dict[str, Any]) -> str:
    contract = _get_parameter_contract(param)
    contract_error = contract_source_value(contract, "error_value")
    semantic_target = _coerce_text(contract.get("semantic_target"))
    semantic_subtype = _coerce_text(contract.get("semantic_subtype"))
    if semantic_target == "input_sensitivity":
        # Sensitivity is the measured result, never an ordinary Error column.
        return contract_error
    if (
        semantic_target == "reference_oscillator"
        and semantic_subtype == "relative_frequency_deviation"
    ):
        # Relative frequency deviation is the measurand itself.  It is checked
        # against the matching crystal-frequency CMC, not a certificate error
        # limit.
        return contract_error
    if semantic_target == "amplitude_flatness":
        # “输出幅度” is a test setting, not an Error column.  Do not let a
        # generic alias fallback turn it into certificate error evidence.
        parser_meta = _get_parser_meta(param)
        header_rules = parser_meta.get("header_rules")
        error_header = contract_source_header(contract, "error_value")
        if not error_header and isinstance(header_rules, dict):
            error_header = _coerce_text(header_rules.get("error_value"))
        explicit_error_header = (
            "error" in _normalize_key_for_match(error_header)
            or "误差" in _coerce_text(error_header)
        )
        if explicit_error_header:
            planner_value = _planner_effective_field_value(param, "error_value")
            if planner_value:
                return planner_value
            return contract_error or _coerce_text(
                _get_normalized_mapping(param).get("error_value")
            )
        return ""
    planner_value = _planner_effective_field_value(param, "error_value")
    if planner_value:
        return planner_value
    if contract_error:
        return contract_error

    normalized = _get_normalized_mapping(param)
    normalized_error = _coerce_text(normalized.get("error_value"))
    if normalized_error:
        return normalized_error

    param_name = _coerce_text(param.get("param_name") or param.get("项目名称") or param.get("测量值") or param.get("name"))
    if _is_power_like_param_name(param_name):
        derived_power_error = _derive_power_error_from_point_and_reference(param)
        if derived_power_error:
            return derived_power_error

    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict):
        return ""

    is_reference_like = _is_reference_oscillator_param_name(param_name)

    alias_groups = []
    if is_reference_like:
        alias_groups.extend(
            [
                ["开机特性", "Warm-up Characteristics", "warm-up characteristics", "warm up characteristics"],
                ["短期频率稳定度", "Short-Term Stability", "frequency stability", "Stability"],
                ["相对频率偏差", "Relative Frequency Deviation", "relative frequency deviation"],
                ["频率复现性", "reproducibility"],
                ["日老化率", "aging", "ageing"],
            ]
        )
    alias_groups.extend(
        [
            ["灵敏度", "Sensitivity"],
            ["偏差", "Deviation"],
            ["误差", "Error"],
            ["测量值", "结果", "输出", "示值", "读数", "值"],
        ]
    )

    for aliases in alias_groups:
        excludes = ["limit", "range", "uncert", "u("]
        if aliases == ["测量值", "结果", "输出", "示值", "读数", "值"]:
            excludes.extend(["reference", "标准值", "标称值", "nominal"])
        value = _extract_alias_value(source, aliases, excludes=excludes)
        if value:
            return value

    return ""


def _extract_param_point_value(param: Dict[str, Any]) -> str:
    planner_value = _planner_effective_field_value(param, "point_value")
    if planner_value:
        return _normalize_point_value(planner_value)
    contract = _get_parameter_contract(param)
    contract_item = contract_source_value(contract, "item_label")
    if contract_item:
        return _normalize_point_value(contract_item)

    normalized = _get_normalized_mapping(param)
    normalized_point = _coerce_text(normalized.get("point_value"))
    if normalized_point:
        return _normalize_point_value(normalized_point)

    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict):
        return ""

    parser_meta = _get_parser_meta(param)
    section_rule = _coerce_text(parser_meta.get("section_rule"))
    param_name = _coerce_text(param.get("param_name") or param.get("项目名称") or param.get("测量值") or param.get("name"))
    param_name_lower = param_name.lower()

    for aliases in (
        ["点位", "Point", "point"],
        ["通道", "Channel", "channel"],
        ["偏置", "Offset", "offset"],
        ["取样时间", "Gate Time", "gate time", "闸门时间"],
        ["可调节功率值", "Slider Power value", "slider power value", "设定值", "Setting", "power setting", "set level"],
        ["Band", "band"],
        ["档位", "档", "Range", "range"],
        ["端口", "Port", "port"],
    ):
        value = _extract_alias_value(source, aliases)
        if value:
            return _normalize_point_value(value)

    if section_rule in {"modulation_quality", "spectral_purity"} or any(
        token in param_name_lower
        for token in ("signal quality", "信号质量", "spectral purity", "信号纯度")
    ):
        value = _extract_alias_value(
            source,
            ["被测量", "Measured", "measured", "参数", "Parameter", "parameter", "项目", "Item", "item"],
        )
        if value:
            return _normalize_point_value(value)

    for key, value in source.items():
        key_norm = _normalize_key_for_match(key)
        if any(token in key_norm for token in ("点位", "point", "通道", "channel", "偏置", "offset", "band", "档位", "port")):
            text = _normalize_point_value(value)
            if text:
                return text
    return ""


def _looks_like_condition_frequency_value(text: str) -> bool:
    value = _coerce_text(text).lower()
    if not value:
        return False
    if "dbc/hz" in value or "/hz" in value:
        return False
    return bool(re.search(r"[-+]?\d+(?:\.\d+)?\s*(?:g|m|k)?hz\b", value))


def _format_delta_value(delta: float, unit: str) -> str:
    rounded = 0.0 if abs(delta) < 1e-15 else delta
    return f"{rounded:.12g} {unit}".strip()


def _planner_effective_field_value(param: Dict[str, Any], field_name: str) -> str:
    fields = param.get("__planner_effective_fields") if isinstance(param, dict) else None
    return _coerce_text(fields.get(field_name)) if isinstance(fields, dict) else ""


def _derive_power_error_from_point_and_reference(param: Dict[str, Any]) -> str:
    point_value = _extract_param_point_value(param)
    reference_value = _extract_param_reference_value(param)
    if not point_value or not reference_value:
        return ""

    point_num, _ = parse_value_with_unit(point_value, keep_sign=True)
    ref_num, _ = parse_value_with_unit(reference_value, keep_sign=True)
    if point_num is None or ref_num is None:
        return ""

    if not (_looks_like_power_value(point_value) and _looks_like_power_value(reference_value)):
        return ""
    if re.search(r"\b(?:db|dbm)\b", f"{point_value} {reference_value}", flags=re.IGNORECASE):
        return _format_delta_value(ref_num - point_num, "dB")
    return _format_delta_value(ref_num - point_num, "")


def _extract_param_limit_value(param: Dict[str, Any]) -> str:
    planner_value = _planner_effective_field_value(param, "limit_value")
    if planner_value:
        return planner_value
    contract = _get_parameter_contract(param)
    contract_limit = contract_source_value(contract, "limit_value")
    if contract_limit:
        return contract_limit

    normalized = _get_normalized_mapping(param)
    normalized_limit = _coerce_text(normalized.get("limit_value"))
    if normalized_limit:
        return normalized_limit

    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict):
        return ""

    return _extract_alias_value(
        source,
        [
            "允许误差",
            "允许范围",
            "最大允许误差",
            "误差限值",
            "限值",
            "容差",
            "允差",
            "Limit",
            "limit",
        ],
        excludes=["kb"],
    )


def _extract_param_cert_u(param: Dict[str, Any]) -> str:
    planner_value = _planner_effective_field_value(param, "cert_u")
    if planner_value:
        return _sanitize_cert_u_text(planner_value)
    contract = _get_parameter_contract(param)
    contract_u = contract_source_value(contract, "cert_u")
    if contract_u:
        return _sanitize_cert_u_text(contract_u)

    normalized = _get_normalized_mapping(param)
    normalized_u = _sanitize_cert_u_text(normalized.get("cert_u"))
    if normalized_u:
        return normalized_u

    source = _get_detail_mapping(param) or param
    if not isinstance(source, dict):
        return ""

    def _prefix_uncertainty_text(raw: str, prefix: str) -> str:
        text = _sanitize_cert_u_text(raw)
        if not text:
            return ""
        lower = text.lower()
        if lower.startswith("urel=") or lower.startswith("u=") or "%" in text:
            return text
        return f"{prefix}{text}" if prefix else text

    key_prefix_map = {
        "不确定度": "",
        "证书u": "U=",
        "u(k=2)": "U=",
        "urel(k=2)": "Urel=",
        "urel": "Urel=",
        "u": "U=",
    }
    for key, value in source.items():
        key_norm = _normalize_key_for_match(key)
        if key_norm in key_prefix_map:
            text = _prefix_uncertainty_text(value, key_prefix_map[key_norm])
            if text:
                return text
    return ""
