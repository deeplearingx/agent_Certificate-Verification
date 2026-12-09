#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""探针解析层（probe resolution）。

从 parameter.py 抽出，集中承载“给定 KB 能力与参数行，应取哪个字段值/子类型
作为范围核验、不确定度核验的探针”的解析逻辑，以及不确定度表示法分类与可比性判定。

依赖均来自低层模块（text_utils / param_access / contracts / parser_core / parser_domain /
validator / semantic）与已抽出的规则包（param_fields / reference_oscillator_rules），
不反向 import parameter.py，避免循环依赖。parameter.py 主流程通过 import 调用。
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from ..foundation.text_utils import coerce_text as _coerce_text
from ..foundation.param_access import (
    _get_parameter_contract,
    _get_parser_meta,
    _normalize_key_for_match,
)
from ..foundation.contracts import (
    contract_source_value,
    infer_semantic_subtype,
    subtype_probe_role,
    subtype_comparison_mode,
    subtype_text_option,
)
from ..parsing.parser_core import parse_value_with_unit
from ..parsing.parser_domain import _is_power_unit, _is_voltage_unit
from .validator import extract_primary_unit_token
from ..knowledge.semantic import KbCapability
from ..parsing.param_fields import _extract_frequency_token_from_text
from ..rule_sets.reference_oscillator_rules import (
    _reference_oscillator_explicit_frequency_probes,
    _is_plausible_reference_oscillator_frequency,
    _is_carrier_frequency_error_capability,
    _is_reference_oscillator_param_name,
)


def _is_plain_hz_error(text: str) -> bool:
    lowered = _coerce_text(text).lower()
    if not lowered or "hz" not in lowered:
        return False
    return not any(unit in lowered for unit in ("khz", "mhz", "ghz", "thz"))


def _is_plain_cert_u_header(header_text: Any) -> bool:
    normalized = _normalize_key_for_match(header_text)
    if not normalized or normalized.startswith("urel"):
        return False
    return normalized == "u" or re.fullmatch(r"u\([^)]*\)", normalized) is not None


def _resolve_effective_probe_subtype(
    selected_kb: KbCapability,
    *,
    param: Optional[Dict[str, Any]],
    measure_val: str = "",
    error_val: str = "",
    reference_val: str = "",
) -> str:
    current = _coerce_text(getattr(selected_kb, "semantic_subtype", ""))
    if current and current != "__default__":
        return current

    contract = _get_parameter_contract(param) if param is not None else {}
    contract_subtype = _coerce_text(contract.get("semantic_subtype"))
    if contract_subtype and contract_subtype != "__default__":
        return contract_subtype

    source = getattr(selected_kb, "source", None) or {}
    param_name = ""
    if isinstance(param, dict):
        param_name = _coerce_text(param.get("param_name") or param.get("项目名称") or param.get("测量值"))
    measured_text = _coerce_text(getattr(selected_kb, "measured", "")) or _coerce_text(source.get("measured"))
    candidate_text = " ".join(
        part
        for part in (
            measured_text,
            _coerce_text(source.get("measure_range_text") or source.get("measure_range")),
            _coerce_text(source.get("raw") or source.get("raw_block")),
        )
        if part
    )
    inferred, _, _ = infer_semantic_subtype(
        _coerce_text(getattr(selected_kb, "capability_target", "")),
        section_label=param_name,
        item_label=contract_source_value(contract, "item_label") or measured_text,
        condition_axis=contract_source_value(contract, "condition_axis"),
        condition_value=contract_source_value(contract, "condition_value"),
        nominal_value=contract_source_value(contract, "nominal_value"),
        reference_value=contract_source_value(contract, "reference_value") or _coerce_text(reference_val),
        measure_value=contract_source_value(contract, "measure_value") or _coerce_text(measure_val),
        error_value=contract_source_value(contract, "error_value") or _coerce_text(error_val),
        limit_value=contract_source_value(contract, "limit_value"),
        unit_family=_coerce_text(getattr(selected_kb, "unit_family", ""))
        or contract_source_value(contract, "unit_family")
        or "unknown",
        candidate_text=candidate_text,
    )
    return inferred or current or contract_subtype


