#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Oscilloscope and function-generator rule sets."""

from __future__ import annotations

from ..profiles.base import InstrumentProfile
from .common import InstrumentRuleSet, unique_ordered


OSCILLOSCOPE_FUNCTION_COMMON_TARGETS = (
    "frequency_accuracy",
    "period_accuracy",
    "power_accuracy",
    "dynamic_range",
)


def build_oscilloscope_function_rule_set(profile: InstrumentProfile) -> InstrumentRuleSet:
    semantic_targets = unique_ordered((*profile.semantic_targets, *OSCILLOSCOPE_FUNCTION_COMMON_TARGETS))
    return InstrumentRuleSet(
        rule_set_id=f"rule_set.{profile.profile_id}",
        display_name=f"示波/函数仪器核验流程 / {profile.display_name}",
        family="scope_function",
        profile_ids=(profile.profile_id,),
        semantic_targets=semantic_targets,
        special_policies={
            "shared": "第一阶段复用通用频率、时间、幅度、动态范围判定；专属垂直/触发/波形规则后续在本模块扩展。",
            **dict(profile.special_policies),
        },
        owner_hint="scope_function",
    )

