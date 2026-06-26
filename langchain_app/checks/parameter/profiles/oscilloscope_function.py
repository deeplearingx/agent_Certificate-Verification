#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Profiles for oscilloscope/function-generator samples in the PDF tree."""

from __future__ import annotations

from .base import InstrumentProfile


OSCILLOSCOPE_FUNCTION_PROFILES = (
    InstrumentProfile(
        profile_id="scope_function.oscilloscope",
        display_name="示波器",
        family="scope_function",
        instrument_aliases=("示波器", "oscilloscope"),
        pdf_category_aliases=("示波器",),
        semantic_targets=(
            "frequency_accuracy",
            "period_accuracy",
            "dynamic_range",
            # 示波器专属单边限目标（样板）：频带宽度 ≥下限、上升时间 ≤上限。
            "frequency_bandwidth",
            "rise_time",
        ),
        special_policies={
            "gap": "幅度、垂直偏转、直流偏置、输入阻抗、触发灵敏度等仍待建模；"
                   "frequency_bandwidth/rise_time 已接入单边限判定样板，"
                   "其语义识别(SEMANTIC_CATALOG 路由)仍需 scope owner 补齐。",
        },
        verification_notes=("已纳入通用 frequency/period/dynamic_range + 示波器单边限 bandwidth/rise_time 样板。",),
        priority=60,
    ),
    InstrumentProfile(
        profile_id="scope_function.function_generator",
        display_name="函数/任意波形发生器",
        family="scope_function",
        instrument_aliases=("函数", "函数发生器", "任意波形", "function generator"),
        pdf_category_aliases=("函数",),
        semantic_targets=("frequency_accuracy", "period_accuracy", "power_accuracy"),
        special_policies={
            "gap": "幅度准确度、失真、波形参数等后续应新增专属 semantic target。",
        },
        priority=65,
    ),
)

