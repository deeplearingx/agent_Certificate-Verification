#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Frequency-counter-only certificate-to-CNAS matching adapters.

The adapter is enabled exclusively by the ``time_frequency.counter`` profile.
It fixes the field roles used by JJF 2196 frequency-meter / universal-counter
tables without changing the shared range, error, or uncertainty validators:

* internal oscillator relative deviation -> crystal-frequency metric at 10 MHz;
* input sensitivity -> sensitivity result with frequency as a condition axis;
* frequency measurement error -> reference frequency as range/CMC probe;
* period measurement error -> reference period as range/CMC probe.

No function in this module is invoked for another instrument profile.
"""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional

from .common import ParameterRuleContext
from .input_sensitivity_rules import _looks_like_garbled_text
from ..foundation.param_access import _get_parameter_contract


COUNTER_PROFILE_ID = "time_frequency.counter"
COUNTER_INPUT_SENSITIVITY_RULE_ID = (
    "time_frequency.counter.input_sensitivity_data_quality"
)

_NUMBER_PATTERN = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
_ENGINEERING_UNIT_SCALES = {
    "GHz": Decimal("1e9"),
    "MHz": Decimal("1e6"),
    "kHz": Decimal("1e3"),
    "Hz": Decimal("1"),
    "mHz": Decimal("1e-3"),
    "s": Decimal("1"),
    "ms": Decimal("1e-3"),
    "μs": Decimal("1e-6"),
    "µs": Decimal("1e-6"),
    "us": Decimal("1e-6"),
    "ns": Decimal("1e-9"),
    "ps": Decimal("1e-12"),
}


def is_counter_rule_context(rule_context: Optional[ParameterRuleContext]) -> bool:
    """Return true only for the universal/frequency-counter profile."""

    return bool(rule_context and COUNTER_PROFILE_ID in rule_context.profile_ids)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _key(value: Any) -> str:
    return re.sub(r"[\s_()（）/\\\-:：]+", "", _text(value).lower())


def _project_name(param: Mapping[str, Any]) -> str:
    return _text(param.get("param_name") or param.get("项目名称") or param.get("测量值"))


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
                token and (normalized == token if len(token) == 1 else token in normalized)
                for token in alias_keys
            ):
                value = _text(raw_value)
                if value:
                    return value
    return ""


def _detail_mapping(param: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    for detail_key in ("数据明细", "明细", "detail", "details", "测量明细"):
        detail = param.get(detail_key)
        if isinstance(detail, dict):
            return detail
    return param if isinstance(param, dict) else None


def _refresh_cached_field(
    param: Dict[str, Any],
    field_name: str,
    value: str,
) -> None:
    """Keep parser caches aligned with an evidence-backed row repair."""

    for cache_key in ("__normalized_fields", "__parameter_contract"):
        cache = param.get(cache_key)
        if isinstance(cache, dict):
            cache[field_name] = value


def _set_detail_value(
    param: Dict[str, Any],
    aliases: Iterable[str],
    value: str,
    *,
    excludes: Iterable[str] = (),
) -> bool:
    mapping = _detail_mapping(param)
    if mapping is None:
        return False
    alias_keys = tuple(_key(alias) for alias in aliases)
    exclude_keys = tuple(_key(alias) for alias in excludes)
    for raw_key in list(mapping):
        normalized = _key(raw_key)
        if exclude_keys and any(token and token in normalized for token in exclude_keys):
            continue
        if any(token and token in normalized for token in alias_keys):
            mapping[raw_key] = value
            return True
    return False


def _mark_deterministic_repair(param: Dict[str, Any], repair_name: str) -> None:
    parser_meta = param.get("__parser_meta")
    if not isinstance(parser_meta, dict):
        parser_meta = {}
        param["__parser_meta"] = parser_meta
    repairs = list(parser_meta.get("deterministic_repairs") or ())
    if repair_name not in repairs:
        repairs.append(repair_name)
    parser_meta["deterministic_repairs"] = tuple(repairs)


def _engineering_value(value: str) -> tuple[Optional[Decimal], Optional[Decimal]]:
    text = _text(value).replace("µ", "μ")
    number_match = _NUMBER_PATTERN.search(text)
    if number_match is None:
        return None, None
    unit = next(
        (
            token
            for token in ("GHz", "MHz", "kHz", "mHz", "Hz", "ms", "μs", "us", "ns", "ps", "s")
            if re.search(rf"(?<![A-Za-z]){re.escape(token)}(?![A-Za-z])", text)
        ),
        None,
    )
    if unit is None:
        return None, None
    scale_key = "μs" if unit == "us" else unit
    scale = _ENGINEERING_UNIT_SCALES.get(scale_key)
    if scale is None:
        return None, None
    try:
        number = Decimal(number_match.group(0))
    except InvalidOperation:
        return None, None
    return number * scale, scale


def _display_resolution(value: str) -> Optional[Decimal]:
    text = _text(value)
    number_match = _NUMBER_PATTERN.search(text)
    _, scale = _engineering_value(text)
    if number_match is None or scale is None:
        return None
    try:
        number = Decimal(number_match.group(0))
        return abs(Decimal(1).scaleb(number.as_tuple().exponent) * scale)
    except InvalidOperation:
        return None


def _derived_error_is_display_consistent(
    reference: str,
    indicated: str,
    error: str,
) -> bool:
    reference_value, _ = _engineering_value(reference)
    indicated_value, _ = _engineering_value(indicated)
    error_value, _ = _engineering_value(error)
    resolution = _display_resolution(error)
    if None in {reference_value, indicated_value, error_value, resolution}:
        return False
    assert reference_value is not None
    assert indicated_value is not None
    assert error_value is not None
    assert resolution is not None
    return (
        abs(abs(indicated_value - reference_value) - abs(error_value))
        <= resolution / Decimal(2)
    )


def _repair_missing_zero_in_indicated(
    reference: str,
    indicated: str,
    error: str,
) -> str:
    """Repair a unique one-zero OCR omission proven by the row arithmetic."""

    if _derived_error_is_display_consistent(reference, indicated, error):
        return indicated
    match = _NUMBER_PATTERN.search(_text(indicated))
    if match is None or "." not in match.group(0):
        return indicated
    token = match.group(0)
    decimal_index = token.index(".")
    candidates: Dict[Decimal, str] = {}
    for position in range(decimal_index + 1, len(token) + 1):
        candidate_token = token[:position] + "0" + token[position:]
        candidate_text = _text(indicated)[: match.start()] + candidate_token + _text(indicated)[match.end() :]
        candidate_value, _ = _engineering_value(candidate_text)
        original_value, _ = _engineering_value(indicated)
        if candidate_value is None or candidate_value == original_value:
            continue
        if _derived_error_is_display_consistent(reference, candidate_text, error):
            candidates[candidate_value] = candidate_text
    return next(iter(candidates.values())) if len(candidates) == 1 else indicated


def _uncertainty_with_source_kind(param: Mapping[str, Any], cert_u: str) -> str:
    if not cert_u or "rel" in cert_u.lower():
        return cert_u
    mapping = _detail_mapping(param)
    if mapping and any("urel" in _key(raw_key) for raw_key in mapping):
        return f"Urel={cert_u}"
    return cert_u


def repair_counter_parameter_sequence(params: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Repair MinerU artifacts only inside the counter-profile execution.

    Repairs are evidence-based: input-sensitivity channel groups restart when
    their frequency sweep restarts, and an indicated value is changed only
    when inserting exactly one missing zero uniquely reconciles the certificate
    Reference/Indicated/Error arithmetic.
    """

    repaired = [deepcopy(param) for param in params]

    sensitivity_rows = [
        param
        for param in repaired
        if "输入灵敏度" in _project_name(param)
        or "inputsensitivity" in _key(_project_name(param))
    ]
    current_channel = ""
    previous_frequency: Optional[Decimal] = None
    previous_result_unit = ""
    for param in sensitivity_rows:
        explicit_channel = _detail_value(param, ("通道", "channel"))
        frequency = _detail_value(param, ("频率", "frequency"))
        sensitivity = _detail_value(param, ("灵敏度", "sensitivity"))
        frequency_value, _ = _engineering_value(frequency)
        result_unit = next(
            (unit for unit in ("dBm", "mV", "V") if unit.lower() in sensitivity.lower()),
            "",
        )
        restart = bool(
            current_channel
            and (
                (
                    frequency_value is not None
                    and previous_frequency is not None
                    and frequency_value < previous_frequency
                )
                or (
                    result_unit
                    and previous_result_unit
                    and result_unit != previous_result_unit
                )
            )
        )
        if not current_channel or restart:
            current_channel = explicit_channel or current_channel
        if current_channel and explicit_channel != current_channel:
            if _set_detail_value(param, ("通道", "channel"), current_channel):
                _mark_deterministic_repair(param, "counter_sensitivity_channel_group")
        previous_frequency = frequency_value or previous_frequency
        previous_result_unit = result_unit or previous_result_unit

    accuracy_rows: List[Dict[str, Any]] = []
    indicated_repair_proposals: Dict[
        tuple[Any, ...],
        List[tuple[Dict[str, Any], str, str, Decimal]],
    ] = {}
    for param in repaired:
        title_key = _key(_project_name(param))
        if not any(
            marker in title_key
            for marker in ("频率测量误差", "frequencymeasurementerror", "周期测量误差", "periodmeasurementerror")
        ):
            continue
        accuracy_rows.append(param)
        reference = _detail_value(param, ("标准值", "参考值", "reference"))
        indicated = _detail_value(param, ("指示值", "示值", "indicated"))
        error = _detail_value(param, ("误差", "error"), excludes=("允许", "limit"))
        repaired_indicated = _repair_missing_zero_in_indicated(reference, indicated, error)
        repaired_value, _ = _engineering_value(repaired_indicated)
        if repaired_indicated != indicated and repaired_value is not None:
            cert_u = _detail_value(param, ("u(k=2)", "urel(k=2)", "不确定度", "urel", "u"))
            reference_value, _ = _engineering_value(reference)
            error_value, _ = _engineering_value(error)
            cert_u_value, _ = _engineering_value(cert_u)
            proposal_key = (
                _key(_project_name(param)),
                reference_value,
                error_value,
                cert_u_value,
            )
            indicated_repair_proposals.setdefault(proposal_key, []).append(
                (param, indicated, repaired_indicated, repaired_value)
            )

    # A single row is not enough evidence to rewrite certificate data.  Apply
    # the missing-zero repair only when at least two peer rows independently
    # produce the same unique arithmetic reconstruction.
    for proposals in indicated_repair_proposals.values():
        repaired_values = {proposal[3] for proposal in proposals}
        if len(proposals) < 2 or len(repaired_values) != 1:
            continue
        for param, _original, repaired_indicated, _value in proposals:
            if _set_detail_value(
                param, ("指示值", "示值", "indicated"), repaired_indicated
            ):
                _refresh_cached_field(param, "measure_value", repaired_indicated)
                _mark_deterministic_repair(param, "counter_indicated_missing_zero")

    # The same reference/error/U repeated across counter channels should carry
    # the same published limit.  Correct a lone factor-of-ten OCR omission by
    # choosing the stricter peer text; this affects only the counter profile.
    peer_groups: Dict[tuple[Any, ...], List[Dict[str, Any]]] = {}
    for param in accuracy_rows:
        reference = _detail_value(param, ("标准值", "参考值", "reference"))
        indicated = _detail_value(param, ("指示值", "示值", "indicated"))
        error = _detail_value(param, ("误差", "error"), excludes=("允许", "limit"))
        cert_u = _detail_value(param, ("u(k=2)", "urel(k=2)", "不确定度", "urel", "u"))
        reference_value, _ = _engineering_value(reference)
        indicated_value, _ = _engineering_value(indicated)
        error_value, _ = _engineering_value(error)
        cert_u_value, _ = _engineering_value(cert_u)
        key = (_key(_project_name(param)), reference_value, indicated_value, error_value, cert_u_value)
        peer_groups.setdefault(key, []).append(param)
    for peers in peer_groups.values():
        if len(peers) < 2:
            continue
        # Peer-limit repair is allowed only across distinct, explicit channels;
        # repeated/blank rows are not independent evidence.
        channels = [
            _key(_detail_value(param, ("通道", "channel")))
            for param in peers
        ]
        if any(not channel for channel in channels) or len(set(channels)) != len(channels):
            continue
        limits: List[tuple[Dict[str, Any], str, Decimal]] = []
        for param in peers:
            raw_limit = _detail_value(param, ("允许误差", "允许范围", "limit"))
            limit_value, _ = _engineering_value(raw_limit)
            if limit_value is not None:
                limits.append((param, raw_limit, abs(limit_value)))
        distinct = sorted({item[2] for item in limits})
        if len(distinct) != 2 or distinct[0] == 0 or distinct[1] != distinct[0] * Decimal(10):
            continue
        # The stricter peer must still contain the certificate error and the
        # published absolute U.  Otherwise the two limits may be genuinely
        # different and must remain untouched for REVIEW/normal evaluation.
        sample = peers[0]
        error_value, _ = _engineering_value(
            _detail_value(sample, ("误差", "error"), excludes=("允许", "limit"))
        )
        cert_u_value, _ = _engineering_value(
            _detail_value(sample, ("u(k=2)", "不确定度", "u"))
        )
        if error_value is None or abs(error_value) > distinct[0]:
            continue
        if cert_u_value is not None and abs(cert_u_value) > distinct[0]:
            continue
        strict_text = next(raw for _, raw, value in limits if value == distinct[0])
        for param, raw_limit, value in limits:
            if value == distinct[1] and _set_detail_value(
                param, ("允许误差", "允许范围", "limit"), strict_text
            ):
                _refresh_cached_field(param, "limit_value", strict_text)
                _mark_deterministic_repair(param, "counter_peer_limit_missing_zero")

    return repaired


