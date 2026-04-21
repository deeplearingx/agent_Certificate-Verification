#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rule table for parameter verification."""

from __future__ import annotations

from collections import OrderedDict


FREQUENCY_UNIT_PATTERN = r"(?<![A-Za-z])(?:hz|khz|mhz|ghz)\b"
TIME_UNIT_PATTERN = r"(?<![A-Za-z])(?:h|s|ms|us|µs|μs|ns|ps)\b"
VOLT_POWER_UNIT_PATTERN = r"\b(?:v|mv|uv|dbm|db|vpp|vrms)\b"


REFERENCE_OSCILLATOR_OBJECT_TOKENS = [
    "internal timebase",
    "internal time base",
    "timebase oscillator",
    "time base oscillator",
    "internal crystal",
    "crystal",
    "晶振",
    "内时基",
    "时基振荡器",
    "内部晶振",
    "内晶振",
    "内时基振荡器",
    "internal timebase oscillator",
]


REFERENCE_OSCILLATOR_METRIC_TOKENS = [
    "relative frequency deviation",
    "frequency stability",
    "1s frequency stability",
    "1 s frequency stability",
    "warm-up",
    "warm up",
    "warm-up characteristics",
    "warm up characteristics",
    "aging",
    "ageing",
    "reproducibility",
    "相对频率偏差",
    "开机特性",
    "频率稳定度",
    "日老化率",
    "频率复现性",
    "1s频率稳定度",
    "1 s频率稳定度",
    "1秒频率稳定度",
]


PARAMETER_NAME_RULES = {
    "frequency_measurement_sensitivity": [
        "frequency measurement and sensitivity",
        "frequency measurement range and sensitivity",
        "frequency measurement range and input sensitivity",
        "frequency measurement and input sensitivity",
        "frequency measurement range & sensitivity",
        "frequency measurement range及灵敏度",
        "frequency measurement及灵敏度",
        "频率测量范围及灵敏度",
        "频率测量及灵敏度",
        "频率测量范围及输入灵敏度",
        "频率测量及输入灵敏度",
    ],
    "period_measurement_sensitivity": [
        "period measurement and sensitivity",
        "period measurement range and sensitivity",
        "period measurement range and input sensitivity",
        "period measurement and input sensitivity",
        "period measurement range & sensitivity",
        "period measurement range及灵敏度",
        "period measurement及灵敏度",
        "周期测量范围及灵敏度",
        "周期测量及灵敏度",
        "周期测量范围及输入灵敏度",
        "周期测量及输入灵敏度",
    ],
    "frequency_measurement_range": [
        "frequency measurement",
        "frequency measurement range",
        "frequency range",
        "频率测量",
        "频率测量范围",
        "频率范围",
    ],
    "period_measurement_range": [
        "period measurement",
        "period measurement range",
        "period range",
        "周期测量",
        "周期测量范围",
        "周期范围",
    ],
    "reference_oscillator": [
        "relative frequency deviation",
        "frequency stability",
        "1s frequency stability",
        "1 s frequency stability",
        "warm-up characteristics",
        "warm up characteristics",
        "相对频率偏差",
        "crystal",
        "晶振",
        "晶振频率",
        "internal crystal",
        "internal crystal output frequency",
        "internal crystal frequency",
        "内晶振",
        "内部晶振",
        "reference oscillator",
        "开机特性",
        "频率稳定度",
        "1s频率稳定度",
        "1 s频率稳定度",
        "日老化率",
        "频率复现性",
    ],
    "phase_noise": ["phase noise", "相位噪声"],
    "evm": ["evm", "error vector magnitude", "误差矢量幅度"],
    "dynamic_range": ["dynamic range", "动态范围"],
    "power_accuracy": [
        "power accuracy",
        "power deviation",
        "功率准确度",
        "功率偏差",
    ],
}


KB_MEASURED_RULES = {
    "reference_oscillator": [
        "crystal",
        "crystal frequency",
        "internal crystal output frequency",
        "internal crystal frequency",
        "晶振",
        "晶振频率",
        "内晶振输出频率",
        "内部晶振频率",
    ],
    "frequency_range": ["frequency", "频率"],
    "frequency_accuracy": ["frequency", "频率"],
    "period_range": ["period", "周期"],
    "period_accuracy": ["period", "周期"],
    "input_sensitivity_frequency": [
        "frequency_measurement_range_and_input_sensitivity",
        "频率测量范围及输入灵敏度",
        "频率测量范围及灵敏度",
    ],
    "input_sensitivity_period": [
        "period_measurement_range_and_input_sensitivity",
        "周期测量范围及输入灵敏度",
        "周期测量范围及灵敏度",
    ],
    "phase_noise": ["phase_noise", "相位噪声"],
    "modulation_quality": ["error_vector_magnitude", "误差矢量幅度", "evm"],
    "dynamic_range": ["power_dynamic_range", "功率动态范围"],
    "power_accuracy": ["power_range", "功率范围", "power_deviation", "功率偏差"],
}


