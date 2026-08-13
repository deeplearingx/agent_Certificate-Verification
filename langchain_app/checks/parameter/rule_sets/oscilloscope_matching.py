#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GJB 7691 oscilloscope-only parameter/KB matching adapters.

This module deliberately sits behind the exact ``scope_function.oscilloscope``
profile gate.  It never runs for a function generator or any other instrument
profile.  The adapter only changes the *matching probe* used to select a CNAS
capability row; certificate indicated/reference/error values remain available
for the later certificate-limit and uncertainty checks.
"""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional

from .common import ParameterRuleContext
from ..parsing.parser_core import parse_value_with_unit


OSCILLOSCOPE_PROFILE_ID = "scope_function.oscilloscope"
_CAPABILITY_OVERRIDE_KEY = "__instrument_capability_override"

_CONDITION_AXIS_DISPLAY_LABELS = {
    "vertical_scale": "偏转因数 (Vertical Scale)",
    "nominal_impedance": "标称阻抗 (Nominal Impedance)",
    "period_band": "时基档位 (Timebase Scale)",
    "carrier_frequency": "频率 (Frequency)",
    "frequency_band": "频率档位 (Frequency Scale)",
    "calibration_level": "校准信号电平 (Calibration Level)",
}


def is_oscilloscope_rule_context(
    rule_context: Optional[ParameterRuleContext],
    criterion: str = "",
) -> bool:
    """Return true only for the dedicated oscilloscope profile under GJB 7691."""
    normalized_criterion = re.sub(r"[^a-z0-9]", "", _text(criterion).lower())
    return bool(
        rule_context
        and OSCILLOSCOPE_PROFILE_ID in rule_context.profile_ids
        and "gjb7691" in normalized_criterion
    )


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _key(value: Any) -> str:
    return re.sub(r"[\s_()（）/\\-]+", "", _text(value).lower())


def _project_name(param: Mapping[str, Any]) -> str:
    return _text(param.get("param_name") or param.get("项目名称") or param.get("测量值"))


def _without_continuation(title: str) -> str:
    return re.sub(r"\s*\(\s*cont(?:inue)?['’]?d\s*\)\s*$", "", title, flags=re.IGNORECASE).strip()


def _with_item_suffix(param: Dict[str, Any], suffix: str) -> Dict[str, Any]:
    adapted = deepcopy(param)
    title = re.sub(r"\s*/\s*(?:上升时间|过冲)\s*$", "", _without_continuation(_project_name(param)))
    adapted["param_name"] = f"{title} / {suffix}"
    adapted["项目名称"] = adapted["param_name"]
    return adapted


def prepare_oscilloscope_parameters(
    params: Iterable[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    prepared: List[Dict[str, Any]] = []
    for original in params:
        param = deepcopy(original)
        title = _without_continuation(_project_name(param))
        if title:
            param["param_name"] = title
            param["项目名称"] = title
        prepared.append(param)
    return prepared


def _detail_value(
    param: Mapping[str, Any],
    aliases: Iterable[str],
    *,
    excludes: Iterable[str] = (),
) -> str:
    alias_keys = tuple(_key(alias) for alias in aliases)
    exclude_keys = tuple(_key(alias) for alias in excludes)
    mappings: List[Mapping[str, Any]] = [param]
    for detail_key in ("数据明细", "明细", "detail", "details", "测量明细"):
        detail = param.get(detail_key)
        if isinstance(detail, Mapping):
            mappings.append(detail)
    for mapping in mappings:
        for raw_key, raw_value in mapping.items():
            if _text(raw_key).startswith("__") or isinstance(raw_value, (dict, list, tuple)):
                continue
            normalized = _key(raw_key)
            if exclude_keys and any(token and token in normalized for token in exclude_keys):
                continue
            if any(
                token
                and (normalized == token if len(token) == 1 else token in normalized)
                for token in alias_keys
            ):
                value = _text(raw_value)
                if value:
                    return value
    return ""


def _is_primary_measurement_title(title: str, *aliases: str) -> bool:
    """Match the project name itself, ignoring a leading item number.

    Parenthetical test conditions such as ``(Input Impedance:1MΩ)`` must not
    turn a DC-offset project into an input-impedance project.
    """

    primary = re.sub(
        r"^\s*\d+(?:\.\d+)*(?:[.)、:：]\s*|\s+)?",
        "",
        _text(title),
    ).strip().lower()
    return any(primary.startswith(_text(alias).lower()) for alias in aliases if _text(alias))


def _numeric_token(value: str) -> str:
    match = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", _text(value))
    return match.group(0) if match else ""


def _replace_unit(value: str, unit: str) -> str:
    number = _numeric_token(value)
    return f"{number} {unit}" if number else _text(value)


def _scale_div_value(value: str, scale: str) -> str:
    """Convert a value in div to the physical unit represented by scale/div."""
    value_number = _numeric_token(value)
    scale_match = re.search(
        r"([-+]?\d+(?:\.\d+)?)\s*(ps|ns|(?:u|µ|μ)s|ms|s)\s*/?\s*div",
        _text(scale),
        flags=re.IGNORECASE,
    )
    if not value_number or not scale_match:
        return _text(value)
    result = float(value_number) * float(scale_match.group(1))
    unit = scale_match.group(2)
    return f"{result:.12g} {unit}"


def _voltage_difference(indicated: str, offset: str) -> str:
    """Return ``indicated - offset`` in the indicated voltage unit."""

    indicated_match = re.search(
        r"(?<![A-Za-z])([pnumkMGµμ]?)V\b",
        _text(indicated),
    )
    offset_match = re.search(
        r"(?<![A-Za-z])([pnumkMGµμ]?)V\b",
        _text(offset),
    )
    if not indicated_match or not offset_match:
        return ""
    indicated_value, _ = parse_value_with_unit(indicated, keep_sign=True)
    offset_value, _ = parse_value_with_unit(offset, keep_sign=True)
    if indicated_value is None or offset_value is None:
        return ""

    prefix = indicated_match.group(1)
    multipliers = {
        "p": 1e-12,
        "n": 1e-9,
        "u": 1e-6,
        "µ": 1e-6,
        "μ": 1e-6,
        "m": 1e-3,
        "": 1.0,
        "k": 1e3,
        "M": 1e6,
        "G": 1e9,
    }
    multiplier = multipliers.get(prefix)
    if multiplier is None:
        return ""
    delta = (indicated_value - offset_value) / multiplier
    unit = f"{prefix}V" if prefix else "V"
    return f"{delta:.12g} {unit}"


def _base_contract(param: Mapping[str, Any]) -> Dict[str, Any]:
    contract = param.get("__parameter_contract")
    return deepcopy(contract) if isinstance(contract, dict) else {}


def _apply_contract(
    param: Dict[str, Any],
    *,
    semantic_target: str,
    semantic_subtype: str = "",
    unit_family: str,
    item_label: str = "",
    condition_axis: str = "",
    condition_value: str = "",
    nominal_value: str = "",
    reference_value: str = "",
    measure_value: str = "",
    error_value: str = "",
    limit_value: str = "",
    cert_u: str = "",
    needs_disambiguation: bool = False,
) -> Dict[str, Any]:
    adapted = deepcopy(param)
    contract = _base_contract(param)
    contract.update(
        {
            "semantic_target": semantic_target,
            "semantic_subtype": semantic_subtype,
            "unit_family": unit_family,
            "item_label": item_label,
            "condition_axis": condition_axis,
            "condition_value": condition_value,
            "nominal_value": nominal_value,
            "reference_value": reference_value,
            "measure_value": measure_value,
            "error_value": error_value,
            "limit_value": limit_value,
            "cert_u": cert_u,
            "confidence": 0.99,
            "needs_disambiguation": needs_disambiguation,
        }
    )
    # The parser contract may have classified another column as condition_value
    # before the oscilloscope adapter replaces its value.  Replace the source
    # header as well, otherwise a vertical scale can be rendered as e.g.
    # "Offset: 2 mV/div" even though the matching probe is correct.
    if condition_axis and condition_value:
        source_headers = contract.get("source_headers")
        source_headers_copy = (
            deepcopy(source_headers) if isinstance(source_headers, dict) else {}
        )
        source_headers_copy["condition_value"] = _CONDITION_AXIS_DISPLAY_LABELS.get(
            condition_axis,
            condition_axis,
        )
        contract["source_headers"] = source_headers_copy
    adapted["__parameter_contract"] = contract

    normalized = adapted.get("__normalized_fields")
    normalized_copy = deepcopy(normalized) if isinstance(normalized, dict) else {}
    normalized_copy.update(
        {
            key: value
            for key, value in {
                "point_value": item_label,
                "reference_value": reference_value,
                "measure_value": measure_value,
                "error_value": error_value,
                "limit_value": limit_value,
                "cert_u": cert_u,
            }.items()
            if value
        }
    )
    adapted["__normalized_fields"] = normalized_copy
    return adapted


def adapt_oscilloscope_parameter(param: Dict[str, Any]) -> Dict[str, Any]:
    """Apply GJB 7691 point-to-CNAS matching roles to one certificate row."""
    title = _project_name(param)
    title_lower = title.lower()
    channel = _detail_value(param, ("通道", "channel"))
    item_parameter = _detail_value(param, ("参数", "parameter", "被测量", "measured"))
    item_lower = item_parameter.lower()
    deflection = _detail_value(param, ("偏转因数", "deflection", "defection"))
    offset = _detail_value(param, ("偏置", "offset"))
    nominal = _detail_value(param, ("标称值", "nominal"))
    reference = _detail_value(param, ("标准值", "参考值", "reference"))
    indicated = _detail_value(param, ("指示值", "示值", "indicated"))
    error = _detail_value(param, ("误差", "error"), excludes=("允许", "limit"))
    limit_value = _detail_value(param, ("允许误差", "允许范围", "limit"))
    cert_u = _detail_value(param, ("u(k=2)", "u", "不确定度"))

    if "本底噪声" in title or "baseline noise" in title_lower:
        # The certificate marks this item with ▽ and GJB 7691 has no CNAS row.
        return _apply_contract(
            param,
            semantic_target="oscilloscope_unmatched",
            semantic_subtype="oscilloscope_baseline_noise_uncovered",
            unit_family="voltage_power",
            item_label=channel,
            condition_axis="vertical_scale",
            condition_value=deflection,
            measure_value=indicated,
            cert_u=cert_u,
            needs_disambiguation=False,
        )

    if "overshoot" in item_lower or "/ 过冲" in title or title.rstrip().endswith("/过冲"):
        return _apply_contract(
            _with_item_suffix(param, "过冲"),
            semantic_target="overshoot",
            semantic_subtype="",
            unit_family="ratio",
            item_label=channel,
            measure_value=_replace_unit(indicated, "%"),
            limit_value=_replace_unit(limit_value, "%") if limit_value else "",
            cert_u=_replace_unit(cert_u, "%"),
            needs_disambiguation=False,
        )

    if "上升时间" in title or re.search(
        r"\b(?:rise|rising)[\s-]*time\b",
        f"{title_lower} {item_lower}",
    ):
        return _apply_contract(
            _with_item_suffix(param, "上升时间"),
            semantic_target="rise_time",
            unit_family="time",
            item_label=channel,
            measure_value=indicated,
            limit_value=limit_value,
            cert_u=cert_u,
            needs_disambiguation=False,
        )

    if "频带宽度" in title or "bandwidth" in title_lower:
        bandwidth = _detail_value(param, ("频带宽度", "bandwidth"))
        return _apply_contract(
            param,
            semantic_target="frequency_bandwidth",
            semantic_subtype="oscilloscope_frequency_bandwidth",
            unit_family="frequency",
            item_label=channel,
            condition_axis="vertical_scale",
            condition_value=deflection,
            measure_value=bandwidth or indicated,
            limit_value=limit_value,
            cert_u=cert_u,
            needs_disambiguation=False,
        )

    if _is_primary_measurement_title(title, "直流偏置准确度", "dc offset accuracy"):
        if not deflection:
            return _apply_contract(
                param,
                semantic_target="oscilloscope_unmatched",
                semantic_subtype="oscilloscope_vertical_scale_missing",
                unit_family="voltage_power",
                item_label=channel,
                measure_value=indicated,
                error_value=error or _voltage_difference(indicated, offset),
                limit_value=limit_value,
                cert_u=cert_u,
                needs_disambiguation=False,
            )
        dc_offset_error = error or _voltage_difference(indicated, offset)
        return _apply_contract(
            param,
            semantic_target="power_accuracy",
            semantic_subtype="oscilloscope_vertical_scale",
            unit_family="voltage_power",
            item_label=channel,
            condition_axis="vertical_scale",
            condition_value=deflection,
            # Offset is the certificate reference used by source-consistency
            # checking.  The dedicated probe rule uses condition_value (the
            # V/div scale) for CNAS range and uncertainty calculations.
            reference_value=offset,
            measure_value=indicated,
            error_value=dc_offset_error,
            limit_value=limit_value,
            cert_u=cert_u,
            needs_disambiguation=False,
        )

    if _is_primary_measurement_title(title, "输入阻抗", "input impedance"):
        nominal_number = _numeric_token(nominal)
        if not nominal_number or not (
            abs(float(nominal_number) - 1.0) < 1e-12
            or abs(float(nominal_number) - 50.0) < 1e-12
        ):
            return _apply_contract(
                param,
                semantic_target="oscilloscope_unmatched",
                semantic_subtype="oscilloscope_input_impedance_nominal_missing",
                unit_family="unknown",
                item_label=channel,
                needs_disambiguation=False,
            )
        high_impedance = abs(float(nominal_number) - 1.0) < 1e-12
        nominal_value = "1 MΩ" if high_impedance else "50 Ω"
        reference_value = _replace_unit(reference, "MΩ" if high_impedance else "Ω")
        error_unit = "kΩ" if high_impedance else "Ω"
        return _apply_contract(
            param,
            semantic_target="impedance_accuracy",
            semantic_subtype="oscilloscope_input_impedance",
            unit_family="unknown",
            item_label=channel,
            condition_axis="nominal_impedance",
            condition_value=nominal_value,
            nominal_value=nominal_value,
            reference_value=reference_value,
            error_value=_replace_unit(error, error_unit),
            limit_value=_replace_unit(limit_value, error_unit),
            cert_u=_replace_unit(cert_u, error_unit),
            needs_disambiguation=False,
        )

    if "△t" in title_lower or "delta time" in title_lower or "时间测量准确度" in title:
        if not deflection:
            return _apply_contract(
                param,
                semantic_target="oscilloscope_unmatched",
                semantic_subtype="oscilloscope_timebase_scale_missing",
                unit_family="time",
                reference_value=reference,
                measure_value=indicated,
                error_value=error,
                cert_u=cert_u,
                needs_disambiguation=False,
            )
        return _apply_contract(
            param,
            semantic_target="period_accuracy",
            semantic_subtype="oscilloscope_timebase_scale",
            unit_family="time",
            item_label=deflection,
            condition_axis="period_band",
            condition_value=deflection,
            reference_value=reference,
            measure_value=indicated,
            error_value=error,
            limit_value=limit_value,
            cert_u=cert_u,
            needs_disambiguation=False,
        )

    if "时基准确度" in title or "time base accuracy" in title_lower:
        if not deflection:
            return _apply_contract(
                param,
                semantic_target="oscilloscope_unmatched",
                semantic_subtype="oscilloscope_timebase_scale_missing",
                unit_family="time",
                measure_value=indicated,
                limit_value=limit_value,
                cert_u=cert_u,
                needs_disambiguation=False,
            )
        return _apply_contract(
            param,
            semantic_target="period_accuracy",
            semantic_subtype="oscilloscope_timebase_scale",
            unit_family="time",
            item_label=deflection,
            condition_axis="period_band",
            condition_value=deflection,
            reference_value=deflection,
            measure_value=_scale_div_value(indicated, deflection),
            error_value=_scale_div_value(indicated, deflection),
            limit_value=_scale_div_value(limit_value, deflection),
            cert_u=_scale_div_value(cert_u, deflection),
            needs_disambiguation=False,
        )

    if "触发灵敏度" in title or "trigger sensitivity" in title_lower:
        frequency = _detail_value(param, ("频率", "frequency"))
        return _apply_contract(
            param,
            semantic_target="oscilloscope_unmatched",
            semantic_subtype="oscilloscope_trigger_sensitivity_uncovered",
            unit_family="unknown",
            item_label=channel,
            condition_axis="carrier_frequency",
            condition_value=frequency,
            measure_value=indicated,
            limit_value=limit_value,
            cert_u=cert_u,
            needs_disambiguation=False,
        )

    if "校准信号" in title or "calibration signal" in title_lower:
        if "frequency" in item_lower or "频率" in item_parameter:
            return _apply_contract(
                param,
                semantic_target="frequency_accuracy",
                semantic_subtype="oscilloscope_calibration_frequency",
                unit_family="frequency",
                item_label=item_parameter or "Frequency",
                condition_axis="frequency_band",
                condition_value=nominal,
                nominal_value=nominal,
                reference_value=reference,
                measure_value=reference,
                error_value=error,
                limit_value=limit_value,
                cert_u=cert_u,
                needs_disambiguation=False,
            )
        if "amplitude" in item_lower or "幅度" in item_parameter:
            return _apply_contract(
                param,
                semantic_target="power_accuracy",
                semantic_subtype="oscilloscope_calibration_level",
                unit_family="voltage_power",
                item_label=item_parameter or "Amplitude",
                condition_axis="calibration_level",
                condition_value=nominal,
                nominal_value=nominal,
                reference_value=reference,
                measure_value=reference,
                error_value=error,
                limit_value=limit_value,
                cert_u=cert_u,
                needs_disambiguation=False,
            )

    if (
        "幅度测量准确度" in title
        or "amplitude measurement accuracy" in title_lower
    ):
        if not deflection:
            # Never fall back to the total standard/indicated voltage: CNAS
            # publishes this capability in V/div, so the scale is mandatory.
            return _apply_contract(
                param,
                semantic_target="oscilloscope_unmatched",
                semantic_subtype="oscilloscope_vertical_scale_missing",
                unit_family="voltage_power",
                item_label=channel,
                reference_value=reference,
                measure_value=indicated or reference,
                error_value=error,
                limit_value=limit_value,
                cert_u=cert_u,
                needs_disambiguation=False,
            )
        return _apply_contract(
            param,
            semantic_target="power_accuracy",
            semantic_subtype="oscilloscope_vertical_scale",
            unit_family="voltage_power",
            item_label=channel,
            condition_axis="vertical_scale",
            condition_value=deflection,
            reference_value=reference,
            measure_value=indicated or reference,
            error_value=error,
            limit_value=limit_value,
            cert_u=cert_u,
            needs_disambiguation=False,
        )

    return deepcopy(param)


def resolve_oscilloscope_report_match_value(
    param: Mapping[str, Any],
    fallback_value: str,
) -> str:
    """Return the auditable certificate value used by the comparators.

    Input-impedance candidates are selected by nominal impedance, but range
    and relative-uncertainty comparisons use the certificate reference value.
    The match column must therefore show that reference value (for example
    ``1.0016 MΩ``), while the nominal selector remains visible in the test
    condition column.
    """

    contract = param.get("__parameter_contract")
    if not isinstance(contract, Mapping):
        return _text(fallback_value)
    if _text(contract.get("semantic_subtype")) != "oscilloscope_input_impedance":
        return _text(fallback_value)
    return (
        _text(contract.get("reference_value"))
        or _text(contract.get("condition_value"))
        or _text(contract.get("nominal_value"))
        or _text(fallback_value)
    )


def resolve_oscilloscope_report_condition_text(
    param: Mapping[str, Any],
    fallback_value: str,
) -> str:
    """Keep both scale and nominal impedance visible for impedance rows."""

    contract = param.get("__parameter_contract")
    if not isinstance(contract, Mapping):
        return _text(fallback_value)
    if _text(contract.get("semantic_subtype")) != "oscilloscope_input_impedance":
        return _text(fallback_value)
    deflection = _detail_value(param, ("偏转因数", "Defection", "Deflection"))
    nominal = _text(contract.get("condition_value") or contract.get("nominal_value"))
    pieces = []
    if deflection:
        pieces.append(f"偏转因数 (Deflection): {deflection}")
    if nominal:
        pieces.append(f"标称阻抗 (Nominal Impedance): {nominal}")
    return "; ".join(pieces) or _text(fallback_value)


def resolve_oscilloscope_error_probe(
    param: Mapping[str, Any],
    fallback_value: str,
) -> str:
    """Return the certificate error probe for an oscilloscope row.

    GJB 7691 Rise-Time tables provide an indicated transition time and a
    one-sided acceptance limit; they do not provide an error value.  Some
    legacy parser contracts copied the indicated value into ``error_value``.
    Clear that stale role before evaluation so the generic one-sided-limit
    path receives the intended empty error probe.
    """

    contract = param.get("__parameter_contract")
    if not isinstance(contract, Mapping):
        return _text(fallback_value)
    if _text(contract.get("semantic_target")) == "rise_time":
        return ""
    return _text(fallback_value)


def resolve_oscilloscope_report_cert_error(
    param: Mapping[str, Any],
    error_result: Mapping[str, Any],
    fallback_value: str,
) -> str:
    """Keep a one-sided rise-time acceptance value out of the error column."""

    contract = param.get("__parameter_contract")
    if not isinstance(contract, Mapping):
        return _text(fallback_value)
    if (
        _text(contract.get("semantic_target")) == "rise_time"
        and _text(error_result.get("comparison_mode"))
        == "certificate_one_sided_acceptance"
    ):
        return "N/A"
    if _text(contract.get("semantic_target")) == "overshoot":
        # Overshoot tables contain an indicated/result value, not a separate
        # error column.  Do not duplicate that value into the report's error
        # field (and never retain a wrongly inherited time unit there).
        return "N/A"
    return _text(fallback_value)


def resolve_oscilloscope_uncovered_review_reason(param: Mapping[str, Any]) -> str:
    """Return an explicit CNAS-coverage reason for known uncovered subitems."""

    contract = param.get("__parameter_contract")
    if not isinstance(contract, Mapping):
        return ""
    if (
        _text(contract.get("semantic_subtype"))
        == "oscilloscope_trigger_sensitivity_uncovered"
    ):
        return "GJB 7691 CNAS能力数据中无“触发灵敏度”对应条目，需人工核验"
    return ""


def _capability_override(
    *,
    target: str,
    primary_quantity: str,
    result_quantity: str,
    unit_family: str,
    subtype: str,
    condition_axis: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "capability_target": target,
        "primary_quantity": primary_quantity,
        "result_quantity": result_quantity,
        "condition_axis": condition_axis,
        "unit_family": unit_family,
        "semantic_subtype": subtype,
    }


def adapt_oscilloscope_kb_entries(kb_entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Annotate only GJB 7691 measured names whose generic meaning is ambiguous."""
    adapted_entries: List[Dict[str, Any]] = []
    for original in kb_entries:
        entry = deepcopy(original)
        measured = _text(entry.get("measured") or entry.get("被测量")).lower()
        override: Optional[Dict[str, Any]] = None
        if measured in {"电压", "voltage"}:
            override = _capability_override(
                target="power_accuracy",
                primary_quantity="voltage_amplitude",
                result_quantity="voltage_amplitude",
                unit_family="voltage_power",
                subtype="oscilloscope_vertical_scale",
                condition_axis="vertical_scale",
            )
        elif measured in {"时基", "time base", "timebase"}:
            override = _capability_override(
                target="period_accuracy",
                primary_quantity="period",
                result_quantity="period_error_or_value",
                unit_family="time",
                subtype="oscilloscope_timebase_scale",
                condition_axis="period_band",
            )
        elif measured in {"频带宽度", "frequency bandwidth", "bandwidth"}:
            override = _capability_override(
                target="frequency_bandwidth",
                primary_quantity="frequency",
                result_quantity="frequency",
                unit_family="frequency",
                subtype="oscilloscope_frequency_bandwidth",
            )
        elif measured in {"输入阻抗", "input impedance"}:
            override = _capability_override(
                target="impedance_accuracy",
                primary_quantity="impedance",
                result_quantity="impedance",
                unit_family="unknown",
                subtype="oscilloscope_input_impedance",
                condition_axis="nominal_impedance",
            )
        elif measured in {"校准信号频率", "calibration signal frequency"}:
            override = _capability_override(
                target="frequency_accuracy",
                primary_quantity="frequency",
                result_quantity="frequency_error_or_value",
                unit_family="frequency",
                subtype="oscilloscope_calibration_frequency",
                condition_axis="frequency_band",
            )
        elif measured in {"校准信号电平", "calibration signal level"}:
            override = _capability_override(
                target="power_accuracy",
                primary_quantity="voltage_amplitude",
                result_quantity="voltage_amplitude",
                unit_family="voltage_power",
                subtype="oscilloscope_calibration_level",
                condition_axis="calibration_level",
            )
        if override:
            entry[_CAPABILITY_OVERRIDE_KEY] = override
        adapted_entries.append(entry)
    return adapted_entries


