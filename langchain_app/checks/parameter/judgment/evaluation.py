#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单条参数行评估与记录构建（evaluation）。

从 parameter.py 抽出：源数据一致性检查、选中 KB 后的范围/误差/不确定度综合评估、
综合状态裁决，以及测量点 key、评估记录(EvaluationRecord)与表行(ParamCheckRow)的构建。

依赖均来自低层与已抽出层（text_utils / param_types / param_access / contracts / parser_core /
validator / kb_adapter / param_fields / probe_resolution / rule_sets.*），不反向 import parameter.py。
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..foundation.text_utils import coerce_text as _coerce_text
from ..foundation.param_types import EvaluationRecord, ParamCheckRow
from ..foundation.param_access import (
    _get_parameter_contract,
    _get_normalized_mapping,
    _get_detail_mapping,
)
from ..foundation.contracts import contract_source_header, contract_source_value
from ..parsing.parser_core import (
    EXACT_UNIT_MULTIPLIERS,
    parse_value_with_unit,
    _normalize_unit_text,
    extract_unit_token,
    unit_dimension,
)
from ..parsing.parser_domain import _is_power_unit, _is_voltage_unit
from .validator import verify_error_logic, verify_uncertainty_logic, extract_primary_unit_token
from ..knowledge.kb_adapter import (
    _extract_kb_error_limit,
    _format_uncertainty_text,
    _format_kb_measured_display,
)
from ..parsing.param_fields import _extract_param_limit_value
from .probe_resolution import (
    _resolve_range_probe_value,
    _resolve_uncertainty_probe_value,
    _resolve_uncertainty_comparability,
    _uncertainty_representation_kind,
)
from ..rule_sets.reference_oscillator_rules import _is_plausible_reference_oscillator_frequency
from .one_sided import one_sided_mode, verify_one_sided_limit
from ..rule_sets.semantic_rules import RangeEvalContext, evaluate_range
from ..rule_sets import ParameterRuleContext
from ..rule_sets.adapters import resolve_instrument_parameter_adapter
from ..knowledge.semantic import KbCapability
from ..reporting.report_render import _classify_review_reason


_DECIMAL_NUMBER_PATTERN = re.compile(
    r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
)


def _parse_linear_value_as_decimal(value: str) -> Optional[Decimal]:
    text = _coerce_text(value)
    number_match = _DECIMAL_NUMBER_PATTERN.search(text)
    unit = extract_unit_token(text)
    if number_match is None or not unit:
        return None
    multiplier = EXACT_UNIT_MULTIPLIERS.get(unit)
    if multiplier is None:
        return None
    try:
        return Decimal(number_match.group(0)) * Decimal(str(multiplier))
    except Exception:
        return None


def _display_resolution_as_decimal(value: str) -> Optional[Decimal]:
    text = _coerce_text(value)
    number_match = _DECIMAL_NUMBER_PATTERN.search(text)
    unit = extract_unit_token(text)
    if number_match is None or not unit:
        return None
    multiplier = EXACT_UNIT_MULTIPLIERS.get(unit)
    if multiplier is None:
        return None
    try:
        number = Decimal(number_match.group(0))
        return abs(Decimal(1).scaleb(number.as_tuple().exponent) * Decimal(str(multiplier)))
    except Exception:
        return None


def _evaluate_reference_measure_error_consistency(
    reference_value: str,
    measure_value: str,
    error_value: str,
    nominal_value: str = "",
) -> Dict[str, Any]:
    reference_text = _coerce_text(reference_value)
    measure_text = _coerce_text(measure_value)
    error_text = _coerce_text(error_value)
    nominal_text = _coerce_text(nominal_value)
    if not reference_text or not error_text:
        return {"detected": False, "reason": ""}

    reference_kind = _uncertainty_representation_kind(reference_text)
    comparison_text = nominal_text or measure_text
    comparison_kind = _uncertainty_representation_kind(comparison_text)
    error_kind = _uncertainty_representation_kind(error_text)
    comparable_kinds = {
        "frequency_linear",
        "time_linear",
        "voltage_linear",
        "current_linear",
    }
    if (
        reference_kind not in comparable_kinds
        or comparison_kind not in comparable_kinds
        or error_kind not in comparable_kinds
        or reference_kind != comparison_kind
        or reference_kind != error_kind
    ):
        return {"detected": False, "reason": ""}

    reference_num = _parse_linear_value_as_decimal(reference_text)
    comparison_num = _parse_linear_value_as_decimal(comparison_text)
    error_num = _parse_linear_value_as_decimal(error_text)
    if reference_num is None or comparison_num is None or error_num is None:
        return {"detected": False, "reason": ""}

    # Calibration certificates use both error conventions: ``measured -
    # reference`` and ``reference - measured``.  The ``误差`` header by itself
    # does not identify which convention was used, and the downstream limit
    # checks already compare the error magnitude where appropriate.  Treat a
    # row as source-inconsistent only when it agrees with neither convention;
    # otherwise a valid reverse-sign certificate would be turned into REVIEW.
    expected_error = comparison_num - reference_num
    reverse_expected_error = -expected_error
    observed_error = error_num
    if observed_error in (expected_error, reverse_expected_error):
        return {
            "detected": False,
            "reason": "",
            "error_sign_convention": (
                "measure_minus_reference" if observed_error == expected_error
                else "reference_minus_measure"
            ),
        }

    resolution_candidates = []
    for text_item, require_decimal in (
        (error_text, False),
        (comparison_text, True),
        (reference_text, True),
    ):
        if require_decimal and "." not in _coerce_text(text_item):
            continue
        res = _display_resolution_as_decimal(text_item)
        if res is not None and (not require_decimal or res <= max(abs(expected_error), abs(observed_error))):
            resolution_candidates.append(res)
    display_resolution = max(resolution_candidates) if resolution_candidates else None
    if display_resolution is not None and abs(abs(expected_error) - abs(observed_error)) <= display_resolution / Decimal(2):
        return {
            "detected": False,
            "reason": "",
            "display_rounding_consistent": True,
            "display_resolution": float(display_resolution),
        }

    expected_error_float = float(expected_error)
    reverse_expected_error_float = float(reverse_expected_error)
    observed_error_float = float(observed_error)
    comparison_label = "nominal-reference" if nominal_text else "measure-reference"

    reason = (
        "parser/source anomaly: normalized reference/measure/error are inconsistent "
        f"({comparison_label} magnitude={abs(expected_error_float):.12g}, "
        f"error magnitude={abs(observed_error_float):.12g})"
    )
    return {
        "detected": True,
        "reason": reason,
        "expected_error": expected_error_float,
        "expected_error_candidates": (expected_error_float, reverse_expected_error_float),
        "observed_error": observed_error_float,
        "tolerance": 0.0,
    }


