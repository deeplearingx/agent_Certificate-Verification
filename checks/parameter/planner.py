#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Constrained LLM semantic planner for parameter selection."""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    from pydantic import BaseModel, ConfigDict, Field
except ImportError:  # pragma: no cover - pydantic v1 fallback
    from pydantic import BaseModel, Field

    ConfigDict = None


PLANNER_ALLOWED_ACTIONS = frozenset({"abstain", "suggest"})
PLANNER_CANONICAL_FIELDS = frozenset(
    {
        "measure_value",
        "reference_value",
        "error_value",
        "cert_u",
        "point_value",
        "condition_value",
    }
)
PLANNER_CONDITION_SLOTS = frozenset(
    {
        "frequency_condition",
        "offset_condition",
        "signal_condition",
        "modulation_condition",
    }
)
PLANNER_BINDABLE_FIELDS = frozenset(PLANNER_CANONICAL_FIELDS | PLANNER_CONDITION_SLOTS)
PLANNER_TRIGGER_RATIONALES = frozenset(
    {
        "unknown semantic",
        "same basis but no compatible candidate",
        "axis extraction ambiguous",
    }
)


def _coerce_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    return str(value).strip()


def _normalize_key(text: Any) -> str:
    return "".join(_coerce_text(text).lower().split())


def model_dump_compat(model: Any) -> Dict[str, Any]:
    if model is None:
        return {}
    if hasattr(model, "model_dump"):
        return dict(model.model_dump())
    if hasattr(model, "dict"):
        return dict(model.dict())
    return {}


class PlannerDecision(BaseModel):
    action: str = "abstain"
    semantic_target: str = ""
    field_bindings: Dict[str, str] = Field(default_factory=dict)
    candidate_ids: List[str] = Field(default_factory=list)
    confidence: float = 0.0
    reason: str = ""
    abstain_reason: str = ""

    if ConfigDict is not None:
        model_config = ConfigDict(extra="forbid")
    else:  # pragma: no cover - pydantic v1 fallback
        class Config:
            extra = "forbid"


class PlannerRequestResult(BaseModel):
    decision: Optional[PlannerDecision] = None
    request_ok: bool = False
    error_code: str = ""
    error_message: str = ""
    error_stage: str = ""

    if ConfigDict is not None:
        model_config = ConfigDict(extra="forbid")
    else:  # pragma: no cover - pydantic v1 fallback
        class Config:
            extra = "forbid"


def planner_mode(cfg: Any) -> str:
    mode = _coerce_text(getattr(cfg, "parameter_planner_mode", "live")).lower()
    return mode if mode in {"off", "shadow", "live"} else "live"


def planner_confidence_threshold(cfg: Any) -> float:
    value = getattr(cfg, "parameter_planner_confidence_threshold", 0.85)
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.85


def planner_candidate_limit(cfg: Any) -> int:
    value = getattr(cfg, "parameter_planner_candidate_limit", 20)
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = 20
    return max(1, min(parsed, 50))


def should_trigger_planner(
    *,
    selection_result: Any,
    cfg: Any,
    llm_client: Any = None,
) -> bool:
    if planner_mode(cfg) == "off":
        return False
    if not getattr(cfg, "use_llm_verification", False):
        return False
    if selection_result is None or getattr(selection_result, "selected_candidate", None) is not None:
        return False

    audit = getattr(selection_result, "audit", None)
    cert_point = getattr(selection_result, "cert_point", None)
    rationale = _coerce_text(getattr(audit, "rationale", "")).lower()
    semantic_target = _coerce_text(getattr(cert_point, "semantic_target", "")).lower()
    notes = tuple(getattr(cert_point, "normalization_notes", ()) or ())
    has_axis_ambiguity = any("axis extraction ambiguous" in _coerce_text(note).lower() for note in notes)
    has_unit_mismatch = any("unit family mismatch" in _coerce_text(note).lower() for note in notes)

    if semantic_target == "unknown":
        return True
    if rationale in PLANNER_TRIGGER_RATIONALES:
        return True
    if "unit family mismatch" in rationale:
        return True
    if has_axis_ambiguity:
        return True
    if has_unit_mismatch:
        return True
    return False


