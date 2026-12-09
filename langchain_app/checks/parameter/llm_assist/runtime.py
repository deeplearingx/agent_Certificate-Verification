#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM 辅助运行时（planner / semantic-auditor 调度）。

从 parameter.py 抽出（Phase 14），行为等价的 verbatim 迁移。
属"可选、可替换"的 L6 层：依赖底层解析/语义/选择/评估能力，
绝不反向 import parameter.py。
"""

import json
import re
import time
import hashlib
import logging
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from langchain_app.utils import AppConfig
from langchain_app.core import LLMClient

from ..foundation.text_utils import coerce_text as _coerce_text
from ..foundation.param_access import (
    _normalize_key_for_match,
    _get_detail_mapping,
    _get_normalized_mapping,
    _get_parameter_contract,
    _get_parser_meta,
)
from ..foundation.contracts import normalize_parameter_contract
from ..parsing.param_fields import (
    _extract_param_measure_value,
    _extract_param_reference_value,
    _extract_param_error_value,
    _extract_param_point_value,
    _extract_param_limit_value,
    _extract_param_cert_u,
)
from ..parsing.parser_core import (
    parse_value_with_unit,
    extract_basis_code,
    norm_code,
)
from ..knowledge.semantic import (
    KbCapability,
    select_basis_with_audit,
    _extract_frequency_hz_from_text,
)
from ..judgment.probe_resolution import _is_plain_hz_error
from ..reporting.report_render import _format_explanation_block
from ..knowledge.rules import SEMANTIC_TARGET_WHITELIST
from .planner import (
    PlannerRequestResult,
    SemanticAuditorRequestResult,
    assess_replay_improvement,
    build_candidate_summaries,
    build_raw_field_summary,
    live_mode_allows_takeover,
    model_dump_compat,
    parameter_semantic_auditor_candidate_limit,
    parameter_semantic_auditor_confidence_threshold,
    parameter_semantic_auditor_mode,
    planner_candidate_limit,
    planner_mode,
    request_planner_decision,
    request_semantic_auditor_decision,
    should_trigger_planner,
    validate_planner_decision,
    validate_semantic_auditor_decision,
)
from ..foundation.param_types import (
    LLMAuditorBudget,
    PlannerExecutionResult,
    SemanticAuditorExecutionResult,
)

from .trigger_policy import (
    SignalContext,
    detect_signals,
    evaluate_auditor_trigger,
    REPLAYABLE_SIGNALS,
)

logger = logging.getLogger(__name__)


def _normalized_fields_for_llm(param: Dict[str, Any]) -> Dict[str, str]:
    normalized = {}
    contract = _get_parameter_contract(param)
    for key, value in contract.items():
        if key in {"schema_version", "source_headers", "needs_disambiguation"}:
            continue
        text = _coerce_text(value)
        if text:
            normalized[key] = text
    for key, value in _get_normalized_mapping(param).items():
        text = _coerce_text(value)
        if text:
            normalized[key] = text

    extracted_fields = {
        "measure_value": _extract_param_measure_value(param),
        "reference_value": _extract_param_reference_value(param),
        "error_value": _extract_param_error_value(param),
        "point_value": _extract_param_point_value(param),
        "limit_value": _extract_param_limit_value(param),
        "cert_u": _extract_param_cert_u(param),
    }
    for key, value in extracted_fields.items():
        text = _coerce_text(value)
        if text:
            normalized[key] = text
    return normalized


def _planner_raw_field_source(param: Dict[str, Any]) -> Dict[str, Any]:
    source = _get_detail_mapping(param)
    if source:
        return source
    if not isinstance(param, dict):
        return {}
    return {
        key: value
        for key, value in param.items()
        if not str(key).startswith("__") and not isinstance(value, (dict, list, tuple))
    }


def _planner_trace_output_path(json_file: str, cfg: AppConfig) -> Path:
    return cfg.final_reports_dir / "_planner_traces" / f"Report_{Path(json_file).stem}.json"


def _write_planner_trace_sidecar(
    *,
    json_file: str,
    cfg: AppConfig,
    traces: List[Dict[str, Any]],
) -> Optional[Path]:
    if not traces:
        return None

    output_path = _planner_trace_output_path(json_file, cfg)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "json_file": json_file,
        "planner_mode": planner_mode(cfg),
        "trace_count": len(traces),
        "traces": traces,
    }
    # Planner traces can contain provenance paths supplied by the runtime.
    # Preserve them as text instead of dropping the entire audit sidecar.
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    return output_path


def _build_planner_trace_id(
    *,
    criterion: str,
    batch_index: int,
    cert_index: int,
    param_name: str,
) -> str:
    raw = "|".join(
        [
            _coerce_text(extract_basis_code(criterion) or criterion or "N/A"),
            str(batch_index),
            str(cert_index),
            _coerce_text(param_name) or "unknown",
        ]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _merge_condition_text(existing: str, planner_condition_text: str) -> str:
    parts: List[str] = []
    seen = set()
    for raw in (existing, planner_condition_text):
        for piece in _coerce_text(raw).split(";"):
            text = _coerce_text(piece)
            if not text:
                continue
            norm = _normalize_key_for_match(text)
            if norm in seen:
                continue
            seen.add(norm)
            parts.append(text)
    return "; ".join(parts)


def _validate_planner_bound_value(target: str, value: str) -> bool:
    text = _coerce_text(value)
    if not text:
        return False
    if target in {"point_value", "condition_value", "signal_condition", "modulation_condition"}:
        return True
    if target == "frequency_condition":
        return _extract_frequency_hz_from_text(text) is not None
    parsed, _ = parse_value_with_unit(text, keep_sign=True)
    if parsed is not None:
        return True
    return _extract_frequency_hz_from_text(text) is not None


def _is_missing_like_planner_binding_value(value: Any) -> bool:
    text = _coerce_text(value).strip()
    if not text:
        return True
    normalized = re.sub(r"\s+", "", text).lower()
    return normalized in {
        "n/a",
        "na",
        "n\\a",
        "none",
        "null",
        "nil",
        "未知",
        "未提供",
        "无",
        "--",
        "—",
    }


def _unapplied_planner_bindings(bound_values: Dict[str, str], normalized_fields: Dict[str, str]) -> Dict[str, str]:
    return {
        key: value for key, value in bound_values.items()
        if _coerce_text(value).strip() != _coerce_text(normalized_fields.get(key)).strip()
    }


def _apply_planner_field_bindings(
    *,
    decision: Any,
    param: Dict[str, Any],
) -> Tuple[bool, str, Dict[str, str], str]:
    raw_source = _planner_raw_field_source(param)
    if not raw_source:
        return False, "planner raw field source unavailable", {}, ""

    bindings = model_dump_compat(decision).get("field_bindings") or {}
    if not bindings:
        return True, "planner field bindings empty", {}, ""

    bound_values: Dict[str, str] = {}
    condition_parts: List[str] = []
    skipped_headers: List[str] = []
    for target, source_header in bindings.items():
        value = _coerce_text(raw_source.get(source_header))
        if _is_missing_like_planner_binding_value(value):
            skipped_headers.append(f"{target} <- {source_header}")
            continue
        if not _validate_planner_bound_value(target, value):
            return False, f"planner field binding invalid: {target} <- {source_header}", {}, ""
        bound_values[target] = value
        if target == "condition_value":
            condition_parts.append(f"条件: {value}")
        elif target == "frequency_condition":
            condition_parts.append(f"频率: {value}")
        elif target == "offset_condition":
            condition_parts.append(f"偏置: {value}")
        elif target == "signal_condition":
            condition_parts.append(f"信号: {value}")
        elif target == "modulation_condition":
            condition_parts.append(f"调制: {value}")

    if skipped_headers:
        return True, f"planner field bindings accepted (skipped empty: {', '.join(skipped_headers)})", bound_values, "; ".join(condition_parts)
    return True, "planner field bindings accepted", bound_values, "; ".join(condition_parts)


def _prepare_planner_effective_param(
    *,
    param: Dict[str, Any],
    bound_values: Dict[str, str],
    decision: Any,
    normalized_fields: Dict[str, str],
) -> Tuple[Dict[str, Any], Dict[str, Dict[str, str]]]:
    """Copy validated source-cell bindings into the fields used by judgment.

    The source row is kept intact for evidence. Only the copied parameter
    contract/normalized fields are changed, so downstream selection and
    deterministic range/error/uncertainty checks all evaluate the same values.
    """
    effective_param = deepcopy(param)
    if not bound_values:
        return effective_param, {}

    raw_source = _planner_raw_field_source(param)
    raw_bindings = model_dump_compat(decision).get("field_bindings") or {}
    provenance: Dict[str, Dict[str, str]] = {}
    contract_field_by_target = {
        "measure_value": "measure_value",
        "reference_value": "reference_value",
        "error_value": "error_value",
        "cert_u": "cert_u",
        "point_value": "item_label",
        "condition_value": "condition_value",
    }
    condition_axis_by_target = {
        "frequency_condition": "frequency",
        "offset_condition": "offset",
        "signal_condition": "signal",
        "modulation_condition": "modulation",
    }
    normalized = deepcopy(_get_normalized_mapping(param))
    contract = normalize_parameter_contract(_get_parameter_contract(param))
    contract_present = any(
        isinstance(param.get(key), dict)
        for key in ("__parameter_contract", "parameter_contract")
    )
    condition_slot_bindings: List[Tuple[str, str, str]] = []

    for target, value in bound_values.items():
        source_header = _coerce_text(raw_bindings.get(target))
        source_value = _coerce_text(raw_source.get(source_header)) if source_header else ""
        if not source_header or source_value != _coerce_text(value):
            # _apply_planner_field_bindings already checked this. Keep this
            # second check at the application boundary to make stale or
            # malformed proposals fail closed.
            continue
        provenance[target] = {
            "source_header": source_header,
            "source_value": source_value,
            "previous_value": _coerce_text(normalized_fields.get(target)),
        }
        normalized[target] = value
        contract_field = contract_field_by_target.get(target)
        if contract_field:
            contract[contract_field] = value
            source_headers = dict(contract.get("source_headers") or {})
            source_headers[contract_field] = source_header
            contract["source_headers"] = source_headers
        elif target in condition_axis_by_target:
            condition_slot_bindings.append((target, value, source_header))

    if condition_slot_bindings:
        distinct_values = {value for _, value, _ in condition_slot_bindings}
        if len(distinct_values) == 1 and not contract.get("condition_value"):
            target, value, source_header = condition_slot_bindings[0]
            contract["condition_value"] = value
            contract["condition_axis"] = condition_axis_by_target[target]
            source_headers = dict(contract.get("source_headers") or {})
            source_headers["condition_value"] = source_header
            contract["source_headers"] = source_headers

    effective_param["__normalized_fields"] = normalized
    effective_param["__planner_effective_fields"] = dict(bound_values)
    if isinstance(effective_param.get("normalized_fields"), dict):
        effective_param["normalized_fields"] = deepcopy(normalized)
    if contract_present or condition_slot_bindings:
        if isinstance(effective_param.get("parameter_contract"), dict):
            existing = deepcopy(effective_param["parameter_contract"])
            existing.update(contract)
            effective_param["parameter_contract"] = existing
        if isinstance(effective_param.get("__parameter_contract"), dict):
            existing = deepcopy(effective_param["__parameter_contract"])
            existing.update(contract)
            effective_param["__parameter_contract"] = existing
        if not any(
            isinstance(effective_param.get(key), dict)
            for key in ("__parameter_contract", "parameter_contract")
        ):
            effective_param["__parameter_contract"] = contract
    return effective_param, provenance


def _build_planner_selection_context(
    *,
    original_point_blob: str,
    point_value: str,
    measure_value: str,
    reference_value: str,
    error_value: str,
    planner_condition_text: str,
) -> str:
    return " ".join(
        part
        for part in [
            f"点位:{point_value}" if point_value and point_value != "N/A" else "",
            f"测量值:{measure_value}" if measure_value else "",
            f"标准值:{reference_value}" if reference_value else "",
            f"误差:{error_value}" if error_value else "",
            planner_condition_text,
            original_point_blob,
        ]
        if part
    ).strip()


def _is_db_resolution_text(text: str) -> bool:
    lowered = _coerce_text(text).lower()
    if not lowered or "dbm" in lowered:
        return False
    return "db" in lowered


def _planner_replay_subtype(
    *,
    param_name: str,
    semantic_target: str,
    measure_value: str,
    reference_value: str,
    error_value: str,
    point_value: str,
) -> str:
    lowered_name = _coerce_text(param_name).lower()
    if semantic_target == "frequency_accuracy":
        if (
            any(token in lowered_name for token in ("rf cw frequency", "载波频率", "carrier frequency"))
            and (_extract_frequency_hz_from_text(reference_value) is not None or _extract_frequency_hz_from_text(measure_value) is not None)
            and _is_plain_hz_error(error_value)
        ):
            return "carrier_frequency_error"
        if any(token in lowered_name for token in ("时基", "参考频率", "timebase", "reference frequency")):
            return "timebase_accuracy"
        if _coerce_text(reference_value).lower() == "10 mhz":
            return "timebase_accuracy"
        return ""
    if semantic_target == "power_accuracy":
        if any(token in lowered_name for token in ("resolution", "分辨力")) and any(
            _is_db_resolution_text(value)
            for value in (measure_value, reference_value, error_value, point_value)
        ):
            return "power_resolution"
        if any(token in lowered_name for token in ("偏差", "error", "deviation")):
            return "power_error"
        if any("dbm" in _coerce_text(value).lower() for value in (measure_value, reference_value, point_value)):
            return "power_range"
        return ""
    return ""


def _planner_candidate_subtype(candidate: Any, semantic_target: str) -> str:
    measured = _coerce_text(getattr(candidate, "measured", ""))
    source = getattr(candidate, "source", {}) or {}
    text = " ".join(
        part
        for part in (
            measured,
            _coerce_text(source.get("measure_range_text")),
            _coerce_text(source.get("raw")),
            _coerce_text(source.get("raw_block")),
        )
        if part
    ).lower()
    if semantic_target == "frequency_accuracy":
        if any(token in text for token in ("载波频率偏差", "carrier frequency", "载波")):
            return "carrier_frequency_error"
        if any(token in text for token in ("时基准确度", "timebase", "10mhz", "10 mhz")):
            return "timebase_accuracy"
        return ""
    if semantic_target == "power_accuracy":
        if any(token in text for token in ("功率分辨力", "power resolution", "分辨力")):
            return "power_resolution"
        if any(token in text for token in ("功率偏差", "power deviation", "偏差")):
            return "power_error"
        if any(token in text for token in ("功率范围", "power range", "电平", "dBm".lower())):
            return "power_range"
        return ""
    return ""


def _planner_same_basis_candidate_pool(
    *,
    kb_items: List[Dict[str, Any]],
    criterion: str,
) -> List[Tuple[Any, Dict[str, Any]]]:
    from ..knowledge.selector import normalize_kb_candidate

    basis_code_norm = norm_code(extract_basis_code(criterion) or criterion or "")
    pool: List[Tuple[Any, Dict[str, Any]]] = []
    for entry in kb_items:
        candidate = normalize_kb_candidate(entry)
        if basis_code_norm and norm_code(getattr(candidate, "basis_code", "")) != basis_code_norm:
            continue
        pool.append((candidate, entry))
    return pool


def _planner_candidate_summaries_with_same_basis_pool(
    *,
    selection_result: Any,
    same_basis_pool: List[Tuple[Any, Dict[str, Any]]],
    limit: int,
) -> List[Dict[str, str]]:
    base_summaries = build_candidate_summaries(selection_result, limit=limit)
    same_basis_candidates = [candidate for candidate, _ in same_basis_pool]
    if not same_basis_candidates:
        return base_summaries

    merged_source = SimpleNamespace(
        ranked_candidates=list(getattr(selection_result, "ranked_candidates", []) or []),
        basis_candidates=same_basis_candidates,
    )
    return build_candidate_summaries(merged_source, limit=max(limit, len(base_summaries)))


def _planner_prior_entries(
    *,
    same_basis_pool: List[Tuple[Any, Dict[str, Any]]],
    candidate_ids: List[str],
    semantic_target: str,
    replay_subtype: str,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    ordered_ids = [_coerce_text(candidate_id) for candidate_id in candidate_ids if _coerce_text(candidate_id)]
    candidate_map = {candidate.candidate_id: (candidate, entry) for candidate, entry in same_basis_pool}
    matched_pairs: List[Tuple[Any, Dict[str, Any]]] = [
        candidate_map[candidate_id] for candidate_id in ordered_ids if candidate_id in candidate_map
    ]
    matched_ids = [candidate.candidate_id for candidate, _ in matched_pairs]
    subtype_matched_pairs: List[Tuple[Any, Dict[str, Any]]] = []
    if replay_subtype:
        subtype_matched_pairs = [
            (candidate, entry)
            for candidate, entry in matched_pairs
            if _planner_candidate_subtype(candidate, semantic_target) == replay_subtype
        ]
    active_pairs = subtype_matched_pairs or matched_pairs
    metadata = {
        "requested_candidate_ids": ordered_ids,
        "matched_candidate_ids": matched_ids,
        "active_candidate_ids": [candidate.candidate_id for candidate, _ in active_pairs],
        "replay_subtype": replay_subtype,
        "subtype_filtered": bool(replay_subtype and subtype_matched_pairs),
    }
    return [entry for _, entry in active_pairs], metadata


def _planner_candidate_target_preference(
    *,
    same_basis_pool: List[Tuple[Any, Dict[str, Any]]],
    candidate_ids: List[str],
) -> str:
    ordered_ids = [_coerce_text(candidate_id) for candidate_id in candidate_ids if _coerce_text(candidate_id)]
    if not ordered_ids:
        return ""
    candidate_map = {candidate.candidate_id: candidate for candidate, _ in same_basis_pool}
    matched_targets = {
        _coerce_text(getattr(candidate_map[candidate_id], "capability_target", ""))
        for candidate_id in ordered_ids
        if candidate_id in candidate_map and _coerce_text(getattr(candidate_map[candidate_id], "capability_target", ""))
    }
    return matched_targets.pop() if len(matched_targets) == 1 else ""


def _planner_replay_result_summary(selection_result: Any) -> Dict[str, Any]:
    if selection_result is None:
        return {
            "selected_candidate_id": "",
            "rationale": "",
            "semantic_target": "",
            "ranked_candidate_ids": [],
        }
    return {
        "selected_candidate_id": _coerce_text(getattr(selection_result, "selected_candidate_id", "")),
        "rationale": _coerce_text(getattr(selection_result.audit, "rationale", "")),
        "semantic_target": _coerce_text(getattr(selection_result.cert_point, "semantic_target", "")),
        "semantic_subtype": _coerce_text(getattr(selection_result.cert_point, "semantic_subtype", "")),
        "ranked_candidate_ids": [
            _coerce_text(getattr(candidate, "candidate_id", "")) for candidate in (getattr(selection_result, "ranked_candidates", []) or [])
        ],
    }


def _planner_note_lines(summary: Dict[str, Any]) -> List[str]:
    if not summary:
        return []
    candidate_ids = summary.get("planner_candidate_ids") or []
    candidate_text = ", ".join(candidate_ids) if candidate_ids else "N/A"
    confidence = summary.get("planner_confidence")
    confidence_text = "N/A"
    if isinstance(confidence, (int, float)):
        confidence_text = f"{float(confidence):.2f}"
    takeover_score = summary.get("planner_takeover_score")
    takeover_threshold = summary.get("planner_takeover_threshold")
    takeover_score_text = "N/A"
    if isinstance(takeover_score, (int, float)):
        takeover_score_text = str(int(takeover_score))
        if isinstance(takeover_threshold, (int, float)):
            takeover_score_text = f"{takeover_score_text}/{int(takeover_threshold)}"
    return [
        f"`planner_mode` {_coerce_text(summary.get('planner_mode'), 'shadow')}",
        f"`planner_action` {_coerce_text(summary.get('planner_action'), 'abstain')}",
        f"`planner_semantic_target` {_coerce_text(summary.get('planner_semantic_target'), 'N/A') or 'N/A'}",
        f"`planner_semantic_subtype` {_coerce_text(summary.get('planner_semantic_subtype'), 'N/A') or 'N/A'}",
        f"`planner_candidate_ids` {candidate_text}",
        f"`planner_confidence` {confidence_text}",
        f"`contract_confidence` {_coerce_text(summary.get('contract_confidence'), 'N/A') or 'N/A'}",
        f"`disambiguation_used` {_coerce_text(summary.get('disambiguation_used'), 'False') or 'False'}",
        f"`planner_reason` {_coerce_text(summary.get('planner_reason'), 'N/A') or 'N/A'}",
        f"`planner_takeover_score` {takeover_score_text}",
        f"`planner_parser_risk` {_coerce_text(summary.get('planner_parser_risk'), 'N/A') or 'N/A'}",
        f"`planner_takeover_basis` {_coerce_text(summary.get('planner_takeover_basis'), 'deterministic_retained') or 'deterministic_retained'}",
    ]


def _planner_client_state(
    *,
    cfg: AppConfig,
    llm_client: Optional[LLMClient],
    llm_client_error: Optional[Dict[str, str]],
) -> Dict[str, Any]:
    init_error = dict(llm_client_error or {})
    if llm_client is not None:
        return {"available": True, "init_error": init_error}
    if init_error:
        return {"available": False, "init_error": init_error}
    if not getattr(cfg, "use_llm_verification", False):
        return {
            "available": False,
            "init_error": {
                "error_stage": "client_missing",
                "error_code": "LLMDisabled",
                "error_message": "llm verification disabled",
            },
        }
    if not _coerce_text(getattr(cfg, "api_key", "")):
        return {
            "available": False,
            "init_error": {
                "error_stage": "client_missing",
                "error_code": "MissingAPIKey",
                "error_message": "api key missing",
            },
        }
    return {"available": False, "init_error": {}}


def _planner_summary_reason(
    *,
    request_result: PlannerRequestResult,
    validation_reason: str,
    client_state: Dict[str, Any],
) -> str:
    init_error = dict(client_state.get("init_error") or {})
    if init_error:
        stage = _coerce_text(init_error.get("error_stage"))
        code = _coerce_text(init_error.get("error_code"))
        message = _coerce_text(init_error.get("error_message"))
        if stage == "client_missing":
            if code == "LLMDisabled":
                return "planner client unavailable: llm disabled"
            if code == "MissingAPIKey":
                return "planner client unavailable: api key missing"
            return f"planner client unavailable: {message or code or 'unknown'}"
        if stage == "client_init":
            detail = message or code or "unknown"
            return f"planner init failed: {detail}"
    if not request_result.request_ok:
        stage = _coerce_text(request_result.error_stage)
        code = _coerce_text(request_result.error_code)
        if stage == "structured_parse":
            return f"planner structured parse failed: {code or 'unknown'}"
        if stage == "client_init":
            return f"planner init failed: {code or 'unknown'}"
        if stage == "client_missing":
            return f"planner client unavailable: {code or 'unknown'}"
        return f"planner request failed: {code or 'unknown'}"
    if validation_reason.startswith("planner "):
        return f"planner decision rejected: {validation_reason.removeprefix('planner ')}"
    return validation_reason


def _attach_planner_summary(
    selection_result: Any,
    *,
    trace_id: str,
    planner_summary: Dict[str, Any],
) -> Any:
    if selection_result is None:
        return None
    audit = getattr(selection_result, "audit", None)
    if audit is None:
        return selection_result
    return replace(
        selection_result,
        audit=replace(
            audit,
            planner_trace_id=trace_id,
            planner_summary=dict(planner_summary),
        ),
    )


def _semantic_auditor_note_lines(summary: Dict[str, Any]) -> List[str]:
    return [
        f"`semantic_auditor_mode` {_coerce_text(summary.get('semantic_auditor_mode'), 'shadow')}",
        f"`semantic_auditor_action` {_coerce_text(summary.get('semantic_auditor_action'), 'abstain')}",
        f"`semantic_auditor_issue_type` {_coerce_text(summary.get('semantic_auditor_issue_type'), 'N/A') or 'N/A'}",
        f"`semantic_auditor_suggested_target` {_coerce_text(summary.get('semantic_auditor_suggested_target'), 'N/A') or 'N/A'}",
        f"`semantic_auditor_target_preference` {_coerce_text(summary.get('semantic_auditor_target_preference'), 'N/A') or 'N/A'}",
        f"`semantic_auditor_confidence` {_coerce_text(summary.get('semantic_auditor_confidence'), '0') or '0'}",
        f"`semantic_auditor_takeover_basis` {_coerce_text(summary.get('semantic_auditor_takeover_basis'), 'shadow_retained') or 'shadow_retained'}",
        f"`semantic_auditor_replay_selected_candidate_id` {_coerce_text(summary.get('semantic_auditor_replay_selected_candidate_id'), 'N/A') or 'N/A'}",
        f"`semantic_auditor_replay_rationale` {_coerce_text(summary.get('semantic_auditor_replay_rationale'), 'N/A') or 'N/A'}",
        f"`semantic_auditor_signals` {', '.join(summary.get('semantic_auditor_signals') or []) or 'N/A'}",
        f"`semantic_auditor_reason` {_coerce_text(summary.get('semantic_auditor_reason'), 'N/A') or 'N/A'}",
    ]


def _semantic_auditor_summary_reason(
    *,
    request_result: SemanticAuditorRequestResult,
    validation_reason: str,
    client_state: Dict[str, Any],
) -> str:
    init_error = dict(client_state.get("init_error") or {})
    if init_error:
        stage = _coerce_text(init_error.get("error_stage"))
        code = _coerce_text(init_error.get("error_code"))
        message = _coerce_text(init_error.get("error_message"))
        if stage == "client_missing":
            if code == "LLMDisabled":
                return "semantic auditor client unavailable: llm disabled"
            if code == "MissingAPIKey":
                return "semantic auditor client unavailable: api key missing"
            return f"semantic auditor client unavailable: {message or code or 'unknown'}"
        if stage == "client_init":
            detail = message or code or "unknown"
            return f"semantic auditor init failed: {detail}"
    if not request_result.request_ok:
        stage = _coerce_text(request_result.error_stage)
        code = _coerce_text(request_result.error_code)
        if stage == "structured_parse":
            return f"semantic auditor structured parse failed: {code or 'unknown'}"
        if stage == "client_init":
            return f"semantic auditor init failed: {code or 'unknown'}"
        if stage == "client_missing":
            return f"semantic auditor client unavailable: {code or 'unknown'}"
        return f"semantic auditor request failed: {code or 'unknown'}"
    if validation_reason.startswith("semantic auditor "):
        return f"semantic auditor decision rejected: {validation_reason.removeprefix('semantic auditor ')}"
    return validation_reason


def _attach_semantic_auditor_summary(
    selection_result: Any,
    *,
    trace_id: str,
    summary: Dict[str, Any],
) -> Any:
    if selection_result is None:
        return None
    audit = getattr(selection_result, "audit", None)
    if audit is None:
        return selection_result
    return replace(
        selection_result,
        audit=replace(
            audit,
            semantic_auditor_trace_id=trace_id,
            semantic_auditor_summary=dict(summary),
        ),
    )


def _build_semantic_auditor_trace_id(
    *,
    criterion: str,
    batch_index: int,
    cert_index: int,
    param_name: str,
) -> str:
    raw = "|".join(
        [
            "semantic_auditor",
            _coerce_text(extract_basis_code(criterion) or criterion or "N/A"),
            str(batch_index),
            str(cert_index),
            _coerce_text(param_name) or "unknown",
        ]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _semantic_auditor_replay_subtype(
    *,
    selection_result: Any,
    suggested_subtype: str,
) -> str:
    current_subtype = _coerce_text(getattr(getattr(selection_result, "cert_point", None), "semantic_subtype", ""))
    hint = _coerce_text(suggested_subtype)
    if current_subtype and hint and current_subtype != hint:
        return current_subtype
    return current_subtype or hint


def _semantic_auditor_has_substantive_improvement(
    *,
    selection_result: Any,
    retry_result: Any,
    suspicion_signals: Sequence[str],
) -> Tuple[bool, str]:
    if retry_result is None or getattr(retry_result, "selected_candidate", None) is None:
        return False, "semantic replay produced no candidate"

    original_candidate = getattr(selection_result, "selected_candidate", None)
    retry_candidate = getattr(retry_result, "selected_candidate", None)
    original_relation = _coerce_text(getattr(getattr(selection_result, "audit", None), "selected_target_relation", ""))
    retry_relation = _coerce_text(getattr(getattr(retry_result, "audit", None), "selected_target_relation", ""))
    original_rationale = _coerce_text(getattr(getattr(selection_result, "audit", None), "rationale", "")).lower()
    retry_rationale = _coerce_text(getattr(getattr(retry_result, "audit", None), "rationale", ""))

    if original_candidate is None and retry_candidate is not None:
        if (
            "unknown semantic" in original_rationale
            or "same basis but no compatible candidate" in original_rationale
        ):
            return True, "semantic replay resolved missing candidate"

    if original_relation == "fallback_cross_target" and retry_relation == "exact":
        return True, "semantic replay promoted fallback target to exact target"

    if "uncertainty_only_incompatibility" in set(suspicion_signals) and retry_relation == "exact":
        return True, "semantic replay resolved uncertainty-only incompatibility with exact target"

    return False, retry_rationale or "semantic replay did not materially improve selection"


# 可疑信号检测与触发判定已收口到 trigger_policy.py（声明式 + 类型化）。
# 下列函数保持原签名，委托给策略模块，行为等价。
_SEMANTIC_AUDITOR_REPLAYABLE_SIGNALS = REPLAYABLE_SIGNALS  # 兼容别名


def _auditor_signal_context(
    *,
    selection_result: Any,
    parser_meta: Dict[str, Any],
    selected_kb: Optional[KbCapability] = None,
    range_result: Optional[Dict[str, Any]] = None,
    error_result: Optional[Dict[str, Any]] = None,
    u_result: Optional[Dict[str, Any]] = None,
) -> SignalContext:
    return SignalContext(
        selection_result=selection_result,
        parser_meta=parser_meta,
        selected_kb=selected_kb,
        range_result=range_result,
        error_result=error_result,
        u_result=u_result,
    )


def _semantic_auditor_signal_list(
    *,
    selection_result: Any,
    parser_meta: Dict[str, Any],
    selected_kb: Optional[KbCapability],
    range_result: Optional[Dict[str, Any]],
    error_result: Optional[Dict[str, Any]],
    u_result: Optional[Dict[str, Any]],
) -> List[str]:
    ctx = _auditor_signal_context(
        selection_result=selection_result,
        parser_meta=parser_meta,
        selected_kb=selected_kb,
        range_result=range_result,
        error_result=error_result,
        u_result=u_result,
    )
    return [signal.name for signal in detect_signals(ctx)]


def _should_trigger_semantic_auditor(
    *,
    selection_result: Any,
    parser_meta: Dict[str, Any],
    cfg: AppConfig,
    selected_kb: Optional[KbCapability],
    range_result: Optional[Dict[str, Any]],
    error_result: Optional[Dict[str, Any]],
    u_result: Optional[Dict[str, Any]],
    source_anomaly: Optional[Dict[str, Any]] = None,
    semantic_ambiguity: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, List[str]]:
    # The selector has a same-basis, same-physical-item KB candidate but has
    # rejected it because the certificate point is outside the KB CMC scope.
    # This is a deterministic coverage outcome, not an LLM disambiguation task.
    rationale = _coerce_text(getattr(getattr(selection_result, "audit", None), "rationale", ""))
    if "KB能力范围未覆盖" in rationale:
        return False, []
    try:
        min_signals = int(getattr(cfg, "llm_suspicion_min_signals", 2) or 2)
    except (TypeError, ValueError):
        min_signals = 2
    ctx = _auditor_signal_context(
        selection_result=selection_result,
        parser_meta=parser_meta,
        selected_kb=selected_kb,
        range_result=range_result,
        error_result=error_result,
        u_result=u_result,
    )
    decision = evaluate_auditor_trigger(
        ctx,
        auditor_mode=parameter_semantic_auditor_mode(cfg),
        min_signals=min_signals,
        source_anomaly=source_anomaly,
        semantic_ambiguity=semantic_ambiguity,
    )
    return decision.should_trigger, decision.signal_names


def _run_parameter_semantic_auditor(
    *,
    llm_client: Optional[LLMClient],
    llm_client_error: Optional[Dict[str, str]],
    cfg: AppConfig,
    criterion: str,
    batch_index: int,
    param: Dict[str, Any],
    param_name: str,
    selection_result: Any,
    parser_meta: Dict[str, Any],
    normalized_fields: Dict[str, str],
    point_blob: str,
    selection_context: str,
    selected_kb: Optional[KbCapability],
    kb_items: List[Dict[str, Any]],
    measure_val: str,
    reference_val: str,
    error_val: str,
    point_value: str,
    range_result: Optional[Dict[str, Any]],
    error_result: Optional[Dict[str, Any]],
    u_result: Optional[Dict[str, Any]],
    source_anomaly: Optional[Dict[str, Any]] = None,
    semantic_ambiguity: Optional[Dict[str, Any]] = None,
    budget: Optional[LLMAuditorBudget] = None,
    semantic_whitelist: Sequence[str] = SEMANTIC_TARGET_WHITELIST,
) -> SemanticAuditorExecutionResult:
    should_run, signals = _should_trigger_semantic_auditor(
        selection_result=selection_result,
        parser_meta=parser_meta,
        cfg=cfg,
        selected_kb=selected_kb,
        range_result=range_result,
        error_result=error_result,
        u_result=u_result,
        source_anomaly=source_anomaly,
        semantic_ambiguity=semantic_ambiguity,
    )
    if not should_run:
        return SemanticAuditorExecutionResult(
            selection_result=selection_result,
            selected_candidate=getattr(selection_result, "selected_candidate", None),
            selected_kb=selected_kb,
        )

    if budget is not None and not budget.try_consume():
        return SemanticAuditorExecutionResult(
            selection_result=selection_result,
            selected_candidate=getattr(selection_result, "selected_candidate", None),
            selected_kb=selected_kb,
        )

    trace_id = _build_semantic_auditor_trace_id(
        criterion=criterion,
        batch_index=batch_index,
        cert_index=int(param.get("__cert_index", 0) or 0),
        param_name=param_name,
    )
    mode = parameter_semantic_auditor_mode(cfg)
    client_state = _planner_client_state(cfg=cfg, llm_client=llm_client, llm_client_error=llm_client_error)
    candidate_summaries = build_candidate_summaries(
        selection_result,
        limit=parameter_semantic_auditor_candidate_limit(cfg),
    )
    request_started = time.perf_counter()
    request_result = request_semantic_auditor_decision(
        llm_client=llm_client,
        criterion=criterion,
        param_name=param_name,
        section_label=param_name,
        point_text=point_blob,
        parser_meta=parser_meta,
        normalized_fields=normalized_fields,
        parameter_contract=_get_parameter_contract(param),
        selection_audit=dict(vars(getattr(selection_result, "audit", None))) if getattr(selection_result, "audit", None) is not None else {},
        candidate_summaries=candidate_summaries,
        semantic_whitelist=semantic_whitelist,
        suspicion_signals=signals,
    )
    request_elapsed_ms = round((time.perf_counter() - request_started) * 1000, 1)
    validation_ok, validation_reason, sanitized = validate_semantic_auditor_decision(
        request_result=request_result,
        semantic_whitelist=semantic_whitelist,
        candidate_summaries=candidate_summaries,
    )
    decision_payload = sanitized or request_result.decision
    summary = {
        "semantic_auditor_mode": mode,
        "semantic_auditor_action": _coerce_text(getattr(decision_payload, "action", "")) or ("invalid" if not validation_ok else "abstain"),
        "semantic_auditor_suggested_target": _coerce_text(getattr(decision_payload, "suggested_semantic_target", "")),
        "semantic_auditor_target_preference": _coerce_text(getattr(decision_payload, "suggested_candidate_target_preference", "")),
        "semantic_auditor_issue_type": _coerce_text(getattr(decision_payload, "suspected_issue_type", "")),
        "semantic_auditor_confidence": float(getattr(decision_payload, "confidence", 0.0) or 0.0),
        "semantic_auditor_reason": _coerce_text(getattr(decision_payload, "reason", "") or getattr(decision_payload, "abstain_reason", "")),
        "semantic_auditor_signals": list(signals),
        "semantic_auditor_applied": False,
        "semantic_auditor_takeover_basis": "shadow_retained",
        "semantic_auditor_replay_selected_candidate_id": "",
        "semantic_auditor_replay_rationale": "",
    }
    if not summary["semantic_auditor_reason"]:
        summary["semantic_auditor_reason"] = _semantic_auditor_summary_reason(
            request_result=request_result,
            validation_reason=validation_reason,
            client_state=client_state,
        )

    trace = {
        "trace_kind": "semantic_auditor",
        "trace_id": trace_id,
        "planner_mode": planner_mode(cfg),
        "semantic_auditor_mode": mode,
        "basis_code": criterion,
        "batch_index": batch_index,
        "cert_index": int(param.get("__cert_index", 0) or 0),
        "param_name": param_name,
        "suspicion_signals": list(signals),
        "deterministic": {
            "selected_candidate_id": _coerce_text(getattr(selection_result, "selected_candidate_id", "")),
            "semantic_target": _coerce_text(getattr(getattr(selection_result, "cert_point", None), "semantic_target", "")),
            "selected_target_relation": _coerce_text(getattr(getattr(selection_result, "audit", None), "selected_target_relation", "")),
        },
        "parser_meta": parser_meta,
        "certificate_source": {
            key: parser_meta.get(key)
            for key in ("source_page", "source_table", "source_table_row", "source_bbox")
            if parser_meta.get(key) is not None
        },
        "normalized_fields": normalized_fields,
        "candidate_summaries": candidate_summaries,
        "semantic_whitelist": list(semantic_whitelist),
        "client": client_state,
        "request": {
            "ok": request_result.request_ok,
            "attempt_count": 0 if request_result.error_stage in {"client_missing", "client_init"} else 1,
            "elapsed_ms": request_elapsed_ms,
            "error_stage": _coerce_text(request_result.error_stage),
            "error_code": _coerce_text(request_result.error_code),
            "error_message": _coerce_text(request_result.error_message),
            "attempt_count": int(getattr(request_result, "attempt_count", 0) or 0),
            "retried_structured_parse": bool(getattr(request_result, "retried_structured_parse", False)),
        },
        "decision": model_dump_compat(request_result.decision),
        "validation": {
            "accepted": validation_ok,
            "reason": validation_reason,
        },
        "summary": summary,
    }
    selected_candidate = getattr(selection_result, "selected_candidate", None)
    replay_result = None
    replay_selected_kb = selected_kb
    if (
        mode == "live"
        and sanitized is not None
        and sanitized.action == "suggest"
        and float(sanitized.confidence or 0.0) >= parameter_semantic_auditor_confidence_threshold(cfg)
    ):
        replay_result = select_basis_with_audit(
            param_name=param_name,
            point_text=selection_context,
            cert_u=_extract_param_cert_u(param),
            kb_entries=kb_items,
            basis_code=criterion,
            section_label=param_name,
            measure_value=measure_val,
            reference_value=reference_val,
            error_value=error_val,
            point_value=point_value if point_value != "N/A" else "",
            parameter_contract=_get_parameter_contract(param),
            parser_meta=_get_parser_meta(param),
            semantic_target_override=sanitized.suggested_semantic_target,
            semantic_subtype_hint=_semantic_auditor_replay_subtype(
                selection_result=selection_result,
                suggested_subtype=sanitized.suggested_semantic_subtype,
            ),
            candidate_target_preference=_coerce_text(sanitized.suggested_candidate_target_preference),
            semantic_whitelist=semantic_whitelist,
            override_note=f"Semantic auditor suggestion accepted: {sanitized.suggested_semantic_target}",
        )
        replay_selected_kb = replay_result.selected[0] if getattr(replay_result, "selected", None) else None
        summary["semantic_auditor_replay_selected_candidate_id"] = _coerce_text(
            getattr(replay_result, "selected_candidate_id", "")
        )
        summary["semantic_auditor_replay_rationale"] = _coerce_text(
            getattr(getattr(replay_result, "audit", None), "rationale", "")
        )
        accepted, gate_reason = _semantic_auditor_has_substantive_improvement(
            selection_result=selection_result,
            retry_result=replay_result,
            suspicion_signals=signals,
        )
        trace["replay"] = {
            "selected_candidate_id": _coerce_text(getattr(replay_result, "selected_candidate_id", "")),
            "rationale": _coerce_text(getattr(getattr(replay_result, "audit", None), "rationale", "")),
            "semantic_target": _coerce_text(getattr(getattr(replay_result, "cert_point", None), "semantic_target", "")),
            "selected_target_relation": _coerce_text(getattr(getattr(replay_result, "audit", None), "selected_target_relation", "")),
            "candidate_target_preference": _coerce_text(sanitized.suggested_candidate_target_preference),
        }
        trace["live"] = {
            "allowed": bool(accepted),
            "reason": gate_reason,
        }
        if accepted:
            summary["semantic_auditor_applied"] = True
            summary["semantic_auditor_takeover_basis"] = "live_replay_takeover"
            if not summary["semantic_auditor_reason"]:
                summary["semantic_auditor_reason"] = gate_reason
            trace["summary"] = summary
            attached_result = _attach_semantic_auditor_summary(replay_result, trace_id=trace_id, summary=summary)
            return SemanticAuditorExecutionResult(
                selection_result=attached_result,
                selected_candidate=getattr(replay_result, "selected_candidate", None),
                selected_kb=replay_selected_kb,
                applied=True,
                note=_format_explanation_block(_semantic_auditor_note_lines(summary)),
                trace=trace,
            )
        summary["semantic_auditor_takeover_basis"] = "live_replay_rejected"
        if not summary["semantic_auditor_reason"]:
            summary["semantic_auditor_reason"] = gate_reason

    attached_result = _attach_semantic_auditor_summary(selection_result, trace_id=trace_id, summary=summary)
    return SemanticAuditorExecutionResult(
        selection_result=attached_result,
        selected_candidate=selected_candidate,
        selected_kb=selected_kb,
        applied=False,
        note=_format_explanation_block(_semantic_auditor_note_lines(summary)),
        trace=trace,
    )


def _run_parameter_planner(
    *,
    llm_client: Optional[LLMClient],
    llm_client_error: Optional[Dict[str, str]],
    cfg: AppConfig,
    criterion: str,
    batch_index: int,
    param: Dict[str, Any],
    param_name: str,
    selection_result: Any,
    kb_items: List[Dict[str, Any]],
    point_blob: str,
    selection_context: str,
    normalized_fields: Dict[str, str],
    parser_meta: Dict[str, Any],
    measure_val: str,
    reference_val: str,
    error_val: str,
    point_value: str,
    semantic_whitelist: Sequence[str] = SEMANTIC_TARGET_WHITELIST,
) -> PlannerExecutionResult:
    default_selected_candidate = getattr(selection_result, "selected_candidate", None)
    default_selected_kb = selection_result.selected[0] if getattr(selection_result, "selected", None) else None

    if not should_trigger_planner(selection_result=selection_result, cfg=cfg, llm_client=llm_client):
        return PlannerExecutionResult(
            selection_result=selection_result,
            selected_candidate=default_selected_candidate,
            selected_kb=default_selected_kb,
            selection_context=selection_context,
        )

    trace_id = _build_planner_trace_id(
        criterion=criterion,
        batch_index=batch_index,
        cert_index=int(param.get("__cert_index", 0) or 0),
        param_name=param_name,
    )
    mode = planner_mode(cfg)
    client_state = _planner_client_state(cfg=cfg, llm_client=llm_client, llm_client_error=llm_client_error)
    raw_field_summary = build_raw_field_summary(_planner_raw_field_source(param))
    same_basis_pool = _planner_same_basis_candidate_pool(kb_items=kb_items, criterion=criterion)
    candidate_limit = planner_candidate_limit(cfg)
    candidate_summaries = _planner_candidate_summaries_with_same_basis_pool(
        selection_result=selection_result,
        same_basis_pool=same_basis_pool,
        limit=max(candidate_limit, min(len(same_basis_pool), 50)),
    )
    request_started = time.perf_counter()
    request_result = request_planner_decision(
        llm_client=llm_client,
        criterion=criterion,
        param_name=param_name,
        section_label=param_name,
        parser_meta=parser_meta,
        normalized_fields=normalized_fields,
        raw_field_summary=raw_field_summary,
        deterministic_rationale=_coerce_text(getattr(selection_result.audit, "rationale", "")),
        candidate_summaries=candidate_summaries,
        semantic_whitelist=semantic_whitelist,
    )
    request_elapsed_ms = round((time.perf_counter() - request_started) * 1000, 1)
    validation_ok, validation_reason, sanitized_decision = validate_planner_decision(
        request_result=request_result,
        semantic_whitelist=semantic_whitelist,
        raw_field_summary=raw_field_summary,
        candidate_summaries=candidate_summaries,
    )

    trace: Dict[str, Any] = {
        "trace_id": trace_id,
        "planner_mode": mode,
        "basis_code": criterion,
        "batch_index": batch_index,
        "cert_index": int(param.get("__cert_index", 0) or 0),
        "param_name": param_name,
        "deterministic": {
            "rationale": _coerce_text(getattr(selection_result.audit, "rationale", "")),
            "semantic_target": _coerce_text(getattr(selection_result.cert_point, "semantic_target", "")),
            "semantic_subtype": _coerce_text(getattr(selection_result.cert_point, "semantic_subtype", "")),
            "contract_confidence": float(getattr(selection_result.cert_point, "contract_confidence", 0.0) or 0.0),
            "disambiguation_used": bool(getattr(selection_result.cert_point, "needs_disambiguation", False)),
            "selected_candidate_id": _coerce_text(getattr(selection_result, "selected_candidate_id", "")),
        },
        "parser_meta": parser_meta,
        "normalized_fields": normalized_fields,
        "raw_field_summary": raw_field_summary,
        "candidate_summaries": candidate_summaries,
        "semantic_whitelist": list(semantic_whitelist),
        "client": client_state,
        "request": {
            "ok": request_result.request_ok,
            "attempt_count": int(getattr(request_result, "attempt_count", 0) or 0),
            "retried_structured_parse": bool(getattr(request_result, "retried_structured_parse", False)),
            "elapsed_ms": request_elapsed_ms,
            "error_stage": _coerce_text(request_result.error_stage),
            "error_code": _coerce_text(request_result.error_code),
            "error_message": _coerce_text(request_result.error_message),
        },
        "decision": model_dump_compat(request_result.decision),
        "validation": {
            "accepted": validation_ok,
            "reason": validation_reason,
        },
    }

    decision_payload = sanitized_decision or request_result.decision
    summary = {
        "planner_mode": mode,
        "planner_action": _coerce_text(getattr(decision_payload, "action", "")) or ("invalid" if not validation_ok else "abstain"),
        "planner_semantic_target": _coerce_text(getattr(decision_payload, "semantic_target", "")),
        "planner_semantic_subtype": _coerce_text(getattr(selection_result.cert_point, "semantic_subtype", "")),
        "planner_candidate_ids": list(getattr(decision_payload, "candidate_ids", []) or []),
        "planner_confidence": float(getattr(decision_payload, "confidence", 0.0) or 0.0),
        "contract_confidence": float(getattr(selection_result.cert_point, "contract_confidence", 0.0) or 0.0),
        "disambiguation_used": bool(getattr(selection_result.cert_point, "needs_disambiguation", False)),
        "planner_reason": _coerce_text(
            getattr(decision_payload, "reason", "")
            or getattr(decision_payload, "abstain_reason", "")
        ),
        "planner_takeover_score": None,
        "planner_takeover_threshold": None,
        "planner_parser_risk": "",
        "planner_takeover_basis": "deterministic_retained",
    }
    if not summary["planner_reason"]:
        summary["planner_reason"] = _planner_summary_reason(
            request_result=request_result,
            validation_reason=validation_reason,
            client_state=client_state,
        )

    if not request_result.request_ok or not validation_ok:
        logger.warning(
            "Planner issue trace_id=%s param=%s basis=%s stage=%s code=%s",
            trace_id,
            param_name,
            criterion,
            _coerce_text(request_result.error_stage or (client_state.get("init_error") or {}).get("error_stage") or "validation"),
            _coerce_text(request_result.error_code or (client_state.get("init_error") or {}).get("error_code") or validation_reason),
        )

    if not validation_ok or sanitized_decision is None:
        attached_result = _attach_planner_summary(selection_result, trace_id=trace_id, planner_summary=summary)
        trace["summary"] = summary
        return PlannerExecutionResult(
            selection_result=attached_result,
            selected_candidate=default_selected_candidate,
            selected_kb=default_selected_kb,
            selection_context=selection_context,
            note=_format_explanation_block(_planner_note_lines(summary)),
            trace=trace,
        )

    if sanitized_decision.action == "abstain":
        attached_result = _attach_planner_summary(selection_result, trace_id=trace_id, planner_summary=summary)
        trace["summary"] = summary
        return PlannerExecutionResult(
            selection_result=attached_result,
            selected_candidate=default_selected_candidate,
            selected_kb=default_selected_kb,
            selection_context=selection_context,
            note=_format_explanation_block(_planner_note_lines(summary)),
            trace=trace,
        )

    binding_ok, binding_reason, bound_values, planner_condition_text = _apply_planner_field_bindings(
        decision=sanitized_decision,
        param=param,
    )
    trace["bindings"] = {
        "accepted": binding_ok,
        "reason": binding_reason,
        "values": bound_values,
        "planner_condition_text": planner_condition_text,
    }
    if not binding_ok:
        summary["planner_reason"] = binding_reason
        attached_result = _attach_planner_summary(selection_result, trace_id=trace_id, planner_summary=summary)
        trace["summary"] = summary
        return PlannerExecutionResult(
            selection_result=attached_result,
            selected_candidate=default_selected_candidate,
            selected_kb=default_selected_kb,
            selection_context=selection_context,
            note=_format_explanation_block(_planner_note_lines(summary)),
            trace=trace,
        )

    planned_param, binding_provenance = _prepare_planner_effective_param(
        param=param,
        bound_values=bound_values,
        decision=sanitized_decision,
        normalized_fields=normalized_fields,
    )
    trace["bindings"]["provenance"] = binding_provenance
    if len(binding_provenance) != len(bound_values):
        binding_ok = False
        binding_reason = "planner field binding source changed before application"
        summary["planner_reason"] = binding_reason
        attached_result = _attach_planner_summary(selection_result, trace_id=trace_id, planner_summary=summary)
        trace["summary"] = summary
        return PlannerExecutionResult(
            selection_result=attached_result,
            selected_candidate=default_selected_candidate,
            selected_kb=default_selected_kb,
            selection_context=selection_context,
            note=_format_explanation_block(_planner_note_lines(summary)),
            trace=trace,
        )

    planned_measure_val = _extract_param_measure_value(planned_param)
    planned_reference_val = _extract_param_reference_value(planned_param)
    planned_error_val = _extract_param_error_value(planned_param)
    planned_cert_u = _extract_param_cert_u(planned_param)
    planned_point_val = _extract_param_point_value(planned_param) or (
        point_value if point_value != "N/A" else ""
    )
    planned_selection_context = _build_planner_selection_context(
        original_point_blob=point_blob,
        point_value=planned_point_val,
        measure_value=planned_measure_val,
        reference_value=planned_reference_val,
        error_value=planned_error_val,
        planner_condition_text=planner_condition_text,
    )
    replay_subtype = _planner_replay_subtype(
        param_name=param_name,
        semantic_target=sanitized_decision.semantic_target,
        measure_value=planned_measure_val,
        reference_value=planned_reference_val,
        error_value=planned_error_val,
        point_value=planned_point_val,
    )
    same_basis_entries = [entry for _, entry in same_basis_pool]
    formal_replay_trace: Dict[str, Any] = {
        "semantic_target": sanitized_decision.semantic_target,
        "replay_subtype": replay_subtype,
        "used_planner_candidates": False,
        "fallback_reason": "",
        "same_basis_candidate_count": len(same_basis_entries),
    }
    replay_target_preference = _planner_candidate_target_preference(
        same_basis_pool=same_basis_pool,
        candidate_ids=list(getattr(sanitized_decision, "candidate_ids", []) or []),
    )
    if replay_target_preference:
        formal_replay_trace["candidate_target_preference"] = replay_target_preference

    retry_result = None
    if sanitized_decision.candidate_ids:
        planner_prior_entries, planner_prior_meta = _planner_prior_entries(
            same_basis_pool=same_basis_pool,
            candidate_ids=list(sanitized_decision.candidate_ids),
            semantic_target=sanitized_decision.semantic_target,
            replay_subtype=replay_subtype,
        )
        formal_replay_trace["planner_candidate_pool"] = planner_prior_meta
        if planner_prior_entries:
            planner_prior_result = select_basis_with_audit(
                param_name=param_name,
                point_text=planned_selection_context,
                cert_u=planned_cert_u,
                kb_entries=planner_prior_entries,
                basis_code=criterion,
                section_label=param_name,
                measure_value=planned_measure_val,
                reference_value=planned_reference_val,
                error_value=planned_error_val,
                point_value=planned_point_val,
                parameter_contract=_get_parameter_contract(planned_param),
                parser_meta=_get_parser_meta(planned_param),
                semantic_target_override=sanitized_decision.semantic_target,
                candidate_target_preference=replay_target_preference,
                llm_nominated_candidate_ids=list(sanitized_decision.candidate_ids),
                semantic_whitelist=semantic_whitelist,
                override_note=f"Planner semantic suggestion accepted: {sanitized_decision.semantic_target}",
            )
            formal_replay_trace["planner_candidate_replay"] = _planner_replay_result_summary(planner_prior_result)
            if getattr(planner_prior_result, "selected_candidate", None) is not None:
                retry_result = planner_prior_result
                formal_replay_trace["used_planner_candidates"] = True
            else:
                formal_replay_trace["fallback_reason"] = "planner nominated candidates produced no compatible candidate"
        else:
            formal_replay_trace["fallback_reason"] = "planner candidate ids not found in same-basis pool"
    else:
        formal_replay_trace["fallback_reason"] = "planner candidate ids unavailable"

    if retry_result is None:
        retry_result = select_basis_with_audit(
            param_name=param_name,
            point_text=planned_selection_context,
            cert_u=planned_cert_u,
            kb_entries=same_basis_entries or kb_items,
            basis_code=criterion,
            section_label=param_name,
            measure_value=planned_measure_val,
            reference_value=planned_reference_val,
            error_value=planned_error_val,
            point_value=planned_point_val,
            parameter_contract=_get_parameter_contract(planned_param),
            parser_meta=_get_parser_meta(planned_param),
            semantic_target_override=sanitized_decision.semantic_target,
            candidate_target_preference=replay_target_preference,
            llm_nominated_candidate_ids=list(sanitized_decision.candidate_ids),
            semantic_whitelist=semantic_whitelist,
            override_note=f"Planner semantic suggestion accepted: {sanitized_decision.semantic_target}",
        )
        formal_replay_trace["same_basis_replay"] = _planner_replay_result_summary(retry_result)

    retry_candidate = getattr(retry_result, "selected_candidate", None)
    retry_selected_kb = retry_result.selected[0] if getattr(retry_result, "selected", None) else None
    formal_replay_trace.update(_planner_replay_result_summary(retry_result))
    trace["formal_replay"] = formal_replay_trace
    trace["retry"] = {
        "selected_candidate_id": formal_replay_trace["selected_candidate_id"],
        "rationale": formal_replay_trace["rationale"],
        "semantic_target": formal_replay_trace["semantic_target"],
    }

    assessment = assess_replay_improvement(
        selection_result=selection_result,
        retry_result=retry_result,
        decision=sanitized_decision,
        parser_meta=parser_meta,
        validation_ok=validation_ok and binding_ok,
        replay_used_planner_candidates=bool(formal_replay_trace.get("used_planner_candidates")),
        fallback_reason=_coerce_text(formal_replay_trace.get("fallback_reason")),
        cfg=cfg,
    )
    trace["assessment"] = model_dump_compat(assessment)

    live_allowed, live_reason, assessment = live_mode_allows_takeover(
        cfg=cfg,
        assessment=assessment,
    )
    changed_bindings = _unapplied_planner_bindings(bound_values, normalized_fields)
    trace["live"] = {
        "allowed": live_allowed,
        "reason": live_reason,
    }
    summary.update(
        {
            "planner_takeover_score": assessment.score,
            "planner_takeover_threshold": assessment.threshold,
            "planner_parser_risk": assessment.parser_risk,
            "planner_takeover_basis": "deterministic_retained",
        }
    )
    if live_allowed:
        summary["planner_takeover_basis"] = (
            "nominated_replay"
            if assessment.nominated_match and bool(formal_replay_trace.get("used_planner_candidates"))
            else "same_basis_fallback"
        )

    if mode == "shadow":
        summary["planner_reason"] = (
            sanitized_decision.reason
            or f"shadow formal replay selected {trace['retry']['selected_candidate_id'] or '无候选'}"
        )
    elif live_allowed:
        summary["planner_reason"] = sanitized_decision.reason or live_reason
    else:
        summary["planner_reason"] = (
            live_reason if changed_bindings and trace.get("unapplied_bindings")
            else sanitized_decision.reason or live_reason
        )

    trace["summary"] = summary

    if live_allowed:
        trace["final"] = {
            "selected_candidate_id": _coerce_text(getattr(retry_result, "selected_candidate_id", "")),
            "selection_source": "formal_replay",
        }
        attached_retry_result = _attach_planner_summary(
            retry_result,
            trace_id=trace_id,
            planner_summary=summary,
        )
        if binding_provenance:
            trace["applied_field_bindings"] = binding_provenance
        return PlannerExecutionResult(
            selection_result=attached_retry_result,
            selected_candidate=retry_candidate,
            selected_kb=retry_selected_kb,
            selection_context=planned_selection_context,
            note=_format_explanation_block(_planner_note_lines(summary)),
            trace=trace,
            effective_param=planned_param,
            applied_field_bindings=binding_provenance,
        )

    trace["final"] = {
        "selected_candidate_id": _coerce_text(getattr(selection_result, "selected_candidate_id", "")),
        "selection_source": "deterministic",
    }
    attached_result = _attach_planner_summary(selection_result, trace_id=trace_id, planner_summary=summary)
    return PlannerExecutionResult(
        selection_result=attached_result,
        selected_candidate=default_selected_candidate,
        selected_kb=default_selected_kb,
        selection_context=selection_context,
            note=_format_explanation_block(_planner_note_lines(summary)),
            trace=trace,
        )
