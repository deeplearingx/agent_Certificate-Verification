#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Time/frequency instrument rule sets."""

from __future__ import annotations

from ..profiles.base import InstrumentProfile
from .common import InstrumentRuleSet, unique_ordered


TIME_FREQUENCY_COMMON_TARGETS = (
    "frequency_accuracy",
    "frequency_range",
    "period_accuracy",
    "period_range",
    "count_accuracy",
    "input_sensitivity",
    "reference_oscillator",
)


def build_time_frequency_rule_set(profile: InstrumentProfile) -> InstrumentRuleSet:
    semantic_targets = unique_ordered((*profile.semantic_targets, *TIME_FREQUENCY_COMMON_TARGETS))
    return InstrumentRuleSet(
        rule_set_id=f"rule_set.{profile.profile_id}",
        display_name=f"时间频率核验流程 / {profile.display_name}",
        family="time_frequency",
        profile_ids=(profile.profile_id,),
        semantic_targets=semantic_targets,
        special_policies={
            "shared": "复用通用范围、误差、不确定度判定器；按 semantic_target/subtype 切换字段探针。",
            **dict(profile.special_policies),
        },
        owner_hint="time_frequency",
    )

