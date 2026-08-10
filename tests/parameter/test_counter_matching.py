import json
from pathlib import Path
from types import SimpleNamespace

from langchain_app.checks.parameter.reporting.batch import run_agentic_batch
from langchain_app.checks.parameter.rule_sets.counter_matching import (
    adapt_counter_parameter,
    counter_candidate_is_compatible,
    is_counter_rule_context,
    repair_counter_parameter_sequence,
    resolve_counter_direct_decision,
)
from langchain_app.checks.parameter.parsing.param_fields import _extract_param_error_value
from langchain_app.checks.parameter.rule_sets.router import (
    resolve_parameter_rule_context,
)


def _param(title, details):
    return {"测量值": title, "数据明细": details}


def test_counter_input_sensitivity_data_quality_decision():
    complete = adapt_counter_parameter(
        _param(
            "3 Input Sensitivity Check",
            {
                "Channel": "1",
                "Frequency": "100 kHz",
                "Sensitivity": "9.2 mV",
            },
        )
    )
    complete_decision = resolve_counter_direct_decision(complete)
    assert complete_decision is not None
    assert complete_decision["status"] == "PASS"
    assert complete_decision["comparison_skipped"] == [
        "range",
        "error",
        "uncertainty",
    ]

    missing = adapt_counter_parameter(
        _param(
            "3 Input Sensitivity Check",
            {
                "Channel": "1",
                "Frequency": "100 kHz",
                "Sensitivity": "",
            },
        )
    )
    missing_decision = resolve_counter_direct_decision(missing)
    assert missing_decision is not None
    assert missing_decision["status"] == "FAIL"
    assert "缺失字段：灵敏度" in missing_decision["reason"]

    garbled = adapt_counter_parameter(
        _param(
            "3 Input Sensitivity Check",
            {
                "Channel": "1",
                "Frequency": "100 kHz",
                "Sensitivity": "9.2 m\ufffdV",
            },
        )
    )
    garbled_decision = resolve_counter_direct_decision(garbled)
    assert garbled_decision is not None
    assert garbled_decision["status"] == "FAIL"
    assert "疑似乱码字段：灵敏度" in garbled_decision["reason"]

    ordinary_frequency = adapt_counter_parameter(
        _param(
            "4 Frequency Measurement Error",
            {
                "Channel": "1",
                "Reference": "100 kHz",
                "Indicated": "100.0001 kHz",
            },
        )
    )
    assert resolve_counter_direct_decision(ordinary_frequency) is None


def test_counter_fixtures_cover_three_states_for_adapted_targets():
    fixture_path = (
        Path(__file__).parents[1]
        / "fixtures"
        / "parameter"
        / "time_frequency"
        / "param_rows.json"
    )
    rows = json.loads(fixture_path.read_text(encoding="utf-8"))
    covered = {
        "reference_oscillator": set(),
        "input_sensitivity": set(),
        "frequency_accuracy": set(),
        "period_accuracy": set(),
    }
    for row in rows:
        expected = row["__expected"]
        target = expected["semantic_target"]
        if target in covered:
            covered[target].add(expected["intent"].upper())

    assert all(statuses == {"PASS", "FAIL", "REVIEW"} for statuses in covered.values())


def test_counter_adapter_is_enabled_only_for_counter_profile():
    counter = resolve_parameter_rule_context(
        instrument_name="数字频率计",
        criterion="JJF 2196-2025",
    )
    universal_counter = resolve_parameter_rule_context(
        instrument_name="通用计数器",
        criterion="JJF 2196-2025",
    )
    function_generator = resolve_parameter_rule_context(
        instrument_name="函数信号发生器",
        criterion="JJG 840-2015",
    )
    oscilloscope = resolve_parameter_rule_context(
        instrument_name="数字存储示波器",
        criterion="GJB 7691",
    )

    assert is_counter_rule_context(counter)
    assert is_counter_rule_context(universal_counter)
    assert not is_counter_rule_context(function_generator)
    assert not is_counter_rule_context(oscilloscope)


def test_counter_adapter_maps_relative_frequency_deviation_to_crystal_metric():
    adapted = adapt_counter_parameter(
        _param(
            "2 内置时基振荡器 相对频率偏差(Relative Frequency Deviation)",
            {
                "输出频率 (Frequency)": "10 MHz",
                "相对频率偏差 (Relative Frequency Deviation)": "-3.0×10^-7",
                "Urel (k=2)": "3×10^-8",
            },
        )
    )

    contract = adapted["__parameter_contract"]
    assert contract["semantic_target"] == "reference_oscillator"
    assert contract["semantic_subtype"] == "relative_frequency_deviation"
    assert contract["condition_value"] == "10 MHz"
    assert contract["measure_value"] == "-3.0×10^-7"
    assert contract["error_value"] == ""
    assert contract["cert_u"] == "Urel=3×10^-8"
    assert _extract_param_error_value(adapted) == ""