def _evaluate_nominal_reference_error_consistency(param: Dict[str, Any]) -> Dict[str, Any]:
    """Validate an explicit Nominal/Reference/Error layout using its table convention.

    The parser records one convention for the complete source table.  A row
    that contradicts an established convention is a source-data FAIL; a table
    with mixed or insufficient evidence stays REVIEW rather than silently
    selecting a formula per row.
    """
    contract = _get_parameter_contract(param)
    row_shape = _coerce_text(contract.get("row_shape"))
    source_headers = contract.get("source_headers") if isinstance(contract, dict) else {}
    nominal_header = _coerce_text(source_headers.get("nominal_value")) if isinstance(source_headers, dict) else ""
    reference_header = _coerce_text(source_headers.get("reference_value")) if isinstance(source_headers, dict) else ""
    if nominal_header and reference_header and nominal_header == reference_header:
        return {"detected": False, "reason": ""}
    is_explicit_layout = row_shape in {"nominal_reference_error_u", "item_nominal_reference_error_u"}
    if not is_explicit_layout and not (
        isinstance(source_headers, dict)
        and all(_coerce_text(source_headers.get(field)) for field in ("nominal_value", "reference_value", "error_value"))
    ):
        return {"detected": False, "reason": ""}

    parser_meta = param.get("__parser_meta", {}) if isinstance(param, dict) else {}
    convention = _coerce_text(
        parser_meta.get("nominal_reference_error_convention")
        if isinstance(parser_meta, dict)
        else ""
    )
    if convention == "not_applicable_non_linear_unit":
        return {"detected": False, "reason": ""}

    nominal_value = contract_source_value(contract, "nominal_value")
    reference_value = contract_source_value(contract, "reference_value")
    error_value = contract_source_value(contract, "error_value")
    nominal_unit = extract_unit_token(nominal_value) if nominal_value else ""
    reference_unit = extract_unit_token(reference_value) if reference_value else ""
    error_unit = extract_unit_token(error_value) if error_value else ""
    if any(unit and unit.lower().startswith("db") for unit in (nominal_unit, reference_unit, error_unit)):
        return {"detected": False, "reason": ""}

    if convention in {
        "ambiguous_mixed_sign_conventions",
        "zero_error_or_insufficient_evidence",
        "insufficient_evidence",
    }:
        return {
            "detected": True,
            "severity": "REVIEW",
            "formula": convention,
            "reason": "同一参数表无法稳定识别标准值/误差的符号约定，需人工确认",
        }

    if not nominal_value or not reference_value or not error_value:
        return {"detected": False, "reason": ""}

    if (
        not nominal_unit
        or not reference_unit
        or not error_unit
        or any(unit.lower().startswith("db") for unit in (nominal_unit, reference_unit, error_unit))
        or unit_dimension(nominal_unit) == "unknown"
        or unit_dimension(nominal_unit) != unit_dimension(reference_unit)
        or unit_dimension(nominal_unit) != unit_dimension(error_unit)
    ):
        return {"detected": False, "reason": ""}

    nominal_num, _ = parse_value_with_unit(nominal_value, keep_sign=True)
    reference_num, _ = parse_value_with_unit(reference_value, keep_sign=True)
    error_num, _ = parse_value_with_unit(error_value, keep_sign=True)
    if nominal_num is None or reference_num is None or error_num is None:
        return {"detected": False, "reason": ""}

    if convention == "reference_plus_error_equals_nominal":
        expected_nominal = reference_num + error_num
        formula = convention
        formula_text = "标准值＋误差"
    else:
        # Backward compatibility for historical JSON without parser metadata.
        expected_nominal = reference_num - error_num
        formula = "reference_minus_error_equals_nominal"
        formula_text = "标准值−误差"
    tolerance = max(1e-12, max(abs(expected_nominal), abs(nominal_num), 1.0) * 1e-9)
    if math.isclose(expected_nominal, nominal_num, rel_tol=0.0, abs_tol=tolerance):
        return {
            "detected": False,
            "reason": "",
            "formula": formula,
        }

    return {
        "detected": True,
        "severity": "FAIL",
        "formula": formula,
        "reason": (
            f"证书数据不一致：{formula_text}应等于标称值，"
            f"但计算值为 {expected_nominal:.12g}，标称值为 {nominal_num:.12g}"
        ),
        "expected_nominal": expected_nominal,
        "observed_nominal": nominal_num,
        "tolerance": tolerance,
    }


def _evaluate_warmup_heading_nominal_frequency_consistency(
    param: Dict[str, Any],
    nominal_value: str,
) -> Dict[str, Any]:
    """Detect contradictory output frequencies in warm-up characteristic rows.

    A section heading such as ``开机特性(5 MHz)`` declares the output-frequency
    condition for its table.  If the table's nominal-frequency column instead
    says ``10 MHz``, neither field may silently override the other.  This is a
    source-document conflict, not a KB selection problem.
    """
    contract = _get_parameter_contract(param)
    subtype = _coerce_text(contract.get("semantic_subtype"))
    section = _coerce_text(
        param.get("项目名称")
        or param.get("测量值")
        or param.get("param_name")
    )
    if subtype != "warmup_characteristics" or not re.search(r"开机特性|warm\s*-?\s*up", section, re.I):
        return {"detected": False, "reason": ""}

    heading_match = re.search(
        r"(?:开机特性|warm\s*-?\s*up[^()（）]*)\s*[（(]\s*"
        r"([-+]?\d+(?:\.\d+)?)\s*(GHz|MHz|kHz|Hz)\s*[）)]",
        section,
        flags=re.I,
    )
    if not heading_match:
        return {"detected": False, "reason": ""}

    heading_frequency, _ = parse_value_with_unit(heading_match.group(0))
    nominal_frequency, _ = parse_value_with_unit(_coerce_text(nominal_value))
    if heading_frequency is None or nominal_frequency is None:
        return {"detected": False, "reason": ""}

    tolerance = max(abs(heading_frequency), abs(nominal_frequency), 1.0) * 1e-9
    if math.isclose(heading_frequency, nominal_frequency, rel_tol=0.0, abs_tol=tolerance):
        return {"detected": False, "reason": ""}

    return {
        "detected": True,
        "reason": (
            "parser/source anomaly: warm-up section heading declares "
            f"{heading_match.group(1)} {heading_match.group(2)}, but the nominal-frequency field is "
            f"{_coerce_text(nominal_value)}"
        ),
        "heading_frequency": heading_match.group(0),
        "nominal_frequency": _coerce_text(nominal_value),
    }