def _apply_contract(
    param: Mapping[str, Any],
    *,
    semantic_target: str,
    semantic_subtype: str = "",
    unit_family: str,
    item_label: str = "",
    condition_axis: str = "",
    condition_value: str = "",
    reference_value: str = "",
    measure_value: str = "",
    error_value: str = "",
    limit_value: str = "",
    cert_u: str = "",
) -> Dict[str, Any]:
    adapted = deepcopy(dict(param))
    project_title = _project_name(param)
    adapted["param_name"] = project_title

    existing_contract = _get_parameter_contract(adapted)
    contract = deepcopy(existing_contract) if isinstance(existing_contract, dict) else {}
    contract.update(
        {
            "project_title": project_title,
            "semantic_target": semantic_target,
            "semantic_subtype": semantic_subtype,
            "unit_family": unit_family,
            "item_label": item_label,
            "condition_axis": condition_axis,
            "condition_value": condition_value,
            "reference_value": reference_value,
            "measure_value": measure_value,
            "error_value": error_value,
            "limit_value": limit_value,
            "cert_u": cert_u,
            "confidence": 0.99,
            "needs_disambiguation": False,
        }
    )
    adapted["__parameter_contract"] = contract

    normalized = adapted.get("__normalized_fields")
    normalized_copy = deepcopy(normalized) if isinstance(normalized, dict) else {}
    normalized_copy.update(
        {
            key: value
            for key, value in {
                "point_value": item_label,
                "condition_value": condition_value,
                "reference_value": reference_value,
                "measure_value": measure_value,
                "error_value": error_value,
                "limit_value": limit_value,
                "cert_u": cert_u,
            }.items()
            if value
        }
    )
    # An earlier generic parser may have put the sensitivity result into the
    # error column.  The counter adapter deliberately clears that stale role.
    if semantic_target == "input_sensitivity" or (
        semantic_target == "reference_oscillator"
        and semantic_subtype == "relative_frequency_deviation"
    ):
        normalized_copy.pop("error_value", None)
        normalized_copy.pop("limit_value", None)
    adapted["__normalized_fields"] = normalized_copy
    return adapted