def test_counter_adapter_keeps_sensitivity_as_result_and_frequency_as_condition():
    adapted = adapt_counter_parameter(
        _param(
            "3 输入灵敏度检查(Input Sensitivity Check)",
            {
                "通道 (Channel)": "CH3",
                "频率 (Frequency)": "6 GHz",
                "灵敏度 (Sensitivity)": "-33.0 dBm",
            },
        )
    )

    contract = adapted["__parameter_contract"]
    assert contract["semantic_target"] == "input_sensitivity"
    assert contract["condition_value"] == "6 GHz"
    assert contract["measure_value"] == "-33.0 dBm"
    assert contract["error_value"] == ""
    assert adapted["__normalized_fields"]["measure_value"] == "-33.0 dBm"
    assert "error_value" not in adapted["__normalized_fields"]


def test_counter_adapter_uses_reference_for_frequency_and_period_matching():
    frequency = adapt_counter_parameter(
        _param(
            "4 频率测量误差(Frequency Measurement Error)",
            {
                "通道 (Channel)": "CH1",
                "标准值 (Reference)": "100.000000 kHz",
                "指示值 (Indicated)": "100.000020 kHz",
                "误差 (Error)": "0.02 Hz",
                "允许误差 (Limit)": "±0.20 Hz",
                "U (k=2)": "0.01 Hz",
            },
        )
    )
    period = adapt_counter_parameter(
        _param(
            "5 周期测量误差(Period Measurement Error)",
            {
                "通道 (Channel)": "CH1",
                "标准值 (Reference)": "10.000000 μs",
                "指示值 (Indicated)": "9.999998 μs",
                "误差 (Error)": "-0.002 ns",
                "允许误差 (Limit)": "±0.020 ns",
                "U (k=2)": "0.001 ns",
            },
        )
    )

    frequency_contract = frequency["__parameter_contract"]
    assert frequency_contract["semantic_target"] == "frequency_accuracy"
    assert frequency_contract["semantic_subtype"] == "counter_frequency_measurement"
    assert frequency_contract["reference_value"] == "100.000000 kHz"
    assert frequency_contract["measure_value"] == "100.000020 kHz"

    period_contract = period["__parameter_contract"]
    assert period_contract["semantic_target"] == "period_accuracy"
    assert period_contract["semantic_subtype"] == "counter_period_measurement"
    assert period_contract["reference_value"] == "10.000000 μs"
    assert period_contract["measure_value"] == "9.999998 μs"


def test_counter_candidate_guard_rejects_cross_quantity_fallbacks():
    frequency = adapt_counter_parameter(
        _param(
            "4 频率测量误差(Frequency Measurement Error)",
            {"标准值 (Reference)": "10 MHz", "误差 (Error)": "0 Hz"},
        )
    )
    period = adapt_counter_parameter(
        _param(
            "5 周期测量误差(Period Measurement Error)",
            {"标准值 (Reference)": "10 μs", "误差 (Error)": "0 ns"},
        )
    )
    sensitivity = adapt_counter_parameter(
        _param(
            "3 输入灵敏度检查(Input Sensitivity Check)",
            {"频率 (Frequency)": "10 MHz", "灵敏度 (Sensitivity)": "10 mV"},
        )
    )

    assert not counter_candidate_is_compatible(
        frequency,
        SimpleNamespace(
            capability_target="reference_oscillator",
            measured="晶振频率",
            semantic_subtype="relative_frequency_deviation",
            source={"measure_range_text": "相对频率偏差：10 MHz"},
        ),
    )
    assert not counter_candidate_is_compatible(
        period,
        SimpleNamespace(
            capability_target="period_accuracy",
            measured="时间间隔",
            semantic_subtype="",
            source={"measure_range_text": "1 ns～1 s"},
        ),
    )
    assert not counter_candidate_is_compatible(
        sensitivity,
        SimpleNamespace(
            capability_target="frequency_accuracy",
            measured="频率",
            semantic_subtype="",
            source={"measure_range_text": "10 Hz～18 GHz"},
        ),
    )


