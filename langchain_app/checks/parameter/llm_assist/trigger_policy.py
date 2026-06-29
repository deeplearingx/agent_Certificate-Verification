#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""语义审计员(semantic-auditor)触发策略 —— 结构化声明版。

把原先散落在 runtime.py 里 7 段 ad-hoc `if signals.append(...)` 的可疑信号检测，
收口为**声明式的信号检测器表** + 类型化决策对象，便于：
  - 新增/调整触发信号（加一个 detector，不改主流程）；
  - 把"为什么触发"结构化输出到 trace，供 feedback.py 反哺成确定性规则；
  - 单测逐信号覆盖。

行为与原 _semantic_auditor_signal_list / _should_trigger_semantic_auditor 等价：
检测顺序、信号名、可重放集合、min_signals 门槛均保持一致。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..foundation.text_utils import coerce_text as _coerce_text


@dataclass(frozen=True)
class SignalContext:
    """触发信号检测所需的一行上下文（只读）。"""

    selection_result: Any
    parser_meta: Dict[str, Any]
    selected_kb: Any = None
    range_result: Optional[Dict[str, Any]] = None
    error_result: Optional[Dict[str, Any]] = None
    u_result: Optional[Dict[str, Any]] = None

    # ---- 派生只读视图（避免每个 detector 重复 getattr）----
    @property
    def audit(self) -> Any:
        return getattr(self.selection_result, "audit", None)

    @property
    def cert_point(self) -> Any:
        return getattr(self.selection_result, "cert_point", None)

    @property
    def rationale(self) -> str:
        return _coerce_text(getattr(self.audit, "rationale", "")).lower()

    @property
    def section_rule(self) -> str:
        return _coerce_text(
            self.parser_meta.get("section_hint_rule") or self.parser_meta.get("section_rule")
        ).lower()

    @property
    def semantic_target(self) -> str:
        return _coerce_text(getattr(self.cert_point, "semantic_target", "")).lower()

    @property
    def unit_family(self) -> str:
        return _coerce_text(getattr(self.cert_point, "unit_family", "")).lower()


@dataclass(frozen=True)
class TriggerSignal:
    """一条结构化可疑信号。"""

    name: str
    replayable: bool
    detail: str = ""


@dataclass(frozen=True)
class TriggerDecision:
    """审计员触发决策（结构化结果）。"""

    should_trigger: bool
    signals: Tuple[TriggerSignal, ...] = ()
    gate_reason: str = ""
    min_signals: int = 2
    replayable_count: int = 0

    @property
    def signal_names(self) -> List[str]:
        return [s.name for s in self.signals]


# ---- 声明式信号检测器：(name, replayable, detector) ----
# detector(ctx) -> 命中时返回 detail 字符串(可为空串)，未命中返回 None。

def _d_fallback_cross_target(ctx: SignalContext) -> Optional[str]:
    if _coerce_text(getattr(ctx.audit, "selected_target_relation", "")) == "fallback_cross_target":
        return "选中候选为跨目标回落"
    return None


def _d_semantic_section_conflict(ctx: SignalContext) -> Optional[str]:
    sr, st = ctx.section_rule, ctx.semantic_target
    if sr and sr != "unknown" and st and st != "unknown" and sr != st:
        return f"章节规则({sr}) 与语义目标({st}) 冲突"
    return None


def _d_candidate_target_mismatch(ctx: SignalContext) -> Optional[str]:
    if ctx.selected_kb is None:
        return None
    candidate_target = _coerce_text(getattr(ctx.selected_kb, "capability_target", "")).lower()
    if candidate_target and ctx.semantic_target and candidate_target != ctx.semantic_target:
        return f"候选能力目标({candidate_target}) 与语义目标({ctx.semantic_target}) 不一致"
    return None


def _d_unit_family_mismatch(ctx: SignalContext) -> Optional[str]:
    notes = tuple(getattr(ctx.cert_point, "normalization_notes", ()) or ())
    if any("unit family mismatch" in _coerce_text(note).lower() for note in notes) or (
        "unit family mismatch" in ctx.rationale
    ):
        return "单位族不匹配"
    return None


def _d_candidate_gap(ctx: SignalContext) -> Optional[str]:
    if ctx.rationale.startswith("same basis but no compatible candidate") or ctx.rationale.startswith(
        "same basis missing kb subtype"
    ):
        return "同依据无兼容候选"
    return None