def build_raw_field_summary(raw_fields: Dict[str, Any]) -> List[Dict[str, str]]:
    summary: List[Dict[str, str]] = []
    for header, value in (raw_fields or {}).items():
        header_text = _coerce_text(header)
        value_text = _coerce_text(value)
        if not header_text or not value_text:
            continue
        summary.append({"header": header_text, "value": value_text})
    return summary


def _format_candidate_uncertainty(source: Dict[str, Any]) -> str:
    uncertainty = source.get("uncertainty")
    if isinstance(uncertainty, dict):
        for key in ("value_display", "value", "text", "raw"):
            text = _coerce_text(uncertainty.get(key))
            if text:
                return text
    return _coerce_text(source.get("u_text"))


def build_candidate_summaries(
    selection_result: Any,
    *,
    limit: int = 20,
) -> List[Dict[str, str]]:
    ranked_candidates = list(getattr(selection_result, "ranked_candidates", []) or [])
    basis_candidates = list(getattr(selection_result, "basis_candidates", []) or [])
    ordered_candidates: List[Any] = []
    seen_ids = set()

    for candidate in ranked_candidates + basis_candidates:
        candidate_id = _coerce_text(getattr(candidate, "candidate_id", ""))
        if not candidate_id or candidate_id in seen_ids:
            continue
        seen_ids.add(candidate_id)
        ordered_candidates.append(candidate)
        if len(ordered_candidates) >= limit:
            break

    summaries: List[Dict[str, str]] = []
    for candidate in ordered_candidates:
        source = getattr(candidate, "source", {}) or {}
        summaries.append(
            {
                "candidate_id": _coerce_text(getattr(candidate, "candidate_id", "")),
                "measured": _coerce_text(getattr(candidate, "measured", "")),
                "capability_target": _coerce_text(getattr(candidate, "capability_target", "")),
                "result_quantity": _coerce_text(getattr(candidate, "result_quantity", "")),
                "condition_axis": _coerce_text(getattr(candidate, "condition_axis", "")),
                "measure_range_text": _coerce_text(source.get("measure_range_text")),
                "u_text": _format_candidate_uncertainty(source),
            }
        )
    return summaries


def _build_prompt(
    *,
    criterion: str,
    param_name: str,
    section_label: str,
    parser_meta: Dict[str, Any],
    normalized_fields: Dict[str, Any],
    raw_field_summary: List[Dict[str, str]],
    deterministic_rationale: str,
    candidate_summaries: List[Dict[str, str]],
    semantic_whitelist: Sequence[str],
) -> str:
    return "\n".join(
        [
            "你是受约束的参数语义规划器。",
            "只能输出结构化规划，不得输出 PASS/FAIL，不得编造候选或白名单外语义标签。",
            "如果把握不足，必须 action=abstain。",
            f"依据: {criterion}",
            f"参数名: {param_name}",
            f"章节标签: {section_label}",
            f"parser_meta: {json.dumps(parser_meta, ensure_ascii=False, sort_keys=True)}",
            f"normalized_fields: {json.dumps(normalized_fields, ensure_ascii=False, sort_keys=True)}",
            f"raw_field_summary: {json.dumps(raw_field_summary, ensure_ascii=False)}",
            f"deterministic_selector_rationale: {deterministic_rationale}",
            f"candidate_summaries(topk): {json.dumps(candidate_summaries, ensure_ascii=False)}",
            f"semantic_target_whitelist: {json.dumps(list(semantic_whitelist), ensure_ascii=False)}",
            f"bindable_fields: {json.dumps(sorted(PLANNER_BINDABLE_FIELDS), ensure_ascii=False)}",
            "约束：",
            "1. action 只能是 abstain 或 suggest。",
            "2. semantic_target 必须来自白名单。",
            "3. field_bindings 的 value 只能引用 raw_field_summary 里的 header。",
            "4. candidate_ids 只能引用 candidate_summaries 里的 candidate_id，最多 3 个。",
            "5. confidence 取 0 到 1。",
        ]
    )