def _relative_frequency_cert_u_for_comparison(
    param: Dict[str, Any],
    selected_kb: KbCapability,
    cert_u: str,
    kb_u: str,
) -> str:
    """Give unitless frequency-standard U the same relative form as KB Urel.

    Frequency-standard certificates commonly print only a scientific-number
    coefficient under the ``U(k=2)`` column.  For the relative-frequency
    subtypes below, a same-basis KB ``Urel`` proves that this column is a
    dimensionless relative uncertainty, not an absolute uncertainty in the
    preceding error value's unit.
    """
    raw_cert_u = _coerce_text(cert_u)
    if not raw_cert_u or not re.search(r"\burel\b", _coerce_text(kb_u), re.I):
        return raw_cert_u
    capability_target = _coerce_text(getattr(selected_kb, "capability_target", ""))
    if capability_target not in {"reference_oscillator", "frequency_accuracy"}:
        return raw_cert_u

    subtype = _coerce_text(_get_parameter_contract(param).get("semantic_subtype"))
    relative_subtypes = {
        "timebase_accuracy",
        "carrier_frequency_error",
        "warmup_characteristics",
        "frequency_stability",
        "relative_frequency_deviation",
        "frequency_reproducibility",
        "daily_frequency_drift",
    }
    if subtype not in relative_subtypes:
        return raw_cert_u
    explicit_unit_pattern = (
        r"(?<![A-Za-z])(?:dBmV|dBm|dBc|GHz|MHz|kHz|Hz|"
        r"kV|mV|uV|μV|V|mA|uA|μA|A|ms|μs|us|ns|ps|s)\b"
    )
    if re.search(r"\burel\b|%|relative|相对", raw_cert_u, re.I) or re.search(explicit_unit_pattern, raw_cert_u, re.I):
        return raw_cert_u
    if not re.fullmatch(r"(?:U\s*(?:\(\s*k\s*=\s*2\s*\))?\s*=\s*)?[-+]?\d+(?:\.\d+)?(?:\s*[×xX*]\s*10\s*\^?\s*[-+]?\d+|[eE][-+]?\d+)?", raw_cert_u):
        return raw_cert_u
    return f"Urel={raw_cert_u}"


def _is_relative_uncertainty_text(value: str) -> bool:
    text = _coerce_text(value)
    return bool(re.search(r"(?:\burel\b|\brelative\b|相对|%)", text, re.IGNORECASE))


def _kb_uncertainty_is_relative(selected_kb: KbCapability, kb_u: str) -> bool:
    """Read the KB uncertainty kind from semantics, not just display text.

    A KB ``Urel=0.1%`` is intentionally rendered as ``0.1%`` in reports.
    The selected capability therefore remains the authoritative source for
    whether that percentage is a relative coefficient.
    """

    kind = _coerce_text(getattr(selected_kb, "uncertainty_kind", "")).strip().lower()
    return kind in {"urel", "relative"} or "urel" in _coerce_text(kb_u).lower()


def _kb_uncertainty_is_absolute_percentage(
    selected_kb: KbCapability,
    kb_u: str,
) -> bool:
    """Return whether a KB percentage is an absolute ``U``, not ``Urel``.

    Report formatting intentionally removes the leading ``U=``/``Urel=`` in
    some cells.  The selected KB capability therefore remains authoritative
    for distinguishing an absolute percentage-point uncertainty from a
    relative coefficient.
    """

    kind = _coerce_text(getattr(selected_kb, "uncertainty_kind", "")).strip().lower()
    return bool(
        "%" in _coerce_text(kb_u)
        and kind in {"u", "absolute"}
        and not _kb_uncertainty_is_relative(selected_kb, kb_u)
    )


def _duty_cycle_cert_u_is_absolute_percentage_points(
    *,
    semantic_target: str,
    cert_u: str,
    selected_kb: KbCapability,
    kb_u: str,
) -> bool:
    """Identify certificate ``U(%)`` versus KB relative ``Urel(%)``."""

    return bool(
        _coerce_text(semantic_target) == "duty_cycle"
        and "%" in _coerce_text(cert_u)
        and "urel" not in _coerce_text(cert_u).lower()
        and _kb_uncertainty_is_relative(selected_kb, kb_u)
    )


def _is_numeric_physical_value(value: str, expected_dimension: str = "") -> bool:
    """Return whether ``value`` can safely be used as a relative-U base.

    Relative CMC conversion must use a physical reference/nominal value.  A
    unitless scientific-number error (for example ``-2.26e-1``) is not a
    valid base for a frequency Urel, even though it is numerically parseable.
    """
    text = _coerce_text(value)
    if not text or _is_relative_uncertainty_text(text):
        return False
    parsed, _ = parse_value_with_unit(text)
    if parsed is None:
        return False
    unit = extract_unit_token(text)
    if not unit:
        return False
    if expected_dimension:
        return unit_dimension(unit) == expected_dimension
    return unit_dimension(unit) != "unknown"


def _is_numeric_dimensionless_value(value: str) -> bool:
    """Return whether ``value`` is a usable unitless ratio/scale value.

    Most relative-uncertainty conversions need a physical quantity with an
    explicit unit.  VSWR is the deliberate exception: it is a dimensionless
    ratio, so a certificate value such as ``1.18`` is still the valid base for
    converting a KB ``Urel`` into an absolute uncertainty.  Keep this helper
    separate from :func:`_is_numeric_physical_value` so zero-based quantities
    (for example DC offset) do not silently acquire a fabricated reference.
    """
    text = _coerce_text(value)
    if not text or _is_relative_uncertainty_text(text):
        return False
    # ``parse_value_with_unit`` intentionally extracts a numeric token from
    # larger text (which is useful for ranges and free-form certificate
    # fields).  That permissiveness is unsafe here: ``GALILEO-L5`` would be
    # parsed as the number 5 and incorrectly used as a VSWR reference.  A
    # dimensionless base must therefore be a complete numeric token.
    if not re.fullmatch(
        r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)"
        r"(?:\s*(?:[eE]\s*[-+]?\d+|[×xX*]\s*10\s*"
        r"(?:\^?\s*[-+]?\d+|[⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹]+)))?",
        text.strip(),
    ):
        return False
    parsed, _ = parse_value_with_unit(text)
    if parsed is None:
        return False
    return not extract_unit_token(text)


