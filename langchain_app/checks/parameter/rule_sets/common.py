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
from typing import Any, Iterable, Mapping, Sequence, Tuple

from ..profiles.base import ProfileMatch


COMMON_VERIFICATION_STAGES: Tuple[str, ...] = (
    "parse_parameter_contract",
    "select_same_basis_kb_candidate",
    "verify_measurement_range",
    "verify_error_limit",
    "verify_uncertainty",
    "assemble_markdown_report",
)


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

    def semantic_whitelist(self) -> Tuple[str, ...]:
        return unique_ordered(self.semantic_targets)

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
        return [
            f"- 参数核验规则包: {self.rule_set.display_name} ({self.rule_set.rule_set_id})",
            f"- 匹配仪器 profile: {profile_text}",
            f"- 本次启用参数语义: {targets}",
            f"- 通用复用阶段: {', '.join(self.rule_set.common_stages)}",
        ]