def adapt_counter_parameter(param: Dict[str, Any]) -> Dict[str, Any]:
    """Apply frequency-counter-specific field roles to one certificate row."""

    title = _project_name(param)
    title_key = _key(title)
    channel = _detail_value(param, ("通道", "channel"))
    reference = _detail_value(param, ("标准值", "参考值", "reference"))
    indicated = _detail_value(param, ("指示值", "示值", "indicated"))
    error = _detail_value(param, ("误差", "error"), excludes=("允许", "limit"))
    limit_value = _detail_value(param, ("允许误差", "允许范围", "limit"))
    cert_u = _detail_value(param, ("u(k=2)", "urel(k=2)", "不确定度", "urel", "u"))

    if "相对频率偏差" in title or "relativefrequencydeviation" in title_key:
        output_frequency = _detail_value(
            param,
            ("输出频率", "内晶振输出频率", "晶振频率", "frequency"),
            excludes=("偏差", "deviation"),
        )
        relative_deviation = _detail_value(
            param,
            ("相对频率偏差", "relative frequency deviation"),
        ) or error
        relative_cert_u = _uncertainty_with_source_kind(param, cert_u)
        return _apply_contract(
            param,
            semantic_target="reference_oscillator",
            semantic_subtype="relative_frequency_deviation",
            unit_family="frequency",
            item_label=channel,
            condition_axis="carrier_frequency",
            condition_value=output_frequency,
            measure_value=relative_deviation,
            cert_u=relative_cert_u,
        )

    if any(
        token in title
        for token in (
            "输入灵敏度",
            "频率测量范围及灵敏度",
            "周期测量范围及灵敏度",
            "频率测量范围及输入灵敏度",
            "周期测量范围及输入灵敏度",
        )
    ) or any(
        token in title_key
        for token in (
            "inputsensitivity",
            "frequencymeasurementandsensitivity",
            "frequencymeasurementrangeandsensitivity",
            "frequencymeasurementrangeandinputsensitivity",
            "periodmeasurementandsensitivity",
            "periodmeasurementrangeandsensitivity",
            "periodmeasurementrangeandinputsensitivity",
        )
    ):
        is_period_sensitivity = "周期" in title or "period" in title_key
        condition_value = (
            _detail_value(param, ("周期", "period", "频率", "frequency"))
            if is_period_sensitivity
            else _detail_value(param, ("频率", "frequency", "周期", "period"))
        )
        sensitivity = _detail_value(param, ("灵敏度", "sensitivity"))
        return _apply_contract(
            param,
            semantic_target="input_sensitivity",
            semantic_subtype="counter_input_sensitivity",
            unit_family="voltage_power",
            item_label=channel,
            condition_axis="period_band" if is_period_sensitivity else "carrier_frequency",
            condition_value=condition_value,
            measure_value=sensitivity,
            cert_u=cert_u,
        )

    if "频率测量误差" in title or "frequencymeasurementerror" in title_key:
        return _apply_contract(
            param,
            semantic_target="frequency_accuracy",
            semantic_subtype="counter_frequency_measurement",
            unit_family="frequency",
            item_label=channel,
            condition_axis="frequency_band",
            condition_value=reference,
            reference_value=reference,
            measure_value=indicated,
            error_value=error,
            limit_value=limit_value,
            cert_u=cert_u,
        )

    if "周期测量误差" in title or "periodmeasurementerror" in title_key:
        return _apply_contract(
            param,
            semantic_target="period_accuracy",
            semantic_subtype="counter_period_measurement",
            unit_family="time",
            item_label=channel,
            condition_axis="period_band",
            condition_value=reference,
            reference_value=reference,
            measure_value=indicated,
            error_value=error,
            limit_value=limit_value,
            cert_u=cert_u,
        )

    return dict(param)