STRUCTURED_PREFILTER_TARGETS = {
    ("reference_check", "relative_frequency"): {"reference_oscillator"},
    ("sensitivity_check", "input_sensitivity"): {"input_sensitivity"},
    ("range_check", "frequency"): {"frequency_range"},
    ("range_check", "period"): {"period_range"},
    ("accuracy_check", "frequency"): {"frequency_accuracy"},
    ("accuracy_check", "count"): {"period_accuracy", "period_range"},
    # 时间类“准确度核验”会同时遇到“周期”与“时间间隔”两种 KB 写法。
    # 两者都放进候选池后，再由时间轴排序挑选更贴近点位的条目，避免像 JJG238
    # 这种含双段时间范围的能力被过早过滤掉。
    ("accuracy_check", "period"): {"period_accuracy", "period_range"},
    ("accuracy_check", "power"): {"power_accuracy"},
    ("noise_check", "phase_noise"): {"phase_noise"},
    ("quality_check", "modulation_quality"): {"modulation_quality"},
    ("range_check", "dynamic_range"): {"dynamic_range"},
}


PLACEHOLDER_INSTRUMENT_NAMES = {
    "description",
    "model",
    "modeltype",
    "manufacturer",
    "serial",
    "asset",
    "instrument",
    "instrumentname",
    "name",
    "n/a",
    "na",
    "none",
    "unknown",
}


FALLBACK_SCORE_RULES = {
    "frequency_measurement": {
        "period_penalty": -3.5,
        "frequency_bonus": 1.5,
    },
    "period_measurement": {
        "frequency_penalty": -3.5,
        "period_bonus": 1.5,
    },
    "frequency_measurement_range": {
        "sensitivity_penalty": -2.5,
        "frequency_bonus": 1.0,
    },
    "period_measurement_range": {
        "sensitivity_penalty": -2.5,
        "period_bonus": 1.0,
    },
    "sensitivity": {
        "sensitivity_bonus": 2.5,
        "non_sensitivity_penalty": -1.5,
    },
}


