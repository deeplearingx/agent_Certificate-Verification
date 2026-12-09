#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Agent 产出 → 确定性规则 的反哺回路。

planner / semantic-auditor 在运行时把决策写进 trace（sidecar JSON）。本模块把这些
**agent 决策**聚合成**确定性规则提案**（给某语义目标补 section_alias、提示优先级缺口），
供人工 review 后并入 knowledge/rules.py::SEMANTIC_CATALOG —— 让 LLM 的泛化力沉淀为
可复现、可单测的确定性规则，而不是停留在运行时黑箱。

闭环：确定性打分(主判定) → 低置信/可疑触发 agent(兜底) → agent 决策入 trace
      → 本模块聚合成规则提案 → 人工 review 并入 catalog → 下次确定性命中(无需 agent)。

纯解析 + 聚合，不调用任何 LLM、不依赖运行时状态，可对历史 trace 离线跑。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..foundation.text_utils import coerce_text as _coerce_text
from ..knowledge.rules import SEMANTIC_CATALOG
from ..knowledge.semantic import _SEMANTIC_RULE_PRIORITY


# planner_takeover_basis 中代表"确定性保留(未接管)"的值
_DETERMINISTIC_BASES = {"", "deterministic_retained", "shadow_retained"}


@dataclass(frozen=True)
class AgentSuggestion:
    """从单条 trace 抽出的一条 agent 建议。"""

    source: str            # "planner" | "auditor"
    semantic_target: str   # agent 建议/接管的语义目标
    title: str             # 参数行标题（候选别名来源）
    confidence: float
    applied: bool          # 是否真的接管/采纳
    basis_code: str = ""
    signals: Tuple[str, ...] = ()
    document_key: str = ""
    conditions: Tuple[str, ...] = ()
    source_example: str = ""
    confusable_examples: Tuple[str, ...] = ()


@dataclass
class RuleProposal:
    """聚合后的一条确定性规则提案。"""

    semantic_target: str
    alias_candidate: str          # 规范化标题，建议加入该目标的 section_aliases
    support_count: int = 0
    applied_count: int = 0
    sources: set = field(default_factory=set)
    confidences: List[float] = field(default_factory=list)
    example_basis_codes: List[str] = field(default_factory=list)
    application_conditions: List[str] = field(default_factory=list)
    source_examples: List[str] = field(default_factory=list)
    confusable_examples: List[str] = field(default_factory=list)
    supporting_documents: set = field(default_factory=set)
    applied_documents: set = field(default_factory=set)

    @property
    def avg_confidence(self) -> float:
        return round(sum(self.confidences) / len(self.confidences), 3) if self.confidences else 0.0

    @property
    def max_confidence(self) -> float:
        return round(max(self.confidences), 3) if self.confidences else 0.0

    @property
    def priority_missing(self) -> bool:
        """目标未登记到 _SEMANTIC_RULE_PRIORITY → 易被通用目标抢路由，需在提案中提示。"""
        return self.semantic_target not in _SEMANTIC_RULE_PRIORITY


def _normalize_title(title: str) -> str:
    return _coerce_text(title).strip().lower()


def existing_aliases_by_target() -> Dict[str, Tuple[str, ...]]:
    """从 SEMANTIC_CATALOG 取每个目标已有的 section_aliases（小写）。"""
    out: Dict[str, Tuple[str, ...]] = {}
    for target, spec in SEMANTIC_CATALOG.items():
        aliases = tuple(_coerce_text(a).lower() for a in spec.get("section_aliases", ()) if _coerce_text(a))
        out[target] = aliases
    return out


def _already_recognized(title_norm: str, aliases: Sequence[str]) -> bool:
    """与识别层一致：任一已有别名是标题子串 → 已可识别，无需提案。"""
    return any(alias and alias in title_norm for alias in aliases)