def resolve_oscilloscope_formula_uncertainty(
    kb_source: Mapping[str, Any],
    probe_value: str,
    fallback_text: str,
) -> str:
    """Evaluate GJB 7691 ``a% Ux + b`` voltage CMC formulas per point."""
    override = kb_source.get(_CAPABILITY_OVERRIDE_KEY)
    if not isinstance(override, Mapping):
        return fallback_text
    subtype = _text(override.get("semantic_subtype"))
    if subtype not in {"oscilloscope_vertical_scale", "oscilloscope_calibration_level"}:
        return fallback_text

    raw_u = _text(kb_source.get("u_text") or kb_source.get("kb_u"))
    if not raw_u:
        uncertainty = kb_source.get("uncertainty")
        if isinstance(uncertainty, Mapping):
            raw_u = _text(
                uncertainty.get("raw")
                or uncertainty.get("value_display")
                or uncertainty.get("value")
            )
        else:
            raw_u = _text(uncertainty)
    compact = raw_u.replace(" ", "")
    formula = re.search(
        r"([-+]?\d+(?:\.\d+)?)%\s*(?:u?x)?\s*\+\s*"
        r"([-+]?\d+(?:\.\d+)?)\s*(kV|V|mV|(?:u|µ|μ)V)",
        compact,
        flags=re.IGNORECASE,
    )
    if not formula:
        return fallback_text

    probe, _ = parse_value_with_unit(probe_value, keep_sign=True)
    additive, _ = parse_value_with_unit(f"{formula.group(2)} {formula.group(3)}", keep_sign=True)
    if probe is None or additive is None:
        return fallback_text
    coefficient = abs(float(formula.group(1))) / 100.0
    absolute_u = coefficient * abs(probe) + abs(additive)
    return f"U={absolute_u:.12g} V"


__all__ = [
    "OSCILLOSCOPE_PROFILE_ID",
    "adapt_oscilloscope_kb_entries",
    "adapt_oscilloscope_parameter",
    "prepare_oscilloscope_parameters",
    "is_oscilloscope_rule_context",
    "resolve_oscilloscope_formula_uncertainty",
    "resolve_oscilloscope_report_condition_text",
]