def _resolve_uncertainty_probe_value(
    param: Dict[str, Any],
    measure_val: str,
    error_val: str,
    *,
    selected_kb: Optional[KbCapability] = None,
    reference_val: str = "",
) -> str:
    """
    证书列头是 plain U 且解析器标记 unit_inherited=true 时，
    U 的量纲应继承结果列，而不是标称/参考值列。
    """
    if selected_kb is not None:
        effective_subtype = _resolve_effective_probe_subtype(
            selected_kb,
            param=param,
            measure_val=measure_val,
            error_val=error_val,
            reference_val=reference_val,
        )
        role = subtype_probe_role(
            selected_kb.capability_target,
            effective_subtype,
            "uncertainty_probe_role",
            "measure_value",
        )
        contract = _get_parameter_contract(param)
        role_map = {
            "measure_value": contract_source_value(contract, "measure_value") or _coerce_text(measure_val),
            "error_value": contract_source_value(contract, "error_value") or _coerce_text(error_val),
            "reference_value": contract_source_value(contract, "reference_value") or _coerce_text(reference_val),
            "condition_value": contract_source_value(contract, "condition_value"),
        }
        role_value = _coerce_text(role_map.get(role))
        if role_value:
            return role_value

    parser_meta = _get_parser_meta(param)
    if not parser_meta:
        return measure_val

    header_rules = parser_meta.get("header_rules")
    cert_u_header = header_rules.get("cert_u") if isinstance(header_rules, dict) else ""
    if not _is_plain_cert_u_header(cert_u_header):
        return measure_val

    inherited_probe = _coerce_text(error_val)
    if parser_meta.get("unit_inherited"):
        return inherited_probe or measure_val

    # 兼容旧 JSON：开机特性这类 reference_oscillator 单值结果行可能还未补上
    # unit_inherited 标记，但 cert_u/plain U 与 error_value 的从属关系已经明确。
    section_rule = _coerce_text(parser_meta.get("section_rule"))
    has_error_header = bool(_coerce_text(header_rules.get("error_value"))) if isinstance(header_rules, dict) else False
    if inherited_probe and not _coerce_text(measure_val) and section_rule == "reference_oscillator" and has_error_header:
        return inherited_probe

    param_name = _coerce_text(param.get("param_name") or param.get("项目名称") or param.get("测量值"))
    if inherited_probe and not _coerce_text(measure_val) and _is_reference_oscillator_param_name(param_name):
        return inherited_probe

    return measure_val


def _uncertainty_representation_kind(text: str) -> str:
    raw = _coerce_text(text)
    if not raw:
        return "unknown"

    lowered = raw.lower()
    if "urel" in lowered or "%" in raw:
        return "relative"

    unit = extract_primary_unit_token(raw)
    if _is_power_unit(unit):
        return "power_db"
    if _is_voltage_unit(unit):
        return "voltage_linear"
    if unit.lower() in {"a", "ma", "ua", "μa"}:
        return "current_linear"
    if unit.lower() in {"hz", "khz", "mhz", "ghz", "thz"}:
        return "frequency_linear"
    if unit.lower() in {"s", "ms", "us", "μs", "ns", "ps", "s/d", "s/m"}:
        return "time_linear"
    return "unknown"