def test_counter_relative_deviation_selects_only_matching_crystal_subitem():
    param = _param(
        "2 内置时基振荡器 相对频率偏差(Relative Frequency Deviation)",
        {
            "输出频率 (Frequency)": "10 MHz",
            "相对频率偏差 (Relative Frequency Deviation)": "-3.0×10^-7",
            "Urel (k=2)": "3×10^-8",
        },
    )
    kb_items = [
        {
            "file_code": "JJF 2196",
            "measured": "晶振频率",
            "measure_range_text": "开机特性：10 MHz",
            "uncertainty": {"type": "Urel", "value_display": "Urel=7.0×10^-11"},
        },
        {
            "file_code": "JJF 2196",
            "measured": "晶振频率",
            "measure_range_text": "相对频率偏差：10 MHz",
            "uncertainty": {"type": "Urel", "value_display": "Urel=1.0×10^-11"},
        },
        {
            "file_code": "JJF 2196",
            "measured": "晶振频率",
            "measure_range_text": "日老化率：10 MHz",
            "uncertainty": {"type": "Urel", "value_display": "Urel=6.1×10^-12"},
        },
    ]
    context = resolve_parameter_rule_context(
        instrument_name="频率计",
        criterion="JJF 2196-2025",
    )

    result = run_agentic_batch(
        llm_client=None,
        llm_client_error=None,
        batch_params=[param],
        kb_items=kb_items,
        instrument="频率计",
        criterion="JJF 2196-2025",
        cfg=SimpleNamespace(model="", temperature=0.0, topk=3),
        batch_index=1,
        rule_context=context,
    )

    assert len(result.rows) == 1
    assert result.rows[0].raw_row["KB条目"] == "晶振频率"
    assert "相对频率偏差" in result.rows[0].raw_row["范围"]
    assert result.rows[0].raw_row["证书匹配项"] == "10 MHz"
    assert result.rows[0].status == "PASS"
    assert result.rows[0].raw_row["证书误差"] == "N/A"
    assert result.rows[0].raw_row["证书U"] == "Urel=3×10^-8"
    assert "证书cert_u: 3e-08 (系数)" in result.rows[0].reason
    assert "KB_U: 1e-11 (系数)" in result.rows[0].reason


def test_counter_sequence_repairs_only_evidence_backed_mineru_artifacts():
    params = [
        _param(
            "3 输入灵敏度检查(Input Sensitivity Check)",
            {"通道 (Channel)": channel, "频率 (Frequency)": frequency, "灵敏度 (Sensitivity)": sensitivity},
        )
        for channel, frequency, sensitivity in (
            ("1", "100 kHz", "9.2 mV"),
            ("2", "10 MHz", "10.1 mV"),
            ("2", "350 MHz", "16.2 mV"),
            ("2", "100 kHz", "8.3 mV"),
            ("2", "10 MHz", "9.4 mV"),
            ("2", "350 MHz", "16.1 mV"),
            ("3", "0.1 GHz", "-35.0 dBm"),
            ("3", "6 GHz", "-33.0 dBm"),
        )
    ]
    params.extend(
        [
            _param(
                "4 频率测量误差(Frequency Measurement Error)",
                {
                    "通道 (Channel)": channel,
                    "标准值 (Reference)": "10.00000000 MHz",
                    "指示值 (Indicated)": "10.00002 MHz",
                    "误差 (Error)": "0.002 kHz",
                    "允许误差 (Limit)": limit_value,
                    "U (k=2)": "0.001 kHz",
                },
            )
            for channel, limit_value in (("1", "±0.020 kHz"), ("2", "±0.20 kHz"))
        ]
    )

    repaired = repair_counter_parameter_sequence(params)

    assert [row["数据明细"]["通道 (Channel)"] for row in repaired[:8]] == [
        "1", "1", "1", "2", "2", "2", "3", "3"
    ]
    assert repaired[8]["数据明细"]["指示值 (Indicated)"] == "10.000002 MHz"
    assert repaired[9]["数据明细"]["指示值 (Indicated)"] == "10.000002 MHz"
    assert repaired[9]["数据明细"]["允许误差 (Limit)"] == "±0.020 kHz"
    assert params[1]["数据明细"]["通道 (Channel)"] == "2"


def test_counter_sequence_does_not_rewrite_single_unconfirmed_ocr_candidate():
    source = _param(
        "4 频率测量误差(Frequency Measurement Error)",
        {
            "通道 (Channel)": "CH1",
            "标准值 (Reference)": "10.00000000 MHz",
            "指示值 (Indicated)": "10.00002 MHz",
            "误差 (Error)": "0.002 kHz",
            "允许误差 (Limit)": "±0.020 kHz",
            "U (k=2)": "0.001 kHz",
        },
    )

    repaired = repair_counter_parameter_sequence([source])

    assert repaired[0]["数据明细"]["指示值 (Indicated)"] == "10.00002 MHz"
    assert "__parser_meta" not in repaired[0]


