#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""JJG 840 function-generator-only parser evidence adapter.

The merged Markdown parser can expose a table's frequency column as the
condition axis while also leaving it in ``measure_value``.  In function
generator result tables the calibrated result is the certificate standard
value.  Repairs here are gated by the exact function-generator profile and do
not alter the shared range/error/uncertainty comparators.
"""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Any, Dict, Iterable, List, Mapping


FUNCTION_GENERATOR_PROFILE_ID = "scope_function.function_generator"


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _project_name(param: Mapping[str, Any]) -> str:
    return _text(param.get("param_name") or param.get("项目名称"))


def _contract(param: Mapping[str, Any]) -> Dict[str, Any]:
    value = param.get("__parameter_contract")
    return deepcopy(value) if isinstance(value, dict) else {}


def _key(value: Any) -> str:
    return re.sub(r"[\s_()（）/\\\-]+", "", _text(value).lower())


def _detail_value(param: Mapping[str, Any], aliases: Iterable[str]) -> str:
    """Read a scalar source-table value without trusting parser field roles."""

    alias_keys = tuple(_key(alias) for alias in aliases)
    detail = param.get("数据明细")
    sources = (param, detail) if isinstance(detail, Mapping) else (param,)
    for source in sources:
        for raw_key, raw_value in source.items():
            if _text(raw_key).startswith("__") or isinstance(raw_value, (dict, list, tuple)):
                continue
            normalized = _key(raw_key)
            if any(token and token in normalized for token in alias_keys):
                value = _text(raw_value)
                if value:
                    return value
    return ""


def _without_continuation(title: str) -> str:
    return re.sub(r"\s*\(\s*cont(?:inue)?['’]?d\s*\)\s*$", "", title, flags=re.IGNORECASE).strip()


def _set_title(param: Dict[str, Any], title: str) -> None:
    param["param_name"] = title
    param["项目名称"] = title


def _has_unit(value: str, *units: str) -> bool:
    compact = re.sub(r"\s+", "", _text(value)).lower()
    return any(unit.lower() in compact for unit in units)


def _inherit_amplitude_unit(value: str, cert_u: str, fallback_unit: str = "") -> str:
    text = _text(value)
    if not text or re.search(r"[A-Za-zΩ%µμ]", text):
        return text
    match = re.search(r"(Vp-p|Vpp|mVp-p|mVpp|mV|V)\b", _text(cert_u), re.IGNORECASE)
    unit = match.group(1) if match else fallback_unit
    return f"{text} {unit}" if unit else text


def _repair_amplitude_units(param: Dict[str, Any]) -> Dict[str, Any]:
    """Restore units inherited from the U header in split HTML tables."""

    repaired = deepcopy(param)
    contract = _contract(repaired)
    cert_u = _text(contract.get("cert_u"))
    # Function-generator wave-amplitude tables use Vp-p columns.  Some merged
    # HTML tables lose the unit-only row completely, so U cannot be used as the
    # inheritance source.  The fallback is deliberately scoped to the exact
    # function-generator wave-amplitude adapter.
    fallback_unit = "Vp-p"
    contract["cert_u"] = _inherit_amplitude_unit(cert_u, cert_u, fallback_unit)
    for field in ("nominal_value", "reference_value", "error_value", "limit_value"):
        contract[field] = _inherit_amplitude_unit(
            _text(contract.get(field)), contract["cert_u"], fallback_unit
        )
    repaired["__parameter_contract"] = contract
    normalized = repaired.get("__normalized_fields")
    normalized_fields = deepcopy(normalized) if isinstance(normalized, dict) else {}
    for field in ("nominal_value", "reference_value", "error_value", "limit_value", "cert_u"):
        if _text(contract.get(field)):
            normalized_fields[field] = contract[field]
    repaired["__normalized_fields"] = normalized_fields
    return repaired


def _is_amplitude_title(title: str) -> bool:
    lower = title.lower()
    return (
        "输出幅度" in title or "wave amplitude" in lower
    ) and "平坦度" not in title and "flatness" not in lower


def _is_flatness_title(title: str) -> bool:
    return "平坦度" in title or "flatness" in title.lower()


def _is_duty_cycle_title(title: str) -> bool:
    return "占空比" in title or "duty cycle" in title.lower()


def _is_rise_overshoot_title(title: str) -> bool:
    lower = title.lower()
    return "上升时间" in title or "rise time" in lower or "过冲" in title or "overshoot" in lower


def _is_parser_unit_row(param: Mapping[str, Any]) -> bool:
    """Identify the Triangle-Wave continuation/unit row, not a data point."""

    title = _project_name(param)
    contract = _contract(param)
    if not _is_amplitude_title(title):
        return False
    has_result = any(
        _text(contract.get(key))
        for key in ("nominal_value", "reference_value", "error_value", "limit_value", "cert_u")
    )
    if not has_result:
        # Rowspan/colspan parsing can emit an impedance-only row (50 Ω/High Z)
        # for the physical unit row.  It is table structure, not a measurement.
        structural_value = _text(contract.get("measure_value"))
        return bool(
            re.search(r"(?:Ω|ohm)", structural_value, flags=re.IGNORECASE)
            or re.fullmatch(r"high\s*z", structural_value, flags=re.IGNORECASE)
        )
    return bool(
        _text(contract.get("row_shape")) == "condition_measure_u"
        and _text(contract.get("condition_value"))
        and _text(contract.get("measure_value")) == _text(contract.get("condition_value"))
        and _text(contract.get("cert_u"))
        and not any(
            _text(contract.get(key))
            for key in ("nominal_value", "reference_value", "error_value", "limit_value")
        )
    )


def _is_group_separator_row(param: Mapping[str, Any]) -> bool:
    """Drop a rowspan unit/separator row inside rise-time/overshoot tables."""

    title = _project_name(param)
    contract = _contract(param)
    measure = _text(contract.get("measure_value"))
    return bool(
        _is_rise_overshoot_title(title)
        and _has_unit(measure, "hz")
        and not any(
            _text(contract.get(key))
            for key in ("nominal_value", "reference_value", "error_value", "limit_value", "cert_u")
        )
    )


def prepare_function_generator_parameters(
    params: Iterable[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    prepared: List[Dict[str, Any]] = []
    current_channel = ""
    for original in params:
        param = deepcopy(original)
        title = _without_continuation(_project_name(param))
        if title:
            _set_title(param, title)

        contract = _contract(param)
        channel = _detail_value(param, ("通道", "channel")) or _text(contract.get("item_label"))
        if re.fullmatch(r"CH\s*\d+", channel, flags=re.IGNORECASE):
            current_channel = re.sub(r"\s+", "", channel).upper()
        elif current_channel and _is_amplitude_title(title):
            contract["item_label"] = current_channel
            source_headers = contract.get("source_headers")
            headers = deepcopy(source_headers) if isinstance(source_headers, dict) else {}
            headers["item_label"] = "通道 (Channel)"
            contract["source_headers"] = headers
            param["__parameter_contract"] = contract

        if _is_parser_unit_row(param) or _is_group_separator_row(param):
            continue
        prepared.append(param)
    return prepared


def _apply_contract_roles(
    param: Dict[str, Any],
    *,
    semantic_target: str,
    semantic_subtype: str,
    unit_family: str,
    measure_value: str,
    reference_value: str,
    title_suffix: str = "",
    explicit_nominal_reference: bool = False,
) -> Dict[str, Any]:
    adapted = deepcopy(param)
    contract = _contract(param)
    contract.update(
        {
            "semantic_target": semantic_target,
            "semantic_subtype": semantic_subtype,
            "unit_family": unit_family,
            "measure_value": measure_value,
            "reference_value": reference_value,
            "confidence": 0.99,
            "needs_disambiguation": False,
        }
    )
    if explicit_nominal_reference:
        # Preserve the source columns as Nominal + Standard + Error.  The
        # shared field extractor then exposes Standard as the measurement and
        # Nominal as its set point, while the source-consistency checker still
        # sees the original arithmetic evidence.
        contract["row_shape"] = "nominal_reference_error_u"
        contract["reference_value"] = measure_value
    source_headers = contract.get("source_headers")
    headers = deepcopy(source_headers) if isinstance(source_headers, dict) else {}
    headers["measure_value"] = "标准值 (Reference)"
    if reference_value:
        headers["reference_value"] = "标称值 (Nominal)"
    contract["source_headers"] = headers
    adapted["__parameter_contract"] = contract

    normalized = adapted.get("__normalized_fields")
    normalized_fields = deepcopy(normalized) if isinstance(normalized, dict) else {}
    normalized_fields["measure_value"] = measure_value
    if reference_value:
        normalized_fields["reference_value"] = reference_value
    if explicit_nominal_reference:
        normalized_fields["reference_value"] = measure_value
    adapted["__normalized_fields"] = normalized_fields

    if title_suffix:
        title = re.sub(r"\s*/\s*(?:上升时间|过冲)\s*$", "", _project_name(param))
        adapted["param_name"] = f"{title} / {title_suffix}"
        adapted["项目名称"] = adapted["param_name"]
    return adapted


def adapt_function_generator_parameter(param: Dict[str, Any]) -> Dict[str, Any]:
    title = _project_name(param)
    contract = _contract(param)
    nominal = _text(contract.get("nominal_value"))
    standard = _text(contract.get("reference_value"))

    if _is_flatness_title(title):
        frequency = _detail_value(param, ("频率", "frequency")) or _text(contract.get("condition_value"))
        amplitude = _detail_value(param, ("输出幅度", "output amplitude", "amplitude"))
        flatness = _detail_value(param, ("平坦度", "flatness"))
        # MinerU may emit the otherwise valid Limit column under a generic
        # ``列5`` key when the header row is split.  Recover it only inside the
        # exact function-generator flatness adapter and only when it has the
        # shape of a dB acceptance limit.
        flatness_limit = _detail_value(
            param,
            ("允许误差", "允许范围", "limit", "列5"),
        )
        if flatness_limit and not (
            re.search(r"(?:±|\+/-|<=|>=|[<>≤≥])", flatness_limit)
            and re.search(r"\bdB\b", flatness_limit, flags=re.IGNORECASE)
        ):
            flatness_limit = ""
        condition = frequency
        if amplitude:
            condition = f"{frequency}; 输出幅度 (Amplitude): {amplitude}" if frequency else f"输出幅度 (Amplitude): {amplitude}"
        adapted = _apply_contract_roles(
            param,
            semantic_target="amplitude_flatness",
            semantic_subtype="amplitude_flatness_db",
            unit_family="ratio",
            measure_value=flatness or _text(contract.get("measure_value")),
            reference_value="",
        )
        adapted_contract = _contract(adapted)
        adapted_contract["condition_axis"] = "carrier_frequency"
        adapted_contract["condition_value"] = condition
        adapted_contract["limit_value"] = flatness_limit
        headers = deepcopy(adapted_contract.get("source_headers") or {})
        headers["condition_value"] = "频率 (Frequency)"
        headers["measure_value"] = "平坦度 (Flatness)"
        if flatness_limit:
            headers["limit_value"] = "允许误差 (Limit)"
        adapted_contract["source_headers"] = headers
        adapted["__parameter_contract"] = adapted_contract
        normalized = adapted.get("__normalized_fields")
        normalized_fields = deepcopy(normalized) if isinstance(normalized, dict) else {}
        if flatness_limit:
            normalized_fields["limit_value"] = flatness_limit
        adapted["__normalized_fields"] = normalized_fields
        return adapted
    if _is_amplitude_title(title) and standard:
        param = _repair_amplitude_units(param)
        contract = _contract(param)
        nominal = _text(contract.get("nominal_value"))
        standard = _text(contract.get("reference_value"))
        adapted = _apply_contract_roles(
            param,
            semantic_target="power_accuracy",
            semantic_subtype="voltage_amplitude",
            unit_family="voltage_power",
            measure_value=standard,
            reference_value=nominal,
            explicit_nominal_reference=True,
        )
        adapted_contract = _contract(adapted)
        impedance = _detail_value(param, ("输出电阻", "输出阻抗", "impedance"))
        title_frequency = re.search(r"\bat\s*([^()]+?Hz)\b", title, flags=re.IGNORECASE)
        conditions: List[str] = []
        if title_frequency:
            conditions.append(f"标题频率 (Frequency): {title_frequency.group(1).strip()}")
        if impedance:
            conditions.append(f"输出电阻 (Impedance): {impedance}")
        if conditions:
            adapted_contract["condition_axis"] = "test_condition"
            adapted_contract["condition_value"] = "; ".join(conditions)
            headers = deepcopy(adapted_contract.get("source_headers") or {})
            headers["condition_value"] = "测试条件"
            adapted_contract["source_headers"] = headers
            adapted["__parameter_contract"] = adapted_contract
        return adapted

    if _is_duty_cycle_title(title) and standard:
        return _apply_contract_roles(
            param,
            semantic_target="duty_cycle",
            semantic_subtype="duty_cycle",
            unit_family="ratio",
            measure_value=standard,
            reference_value=nominal,
            explicit_nominal_reference=True,
        )

    if _is_rise_overshoot_title(title) and standard:
        item = _detail_value(param, ("列1", "参数", "parameter", "被测量", "measured"))
        is_overshoot = "过冲" in item or "overshoot" in item.lower() or _has_unit(standard, "%")
        if is_overshoot:
            standard = _inherit_amplitude_unit(
                re.sub(r"\s*(?:ps|ns|(?:u|μ|µ)s|ms|s)\s*$", "", standard, flags=re.IGNORECASE),
                "",
                "%",
            )
            limit_value = _text(contract.get("limit_value"))
            cert_u = _text(contract.get("cert_u"))
            contract["reference_value"] = standard
            contract["limit_value"] = _inherit_amplitude_unit(
                re.sub(r"\s*(?:ps|ns|(?:u|μ|µ)s|ms|s)\s*$", "", limit_value, flags=re.IGNORECASE),
                "",
                "%",
            )
            contract["cert_u"] = _inherit_amplitude_unit(
                re.sub(r"\s*(?:ps|ns|(?:u|μ|µ)s|ms|s)\s*$", "", cert_u, flags=re.IGNORECASE),
                "",
                "%",
            )
            param = deepcopy(param)
            param["__parameter_contract"] = contract
            return _apply_contract_roles(
                param,
                semantic_target="overshoot",
                semantic_subtype="overshoot",
                unit_family="ratio",
                measure_value=standard,
                reference_value="",
                title_suffix="过冲",
            )
        if _has_unit(standard, "ps", "ns", "us", "µs", "μs", "ms", "s"):
            return _apply_contract_roles(
                param,
                semantic_target="rise_time",
                semantic_subtype="rise_time",
                unit_family="time",
                measure_value=standard,
                reference_value="",
                title_suffix="上升时间",
            )

    return param


def resolve_function_generator_report_condition_text(param: Mapping[str, Any], fallback: str) -> str:
    """Show the source reference marker alongside the reported test conditions."""
    if _is_flatness_title(_project_name(param)):
        marker = _detail_value(param, ("列5",))
        if marker.casefold() == "(ref.)":
            return "; ".join(filter(None, (fallback, f"参考点 {marker}")))
    return fallback


def resolve_function_generator_uncovered_review_reason(param: Mapping[str, Any]) -> str:
    """Explain known CNAS coverage gaps without misreporting a unit error."""

    contract = _contract(param)
    if _text(contract.get("semantic_target")) == "amplitude_flatness":
        return "CNAS能力数据中无“幅度平坦度”对应条目，需人工核验"
    return ""


__all__ = [
    "FUNCTION_GENERATOR_PROFILE_ID",
    "adapt_function_generator_parameter",
    "prepare_function_generator_parameters",
    "resolve_function_generator_report_condition_text",
    "resolve_function_generator_uncovered_review_reason",
]