def counter_candidate_is_compatible(param: Mapping[str, Any], selected_kb: Any) -> bool:
    """Reject cross-quantity fallbacks for adapted counter rows."""

    if selected_kb is None:
        return True
    contract = _get_parameter_contract(dict(param))
    target = _text(contract.get("semantic_target"))
    candidate_target = _text(getattr(selected_kb, "capability_target", ""))
    candidate_primary_quantity = _text(
        getattr(selected_kb, "primary_quantity", "")
    ).lower()
    candidate_result_quantity = _text(
        getattr(selected_kb, "result_quantity", "")
    ).lower()
    candidate_semantic_subtype = _text(
        getattr(selected_kb, "semantic_subtype", "")
    ).lower()
    candidate_text = " ".join(
        _text(value).lower()
        for value in (
            getattr(selected_kb, "measured", ""),
            candidate_semantic_subtype,
            (getattr(selected_kb, "source", {}) or {}).get("measure_range_text", ""),
        )
        if _text(value)
    )

    if target == "reference_oscillator":
        return candidate_target == "reference_oscillator" and (
            candidate_primary_quantity == "relative_frequency"
            or candidate_result_quantity == "relative_frequency"
            or "relative_frequency_deviation" in candidate_text
            or "相对频率偏差" in candidate_text
            or "relative frequency deviation" in candidate_text
        )
    if target == "input_sensitivity":
        return candidate_target == "input_sensitivity"
    if target == "frequency_accuracy":
        return candidate_target == "frequency_accuracy" and "晶振" not in candidate_text
    if target == "period_accuracy":
        return candidate_target == "period_accuracy" and not any(
            token in candidate_text for token in ("时间间隔", "time interval")
        )
    return True