def _resolve_uncertainty_reference_value(
    *,
    param: Dict[str, Any],
    selected_kb: KbCapability,
    cert_u: str,
    kb_u: str,
    default_probe: str,
    reference_val: str,
    measure_val: str,
) -> Tuple[str, str]:
    """Resolve the base used when an absolute U is compared with KB Urel.

    The project rule is explicit: KB ``Urel`` is converted with the
    certificate's standard/reference/nominal value.  The measured error is
    never a legal fallback.  JJF 2197 keeps its approved set-value rule.
    """
    if not (_is_relative_uncertainty_text(cert_u) or _is_relative_uncertainty_text(kb_u)):
        return _coerce_text(default_probe), "测量值"
    contract = _get_parameter_contract(param)
    if _duty_cycle_cert_u_is_absolute_percentage_points(
        semantic_target=_coerce_text(contract.get("semantic_target")),
        cert_u=cert_u,
        selected_kb=selected_kb,
        kb_u=kb_u,
    ):
        # The function-generator adapter stores the certificate standard value
        # in measure_value.  Here plain U(%) is an absolute percentage-point
        # uncertainty, so only KB Urel is multiplied by that standard value.
        standard_value = contract_source_value(contract, "measure_value") or _coerce_text(default_probe)
        return standard_value, "标准值/参考值"
    if _is_relative_uncertainty_text(cert_u) and _is_relative_uncertainty_text(kb_u):
        # Both values are coefficients; validator compares them directly.
        return _coerce_text(default_probe), "测量值"

    capability_target = _coerce_text(getattr(selected_kb, "capability_target", ""))
    semantic_subtype = _coerce_text(contract.get("semantic_subtype"))
    selected_axis = _coerce_text(getattr(selected_kb, "condition_axis", ""))
    expected_dimension = "frequency" if capability_target in {
        "frequency_accuracy",
        "reference_oscillator",
    } else ""
    # VSWR is a ratio rather than a physical-unit quantity.  Its KB Urel is
    # nevertheless relative to the certificate's measured/reference value;
    # permit a unitless numeric base only for this explicitly dimensionless
    # capability target.  Do not broaden this exception to all unitless rows.
    allow_dimensionless_base = capability_target == "vswr_accuracy"

    # JJF 2197: Urel is explicitly relative to the same-row set value.
    if selected_axis == "relative_frequency_offset":
        set_value = contract_source_value(contract, "condition_value")
        # JJF 2197 的设定值本身可以是无量纲科学计数法（例如 1e-8），
        # 它是规程定义的相对频差基准，不要求带 Hz 等物理单位。这里仅
        # 检查能否解析为数值，不能套用“物理量基准”校验，否则会把已
        # 明确的同条件相对频差规则错误地降级为 REVIEW。
        set_numeric, _ = parse_value_with_unit(set_value)
        if set_numeric is not None:
            return set_value, "设定值"

    # Time-base accuracy is expressed in divisions on the certificate.  The
    # oscilloscope adapter converts the indicated value into physical time and
    # stores it as the uncertainty probe (for example 0.2 div * 100 ns/div =
    # 20 ns).  KB Urel must use that indicated-time value, not the 100 ns/div
    # scale stored in reference_value for CNAS range matching.
    if (
        semantic_subtype == "oscilloscope_timebase_scale"
        and _is_numeric_physical_value(default_probe, "time")
    ):
        return _coerce_text(default_probe), "指示值"

    # GJB 7691 vertical-scale rows include DC-offset tables whose reference
    # column is the offset set point (often 0 V), not the physical base of the
    # CNAS relative uncertainty.  The adapter's declared uncertainty probe is
    # the indicated/standard value and must take precedence here.
    if (
        semantic_subtype == "oscilloscope_vertical_scale"
        and _is_numeric_physical_value(default_probe, expected_dimension)
    ):
        return _coerce_text(default_probe), "测量值"

    candidates = (
        (contract_source_value(contract, "reference_value") or _coerce_text(reference_val), "标准值/参考值"),
        (contract_source_value(contract, "nominal_value"), "标称值"),
    )
    # A frequency-axis condition is a valid reference only after explicit
    # standard/nominal fields are exhausted.  It is not a generic fallback.
    condition_value = contract_source_value(contract, "condition_value")
    if expected_dimension and _coerce_text(condition_value):
        candidates += ((condition_value, "条件频率"),)

    for value, label in candidates:
        if (
            _is_numeric_physical_value(value, expected_dimension)
            or (allow_dimensionless_base and _is_numeric_dimensionless_value(value))
        ):
            return value, label

    # A measured physical quantity is the last permitted fallback.  Do not
    # use the error field: it is the quantity being compared, not its base.
    if (
        _is_numeric_physical_value(measure_val, expected_dimension)
        or (allow_dimensionless_base and _is_numeric_dimensionless_value(measure_val))
    ):
        return _coerce_text(measure_val), "测量值"
    return "", "标准值/参考值"