def _d_uncertainty_only_incompatibility(ctx: SignalContext) -> Optional[str]:
    rr, er, ur = ctx.range_result, ctx.error_result, ctx.u_result
    if (
        rr is not None
        and er is not None
        and ur is not None
        and _coerce_text(rr.get("status")) == "PASS"
        and _coerce_text(er.get("status")) == "PASS"
        and _coerce_text(ur.get("status")) in {"REVIEW", "FAIL"}
    ):
        return "仅不确定度不相容（范围/误差均 PASS）"
    return None


def _d_unknown_unit_family(ctx: SignalContext) -> Optional[str]:
    if ctx.unit_family == "unknown":
        return "单位族未知"
    return None


# 顺序与原 _semantic_auditor_signal_list 逐段一致；replayable 与原 frozenset 一致。
AUDITOR_SIGNAL_DETECTORS: Tuple[Tuple[str, bool, Callable[[SignalContext], Optional[str]]], ...] = (
    ("fallback_cross_target", True, _d_fallback_cross_target),
    ("semantic_section_conflict", True, _d_semantic_section_conflict),
    ("candidate_target_mismatch", True, _d_candidate_target_mismatch),
    ("unit_family_mismatch", True, _d_unit_family_mismatch),
    ("candidate_gap", True, _d_candidate_gap),
    ("uncertainty_only_incompatibility", False, _d_uncertainty_only_incompatibility),
    ("unknown_unit_family", True, _d_unknown_unit_family),
)

REPLAYABLE_SIGNALS = frozenset(name for name, replayable, _ in AUDITOR_SIGNAL_DETECTORS if replayable)


def detect_signals(ctx: SignalContext) -> Tuple[TriggerSignal, ...]:
    """逐检测器跑一遍，返回去重后的结构化信号（保持声明顺序）。"""
    if ctx.selection_result is None:
        return ()
    seen: set = set()
    out: List[TriggerSignal] = []
    for name, replayable, detector in AUDITOR_SIGNAL_DETECTORS:
        if name in seen:
            continue
        detail = detector(ctx)
        if detail is None:
            continue
        seen.add(name)
        out.append(TriggerSignal(name=name, replayable=replayable, detail=detail))
    return tuple(out)


def _review_is_replayable(
    signals: Sequence[TriggerSignal],
    *,
    source_anomaly: Optional[Dict[str, Any]] = None,
    semantic_ambiguity: Optional[Dict[str, Any]] = None,
) -> bool:
    if dict(source_anomaly or {}).get("detected"):
        return False
    replayable = [s for s in signals if s.replayable]
    if dict(semantic_ambiguity or {}).get("detected") and not replayable:
        return False
    return bool(replayable)


def evaluate_auditor_trigger(
    ctx: SignalContext,
    *,
    auditor_mode: str,
    min_signals: int = 2,
    source_anomaly: Optional[Dict[str, Any]] = None,
    semantic_ambiguity: Optional[Dict[str, Any]] = None,
) -> TriggerDecision:
    """结构化触发决策（与原 _should_trigger_semantic_auditor 等价）。

    前置门：mode==off / 无选择结果 / 已 llm_fallback / 章节或目标 unknown → 不触发。
    再按可重放信号数 ≥ max(1, min_signals) 判触发。
    """
    if auditor_mode == "off":
        return TriggerDecision(False, (), "auditor mode off", min_signals)
    if ctx.selection_result is None:
        return TriggerDecision(False, (), "no selection result", min_signals)
    if str(ctx.parser_meta.get("llm_fallback_applied") or "").strip():
        return TriggerDecision(False, (), "llm fallback already applied", min_signals)
    if ctx.section_rule == "unknown":
        return TriggerDecision(False, (), "section rule unknown", min_signals)
    if ctx.semantic_target == "unknown":
        return TriggerDecision(False, (), "semantic target unknown", min_signals)

    signals = detect_signals(ctx)
    if not _review_is_replayable(
        signals, source_anomaly=source_anomaly, semantic_ambiguity=semantic_ambiguity
    ):
        return TriggerDecision(False, signals, "no replayable signal", min_signals)

    replayable_count = sum(1 for s in signals if s.replayable)
    threshold = max(1, min_signals)
    return TriggerDecision(
        should_trigger=replayable_count >= threshold,
        signals=signals,
        gate_reason="triggered" if replayable_count >= threshold else "below min_signals",
        min_signals=min_signals,
        replayable_count=replayable_count,
    )
