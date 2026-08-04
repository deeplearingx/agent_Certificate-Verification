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
import re
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..foundation.text_utils import coerce_text as _coerce_text
from ..foundation.param_types import EvaluationRecord, ParamCheckRow
from ..foundation.param_access import (
    _get_parameter_contract,
    _get_normalized_mapping,
    _get_detail_mapping,
)
from ..foundation.contracts import contract_source_value, subtype_bool_option
from ..parsing.parser_core import (
    EXACT_UNIT_MULTIPLIERS,
    extract_unit_token,
    parse_value_with_unit,
    _normalize_unit_text,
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
from .one_sided import (
    one_sided_mode,
    verify_one_sided_limit,
)
from ..rule_sets.semantic_rules import RangeEvalContext, evaluate_range
from ..rule_sets import ParameterRuleContext
from ..rule_sets.oscilloscope_matching import resolve_oscilloscope_formula_uncertainty
from ..knowledge.semantic import KbCapability
from ..reporting.report_render import _classify_review_reason


_DECIMAL_NUMBER_PATTERN = re.compile(
    r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
)


def _parse_linear_value_as_decimal(value: str) -> Optional[Decimal]:
    """Parse a linear engineering value without passing through ``float``.

    Source-consistency checking is intentionally exact.  Converting a value
    such as ``2.000002 kHz`` to a binary float before subtraction can produce
    ``0.001999999999...`` instead of the exact decimal result ``0.002 Hz``.
    Parse the original numeric token and apply the unit scale as Decimals so
    exact comparison does not require (or accidentally introduce) tolerance.
    """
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
        scale = Decimal(str(multiplier))
    except Exception:
        return None
    return number * scale


def _display_resolution_as_decimal(value: str) -> Optional[Decimal]:
    """Return one displayed least-significant digit in normalized units.

    This is used only by the redundant source-consistency guard.  It is never
    used by range, error-limit, or uncertainty compliance comparisons.
    """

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
        quantum = Decimal(1).scaleb(number.as_tuple().exponent)
        return abs(quantum * Decimal(str(multiplier)))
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

    reference_decimal = _parse_linear_value_as_decimal(reference_text)
    comparison_decimal = _parse_linear_value_as_decimal(comparison_text)
    observed_decimal = _parse_linear_value_as_decimal(error_text)
    if (
        reference_decimal is None
        or comparison_decimal is None
        or observed_decimal is None
    ):
        return {"detected": False, "reason": ""}

    # Certificates use both nominal-reference and reference-nominal sign
    # conventions. Source consistency therefore checks the difference
    # magnitude; compliance is still decided separately against the limit.
    expected_decimal = comparison_decimal - reference_decimal
    expected_candidates_decimal = (expected_decimal, -expected_decimal)
    if observed_decimal in expected_candidates_decimal:
        return {"detected": False, "reason": ""}

    # The printed Error column may legitimately have fewer digits than the
    # Reference/Indicated columns.  Reconcile only values covered by that
    # explicit display resolution.  A dropped OCR digit remains far outside
    # this interval and is still reported as a source anomaly.  This does not
    # relax the exact error-vs-limit or certificate-U-vs-KB-U comparisons.
    display_resolution = _display_resolution_as_decimal(error_text)
    magnitude_delta = abs(abs(expected_decimal) - abs(observed_decimal))
    if (
        display_resolution is not None
        and magnitude_delta <= display_resolution / Decimal(2)
    ):
        return {
            "detected": False,
            "reason": "",
            "display_rounding_consistent": True,
            "display_resolution": float(display_resolution),
        }

    expected_error = float(expected_decimal)
    expected_candidates = tuple(float(value) for value in expected_candidates_decimal)
    observed_error = float(observed_decimal)
    comparison_label = "nominal-reference" if nominal_text else "measure-reference"
    reason = (
        "parser/source anomaly: normalized reference/measure/error are inconsistent "
        f"({comparison_label} magnitude={abs(expected_error):.12g}, "
        f"error magnitude={abs(observed_error):.12g})"
    )
    return {
        "detected": True,
        "reason": reason,
        "expected_error": expected_error,
        "expected_error_candidates": expected_candidates,
        "observed_error": observed_error,
        "tolerance": 0.0,
    }


def _classify_error_comparison_applicability(error_value: Any) -> Dict[str, Any]:
    """Decide whether a certificate row actually requires an error comparison.

    Some certificate tables do not publish an error column at all, while
    others publish a derived error column whose every value is exactly zero.
    In both cases the error comparator is not applicable to that measurement
    point.  A non-zero or unparseable non-empty value still requires the
    certificate's own allowed-error field.
    """
    text = _coerce_text(error_value).strip()
    normalized = re.sub(r"\s+", "", text).lower()
    if not normalized or normalized in {
        "n/a",
        "na",
        "none",
        "null",
        "无",
        "未提供",
        "-",
        "--",
        "/",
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
            "reason": (
                f"证书 error_value={text}，数值为0，"
                "本测量点不需要误差限比较"
            ),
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
    """Evaluate an explicit one-sided certificate limit without instrument routing.

    Instrument profiles may identify fields, but they must not decide the final
    PASS/FAIL/REVIEW status.  Therefore any certificate type can use an explicit
    upper or lower acceptance limit.
    """
    limit_text = _coerce_text(limit_value)
    if not limit_text:
        return None

    actual_mode = one_sided_mode(limit_text)
    if actual_mode not in {"upper", "lower"}:
        return None

    result = dict(
        verify_one_sided_limit(
            _coerce_text(measure_value),
            limit_text,
        )
    )
    result.update(
        {
            "comparison_mode": "certificate_one_sided_acceptance",
            "calc_type": "error",
            # The report error-stage renderer uses these generic names to
            # display the compared value and target.  Here the compared value
            # is the certificate measurement, not a derived error.
            "error_value": _coerce_text(measure_value),
            "limit_value": limit_text,
        }
    )
    return result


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
) -> Dict[str, Any]:
    kb_source = selected_candidate.source if selected_candidate is not None else (selected_kb.source or {})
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
    kb_error_text = _coerce_text(kb_error)
    # Error compliance is a certificate-internal consistency check:
    # certificate error_value vs the certificate's own allowed error/limit.
    # CNAS capability rows generally do not publish an error_limit, so any
    # similarly named KB field is retained only for audit and is not used here.
    limit_for_check = explicit_limit_text
    error_limit_source = (
        "certificate_error_limit"
        if explicit_limit_text
        else "missing_certificate_error_limit"
    )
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
    kb_u = resolve_oscilloscope_formula_uncertainty(
        kb_source,
        uncertainty_probe_value,
        kb_u,
    )
    uncertainty_gate = _resolve_uncertainty_comparability(
        selection_result,
        selected_kb,
        cert_u=cert_u,
        kb_u=kb_u,
        probe_value=uncertainty_probe_value,
    )
    source_anomaly = _evaluate_reference_measure_error_consistency(
        reference_val,
        measure_val,
        error_val,
        nominal_value=contract_source_value(contract, "nominal_value"),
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
    certificate_limit_optional = bool(
        not explicit_limit_text
        and subtype_bool_option(
            selected_kb.capability_target,
            _coerce_text(selected_kb.semantic_subtype),
            "certificate_limit_optional",
            False,
        )
    )
    certificate_one_sided_result = (
        _certificate_one_sided_limit_result(
            measure_value=measure_val,
            # This is a separate certificate-conformity check, not a KB
            # error-limit comparison.  It applies only when the certificate
            # has no error field; a present error (including numeric zero)
            # follows the universal error-applicability rule below.
            limit_value=explicit_limit_text,
        )
        if error_applicability["mode"] == "not_applicable_missing_error"
        else None
    )
    if certificate_limit_optional:
        error_result = {
            "status": "PASS",
            "reason": "该示波器校准信号子项未规定证书允许误差，误差限比较不适用",
            "comparison_mode": "certificate_limit_not_applicable",
            "calc_type": "error",
            "error_value": _coerce_text(error_val),
            "limit_value": "",
        }
        error_limit_source = "not_applicable_by_instrument_subtype"
    elif certificate_one_sided_result is not None:
        error_result = certificate_one_sided_result
        error_limit_source = "certificate_one_sided_limit"
        display_limit = explicit_limit_text or "N/A"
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
        if (
            _coerce_text(error_result.get("status")).upper() == "PASS"
            and "skip" in _coerce_text(error_result.get("reason")).lower()
        ):
            error_result = {
                "status": "REVIEW",
                "reason": (
                    "证书 error_value 或可比较的误差限缺失，"
                    "无法完成误差比较"
                ),
                "comparison_mode": "missing_error_comparison",
                "calc_type": "error",
                "error_value": _coerce_text(error_val),
                "limit_value": _coerce_text(limit_for_check),
            }
    error_result["comparison_target_source"] = error_limit_source
    error_result["certificate_error_value"] = _coerce_text(error_val) or "N/A"
    error_result["kb_error_limit"] = kb_error_text or "N/A"
    error_result["certificate_limit"] = explicit_limit_text or "N/A"
    if uncertainty_gate.get("decision") == "review_skip":
        u_result = {
            "status": "REVIEW",
            "reason": uncertainty_gate.get("reason"),
            "comparison_mode": "review_skip",
            "calc_type": "uncertainty",
        }
    elif uncertainty_gate.get("decision") == "skip_compare":
        u_result = {
            "status": "REVIEW",
            "reason": uncertainty_gate.get("reason"),
            "comparison_mode": "review_skip",
            "calc_type": "uncertainty",
        }
    else:
        u_result = json.loads(verify_uncertainty_logic(uncertainty_probe_value, cert_u, kb_u))
        if (
            _coerce_text(u_result.get("status")).upper() == "PASS"
            and "skip" in _coerce_text(u_result.get("reason")).lower()
        ):
            u_result = {
                "status": "REVIEW",
                "reason": "证书测量值、证书U或KB_U缺失，无法完成不确定度比较",
                "comparison_mode": "missing_uncertainty_comparison",
                "calc_type": "uncertainty",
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
        "uncertainty_gate": uncertainty_gate,
        "error_applicability": error_applicability,
        "source_anomaly": source_anomaly,
        "semantic_ambiguity": semantic_ambiguity,
        "range_result": range_result,
        "error_result": error_result,
        "u_result": u_result,
    }


def _resolve_selected_kb_status(
    range_result: Dict[str, Any],
    error_result: Dict[str, Any],
    u_result: Dict[str, Any],
    source_anomaly: Dict[str, Any],
    semantic_ambiguity: Optional[Dict[str, Any]] = None,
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

    cert_index = param.get("__cert_index")
    if cert_index is not None:
        key_parts.append(f"idx:{cert_index}")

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
    )
