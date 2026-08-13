#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Time/frequency instrument rule sets."""

from __future__ import annotations

from ..profiles.base import InstrumentProfile
from .common import InstrumentRuleSet, unique_ordered


# 时间频率族的字段探针 / 比较模式声明（subtype -> 策略名）。
# 当前仅通过 rule_context / trace 暴露；现有 handler 尚未消费这些声明。
# 声明本身不改变 PASS/FAIL 结论，接入实际判定时必须同步实现消费方与测试。
TIME_FREQUENCY_FIELD_PROBES = {
    "reference_oscillator": "reference_oscillator_frequency_probe",
    "input_sensitivity": "sensitivity_composite_probe",
    # Executed only by the exact time_frequency.counter adapter.  These
    # declarations keep the certificate Reference column as the CNAS range/U
    # probe while preserving Indicated and Error for source/error checks.
    "counter_frequency_measurement": "counter_reference_frequency_probe",
    "counter_period_measurement": "counter_reference_period_probe",
}
TIME_FREQUENCY_COMPARISON_MODES = {
    "reference_oscillator": "reference_oscillator_range_with_ambiguity_guard",
    "input_sensitivity": "input_sensitivity_composite_range",
    "counter_frequency_measurement": "counter_range_error_uncertainty",
    "counter_period_measurement": "counter_range_error_uncertainty",
}


def build_time_frequency_rule_set(profile: InstrumentProfile) -> InstrumentRuleSet:
    semantic_targets = unique_ordered(profile.semantic_targets)
    counter_subtypes = {
        "counter_frequency_measurement",
        "counter_period_measurement",
    } if profile.profile_id == "time_frequency.counter" else set()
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
            if key in semantic_targets or key in counter_subtypes
        },
        comparison_modes={
            key: value
            for key, value in TIME_FREQUENCY_COMPARISON_MODES.items()
            if key in semantic_targets or key in counter_subtypes
        },
    )