def _resolve_uncertainty_comparability(
    selection_result: Any,
    selected_kb: Optional[KbCapability],
    *,
    cert_u: str,
    kb_u: str,
    probe_value: str,
) -> Dict[str, Any]:
    if selection_result is None or selected_kb is None:
        return {"comparable": True, "decision": "compare", "reason": ""}

    cert_point = getattr(selection_result, "cert_point", None)
    audit = getattr(selection_result, "audit", None)
    cert_target = _coerce_text(getattr(cert_point, "semantic_target", ""))
    cert_subtype = _coerce_text(getattr(cert_point, "semantic_subtype", ""))
    candidate_target = _coerce_text(getattr(selected_kb, "capability_target", ""))
    candidate_subtype = _coerce_text(getattr(selected_kb, "semantic_subtype", ""))
    selected_target_relation = _coerce_text(getattr(audit, "selected_target_relation", ""))
    used_fallback = bool(getattr(audit, "used_fallback_candidate_target", False))

    cert_mode = subtype_comparison_mode(cert_target, cert_subtype, "")
    candidate_mode = subtype_comparison_mode(candidate_target, candidate_subtype, "")
    cert_u_policy = subtype_text_option(cert_target, cert_subtype, "uncertainty_policy", "")

    if (
        used_fallback
        and selected_target_relation == "fallback_cross_target"
        and cert_target == "period_accuracy"
        and candidate_target == "period_range"
        and cert_mode == "limit_error"
        and candidate_mode == "range_measure"
        and _coerce_text(cert_u)
        and _coerce_text(kb_u)
        and _coerce_text(probe_value)
    ):
        reason = (
            "period_accuracy fallback to period_range candidate; "
            "candidate uncertainty belongs to range capability and is not directly comparable"
        )
        return {
            "comparable": False,
            "decision": "review_skip",
            "reason": reason,
            "selected_target_relation": selected_target_relation,
            "cert_mode": cert_mode,
            "candidate_mode": candidate_mode,
        }

    if (
        cert_u_policy == "representation_sensitive_skip"
        and cert_target == candidate_target
        and _coerce_text(cert_u)
        and _coerce_text(kb_u)
    ):
        cert_repr = _uncertainty_representation_kind(cert_u)
        kb_repr = _uncertainty_representation_kind(kb_u)
        if (
            cert_repr != "unknown"
            and kb_repr != "unknown"
            and cert_repr != kb_repr
        ):
            reason = (
                "candidate uncertainty uses a different representation from certificate uncertainty; "
                "skip direct uncertainty comparison"
            )
            return {
                "comparable": False,
                "decision": "skip_compare",
                "reason": reason,
                "selected_target_relation": selected_target_relation,
                "cert_mode": cert_mode,
                "candidate_mode": candidate_mode,
                "cert_repr": cert_repr,
                "kb_repr": kb_repr,
            }

    # Duty-cycle certificates conventionally print an absolute percentage
    # point (for example ``0.12 %``), while CNAS/KB entries print ``Urel``.
    # The KB coefficient must first be multiplied by the certificate's
    # duty-cycle value before comparing it with the absolute percentage-point
    # uncertainty.
    if (
        cert_target == "duty_cycle"
        and _coerce_text(cert_u)
        and _coerce_text(kb_u)
        and _coerce_text(probe_value)
        and _uncertainty_representation_kind(cert_u) == "relative"
        and "urel" in _coerce_text(kb_u).lower()
    ):
        return {
            "comparable": True,
            "decision": "compare",
            "reason": (
                "占空比证书 U(%) 按绝对百分点表示；KB Urel(%) 需按测量值换算为绝对百分点后比较"
            ),
            "selected_target_relation": selected_target_relation,
            "cert_mode": cert_mode,
            "candidate_mode": candidate_mode,
        }

    return {
        "comparable": True,
        "decision": "compare",
        "reason": "",
        "selected_target_relation": selected_target_relation,
        "cert_mode": cert_mode,
        "candidate_mode": candidate_mode,
    }


def _absolute_probe_text(value: str) -> str:
    raw = _coerce_text(value)
    if not raw:
        return ""
    parsed, _ = parse_value_with_unit(raw, keep_sign=True)
    if parsed is None:
        return raw
    unit = extract_primary_unit_token(raw)
    return f"{abs(parsed):.12g} {unit}".strip() if unit else f"{abs(parsed):.12g}"


