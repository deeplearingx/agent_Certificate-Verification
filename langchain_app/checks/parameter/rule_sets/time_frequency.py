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

# 时间频率族的字段探针 / 比较模式声明（subtype -> 策略名）。
# 当前由 semantic_rules handler 经 rule_context 读取，用于诊断与后续按 subtype 分流；
# 行为上仍复用通用判定，声明本身不改变 PASS/FAIL 结论。
TIME_FREQUENCY_FIELD_PROBES = {
    "reference_oscillator": "reference_oscillator_frequency_probe",
    "input_sensitivity": "sensitivity_composite_probe",
}
TIME_FREQUENCY_COMPARISON_MODES = {
    "reference_oscillator": "reference_oscillator_range_with_ambiguity_guard",
    "input_sensitivity": "input_sensitivity_composite_range",
}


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
        field_probes=dict(TIME_FREQUENCY_FIELD_PROBES),
        comparison_modes=dict(TIME_FREQUENCY_COMPARISON_MODES),
    )