def request_planner_decision(
    *,
    llm_client: Any,
    criterion: str,
    param_name: str,
    section_label: str,
    parser_meta: Dict[str, Any],
    normalized_fields: Dict[str, Any],
    raw_field_summary: List[Dict[str, str]],
    deterministic_rationale: str,
    candidate_summaries: List[Dict[str, str]],
    semantic_whitelist: Sequence[str],
) -> PlannerRequestResult:
    if llm_client is None:
        return PlannerRequestResult(
            decision=None,
            request_ok=False,
            error_code="ClientUnavailable",
            error_message="planner client unavailable",
            error_stage="client_missing",
        )
    prompt = _build_prompt(
        criterion=criterion,
        param_name=param_name,
        section_label=section_label,
        parser_meta=parser_meta,
        normalized_fields=normalized_fields,
        raw_field_summary=raw_field_summary,
        deterministic_rationale=deterministic_rationale,
        candidate_summaries=candidate_summaries,
        semantic_whitelist=semantic_whitelist,
    )
    try:
        decision = llm_client.invoke_structured(
            user_prompt=prompt,
            output_model=PlannerDecision,
            system_prompt=(
                "你只输出受约束的参数语义规划。"
                "不得输出 PASS/FAIL，不得编造 header、candidate_id 或白名单外 semantic_target。"
            ),
        )
        if decision is None:
            return PlannerRequestResult(
                decision=None,
                request_ok=False,
                error_code="EmptyResponseError",
                error_message="planner returned empty structured response",
                error_stage="structured_parse",
            )
        return PlannerRequestResult(decision=decision, request_ok=True)
    except Exception as exc:
        from langchain_app.core.llm_client import describe_llm_exception

        details = describe_llm_exception(exc)
        return PlannerRequestResult(
            decision=None,
            request_ok=False,
            error_code=details["error_code"],
            error_message=details["error_message"],
            error_stage=details["error_stage"],
        )


def validate_planner_decision(
    *,
    request_result: PlannerRequestResult,
    semantic_whitelist: Sequence[str],
    raw_field_summary: List[Dict[str, str]],
    candidate_summaries: List[Dict[str, str]],
) -> Tuple[bool, str, Optional[PlannerDecision]]:
    if request_result is None or not request_result.request_ok:
        stage = _coerce_text(getattr(request_result, "error_stage", ""))
        if stage == "client_missing":
            return False, "planner client unavailable", None
        if stage == "client_init":
            return False, "planner init failed", None
        if stage == "structured_parse":
            return False, "planner structured parse failed", None
        return False, "planner request failed", None

    decision = request_result.decision
    if decision is None:
        return False, "planner structured parse failed", None
    payload = model_dump_compat(decision)
    action = _coerce_text(payload.get("action")).lower()
    if action not in PLANNER_ALLOWED_ACTIONS:
        return False, "planner action rejected", None

    try:
        confidence = float(payload.get("confidence", 0.0))
    except (TypeError, ValueError):
        return False, "planner confidence rejected", None
    if confidence < 0.0 or confidence > 1.0:
        return False, "planner confidence rejected", None

    raw_header_lookup = {
        _coerce_text(entry.get("header")): _coerce_text(entry.get("header"))
        for entry in raw_field_summary
        if _coerce_text(entry.get("header"))
    }
    raw_header_norm_lookup = {
        _normalize_key(header): header for header in raw_header_lookup
    }
    candidate_id_lookup = {
        _coerce_text(entry.get("candidate_id")): _coerce_text(entry.get("candidate_id"))
        for entry in candidate_summaries
        if _coerce_text(entry.get("candidate_id"))
    }

    if action == "abstain":
        sanitized = PlannerDecision(
            action="abstain",
            semantic_target="",
            field_bindings={},
            candidate_ids=[],
            confidence=confidence,
            reason=_coerce_text(payload.get("reason")),
            abstain_reason=_coerce_text(payload.get("abstain_reason")) or _coerce_text(payload.get("reason")),
        )
        return True, "planner abstained", sanitized

    semantic_target = _coerce_text(payload.get("semantic_target"))
    if semantic_target not in semantic_whitelist:
        return False, "planner semantic target rejected", None

    field_bindings: Dict[str, str] = {}
    raw_bindings = payload.get("field_bindings") or {}
    if not isinstance(raw_bindings, dict):
        raw_bindings = {}
    for target, source_header in raw_bindings.items():
        bind_target = _coerce_text(target)
        bind_source = _coerce_text(source_header)
        if bind_target not in PLANNER_BINDABLE_FIELDS:
            continue
        resolved_header = raw_header_lookup.get(bind_source)
        if resolved_header is None:
            resolved_header = raw_header_norm_lookup.get(_normalize_key(bind_source))
        if resolved_header is None:
            continue
        field_bindings[bind_target] = resolved_header

    candidate_ids: List[str] = []
    raw_candidate_ids = payload.get("candidate_ids") or []
    if not isinstance(raw_candidate_ids, list):
        return False, "planner candidate ids rejected", None
    for candidate_id in raw_candidate_ids[:3]:
        candidate_text = _coerce_text(candidate_id)
        if not candidate_text:
            continue
        resolved_candidate_id = candidate_id_lookup.get(candidate_text)
        if resolved_candidate_id is None:
            return False, "planner candidate ids rejected", None
        if resolved_candidate_id not in candidate_ids:
            candidate_ids.append(resolved_candidate_id)

    sanitized = PlannerDecision(
        action="suggest",
        semantic_target=semantic_target,
        field_bindings=field_bindings,
        candidate_ids=candidate_ids,
        confidence=confidence,
        reason=_coerce_text(payload.get("reason")),
        abstain_reason="",
    )
    return True, "planner suggestion accepted", sanitized


