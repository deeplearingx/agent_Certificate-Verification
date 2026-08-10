#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Common rule-set primitives for parameter verification.

This layer is intentionally separate from instrument-specific rule files:
parser contracts, KB selection, range/error/uncertainty validators, and report
assembly are shared by all instruments; rule sets decide which semantic rules
are valid for a given instrument family.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Literal, Mapping, Sequence, Tuple

from ..profiles.base import ProfileMatch


COMMON_VERIFICATION_STAGES: Tuple[str, ...] = (
    "apply_cnas_scope_exclusion_mark",
    "parse_parameter_contract",
    "select_same_basis_kb_candidate",
    "verify_measurement_range",
    "verify_error_limit",
    "verify_uncertainty",
    "assemble_markdown_report",
)

# 知识库缺项时的判定口径：
# - "review": 已有同依据 KB、但单条参数无同能力项候选时进入人工复核（当前通用默认行为）。
# - "error":  仪器族要求把 KB 缺项视为前置条件失败（如必须有同规程能力项才允许核验）。
# - "fail":   仪器族要求把 KB 缺项直接判不合格（极少用，需谨慎）。
KbGapPolicy = Literal["review", "error", "fail"]


def unique_ordered(values: Iterable[str]) -> Tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        ordered.append(text)
    return tuple(ordered)


@dataclass(frozen=True)
class InstrumentRuleSet:
    """Executable rule package for one instrument family/profile group."""

    rule_set_id: str
    display_name: str
    family: str
    semantic_targets: Tuple[str, ...]
    profile_ids: Tuple[str, ...] = ()
    common_stages: Tuple[str, ...] = COMMON_VERIFICATION_STAGES
    special_policies: Mapping[str, str] = field(default_factory=dict)
    owner_hint: str = ""
    # ---- 阶段 A：仪器专属策略字段（默认空 = 走通用路径，不改变现有行为）----
    # subtype -> 字段提取策略名（如 GNSS 的 IQ 偏置探针、秒表的日差探针）。
    field_probes: Mapping[str, str] = field(default_factory=dict)
    # subtype -> 范围/误差比较模式（如频标稳定度用 Allan、普通频率用相对误差）。
    comparison_modes: Mapping[str, str] = field(default_factory=dict)
    # 知识库缺项时的判定口径，默认 "review"（与当前通用行为一致）。
    kb_gap_policy: KbGapPolicy = "review"
    # 仪器专属 LLM 提示词增量，默认空字符串 = 不追加。
    llm_context_hint: str = ""

    def semantic_whitelist(self) -> Tuple[str, ...]:
        return unique_ordered(self.semantic_targets)

    def probe_for(self, subtype: str) -> str:
        """返回某 subtype 的字段提取策略名；未配置则返回空串（走通用探针）。"""
        return self.field_probes.get(subtype, "")

    def comparison_mode_for(self, subtype: str) -> str:
        """返回某 subtype 的比较模式名；未配置则返回空串（走通用比较器）。"""
        return self.comparison_modes.get(subtype, "")

    def to_summary(self) -> dict[str, Any]:
        return {
            "rule_set_id": self.rule_set_id,
            "display_name": self.display_name,
            "family": self.family,
            "profile_ids": list(self.profile_ids),
            "semantic_targets": list(self.semantic_whitelist()),
            "common_stages": list(self.common_stages),
            "special_policies": dict(self.special_policies),
            "owner_hint": self.owner_hint,
            "field_probes": dict(self.field_probes),
            "comparison_modes": dict(self.comparison_modes),
            "kb_gap_policy": self.kb_gap_policy,
            "llm_context_hint": self.llm_context_hint,
        }


@dataclass(frozen=True)
class ParameterRuleContext:
    """Resolved rule context for one certificate/basis run."""

    rule_set: InstrumentRuleSet
    profile_matches: Tuple[ProfileMatch, ...] = ()

    @property
    def semantic_whitelist(self) -> Tuple[str, ...]:
        return self.rule_set.semantic_whitelist()

    @property
    def profile_ids(self) -> Tuple[str, ...]:
        return tuple(match.profile.profile_id for match in self.profile_matches)

    @property
    def kb_gap_policy(self) -> KbGapPolicy:
        return self.rule_set.kb_gap_policy

    @property
    def llm_context_hint(self) -> str:
        return self.rule_set.llm_context_hint

    def probe_for(self, subtype: str) -> str:
        return self.rule_set.probe_for(subtype)

    def comparison_mode_for(self, subtype: str) -> str:
        return self.rule_set.comparison_mode_for(subtype)

    def to_trace(self) -> dict[str, Any]:
        return {
            **self.rule_set.to_summary(),
            "matched_profiles": [
                {
                    "profile_id": match.profile.profile_id,
                    "display_name": match.profile.display_name,
                    "reason": match.reason,
                }
                for match in self.profile_matches
            ],
        }

    def report_lines(self) -> list[str]:
        profile_text = ", ".join(self.profile_ids) or "generic.default"
        targets = ", ".join(self.semantic_whitelist)
        lines = [
            f"- 参数核验规则包: {self.rule_set.display_name} ({self.rule_set.rule_set_id})",
            f"- 匹配仪器 profile: {profile_text}",
            f"- 本次启用参数语义: {targets}",
            f"- 通用复用阶段: {', '.join(self.rule_set.common_stages)}",
        ]
        # Stage A 策略字段：声明即在报告 trace 中可见，便于族 owner 确认其声明已生效。
        # 仅展示非默认值，不改变任何判定（默认 kb_gap_policy=review / 空提示词 = 现有行为）。
        rs = self.rule_set
        if rs.field_probes:
            probes = ", ".join(f"{k}={v}" for k, v in sorted(rs.field_probes.items()))
            lines.append(f"- 字段探针(field_probes): {probes}")
        if rs.comparison_modes:
            modes = ", ".join(f"{k}={v}" for k, v in sorted(rs.comparison_modes.items()))
            lines.append(f"- 比较模式(comparison_modes): {modes}")
        if rs.kb_gap_policy and rs.kb_gap_policy != "review":
            lines.append(f"- KB缺项口径(kb_gap_policy): {rs.kb_gap_policy}")
        if rs.llm_context_hint:
            lines.append(f"- LLM提示增量(llm_context_hint): {rs.llm_context_hint}")
        return lines

