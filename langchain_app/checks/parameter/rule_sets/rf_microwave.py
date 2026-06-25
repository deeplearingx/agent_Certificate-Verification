#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RF/microwave instrument rule sets."""

from __future__ import annotations

from ..profiles.base import InstrumentProfile
from .common import InstrumentRuleSet, unique_ordered


RF_MICROWAVE_COMMON_TARGETS = (
    "frequency_accuracy",
    "power_accuracy",
    "phase_noise",
    "modulation_quality",
    "spectral_purity",
    "dynamic_range",
    "vswr_accuracy",
    "impedance_accuracy",
)


def build_rf_microwave_rule_set(profile: InstrumentProfile) -> InstrumentRuleSet:
    semantic_targets = unique_ordered((*profile.semantic_targets, *RF_MICROWAVE_COMMON_TARGETS))
    return InstrumentRuleSet(
        rule_set_id=f"rule_set.{profile.profile_id}",
        display_name=f"射频微波核验流程 / {profile.display_name}",
        family="rf_microwave",
        profile_ids=(profile.profile_id,),
        semantic_targets=semantic_targets,
        special_policies={
            "shared": "复用通用数值解析与 PASS/FAIL/REVIEW 判定；射频微波模块负责功率、相噪、调制质量等语义准入。",
            **dict(profile.special_policies),
        },
        owner_hint="rf_microwave",
    )