def live_mode_allows_takeover(
    *,
    cfg: Any,
    decision: Optional[PlannerDecision],
    retry_result: Any,
    validation_ok: bool,
    replay_used_planner_candidates: bool = False,
    fallback_reason: str = "",
    replay_subtype: str = "",
) -> Tuple[bool, str]:
    if planner_mode(cfg) != "live":
        return False, "planner mode is not live"
    if not validation_ok or decision is None or decision.action != "suggest":
        return False, "planner suggestion unavailable"
    if retry_result is None or getattr(retry_result, "selected_candidate", None) is None:
        return False, "planner replay produced no candidate"

    selected_candidate_id = _coerce_text(getattr(retry_result, "selected_candidate_id", ""))
    nominated_candidate_ids = set(decision.candidate_ids)
    nominated_match = bool(selected_candidate_id and selected_candidate_id in nominated_candidate_ids)
    if decision.confidence < planner_confidence_threshold(cfg):
        # 功率分辨力这类行里，formal replay 已经稳定命中 planner 提名候选，
        # 再单靠固定置信度阈值把结果打回 REVIEW 会制造假保守。
        if replay_subtype != "power_resolution" or not nominated_match:
            return False, "planner confidence below threshold"

    cert_point = getattr(retry_result, "cert_point", None)
    notes = tuple(getattr(cert_point, "normalization_notes", ()) or ())
    lowered_notes = tuple(_coerce_text(note).lower() for note in notes)
    if any("unit family mismatch" in note for note in lowered_notes):
        return False, "planner replay introduced unit mismatch"
    if any("axis extraction ambiguous" in note for note in lowered_notes):
        return False, "planner replay introduced axis ambiguity"

    audit = getattr(retry_result, "audit", None)
    rationale = _coerce_text(getattr(audit, "rationale", "")).lower()
    if rationale == "axis extraction ambiguous":
        return False, "planner replay remained axis ambiguous"
    if decision.candidate_ids and selected_candidate_id not in set(decision.candidate_ids):
        if not fallback_reason:
            return False, "planner replay fell outside nominated candidates without fallback reason"
        if replay_used_planner_candidates:
            return False, "planner replay selected incompatible nominated candidate"
        return True, f"planner live takeover allowed via fallback: {fallback_reason}"
    return True, "planner live takeover allowed"