def _resolve_range_probe_value(
    selected_kb: Optional[KbCapability],
    measure_val: str,
    error_val: str,
    *,
    param: Optional[Dict[str, Any]] = None,
    reference_val: str = "",
) -> str:
    measure_probe = _coerce_text(measure_val)
    error_probe = _coerce_text(error_val)
    reference_probe = _coerce_text(reference_val)

    if not selected_kb:
        return measure_probe
    if selected_kb.capability_target == "period_range":
        direct_probe = reference_probe or measure_probe
        if direct_probe:
            return direct_probe
        contract = _get_parameter_contract(param) if isinstance(param, dict) else {}
        if re.search(
            r"(?<![A-Za-z])s/d\b",
            f"{error_probe} {contract_source_value(contract, 'cert_u')}",
            re.IGNORECASE,
        ):
            return "24 h"
        return ""
    # For count accuracy, both table layouts are valid: one exposes an
    # indicated count and the other only reference/nominal count.  The
    # reference count is the calibration point in either case.
    if selected_kb.capability_target == "count_accuracy":
        return reference_probe or measure_probe
    if param is not None:
        contract = _get_parameter_contract(param)
        if contract.get("semantic_target") in {"cnr_consistency", "position_consistency"}:
            condition = _coerce_text(contract_source_value(contract, "condition_value"))
            measured = _coerce_text(contract_source_value(contract, "measure_value") or measure_probe)
            if condition and measured == condition:
                return _coerce_text(contract_source_value(contract, "error_value") or error_probe)
        effective_subtype = _resolve_effective_probe_subtype(
            selected_kb,
            param=param,
            measure_val=measure_val,
            error_val=error_val,
            reference_val=reference_val,
        )
        if effective_subtype in {
            "oscilloscope_vertical_scale",
            "oscilloscope_timebase_scale",
            "oscilloscope_calibration_level",
            "oscilloscope_input_impedance",
        }:
            condition_probe = _coerce_text(
                contract_source_value(contract, "condition_value")
            )
            if condition_probe:
                return condition_probe
        if (
            selected_kb.capability_target == "frequency_accuracy"
            and effective_subtype == "timebase_accuracy"
        ):
            for probe in _reference_oscillator_explicit_frequency_probes(
                param=param,
                reference_val=reference_val,
                measure_val=measure_val,
            ):
                if _is_plausible_reference_oscillator_frequency(probe):
                    return probe
        if (
            selected_kb.capability_target == "frequency_accuracy"
            and effective_subtype == "carrier_frequency_error"
        ):
            absolute_error_probe = _absolute_probe_text(
                contract_source_value(contract, "error_value") or error_probe
            )
            if absolute_error_probe:
                return absolute_error_probe
        if selected_kb.capability_target == "reference_oscillator":
            source = selected_kb.source or {}
            candidate_range = _coerce_text(source.get("measure_range_text") or source.get("measure_range"))
            candidate_frequency_probe = _extract_frequency_token_from_text(candidate_range)
            if candidate_frequency_probe:
                condition_probe = _coerce_text(contract_source_value(contract, "condition_value"))
                if condition_probe:
                    return condition_probe
                return candidate_range
            if not candidate_range:
                condition_probe = _coerce_text(contract_source_value(contract, "condition_value"))
                if condition_probe:
                    return condition_probe
                for probe in (reference_probe, measure_probe):
                    if _is_plausible_reference_oscillator_frequency(probe):
                        return probe
        role_name = "range_probe_role"
        if (
            selected_kb.capability_target == "reference_oscillator"
            and subtype_comparison_mode(selected_kb.capability_target, effective_subtype, "") == "reference_metric"
        ):
            source = selected_kb.source or {}
            candidate_range = _coerce_text(source.get("measure_range_text") or source.get("measure_range"))
            if not _extract_frequency_token_from_text(candidate_range):
                role_name = "error_probe_role"
        role = subtype_probe_role(
            selected_kb.capability_target,
            effective_subtype,
            role_name,
            "measure_value",
        )
        role_map = {
            "measure_value": contract_source_value(contract, "measure_value") or measure_probe,
            "error_value": contract_source_value(contract, "error_value") or error_probe,
            "reference_value": contract_source_value(contract, "reference_value") or reference_probe,
            "condition_value": (
                contract_source_value(contract, "condition_value")
                or contract_source_value(contract, "item_label")
                or reference_probe
                or measure_probe
            ),
        }
        role_value = _coerce_text(role_map.get(role))
        if role_value:
            return role_value
        if role_name == "error_probe_role":
            if (
                role == "error_value"
                and selected_kb.capability_target == "reference_oscillator"
                and effective_subtype == "relative_frequency_deviation"
            ):
                cand_measure = _coerce_text(role_map.get("measure_value"))
                if cand_measure and not _is_plausible_reference_oscillator_frequency(cand_measure):
                    return cand_measure
            return ""
    if selected_kb.capability_target == "reference_oscillator":
        source = selected_kb.source or {}
        candidate_range = _coerce_text(source.get("measure_range_text") or source.get("measure_range"))
        candidate_frequency_probe = _extract_frequency_token_from_text(candidate_range)
        if candidate_frequency_probe:
            return candidate_frequency_probe
        for probe in (reference_probe, measure_probe):
            if _is_plausible_reference_oscillator_frequency(probe):
                return probe
        return error_probe or reference_probe or measure_probe
    if _is_carrier_frequency_error_capability(selected_kb):
        if _is_plain_hz_error(error_probe):
            return _absolute_probe_text(error_probe)
        return error_probe or measure_probe
    if selected_kb.result_quantity == "power_error":
        return error_probe or measure_probe
    source = selected_kb.source or {}
    measured_text = _coerce_text(source.get("measured")).lower()
    if selected_kb.capability_target == "dynamic_range" and any(
        token in measured_text for token in ("伪距分辨力", "pseudorange resolution", "伪距率分辨力", "pseudorange rate resolution")
    ):
        return error_probe or measure_probe
    return measure_probe


# 注：input_sensitivity 语义目标的可执行规则（业务 override / 乱码判定 / 复合范围）
# 已抽至 rule_sets/input_sensitivity_rules.py，并在文件顶部导入。