def _suggestion_from_trace(trace: Dict[str, Any]) -> Optional[AgentSuggestion]:
    summary = trace.get("summary") or {}
    title = _coerce_text(trace.get("param_name"))
    basis = _coerce_text(trace.get("basis_code"))
    document_key = _coerce_text(trace.get("source_document_key") or trace.get("certificate_id") or trace.get("trace_id"))
    raw_fields = trace.get("raw_field_summary") or []
    raw_example = "; ".join(
        f"{_coerce_text(item.get('header'))}={_coerce_text(item.get('value'))}"
        for item in raw_fields[:4]
        if isinstance(item, dict) and _coerce_text(item.get("header")) and _coerce_text(item.get("value"))
    )
    source_example = f"{title}；{raw_example}" if raw_example else title
    candidate_summaries = [item for item in (trace.get("candidate_summaries") or []) if isinstance(item, dict)]
    decision = trace.get("decision") or {}

    def evidence_for(target: str, selected_ids: Sequence[str]) -> tuple[Tuple[str, ...], Tuple[str, ...]]:
        selected = [
            item for item in candidate_summaries
            if _coerce_text(item.get("candidate_id")) in selected_ids
        ]
        if not selected:
            selected = [item for item in candidate_summaries if _coerce_text(item.get("capability_target")) == target][:1]
        conditions = tuple(dict.fromkeys(
            _coerce_text(item.get("condition_evidence") or item.get("condition_value"))
            for item in selected
            if _coerce_text(item.get("condition_evidence") or item.get("condition_value"))
        ))
        confusables = tuple(dict.fromkeys(
            " / ".join(
                part for part in (
                    _coerce_text(item.get("measured")),
                    _coerce_text(item.get("capability_target")),
                    _coerce_text(item.get("condition_evidence")),
                ) if part
            )
            for item in candidate_summaries
            if _coerce_text(item.get("capability_target"))
            and _coerce_text(item.get("capability_target")) != target
        ))
        return conditions, confusables[:3]
    if not title:
        return None

    if _coerce_text(trace.get("trace_kind")) == "semantic_auditor":
        target = _coerce_text(summary.get("semantic_auditor_suggested_target"))
        action = _coerce_text(summary.get("semantic_auditor_action"))
        if not target or action in {"abstain", "invalid", ""}:
            return None
        selected_ids = [
            _coerce_text(value)
            for value in (summary.get("semantic_auditor_replay_selected_candidate_id"),)
            if _coerce_text(value)
        ]
        conditions, confusables = evidence_for(target, selected_ids)
        return AgentSuggestion(
            source="auditor",
            semantic_target=target,
            title=title,
            confidence=float(summary.get("semantic_auditor_confidence") or 0.0),
            applied=bool(summary.get("semantic_auditor_applied")),
            basis_code=basis,
            signals=tuple(trace.get("suspicion_signals") or ()),
            document_key=document_key,
            conditions=conditions,
            source_example=source_example,
            confusable_examples=confusables,
        )

    # 否则按 planner trace 解析
    target = _coerce_text(summary.get("planner_semantic_target"))
    action = _coerce_text(summary.get("planner_action"))
    if not target or action in {"abstain", "invalid", ""}:
        return None
    takeover_basis = _coerce_text(summary.get("planner_takeover_basis"))
    selected_ids = [
        _coerce_text(value)
        for value in (summary.get("planner_candidate_ids") or decision.get("candidate_ids") or [])
        if _coerce_text(value)
    ]
    conditions, confusables = evidence_for(target, selected_ids)
    return AgentSuggestion(
        source="planner",
        semantic_target=target,
        title=title,
        confidence=float(summary.get("planner_confidence") or 0.0),
        applied=takeover_basis not in _DETERMINISTIC_BASES,
        basis_code=basis,
        document_key=document_key,
        conditions=conditions,
        source_example=source_example,
        confusable_examples=confusables,
    )


def iter_suggestions(traces: Iterable[Dict[str, Any]]) -> List[AgentSuggestion]:
    out: List[AgentSuggestion] = []
    for trace in traces:
        if not isinstance(trace, dict):
            continue
        suggestion = _suggestion_from_trace(trace)
        if suggestion is not None:
            out.append(suggestion)
    return out