def test_counter_sequence_does_not_replace_limits_without_distinct_channels():
    params = [
        _param(
            "4 频率测量误差(Frequency Measurement Error)",
            {
                "通道 (Channel)": "CH1",
                "标准值 (Reference)": "10.00000000 MHz",
                "指示值 (Indicated)": "10.000002 MHz",
                "误差 (Error)": "0.002 kHz",
                "允许误差 (Limit)": limit_value,
                "U (k=2)": "0.001 kHz",
            },
        )
        for limit_value in ("±0.020 kHz", "±0.20 kHz")
    ]

    repaired = repair_counter_parameter_sequence(params)

    assert repaired[0]["数据明细"]["允许误差 (Limit)"] == "±0.020 kHz"
    assert repaired[1]["数据明细"]["允许误差 (Limit)"] == "±0.20 kHz"


def test_counter_batch_directly_passes_complete_input_sensitivity_data():
    params = [
        _param(
            "3 输入灵敏度检查(Input Sensitivity Check)",
            {
                "通道 (Channel)": "CH1",
                "频率 (Frequency)": "100 kHz",
                "灵敏度 (Sensitivity)": "9.2 mV",
            },
        ),
        _param(
            "4 频率测量误差(Frequency Measurement Error)",
            {
                "通道 (Channel)": "CH1",
                "标准值 (Reference)": "100.000000 kHz",
                "指示值 (Indicated)": "100.000020 kHz",
                "误差 (Error)": "0.02 Hz",
                "允许误差 (Limit)": "±0.20 Hz",
                "U (k=2)": "0.01 Hz",
            },
        ),
        _param(
            "5 周期测量误差(Period Measurement Error)",
            {
                "通道 (Channel)": "CH1",
                "标准值 (Reference)": "10.000000 μs",
                "指示值 (Indicated)": "9.999998 μs",
                "误差 (Error)": "-0.002 ns",
                "允许误差 (Limit)": "±0.020 ns",
                "U (k=2)": "0.001 ns",
            },
        ),
    ]
    kb_items = [
        {
            "file_code": "JJF 2196",
            "measured": "晶振频率",
            "measure_range_text": "相对频率偏差：10 MHz",
            "uncertainty": {"type": "Urel", "value_display": "Urel=1.0×10^-11"},
        },
        {
            "file_code": "JJF 2196",
            "measured": "频率",
            "measure_range_text": "10 Hz～18 GHz",
            "uncertainty": {"type": "Urel", "value_display": "Urel=6.5×10^-11"},
        },
        {
            "file_code": "JJF 2196",
            "measured": "周期",
            "measure_range_text": "1 ns～10 s",
            "uncertainty": {"type": "Urel", "value_display": "Urel=6.5×10^-11"},
        },
        {
            "file_code": "JJF 2196",
            "measured": "时间间隔",
            "measure_range_text": "1 ns～1 s",
            "uncertainty": {"type": "U", "value_display": "U=3 ns"},
        },
    ]
    context = resolve_parameter_rule_context(
        instrument_name="数字频率计",
        criterion="JJF 2196-2025",
    )

    result = run_agentic_batch(
        llm_client=None,
        llm_client_error=None,
        batch_params=params,
        kb_items=kb_items,
        instrument="数字频率计",
        criterion="JJF 2196-2025",
        cfg=SimpleNamespace(model="", temperature=0.0, topk=3),
        batch_index=1,
        rule_context=context,
    )

    assert [row.status for row in result.rows] == ["PASS", "PASS", "PASS"]
    assert "数据均完整" in result.rows[0].reason
    assert "不执行范围、误差和不确定度比较" in result.rows[0].reason
    assert result.rows[0].raw_row["special_rule_id"] == (
        "time_frequency.counter.input_sensitivity_data_quality"
    )
    assert result.rows[0].raw_row["comparison_skipped"] == [
        "range",
        "error",
        "uncertainty",
    ]
    assert result.rows[0].raw_row["KB编号"] == "不适用"
    assert result.rows[0].raw_row["KB条目"] == "输入灵敏度数据质量检查"
    assert result.rows[1].raw_row["KB条目"].startswith("频率")
    assert result.rows[1].raw_row["证书匹配项"] == "100.000000 kHz"
    assert result.rows[2].raw_row["KB条目"].startswith("周期")
    assert result.rows[2].raw_row["证书匹配项"] == "10.000000 μs"
