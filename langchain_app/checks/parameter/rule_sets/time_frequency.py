#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Time/frequency instrument rule sets."""

from __future__ import annotations

from ..profiles.base import InstrumentProfile
from .common import InstrumentRuleSet, unique_ordered


# 时间频率族的字段探针 / 比较模式声明（semantic_subtype -> 策略名）。
# profile adapter 会显式消费这些声明；未声明的 subtype 回落通用路径。
TIME_FREQUENCY_FIELD_PROBES = {
    # Backward-compatible semantic-target declarations used by existing
    # diagnostics and non-counter time/frequency profiles.
    "reference_oscillator": "reference_oscillator_frequency_probe",
    "input_sensitivity": "sensitivity_composite_probe",
    # Executable counter semantic-subtype declarations.
    "relative_frequency_deviation": "reference_oscillator_frequency_probe",
    "counter_input_sensitivity": "sensitivity_composite_probe",
    "counter_frequency_measurement": "reference_value_probe",
    "counter_period_measurement": "reference_value_probe",
}
TIME_FREQUENCY_COMPARISON_MODES = {
    "reference_oscillator": "reference_oscillator_range_with_ambiguity_guard",
    "input_sensitivity": "input_sensitivity_composite_range",
    "relative_frequency_deviation": "reference_oscillator_range_with_ambiguity_guard",
    "counter_input_sensitivity": "input_sensitivity_composite_range",
    "counter_frequency_measurement": "shared_range_error_uncertainty",
    "counter_period_measurement": "shared_range_error_uncertainty",
}

TIME_FREQUENCY_SUBTYPE_TARGETS = {
    "reference_oscillator": "reference_oscillator",
    "input_sensitivity": "input_sensitivity",
    "relative_frequency_deviation": "reference_oscillator",
    "counter_input_sensitivity": "input_sensitivity",
    "counter_frequency_measurement": "frequency_accuracy",
    "counter_period_measurement": "period_accuracy",
}


def build_time_frequency_rule_set(profile: InstrumentProfile) -> InstrumentRuleSet:
    semantic_targets = unique_ordered(profile.semantic_targets)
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
        field_probes={
            key: value
            for key, value in TIME_FREQUENCY_FIELD_PROBES.items()
            if TIME_FREQUENCY_SUBTYPE_TARGETS[key] in semantic_targets
        },
        comparison_modes={
            key: value
            for key, value in TIME_FREQUENCY_COMPARISON_MODES.items()
            if TIME_FREQUENCY_SUBTYPE_TARGETS[key] in semantic_targets
        },
    )