def resolve_counter_direct_decision(param: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """Return the counter-only data-quality decision for input sensitivity.

    JJF 2196 certificate rows named ``输入灵敏度检查`` are result records,
    not CNAS range/error/uncertainty comparison points.  For this exact
    counter subtype, channel, test frequency and sensitivity are mandatory.
    Readable complete data passes directly; missing or garbled evidence fails
    the data-quality check.  The profile adapter calls this hook before KB
    selection, so no ordinary frequency capability can be selected by mistake.
    """

    contract = _get_parameter_contract(dict(param))
    if (
        _text(contract.get("semantic_target")) != "input_sensitivity"
        or _text(contract.get("semantic_subtype")) != "counter_input_sensitivity"
    ):
        return None

    project_name = _project_name(param)
    condition_axis = _text(contract.get("condition_axis"))
    condition_label = "周期" if condition_axis == "period_band" else "频率"
    details_map = param.get("数据明细") if isinstance(param.get("数据明细"), Mapping) else {}
    has_channel_col = any(
        "通道" in str(k) or "channel" in str(k).lower()
        for k in details_map.keys()
    )
    channel_required = (
        has_channel_col
        or "输入灵敏度" in project_name
        or "inputsensitivity" in _key(project_name)
    )
    required_fields: Dict[str, str] = {
        "核验点名称": project_name,
    }
    if channel_required:
        required_fields["通道"] = _text(contract.get("item_label"))
    required_fields[condition_label] = _text(contract.get("condition_value"))
    required_fields["灵敏度"] = _text(contract.get("measure_value"))
    missing_fields = [
        name
        for name, value in required_fields.items()
        if not value or value.strip().lower() in {"n/a", "na", "none", "null", "-"}
    ]
    garbled_fields = [
        name
        for name, value in required_fields.items()
        if value and name not in missing_fields and _looks_like_garbled_text(value)
    ]

    if missing_fields or garbled_fields:
        details: List[str] = []
        if missing_fields:
            details.append(f"缺失字段：{', '.join(missing_fields)}")
        if garbled_fields:
            details.append(f"疑似乱码字段：{', '.join(garbled_fields)}")
        return {
            "status": "FAIL",
            "reason": (
                "输入灵敏度数据质量检查FAIL（"
                + "；".join(details)
                + "）；按频率计/计数器专属规则跳过范围、误差和不确定度比较。"
            ),
            "rule_id": COUNTER_INPUT_SENSITIVITY_RULE_ID,
            "comparison_skipped": ["range", "error", "uncertainty"],
            "anomaly_flags": [
                *("input_sensitivity_missing" for _ in missing_fields[:1]),
                *("input_sensitivity_garbled" for _ in garbled_fields[:1]),
            ],
            "checked_fields": required_fields,
        }

    if channel_required and condition_label == "频率":
        pass_fields_desc = "核验点名称、通道、频率和灵敏度"
    else:
        pass_fields_desc = "、".join(required_fields.keys())
    return {
        "status": "PASS",
        "reason": (
            f"输入灵敏度数据质量检查PASS：{pass_fields_desc}数据均完整，"
            "且未检测到乱码；按频率计/计数器专属规则直接PASS，不执行范围、误差和不确定度比较。"
        ),
        "rule_id": COUNTER_INPUT_SENSITIVITY_RULE_ID,
        "comparison_skipped": ["range", "error", "uncertainty"],
        "anomaly_flags": [],
        "checked_fields": required_fields,
    }


def resolve_counter_uncovered_review_reason(param: Mapping[str, Any]) -> str:
    """Return a precise KB-gap explanation for known counter-only items."""

    contract = _get_parameter_contract(dict(param))
    if _text(contract.get("semantic_target")) == "input_sensitivity":
        return (
            "CNAS能力中未找到输入灵敏度条目；证书频率仅为测试条件，"
            "不能降级匹配普通‘频率’能力，需人工复核"
        )
    return ""


def resolve_counter_report_match_value(param: Mapping[str, Any], fallback: str = "") -> str:
    """Display the same counter probe that was used for CNAS range/CMC checks."""

    contract = _get_parameter_contract(dict(param))
    target = _text(contract.get("semantic_target"))
    if target in {"frequency_accuracy", "period_accuracy"}:
        return _text(contract.get("reference_value")) or fallback
    if target == "reference_oscillator":
        return _text(contract.get("condition_value")) or fallback
    if target == "input_sensitivity":
        return _text(contract.get("measure_value")) or fallback
    return fallback