def _requires_sampling_time_specific_uncertainty_kb(
    *,
    param: Dict[str, Any],
    selected_kb: KbCapability,
    kb_source: Dict[str, Any],
    kb_u: str,
) -> bool:
    """Guard sampling-time rows whose CMC varies with sampling time.

    A broad CMC interval, without a sampling/gate-time condition in the KB,
    does not identify which endpoint applies to a particular certificate row.
    It is therefore evidence of KB coverage, but not enough evidence for a
    PASS or FAIL decision.
    """

    contract = _get_parameter_contract(param)
    subtype = _coerce_text(contract.get("semantic_subtype")) or _coerce_text(selected_kb.semantic_subtype)
    if subtype not in {"comparison_uncertainty", "frequency_stability"} or not re.search(
        r"[~～]", _coerce_text(kb_u)
    ):
        return False

    # Contract v2 normalizes table point values to ``item_label``; retain the
    # legacy point_value fallback for older cached JSON.
    point_header = _coerce_text(
        contract_source_header(contract, "item_label")
        or contract_source_header(contract, "point_value")
    ).lower()
    point_value = _coerce_text(contract.get("item_label") or contract.get("point_value"))
    has_sampling_point = bool(point_value) and any(
        token in point_header for token in ("取样", "sampling", "gate", "闸门")
    )
    if not has_sampling_point:
        return False

    kb_text = " ".join(
        _coerce_text(kb_source.get(key))
        for key in ("measure_range_text", "measure_range", "raw", "raw_block", "measured")
    ).lower()
    return not any(token in kb_text for token in ("取样", "sampling", "gate", "闸门"))


def _classify_error_comparison_applicability(error_value: Any) -> Dict[str, Any]:
    """Classify whether a row has a comparable certificate error."""
    text = _coerce_text(error_value).strip()
    normalized = re.sub(r"\s+", "", text).lower()
    if not normalized or normalized in {
        "n/a", "na", "none", "null", "无", "未提供", "-", "--", "/",
    }:
        return {
            "required": False,
            "mode": "not_applicable_missing_error",
            "reason": "证书未提供 error_value，本测量点不适用误差比较",
        }
    parsed, _ = parse_value_with_unit(text, keep_sign=True)
    if parsed is not None and float(parsed) == 0.0:
        return {
            "required": False,
            "mode": "not_applicable_zero_error",
            "reason": f"证书 error_value={text}，数值为0，本测量点不需要误差限比较",
        }
    return {
        "required": True,
        "mode": "certificate_error_limit",
        "reason": "证书存在非零误差，需要与证书允许误差比较",
    }


def _certificate_one_sided_limit_result(
    *,
    measure_value: str,
    limit_value: str,
) -> Optional[Dict[str, Any]]:
    """Evaluate an explicit one-sided certificate acceptance limit."""
    limit_text = _coerce_text(limit_value)
    if not limit_text or one_sided_mode(limit_text) not in {"upper", "lower"}:
        return None
    result = dict(verify_one_sided_limit(_coerce_text(measure_value), limit_text))
    result.update({
        "comparison_mode": "certificate_one_sided_acceptance",
        "calc_type": "error",
        "error_value": _coerce_text(measure_value),
        "limit_value": limit_text,
    })
    return result


def _capability_date_review(param: Dict[str, Any], source: Dict[str, Any]) -> str:
    """Reject a capability whose stated effective date is after calibration."""
    metadata = source.get("meta") or source.get("metadata") or {}
    metadata = metadata if isinstance(metadata, dict) else {}

    def parse_date(value: Any) -> Optional[date]:
        match = re.search(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})", _coerce_text(value))
        if not match:
            return None
        try:
            return date(*(int(part) for part in match.groups()))
        except ValueError:
            return None

    calibrated = parse_date(param.get("__calibration_date"))
    if not calibrated and metadata.get("source_type") == "cnas":
        return "证书校准日期缺失或无法解析，无法确认所选认可能力的适用时间"
    raw_effective = (source.get("生效日期") or source.get("effective_date")
                     or metadata.get("生效日期") or metadata.get("effective_date"))
    if calibrated and not raw_effective and metadata.get("source_type") == "cnas":
        try:
            from langchain_app.services.cnas_date_evidence import find_date_evidence

            evidence = find_date_evidence(metadata)
            raw_effective = evidence.get("生效日期")
            if evidence:
                source["__date_evidence"] = evidence
        except Exception:
            logging.getLogger(__name__).exception("Unable to recover CNAS capability effective date")
            raw_effective = None
    effective = parse_date(raw_effective)
    if calibrated and not effective and metadata.get("source_type") == "cnas":
        return f"无法确认能力条目在校准日期 {calibrated} 是否已生效，请核对认可范围"
    if calibrated and effective and effective > calibrated:
        return f"能力条目生效日期 {effective} 晚于校准日期 {calibrated}，需核对当日有效的认可范围"
    return ""


