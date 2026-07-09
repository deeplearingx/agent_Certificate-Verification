#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generic fallback parameter rule set."""

from __future__ import annotations

from ..profiles.base import InstrumentProfile
from .common import InstrumentRuleSet, unique_ordered


GENERIC_TARGETS = (
    "frequency_accuracy",
    "frequency_range",
    "reference_oscillator",
    "period_accuracy",
    "period_range",
    "count_accuracy",
    "input_sensitivity",
    "power_accuracy",
    "phase_noise",
    "modulation_quality",
    "dynamic_range",
    "spectral_purity",
    "cnr_consistency",
    "position_consistency",
    "vswr_accuracy",
    "impedance_accuracy",
)


def build_generic_rule_set(profile: InstrumentProfile) -> InstrumentRuleSet:
    semantic_targets = unique_ordered((*profile.semantic_targets, *GENERIC_TARGETS))
    return InstrumentRuleSet(
        rule_set_id=f"rule_set.{profile.profile_id}",
        display_name=f"通用参数核验流程 / {profile.display_name}",
        family="generic",
        profile_ids=(profile.profile_id,),
        semantic_targets=semantic_targets,
        special_policies={
            "fallback": "未识别到专属仪器族时启用通用参数语义，不做仪器专属字段重解释。",
            **dict(profile.special_policies),
        },
        owner_hint="generic",
    )