def build_rule_proposals(
    traces: Iterable[Dict[str, Any]],
    *,
    min_confidence: float = 0.0,
    require_applied: bool = False,
    existing_aliases: Optional[Dict[str, Tuple[str, ...]]] = None,
) -> List[RuleProposal]:
    """把 agent 建议聚合成去重后的规则提案（已被现有别名识别的标题自动过滤）。"""
    aliases_map = existing_aliases if existing_aliases is not None else existing_aliases_by_target()
    by_key: Dict[Tuple[str, str], RuleProposal] = {}
    for s in iter_suggestions(traces):
        if s.confidence < min_confidence:
            continue
        if require_applied and not s.applied:
            continue
        title_norm = _normalize_title(s.title)
        if not title_norm:
            continue
        if _already_recognized(title_norm, aliases_map.get(s.semantic_target, ())):
            continue  # 现有确定性规则已能识别，无需提案
        key = (s.semantic_target, title_norm)
        prop = by_key.get(key)
        if prop is None:
            prop = RuleProposal(semantic_target=s.semantic_target, alias_candidate=title_norm)
            by_key[key] = prop
        is_new_document = s.document_key not in prop.supporting_documents
        if is_new_document:
            prop.supporting_documents.add(s.document_key)
            prop.support_count += 1
            prop.confidences.append(s.confidence)
        if s.applied and s.document_key not in prop.applied_documents:
            prop.applied_documents.add(s.document_key)
            prop.applied_count += 1
        prop.sources.add(s.source)
        for condition in s.conditions:
            if condition not in prop.application_conditions:
                prop.application_conditions.append(condition)
        if s.source_example and s.source_example not in prop.source_examples:
            prop.source_examples.append(s.source_example)
        for example in s.confusable_examples:
            if example not in prop.confusable_examples:
                prop.confusable_examples.append(example)
        if s.basis_code and s.basis_code not in prop.example_basis_codes:
            prop.example_basis_codes.append(s.basis_code)

    # 排序：先按"是否接管过 + 支持数 + 平均置信"降序，便于优先 review 强证据项。
    return sorted(
        by_key.values(),
        key=lambda p: (p.applied_count, p.support_count, p.avg_confidence),
        reverse=True,
    )


def load_trace_payloads(trace_dir: str | Path) -> List[Dict[str, Any]]:
    """加载某目录下所有 trace sidecar，返回扁平 trace 列表。"""
    traces: List[Dict[str, Any]] = []
    root = Path(trace_dir)
    if not root.exists():
        return traces
    for path in sorted(root.rglob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if isinstance(payload, dict):
            traces.extend(t for t in (payload.get("traces") or []) if isinstance(t, dict))
        elif isinstance(payload, list):
            traces.extend(t for t in payload if isinstance(t, dict))
    return traces


def render_proposals_markdown(proposals: Sequence[RuleProposal]) -> str:
    if not proposals:
        return "# 确定性规则提案\n\n（无：现有别名已覆盖全部 agent 接管的标题。）\n"
    lines = [
        "# 确定性规则提案（agent → SEMANTIC_CATALOG）",
        "",
        "> 由 planner/auditor trace 聚合。**人工 review 后**把 alias 加入对应目标的",
        "> `section_aliases`；标 ⚠ 的目标还需在 `_SEMANTIC_RULE_PRIORITY` 补优先级。",
        "",
        "| 语义目标 | 建议新增别名 | 支持数 | 接管数 | 平均/最高置信 | 来源 | 样例依据 | 适用条件 | 原文样例 | 易混淆反例 | 优先级 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for p in proposals:
        prio = "⚠ 缺失" if p.priority_missing else "已登记"
        sources = "/".join(sorted(p.sources))
        examples = ", ".join(p.example_basis_codes[:3]) or "—"
        conditions = "；".join(p.application_conditions[:3]) or "—"
        source_examples = "；".join(p.source_examples[:2]) or "—"
        confusables = "；".join(p.confusable_examples[:3]) or "—"
        lines.append(
            f"| `{p.semantic_target}` | {p.alias_candidate} | {p.support_count} | "
            f"{p.applied_count} | {p.avg_confidence}/{p.max_confidence} | {sources} | {examples} | "
            f"{conditions} | {source_examples} | {confusables} | {prio} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    import sys

    # Windows 控制台默认 gbk，无法打印 ⚠ 等字符；尽力切到 utf-8。
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="从 planner/auditor trace 生成确定性规则提案")
    parser.add_argument("trace_dir", help="trace sidecar 目录，如 final_reports/_planner_traces")
    parser.add_argument("--min-confidence", type=float, default=0.0)
    parser.add_argument("--require-applied", action="store_true", help="仅纳入真正接管的建议")
    parser.add_argument("-o", "--output", help="提案 Markdown 输出路径（默认打印到 stdout）")
    args = parser.parse_args(argv)

    traces = load_trace_payloads(args.trace_dir)
    proposals = build_rule_proposals(
        traces, min_confidence=args.min_confidence, require_applied=args.require_applied
    )
    md = render_proposals_markdown(proposals)
    if args.output:
        Path(args.output).write_text(md, encoding="utf-8")
        print(f"wrote {len(proposals)} proposal(s) -> {args.output}")
    else:
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