def _evaluate_selected_kb_results(
    *,
    selection_result: Any,
    selected_candidate: Optional[Any],
    selected_kb: KbCapability,
    param: Dict[str, Any],
    measure_val: str,
    reference_val: str,
    error_val: str,
    cert_u: str,
    rule_context: Optional[ParameterRuleContext] = None,
    cnas_effective_date_policy: str = "strict",
) -> Dict[str, Any]:
    kb_source = dict((selected_candidate.source if selected_candidate is not None else selected_kb.source) or {})
    kb_range = _coerce_text(kb_source.get("measure_range_text")) or "N/A"
    kb_error = _extract_kb_error_limit(
        kb_source,
        strict_keys_only=bool(selected_kb and selected_kb.capability_target == "reference_oscillator"),
    )
    kb_u = _format_uncertainty_text(kb_source.get("uncertainty"))
    kb_code = _coerce_text(kb_source.get("file_code"), "N/A") or "N/A"
    kb_measured = _format_kb_measured_display(
        kb_source.get("measured"),
        kb_range,
        selected_kb.capability_target if selected_kb else "",
    )
    explicit_limit_text = _extract_param_limit_value(param)
    display_limit = explicit_limit_text or "N/A"
    contract = _get_parameter_contract(param)
    explicit_limit = bool(
        contract_source_value(contract, "limit_value")
        or _coerce_text(_get_normalized_mapping(param).get("limit_value"))
    )
    if (
        selected_kb.capability_target == "reference_oscillator"
        and not explicit_limit
        and _is_plausible_reference_oscillator_frequency(display_limit)
    ):
        display_limit = "N/A"
    limit_for_check = explicit_limit_text
    range_probe_value = _resolve_range_probe_value(
        selected_kb,
        measure_val,
        error_val,
        param=param,
        reference_val=reference_val,
    )
    uncertainty_probe_value = _resolve_uncertainty_probe_value(
        param,
        measure_val,
        error_val,
        selected_kb=selected_kb,
        reference_val=reference_val,
    )
    kb_u = resolve_instrument_parameter_adapter(
        rule_context,
        _coerce_text(kb_source.get("file_code")),
    ).resolve_uncertainty(
        kb_source,
        uncertainty_probe_value,
        kb_u,
    )
    uncertainty_reference_value, uncertainty_reference_label = _resolve_uncertainty_reference_value(
        param=param,
        selected_kb=selected_kb,
        cert_u=cert_u,
        kb_u=kb_u,
        default_probe=uncertainty_probe_value,
        reference_val=reference_val,
        measure_val=measure_val,
    )
    uncertainty_gate = _resolve_uncertainty_comparability(
        selection_result,
        selected_kb,
        cert_u=cert_u,
        kb_u=kb_u,
        probe_value=uncertainty_probe_value,
    )
    # Contract-v2 extraction exposes the certificate's standard/reference
    # value as ``measure_val`` and its nominal set point as ``reference_val``.
    # The newer table-convention checker expects the opposite field roles and
    # would falsely reject established function/oscilloscope certificates.
    # Keep the historical consistency guard on the isolated specialized path;
    # all ordinary profiles retain the mainline convention checker.
    specialized_adapter = resolve_instrument_parameter_adapter(
        rule_context,
        _coerce_text(kb_source.get("file_code")),
    )
    source_nominal = contract_source_value(contract, "nominal_value")
    source_reference = contract_source_value(contract, "reference_value")
    if specialized_adapter.profile_id:
        # An instrument adapter can reconstruct a derived error or can map a
        # different condition/reference axis into the shared contract.  Apply
        # source arithmetic only to an explicit Nominal/Reference/Error table;
        # comparator results remain strict and unchanged.
        if source_nominal and source_reference:
            source_anomaly = _evaluate_reference_measure_error_consistency(
                source_nominal,
                source_reference,
                error_val,
            )
        else:
            source_anomaly = {"detected": False, "reason": ""}
    else:
        source_anomaly = _evaluate_nominal_reference_error_consistency(param)
        if not source_anomaly.get("detected"):
            # Only pass nominal_value separately when the table provides distinct
            # nominal and reference source columns; otherwise reference_val already
            # carries the nominal/set-point value and passing both would subtract
            # the same column from itself.
            nominal_header = contract_source_header(contract, "nominal_value")
            reference_header = contract_source_header(contract, "reference_value")
            has_distinct_nominal_and_reference = bool(
                source_nominal
                and source_reference
                and nominal_header != reference_header
            )
            consistency_reference = source_reference if has_distinct_nominal_and_reference else reference_val
            source_anomaly = _evaluate_reference_measure_error_consistency(
                consistency_reference,
                measure_val,
                error_val,
                nominal_value=source_nominal if has_distinct_nominal_and_reference else "",
            )
    if not source_anomaly.get("detected"):
        source_anomaly = _evaluate_warmup_heading_nominal_frequency_consistency(
            param,
            reference_val,
        )

    semantic_ambiguity, range_result = evaluate_range(
        RangeEvalContext(
            param=param,
            selected_kb=selected_kb,
            selected_candidate=selected_candidate,
            range_probe_value=range_probe_value,
            reference_val=reference_val,
            measure_val=measure_val,
            error_val=error_val,
            kb_measured=kb_measured,
            kb_range=kb_range,
            rule_context=rule_context,
        )
    )
    error_applicability = _classify_error_comparison_applicability(error_val)
    certificate_one_sided_result = (
        _certificate_one_sided_limit_result(
            measure_value=measure_val,
            limit_value=explicit_limit_text,
        )
        if error_applicability["mode"] == "not_applicable_missing_error"
        else None
    )
    if certificate_one_sided_result is not None:
        error_result = certificate_one_sided_result
        error_limit_source = "certificate_one_sided_limit"
        display_limit = explicit_limit_text or "N/A"
    elif (
        error_applicability["mode"] == "not_applicable_zero_error"
        and _coerce_text(explicit_limit_text).lower()
        not in {"", "n/a", "na", "none", "null", "无", "未提供", "-", "--", "/"}
    ):
        # Zero is still a measured error: compare it when a certificate limit exists.
        error_result = json.loads(verify_error_logic(error_val, explicit_limit_text, measure_val))
        error_limit_source = "certificate_error_limit"
    elif not error_applicability["required"]:
        error_result = {
            "status": "PASS",
            "reason": error_applicability["reason"],
            "comparison_mode": error_applicability["mode"],
            "calc_type": "error",
            "error_value": _coerce_text(error_val),
            "limit_value": "",
        }
        error_limit_source = "not_applicable"
    else:
        error_result = json.loads(verify_error_logic(error_val, limit_for_check, measure_val))
        error_limit_source = "certificate_error_limit" if explicit_limit_text else "missing_certificate_error_limit"
    error_result["comparison_target_source"] = error_limit_source
    error_result["certificate_error_value"] = _coerce_text(error_val) or "N/A"
    error_result["kb_error_limit"] = _coerce_text(kb_error) or "N/A"
    error_result["certificate_limit"] = explicit_limit_text or "N/A"
    if source_anomaly.get("severity") == "FAIL":
        error_result = {
            "status": "FAIL",
            "reason": source_anomaly["reason"],
            "calc_type": "source_consistency",
        }
    if _requires_sampling_time_specific_uncertainty_kb(
        param=param,
        selected_kb=selected_kb,
        kb_source=kb_source,
        kb_u=kb_u,
    ):
        u_result = {
            "status": "REVIEW",
            "reason": (
                "KB不确定度仅给出总区间，未给出与证书取样时间对应的能力值；"
                "无法确认当前点位适用的 CMC，不自动判定 PASS/FAIL"
            ),
            "comparison_mode": "sampling_time_kb_gap",
            "calc_type": "uncertainty",
        }
    elif uncertainty_gate.get("decision") == "review_skip":
        if (
            not source_anomaly.get("detected")
            and range_result.get("status") == "PASS"
            and error_result.get("status") == "PASS"
        ):
            u_result = {
                "status": "PASS",
                "reason": (
                    "period_accuracy fallback_cross_target accepted by policy; "
                    + _coerce_text(uncertainty_gate.get("reason"))
                    + ", so uncertainty comparison was skipped"
                ),
                "comparison_mode": "skip_compare_by_policy",
                "calc_type": "uncertainty",
            }
        else:
            u_result = {
                "status": "REVIEW",
                "reason": uncertainty_gate.get("reason"),
                "comparison_mode": "review_skip",
                "calc_type": "uncertainty",
            }
    elif uncertainty_gate.get("decision") == "skip_compare":
        u_result = {
            "status": "PASS",
            "reason": uncertainty_gate.get("reason"),
            "comparison_mode": "skip_compare",
            "calc_type": "uncertainty",
        }
    else:
        cert_u_for_comparison = _relative_frequency_cert_u_for_comparison(
            param,
            selected_kb,
            cert_u,
            kb_u,
        )
        mixed_relative_forms = _is_relative_uncertainty_text(cert_u_for_comparison) != _is_relative_uncertainty_text(kb_u)
        if mixed_relative_forms and not uncertainty_reference_value:
            u_result = {
                "status": "REVIEW",
                "reason": "KB Urel 与证书绝对不确定度无法按证书标准值/参考值/标称值换算，需人工核验",
                "comparison_mode": "relative_to_absolute_missing_reference",
                "calc_type": "uncertainty",
            }
        else:
            cert_target = _coerce_text(contract.get("semantic_target"))
            cert_percent_is_absolute_points = (
                _duty_cycle_cert_u_is_absolute_percentage_points(
                    semantic_target=cert_target,
                    cert_u=cert_u_for_comparison,
                    selected_kb=selected_kb,
                    kb_u=kb_u,
                )
                or bool(
                    cert_target == "overshoot"
                    and "%" in _coerce_text(cert_u_for_comparison)
                    and "urel" not in _coerce_text(cert_u_for_comparison).lower()
                )
            )
            kb_percent_is_absolute_points = bool(
                cert_target == "overshoot"
                and _kb_uncertainty_is_absolute_percentage(selected_kb, kb_u)
            )
            u_result = json.loads(
                verify_uncertainty_logic(
                    uncertainty_reference_value,
                    cert_u_for_comparison,
                    kb_u,
                    relative_reference_label=uncertainty_reference_label,
                    cert_percent_is_absolute_points=cert_percent_is_absolute_points,
                    kb_percent_is_absolute_points=kb_percent_is_absolute_points,
                )
            )

            # Printed certificate values may have been rounded.  When the
            # gap is smaller than half the last displayed decimal place,
            # the printed value alone cannot establish a CMC violation.
            printed = re.fullmatch(r"\s*(\d+\.\d+)\s*([^\d%]*)\s*", _coerce_text(cert_u))
            if printed and u_result.get("status") == "FAIL" and u_result.get("comparison_mode") == "normalized_abs":
                value = Decimal(printed.group(1))
                cert_compared = u_result.get("cert_u")
                kb_compared = u_result.get("kb_u")
                if value > 0 and isinstance(cert_compared, (int, float)) and isinstance(kb_compared, (int, float)):
                    half_place = Decimal(1).scaleb(value.as_tuple().exponent) / 2
                    uncertainty = abs(cert_compared) * float(half_place / value)
                    if 0 < kb_compared - cert_compared <= uncertainty:
                        u_result = {
                            **u_result,
                            "status": "REVIEW",
                            "reason": "证书不确定度低于 CMC，但差异处于证书显示末位的修约区间，需核对未修约数据和折算基准",
                            "comparison_mode": "rounding_ambiguity",
                        }

    normalized_date_policy = str(cnas_effective_date_policy or "strict").strip().lower()
    if normalized_date_policy not in {"strict", "warn_only"}:
        normalized_date_policy = "strict"
    date_review = _capability_date_review(param, kb_source)
    if date_review:
        if "晚于校准日期" in date_review:
            date_code = "CAPABILITY_EFFECTIVE_AFTER_CALIBRATION"
        elif "校准日期缺失" in date_review:
            date_code = "CALIBRATION_DATE_UNCONFIRMED"
        else:
            date_code = "CAPABILITY_DATE_UNCONFIRMED"
        # Honor warn_only policy when explicitly enabled (Option B), emitting a
        # traceable warning without blocking PASS when numeric checks succeed.
        if normalized_date_policy == "warn_only":
            capability_date_result = {
                "status": "WARN",
                "reason": f"[日期提示] {date_review}",
                "reason_code": date_code,
                "policy": "warn_only",
            }
        else:
            capability_date_result = {
                "status": "REVIEW",
                "reason": date_review,
                "reason_code": date_code,
                "policy": "strict",
            }
    else:
        capability_date_result = {
            "status": "PASS",
            "reason": "",
            "reason_code": "",
            "policy": normalized_date_policy,
        }

    return {
        "kb_source": kb_source,
        "kb_range": kb_range,
        "kb_error": kb_error,
        "kb_u": kb_u,
        "kb_code": kb_code,
        "kb_measured": kb_measured,
        "display_limit": display_limit,
        "limit_for_check": limit_for_check,
        "range_probe_value": range_probe_value,
        "uncertainty_probe_value": uncertainty_probe_value,
        "uncertainty_reference_value": uncertainty_reference_value,
        "uncertainty_reference_label": uncertainty_reference_label,
        "uncertainty_gate": uncertainty_gate,
        "source_anomaly": source_anomaly,
        "semantic_ambiguity": semantic_ambiguity,
        "range_result": range_result,
        "error_result": error_result,
        "u_result": u_result,
        "capability_date_result": capability_date_result,
    }