SEMANTIC_RULE_REGISTRY = OrderedDict(
    [
        (
            "frequency_accuracy",
            {
                "task_intent": "accuracy_check",
                "primary_quantity": "frequency",
                "unit_family": "frequency",
                "condition_axis": "frequency_band",
                "allowed_units": {"frequency"},
                "required_fields": ("reference_value", "error_value"),
                "section_aliases": (
                    "frequency error",
                    "frequency deviation",
                    "frequency measurement error",
                    "frequency measurement deviation",
                    "frequency measurement accuracy",
                    "频率误差",
                    "频率偏差",
                    "频率测量误差",
                    "频率测量偏差",
                ),
                "column_requirements": (
                    ("reference_value", "error_value"),
                    ("measure_value", "error_value"),
                ),
            },
        ),
        (
            "frequency_range",
            {
                "task_intent": "range_check",
                "primary_quantity": "frequency",
                "unit_family": "frequency",
                "condition_axis": "frequency_band",
                "allowed_units": {"frequency"},
                "required_fields": ("measure_value",),
                "section_aliases": (
                    "frequency measurement",
                    "frequency measurement range",
                    "frequency measurement and sensitivity",
                    "frequency measurement range and sensitivity",
                    "frequency measurement range and input sensitivity",
                    "frequency measurement and input sensitivity",
                    "frequency measurement sensitivity",
                    "frequency range",
                    "频率测量",
                    "频率测量范围",
                    "频率测量范围及灵敏度",
                    "频率测量及灵敏度",
                    "频率测量范围及输入灵敏度",
                    "频率测量及输入灵敏度",
                    "频率范围",
                ),
                "column_requirements": (
                    ("measure_value",),
                    ("reference_value",),
                ),
            },
        ),
        (
            "reference_oscillator",
            {
                "task_intent": "reference_check",
                "primary_quantity": "relative_frequency",
                "unit_family": "frequency",
                "condition_axis": "frequency_band",
                "allowed_units": {"frequency", "unknown"},
                "required_fields": (),
                "section_aliases": (
                    "relative frequency deviation",
                    "short-term stability",
                    "frequency stability",
                    "1s frequency stability",
                    "1 s frequency stability",
                    "warm-up characteristics",
                    "warm up characteristics",
                    "internal crystal",
                    "internal crystal output frequency",
                    "internal crystal frequency",
                    "reference oscillator",
                    "time base",
                    "timebase",
                    "晶振",
                    "晶振频率",
                    "内晶振",
                    "内晶振输出频率",
                    "内时基",
                    "时基",
                    "开机特性",
                    "频率稳定度",
                    "短期频率稳定度",
                    "1s频率稳定度",
                    "1 s频率稳定度",
                    "日老化率",
                    "频率复现性",
                ),
                "column_requirements": (
                    ("reference_value",),
                    ("measure_value",),
                    ("error_value",),
                ),
            },
        ),
        (
            "period_accuracy",
            {
                "task_intent": "accuracy_check",
                "primary_quantity": "period",
                "unit_family": "time",
                "condition_axis": "period_band",
                "allowed_units": {"time"},
                "required_fields": ("reference_value", "error_value"),
                "section_aliases": (
                    "time accuracy",
                    "time interval error",
                    "time interval deviation",
                    "time interval measurement error",
                    "period accuracy",
                    "period deviation",
                    "计时准确度",
                    "时间间隔误差",
                    "时间间隔偏差",
                    "周期误差",
                    "周期准确度",
                    "周期测量误差",
                    "周期误差",
                ),
                "column_requirements": (
                    ("reference_value", "error_value"),
                    ("measure_value", "error_value"),
                ),
            },
        ),
        (
            "period_range",
            {
                "task_intent": "range_check",
                "primary_quantity": "period",
                "unit_family": "time",
                "condition_axis": "period_band",
                "allowed_units": {"time"},
                "required_fields": ("measure_value",),
                "section_aliases": (
                    "period measurement",
                    "period measurement range",
                    "period range",
                    "time interval",
                    "周期测量",
                    "周期测量范围",
                    "周期测量范围及灵敏度",
                    "周期测量范围及输入灵敏度",
                    "周期测量及灵敏度",
                    "周期测量及输入灵敏度",
                    "周期范围",
                    "时间间隔",
                ),
                "column_requirements": (
                    ("measure_value",),
                    ("reference_value",),
                ),
            },
        ),
        (
            "count_accuracy",
            {
                "task_intent": "accuracy_check",
                "primary_quantity": "count",
                "unit_family": "count",
                "condition_axis": "count_axis",
                "allowed_units": {"count", "unknown"},
                "required_fields": ("measure_value",),
                "section_aliases": (
                    "count accuracy",
                    "count",
                    "计数准确度",
                    "计数准确",
                    "计数精度",
                    "脉冲计数",
                ),
                "column_requirements": (
                    ("measure_value",),
                    ("reference_value",),
                ),
            },
        ),
        (
            "input_sensitivity",
            {
                "task_intent": "sensitivity_check",
                "primary_quantity": "input_sensitivity",
                "unit_family": "voltage_power",
                "condition_axis": None,
                "allowed_units": {"voltage_power"},
                "required_fields": ("measure_value",),
                "section_aliases": (
                    "input sensitivity",
                    "trigger sensitivity",
                    "sensitivity",
                    "frequency measurement and sensitivity",
                    "frequency measurement range and sensitivity",
                    "frequency measurement range and input sensitivity",
                    "frequency measurement and input sensitivity",
                    "frequency measurement sensitivity",
                    "输入灵敏度",
                    "灵敏度",
                    "触发灵敏度",
                    "频率测量范围及灵敏度",
                    "频率测量及灵敏度",
                    "频率测量范围及输入灵敏度",
                    "频率测量及输入灵敏度",
                    "周期测量范围及灵敏度",
                    "周期测量及输入灵敏度",
                ),
                "column_requirements": (
                    ("error_value",),
                    ("measure_value",),
                ),
            },
        ),
        (
            "power_accuracy",
            {
                "task_intent": "accuracy_check",
                "primary_quantity": "power",
                "unit_family": "voltage_power",
                "condition_axis": None,
                "allowed_units": {"voltage_power"},
                "required_fields": ("error_value",),
                "section_aliases": (
                    "power accuracy",
                    "power deviation",
                    "功率准确度",
                    "功率偏差",
                ),
                "column_requirements": (
                    ("error_value",),
                    ("measure_value",),
                ),
            },
        ),
        (
            "phase_noise",
            {
                "task_intent": "noise_check",
                "primary_quantity": "phase_noise",
                "unit_family": "voltage_power",
                "condition_axis": None,
                "allowed_units": {"voltage_power"},
                "required_fields": ("measure_value",),
                "section_aliases": ("phase noise", "相位噪声"),
                "column_requirements": (("measure_value",),),
            },
        ),
        (
            "modulation_quality",
            {
                "task_intent": "quality_check",
                "primary_quantity": "modulation_quality",
                "unit_family": "voltage_power",
                "condition_axis": None,
                "allowed_units": {"voltage_power"},
                "required_fields": ("measure_value",),
                "section_aliases": (
                    "evm",
                    "error vector magnitude",
                    "误差矢量幅度",
                ),
                "column_requirements": (("measure_value",),),
            },
        ),
    ]
)

SEMANTIC_TARGET_WHITELIST = tuple(SEMANTIC_RULE_REGISTRY.keys())
