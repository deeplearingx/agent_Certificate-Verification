#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Oscilloscope and function-generator rule sets."""

from __future__ import annotations

from ..profiles.base import InstrumentProfile
from .common import InstrumentRuleSet, unique_ordered


# Stage A 比较模式：声明 scope_function 族单边限目标的比较口径（下限 / 上限），随报告 trace 可见。
# 仅当对应 profile 的 semantic_targets 声明了该目标时才生效（builder 内按白名单过滤）。
OSCILLOSCOPE_FUNCTION_COMPARISON_MODES = {
    "frequency_bandwidth": "one_sided_lower",  # 示波器
    "rise_time": "one_sided_upper",            # 示波器 + 函数发生器(方波上升时间)
    "overshoot": "one_sided_upper",            # 函数发生器 + 示波器(过冲)
}


def build_oscilloscope_function_rule_set(profile: InstrumentProfile) -> InstrumentRuleSet:
    semantic_targets = unique_ordered(profile.semantic_targets)
    return InstrumentRuleSet(
        rule_set_id=f"rule_set.{profile.profile_id}",
        display_name=f"示波/函数仪器核验流程 / {profile.display_name}",
        family="scope_function",
        profile_ids=(profile.profile_id,),
        semantic_targets=semantic_targets,
        comparison_modes={
            key: value
            for key, value in OSCILLOSCOPE_FUNCTION_COMPARISON_MODES.items()
            if key in semantic_targets
        },
        special_policies={
            "shared": "第一阶段复用通用频率、时间、幅度、动态范围判定；专属垂直/触发/波形规则后续在本模块扩展。",
            **dict(profile.special_policies),
        },
        owner_hint="scope_function",
    )