def _resolve_selected_kb_status(
    range_result: Dict[str, Any],
    error_result: Dict[str, Any],
    u_result: Dict[str, Any],
    source_anomaly: Dict[str, Any],
    semantic_ambiguity: Optional[Dict[str, Any]] = None,
    capability_date_result: Optional[Dict[str, Any]] = None,
) -> str:
    statuses = {
        range_result.get("status"),
        error_result.get("status"),
        u_result.get("status"),
    }
    if "FAIL" in statuses:
        return "FAIL"
    if "ERROR" in statuses:
        return "ERROR"
    if "REVIEW" in statuses:
        return "REVIEW"
    if dict(capability_date_result or {}).get("status") == "REVIEW":
        return "REVIEW"
    if source_anomaly.get("detected"):
        return "REVIEW"
    if dict(semantic_ambiguity or {}).get("detected"):
        return "REVIEW"
    return "PASS"


def _normalize_merge_token(value: Any) -> str:
    text = _coerce_text(value, "")
    if not text or text.upper() == "N/A":
        return ""
    parsed, unit = parse_value_with_unit(text, keep_sign=True)
    if parsed is not None:
        unit_text = _normalize_unit_text(unit) if unit else ""
        return f"{parsed:.12g}{unit_text}".lower()
    return re.sub(r"\s+", "", text).lower()


