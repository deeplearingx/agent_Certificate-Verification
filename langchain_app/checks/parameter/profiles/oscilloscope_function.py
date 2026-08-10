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
        criterion_aliases=("GJB7691", "GJB 7691"),
        pdf_category_aliases=("示波器",),
        semantic_targets=(
            "frequency_accuracy",
            "frequency_range",
            "period_accuracy",
            "power_accuracy",
            "dynamic_range",
            # 示波器单边限目标：频带宽度 ≥下限、上升时间 ≤上限、过冲 <上限。
            "frequency_bandwidth",
            "rise_time",
            "overshoot",
            "impedance_accuracy",
            "input_sensitivity",
            "baseline_noise",
        ),
        special_policies={
            "generic_measurement": "幅度、输入阻抗、触发灵敏度已分别准入 power_accuracy、impedance_accuracy、input_sensitivity，"
                                   "先走通用/复合判定。",
            "gap": "垂直偏转、直流偏置等后续可按真实 KB 能力条目继续细化；"
                   "frequency_bandwidth/rise_time/overshoot 已接入语义识别和单边限判定；"
                   "baseline_noise 在无允差列时保留为噪声测量项复核。",
        },
        verification_notes=("已纳入通用 frequency/period/dynamic_range + 示波器单边限 bandwidth/rise_time/overshoot，以及 baseline_noise 测量项。",),
        priority=60,
    ),
    InstrumentProfile(
        profile_id="scope_function.function_generator",
        display_name="函数/任意波形发生器",
        family="scope_function",
        instrument_aliases=(
                "函数发生器",
                "函数信号发生器",
                "任意波形发生器",
                "任意函数发生器",
                "function generator",
                "arbitrary waveform generator",
            ),
        criterion_aliases=("JJG840", "JJG 840"),
        pdf_category_aliases=("函数",),
        semantic_targets=(
            "frequency_accuracy",   # 输出频率（±对称限，通用误差判定）
            "period_accuracy",
            "power_accuracy",       # 正弦/方波/三角/斜波输出幅度（Vp-p，通用误差判定）
            "amplitude_flatness",   # 频率响应相对变化（dB），不再作为线性幅度核验
            "duty_cycle",           # 脉冲占空比（%），不再作为周期准确度核验
            # 函数发生器单边限目标：方波上升时间 ≤上限（复用 rise_time）、过冲 <上限。
            "rise_time",
            "overshoot",
        ),
        special_policies={
            "gap": "失真/对称度等后续可继续按 scope_function 族范式新增；"
                   "幅度平坦度和占空比已使用独立语义，rise_time/overshoot 已接入。",
        },
        verification_notes=(
            "JJG 840-2015 函数发生器：频率/幅度走通用误差；"
            "幅度平坦度、占空比独立路由；rise_time/overshoot 走族单边限判定。",
        ),
        priority=65,
    ),
)