def _param_signature_payload(param: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(param, dict):
        return {}
    return {k: v for k, v in param.items() if not str(k).startswith("__")}


def _build_point_key(
    *,
    param: Dict[str, Any],
    param_name: str,
    match_value: str,
    point_value: str,
    measure_value: str,
) -> str:
    cert_index = param.get("__cert_index")
    if cert_index is not None:
        # The same source row can be displayed using different fields by
        # different basis adapters. Its identity must not depend on that text.
        return f"cert_row:{cert_index}"
    param_token = _normalize_merge_token(param_name) or "unknown"
    key_parts: List[str] = [param_token]

    match_token = _normalize_merge_token(match_value)
    point_token = _normalize_merge_token(point_value)
    measure_token = _normalize_merge_token(measure_value)

    if match_token:
        key_parts.append(f"match:{match_token}")
    else:
        if point_token:
            key_parts.append(f"point:{point_token}")
        if measure_token:
            key_parts.append(f"measure:{measure_token}")

    if len(key_parts) == 1:
        signature = hashlib.sha1(
            json.dumps(_param_signature_payload(param), ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()[:12]
        key_parts.append(f"raw:{signature}")

    return "|".join(key_parts)


def _normalize_record_anomaly_flags(flags: Sequence[str]) -> Tuple[str, ...]:
    normalized: List[str] = []
    for flag in flags:
        text = _coerce_text(flag)
        if text and text not in normalized:
            normalized.append(text)
    return tuple(normalized)


def _resolve_structured_review_reason_type(
    *,
    status: str,
    anomaly_flags: Sequence[str],
    reason: str,
) -> str:
    if _coerce_text(status).upper() != "REVIEW":
        return ""
    flags = set(_normalize_record_anomaly_flags(anomaly_flags))
    if "kb_missing" in flags:
        return "kb_coverage_gap"
    if "source_anomaly" in flags:
        return "source_field_gap"
    if "reference_probe_ambiguity" in flags:
        return "semantic_ambiguity"
    if "fallback_cross_target" in flags:
        return "semantic_ambiguity"
    return _classify_review_reason(reason)


def _build_evaluation_record(
    *,
    basis_code: str,
    batch_label: str,
    batch_index: int,
    row_index: int,
    cert_index: int,
    param_name: str,
    point_key: str,
    match_value: str,
    point_value: str,
    status: str,
    reason: str,
    semantic_target: str = "",
    semantic_subtype: str = "",
    axis_family: str = "",
    axis_value: str = "",
    selected_candidate_id: str = "",
    candidate_target: str = "",
    candidate_primary_quantity: str = "",
    selected_target_relation: str = "",
    range_result: Optional[Dict[str, Any]] = None,
    error_result: Optional[Dict[str, Any]] = None,
    u_result: Optional[Dict[str, Any]] = None,
    anomaly_flags: Sequence[str] = (),
    planner_summary: Optional[Dict[str, Any]] = None,
    semantic_auditor_summary: Optional[Dict[str, Any]] = None,
    display_fields: Optional[Dict[str, str]] = None,
    review_reason_type: str = "",
    review_reason_code: str = "",
    review_scope: str = "",
    evidence_location: str = "",
) -> EvaluationRecord:
    normalized_status = _coerce_text(status, "REVIEW") or "REVIEW"
    normalized_reason = _coerce_text(reason)
    normalized_flags = _normalize_record_anomaly_flags(anomaly_flags)
    resolved_review_reason_type = review_reason_type or _resolve_structured_review_reason_type(
        status=normalized_status,
        anomaly_flags=normalized_flags,
        reason=normalized_reason,
    )
    rendered_fields = dict(display_fields or {})
    rendered_fields["判定"] = normalized_status
    rendered_fields["说明"] = normalized_reason
    return EvaluationRecord(
        basis_code=basis_code,
        batch_label=batch_label,
        batch_index=batch_index,
        row_index=row_index,
        cert_index=cert_index,
        param_name=param_name,
        point_key=point_key,
        match_value=match_value,
        point_value=point_value,
        status=normalized_status,
        reason=normalized_reason,
        semantic_target=_coerce_text(semantic_target),
        semantic_subtype=_coerce_text(semantic_subtype),
        axis_family=_coerce_text(axis_family),
        axis_value=_coerce_text(axis_value),
        selected_candidate_id=_coerce_text(selected_candidate_id),
        candidate_target=_coerce_text(candidate_target),
        candidate_primary_quantity=_coerce_text(candidate_primary_quantity),
        selected_target_relation=_coerce_text(selected_target_relation),
        range_result=dict(range_result or {}),
        error_result=dict(error_result or {}),
        u_result=dict(u_result or {}),
        anomaly_flags=normalized_flags,
        review_reason_type=resolved_review_reason_type,
        planner_summary=dict(planner_summary or {}),
        semantic_auditor_summary=dict(semantic_auditor_summary or {}),
        display_fields=rendered_fields,
        review_reason_code=_coerce_text(review_reason_code),
        review_scope=_coerce_text(review_scope),
        evidence_location=_coerce_text(evidence_location),
    )


def _record_to_param_check_row(record: EvaluationRecord) -> ParamCheckRow:
    row_dict = dict(record.display_fields)
    return ParamCheckRow(
        basis_code=record.basis_code,
        batch_label=record.batch_label,
        batch_index=record.batch_index,
        row_index=record.row_index,
        cert_index=record.cert_index,
        param_name=record.param_name,
        point_key=record.point_key,
        match_value=record.match_value,
        point_value=record.point_value,
        status=record.status,
        reason=record.reason,
        kb_code=row_dict.get("KB编号", "无"),
        kb_item=row_dict.get("KB条目", "N/A"),
        range_text=row_dict.get("范围", "N/A"),
        cert_error=row_dict.get("证书误差", "N/A"),
        limit_text=row_dict.get("允许误差", "N/A"),
        cert_u=row_dict.get("证书U", "N/A"),
        kb_u=row_dict.get("KB_U", "N/A"),
        raw_row=row_dict,
        review_reason_type=record.review_reason_type,
        evaluation_record=record,
        review_reason_code=record.review_reason_code,
        review_scope=record.review_scope,
        evidence_location=record.evidence_location,
    )
