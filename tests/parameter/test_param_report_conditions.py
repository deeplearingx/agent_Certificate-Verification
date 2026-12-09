from types import SimpleNamespace

import pytest

from langchain_app.checks.parameter.parameter import (
    _build_evaluation_record,
    ParamCheckRow,
    _build_table_row_dict,
    _extract_param_measure_value,
    _evaluate_reference_measure_error_consistency,
    _evaluate_nominal_reference_error_consistency,
    _evaluate_warmup_heading_nominal_frequency_consistency,
    _relative_frequency_cert_u_for_comparison,
    _evaluate_selected_kb_results,
    _merge_param_rows,
    _record_to_param_check_row,
    _resolve_selected_kb_status,
    _summarize_structured_rows,
    _extract_kb_error_limit,
    _extract_param_condition_text,
    _format_cert_axis_for_candidate,
    _resolve_range_probe_value,
    _resolve_uncertainty_probe_value,
    _resolve_match_display_value,
    _row_to_markdown_line,
    _summarize_check_result,
    _simplify_review_reason_text,
)
from langchain_app.checks.parameter.judgment.validator import verify_error_logic
from langchain_app.checks.parameter.rule_sets.reference_oscillator_rules import (
    _evaluate_reference_oscillator_probe_ambiguity,
)
from langchain_app.checks.parameter.rule_sets.router import resolve_parameter_rule_context
from langchain_app.checks.parameter.reporting.batch import collect_certificate_params, run_agentic_batch
from langchain_app.services.md_parser_pipeline import parse_table_to_rows


def test_pulse_width_report_shows_signed_amplitude_for_repeated_nominal_times():
    title = "4 单脉冲宽度(Single Pulse Width)"
    rows = parse_table_to_rows([
        ["幅度 (Amplitude)", "标称值 (Nominal)", "测量值 (Measurement Value)", "误差 (Error)", "U (k=2)"],
        ["(V)", "(ns)", "(ns)", "(ns)", "(ns)"],
        ["+1", "10", "10.1", "-0.1", "2.4"],
        ["", "20", "20.1", "-0.1", "2.4"],
        ["-1", "10", "10.1", "-0.1", "2.4"],
        ["", "20", "20.1", "-0.1", "2.4"],
    ], title)
    params = collect_certificate_params({"依据参数_中间数据": rows})
    for index, param in enumerate(params, 1):
        param["__cert_index"] = index
    criterion = "JJF 1902-2021"
    result = run_agentic_batch(
        llm_client=None,
        llm_client_error=None,
        batch_params=params,
        kb_items=[{
            "file_code": "JJF1902",
            "measured": "单脉冲宽度",
            "measure_range_text": "1 ns～10 s",
            "uncertainty": {"value_display": "U=2.4ns"},
        }],
        instrument="时间间隔发生器",
        criterion=criterion,
        cfg=SimpleNamespace(model="", temperature=0.0, topk=3),
        batch_index=1,
        rule_context=resolve_parameter_rule_context(pdf_category="时间间隔发生器", criterion=criterion),
    )

    assert len(_merge_param_rows(result.rows)) == 4
    assert [row.raw_row["测试条件"] for row in result.rows] == [
        "幅度 (Amplitude): +1 V", "幅度 (Amplitude): +1 V",
        "幅度 (Amplitude): -1 V", "幅度 (Amplitude): -1 V",
    ]
    assert result.markdown.count("| 幅度 (Amplitude): +1 V |") == 2
    assert result.markdown.count("| 幅度 (Amplitude): -1 V |") == 2


def test_extract_param_condition_text_from_power_table_detail():
    param = {
        "param_name": "3 功率电平(Power Level)(at Hight level Output 1)",
        "信号 (Signal)": "GPS_L1",
        "频率 (Frequency)": "1575.42 MHz",
        "可调节功率值 (Slider Power value)": "15 dB",
        "标准值 (Reference)": "14.93 dBm",
        "U (k=2)": "0.40 dB",
        "__normalized_fields": {
            "measure_value": "1575.42 MHz",
            "reference_value": "14.93 dBm",
            "cert_u": "0.40 dB",
        },
    }

    condition = _extract_param_condition_text(param)

    assert condition == "信号: GPS_L1; 频率: 1575.42 MHz"


def test_extract_param_condition_text_skips_plain_frequency_result_rows():
    param = {
        "param_name": "2 参考频率(Reference Frequency)",
        "标准值 (Reference)": "10 MHz",
        "误差 (Error)": "-0.226 Hz",
        "U (k=2)": "0.03 mHz",
    }

    assert _extract_param_condition_text(param) == ""


def test_markdown_row_includes_condition_column():
    row = SimpleNamespace(
        status="PASS",
        reason="ok",
        raw_row=_build_table_row_dict(
            point_value="15 dB",
            param_name="3 功率电平(Power Level)(at Hight level Output 1)",
            condition_text="信号: GPS_L1; 频率: 1575.42 MHz",
            kb_code="JJF1931",
            kb_item="电平",
            match_value="14.93 dBm",
            range_text="0～30)dBm(9 kHz～26.5 GHz",
            cert_error="-0.07 dB",
            limit_text="N/A",
            cert_u="0.40 dB",
            kb_u="U=(0.04~0.18)dB",
            status="PASS",
            reason="ok",
        ),
    )

    line = _row_to_markdown_line(1, row)

    assert "| 信号: GPS_L1; 频率: 1575.42 MHz |" in line


def test_period_range_match_display_uses_range_probe_value():
    selected_kb = SimpleNamespace(capability_target="period_range")

    assert _resolve_match_display_value(selected_kb, "0 min", "1.000000 h") == "1.000000 h"


def test_period_range_probe_uses_reference_value():
    selected_kb = SimpleNamespace(capability_target="period_range", semantic_subtype="", source={})
    param = {
        "__parameter_contract": {
            "measure_value": "0 min",
            "reference_value": "1.000000 h",
        }
    }

    assert _resolve_range_probe_value(selected_kb, "0 min", "0.02 s", param=param, reference_val="1.000000 h") == "1.000000 h"


def test_reference_oscillator_metric_range_probe_uses_error_value_when_kb_range_is_metric_interval():
    selected_kb = SimpleNamespace(
        capability_target="reference_oscillator",
        semantic_subtype="relative_frequency_deviation",
        source={"measure_range_text": "相对频率偏差：±(1×10^-5～1×10^-10)"},
    )
    param = {
        "__parameter_contract": {
            "condition_value": "10 MHz",
            "error_value": "-4.1×10^-7",
        }
    }

    assert _resolve_range_probe_value(selected_kb, "", "-4.1×10^-7", param=param, reference_val="") == "-4.1×10^-7"


def test_reference_oscillator_range_probe_can_recover_candidate_frequency_point_when_condition_missing():
    selected_kb = SimpleNamespace(
        capability_target="reference_oscillator",
        semantic_subtype="timebase_accuracy",
        source={"measure_range_text": "10 MHz"},
    )
    param = {"__parameter_contract": {"error_value": "8.9×10^-8"}}

    assert _resolve_range_probe_value(selected_kb, "", "8.9×10^-8", param=param, reference_val="") == "10 MHz"


def test_frequency_accuracy_timebase_range_probe_uses_nominal_frequency_instead_of_error():
    selected_kb = SimpleNamespace(
        capability_target="frequency_accuracy",
        semantic_subtype="timebase_accuracy",
        source={"measure_range_text": "5 kHz～60 GHz"},
    )
    param = {
        "__parameter_contract": {
            "semantic_target": "frequency_accuracy",
            "semantic_subtype": "timebase_accuracy",
            "nominal_value": "10 MHz",
            "reference_value": "10.000000226 MHz",
            "error_value": "-0.226 Hz",
        }
    }

    assert _resolve_range_probe_value(selected_kb, "", "-0.226 Hz", param=param, reference_val="10.000000226 MHz") == "10 MHz"


def test_frequency_accuracy_timebase_range_probe_uses_single_frequency_point_for_discrete_kb():
    selected_kb = SimpleNamespace(
        capability_target="frequency_accuracy",
        semantic_subtype="timebase_accuracy",
        source={"measure_range_text": "10 MHz"},
    )
    param = {
        "__parameter_contract": {
            "semantic_target": "frequency_accuracy",
            "semantic_subtype": "timebase_accuracy",
            "nominal_value": "10 MHz",
            "error_value": "-0.226 Hz",
        }
    }

    assert _resolve_range_probe_value(selected_kb, "", "-0.226 Hz", param=param, reference_val="") == "10 MHz"


def test_reference_oscillator_without_plausible_cert_frequency_stays_review():
    candidate_source = {
        "measure_range_text": "1 MHz,2 MHz,5 MHz,10 MHz",
        "measured": "内晶振输出频率",
        "uncertainty": {"value_display": "Urel=3×10⁻¹²"},
        "file_code": "JJG238",
    }
    selected_candidate = SimpleNamespace(
        source=candidate_source,
        condition_axis="frequency_band",
        band_kind="discrete",
        discrete_points=(1_000_000.0, 2_000_000.0, 5_000_000.0, 10_000_000.0),
        capability_target="reference_oscillator",
        result_quantity="frequency_output",
    )
    selected_kb = SimpleNamespace(
        capability_target="reference_oscillator",
        semantic_subtype="",
        source=candidate_source,
        result_quantity="frequency_output",
    )
    selection_result = SimpleNamespace(
        cert_point=SimpleNamespace(
            semantic_target="reference_oscillator",
            semantic_subtype="",
        ),
        audit=SimpleNamespace(
            selected_target_relation="exact",
            used_fallback_candidate_target=False,
        ),
    )
    param = {
        "param_name": "3 时基(Time Base)",
        "__parameter_contract": {
            "nominal_value": "1 Hz",
            "reference_value": "1.00000145 Hz",
            "error_value": "-0.00000145 Hz",
            "limit_value": "±0.0000050 Hz",
        },
        "数据明细": {
            "标称值 (Nominal)": "1 Hz",
            "标准值 (Reference)": "1.00000145 Hz",
        },
    }

    evaluation = _evaluate_selected_kb_results(
        selection_result=selection_result,
        selected_candidate=selected_candidate,
        selected_kb=selected_kb,
        param=param,
        measure_val="",
        reference_val="1.00000145 Hz",
        error_val="-0.00000145 Hz",
        cert_u="0.00000039 Hz",
    )

    assert evaluation["range_result"]["status"] == "REVIEW"
    assert "证书仅给出低频显示/输出 1 Hz" in evaluation["range_result"]["reason"]
    assert evaluation["semantic_ambiguity"]["detected"] is True
    assert _resolve_selected_kb_status(
        evaluation["range_result"],
        evaluation["error_result"],
        evaluation["u_result"],
        evaluation["source_anomaly"],
        evaluation["semantic_ambiguity"],
    ) == "REVIEW"


def test_reference_oscillator_uses_the_unique_same_basis_frequency_point():
    """唯一 KB 频点可作为已批准的条件补全，不应保守降级 REVIEW。"""
    candidate = SimpleNamespace(
        capability_target="reference_oscillator",
        source={"measure_range_text": "10 MHz"},
        discrete_points=(10_000_000.0,),
    )
    kb = SimpleNamespace(capability_target="reference_oscillator", source=candidate.source)

    result = _evaluate_reference_oscillator_probe_ambiguity(
        param={"数据明细": {"项目": "相对频率偏差"}},
        selected_kb=kb,
        selected_candidate=candidate,
        range_probe_value="10 MHz",
        reference_val="5.7×10^-8",
        measure_val="",
    )

    assert result == {"detected": False, "reason": ""}


def test_period_accuracy_output_time_interval_range_probe_uses_reference_value():
    selected_kb = SimpleNamespace(capability_target="period_accuracy", semantic_subtype="output_time_interval", source={})
    param = {
        "__parameter_contract": {
            "reference_value": "1.0000 s",
            "error_value": "0.0 ms",
        }
    }

    assert _resolve_range_probe_value(selected_kb, "", "0.0 ms", param=param, reference_val="1.0000 s") == "1.0000 s"


def test_output_time_interval_probe_recovers_subtype_from_kb_text_when_contract_is_stale():
    selected_kb = SimpleNamespace(
        capability_target="period_accuracy",
        semantic_subtype="",
        measured="输出时间间隔",
        unit_family="time",
        source={"measured": "输出时间间隔", "measure_range_text": ">1 ms～9999.9 s"},
    )
    param = {
        "param_name": "3 秒表功能输出时间间隔(Time Interval)",
        "__parameter_contract": {
            "semantic_target": "period_accuracy",
            "semantic_subtype": "__default__",
            "reference_value": "1.0000 s",
            "error_value": "0.0 ms",
            "cert_u": "0.1 ms",
            "unit_family": "time",
        },
    }

    assert _resolve_range_probe_value(selected_kb, "", "0.0 ms", param=param, reference_val="1.0000 s") == "1.0000 s"
    assert _resolve_uncertainty_probe_value(param, "", "0.0 ms", selected_kb=selected_kb, reference_val="1.0000 s") == "1.0000 s"


def test_period_accuracy_default_probe_uses_reference_value_for_range_and_uncertainty():
    selected_kb = SimpleNamespace(
        capability_target="period_accuracy",
        semantic_subtype="__default__",
        measured="时间(延时)",
        unit_family="time",
        source={"measured": "时间(延时)", "measure_range_text": "1 ms～9999 s"},
    )
    param = {
        "param_name": "2 时间(Time)",
        "__parameter_contract": {
            "semantic_target": "period_accuracy",
            "semantic_subtype": "__default__",
            "reference_value": "10.02 s",
            "error_value": "-0.02 s",
            "cert_u": "0.01 s",
            "unit_family": "time",
        },
    }

    assert _resolve_range_probe_value(selected_kb, "", "-0.02 s", param=param, reference_val="10.02 s") == "10.02 s"
    assert _resolve_uncertainty_probe_value(
        param,
        "",
        "-0.02 s",
        selected_kb=selected_kb,
        reference_val="10.02 s",
    ) == "10.02 s"


def test_reference_oscillator_range_probe_prefers_candidate_applicability_point_over_offset_reference():
    selected_kb = SimpleNamespace(
        capability_target="reference_oscillator",
        semantic_subtype="warmup_characteristics",
        source={"measure_range_text": "10 MHz"},
    )
    param = {
        "__parameter_contract": {
            "semantic_target": "reference_oscillator",
            "semantic_subtype": "warmup_characteristics",
            "reference_value": "10.000000693 MHz",
            "error_value": "-0.693 Hz",
        }
    }

    assert _resolve_range_probe_value(selected_kb, "", "-0.693 Hz", param=param, reference_val="10.000000693 MHz") == "10 MHz"


def test_reference_oscillator_limit_extraction_ignores_metric_labels_when_strict():
    source = {
        "raw": "相对频率偏差：10 MHz",
        "measure_range_text": "相对频率偏差：10 MHz",
    }

    assert _extract_kb_error_limit(source, strict_keys_only=True) == "N/A"


def test_reference_measure_error_consistency_flags_source_anomaly():
    result = _evaluate_reference_measure_error_consistency(
        "225.000000 MHz",
        "10.00038 MHz",
        "0.38 kHz",
    )

    assert result["detected"] is True
    assert "parser/source anomaly" in result["reason"]


def test_reference_measure_error_consistency_accepts_reverse_sign_convention():
    result = _evaluate_reference_measure_error_consistency(
        "5 ns",
        "3.1 ns",
        "1.9 ns",
    )

    assert result["detected"] is False
    assert result["error_sign_convention"] == "reference_minus_measure"


def test_explicit_nominal_reference_error_layout_requires_reference_minus_error():
    consistent = _evaluate_nominal_reference_error_consistency(
        {
            "__parameter_contract": {
                "row_shape": "nominal_reference_error_u",
                "nominal_value": "100.000 ms",
                "reference_value": "100.002 ms",
                "error_value": "0.002 ms",
                "source_headers": {
                    "nominal_value": "标称值",
                    "reference_value": "标准值",
                    "error_value": "误差",
                },
            }
        }
    )
    inconsistent = _evaluate_nominal_reference_error_consistency(
        {
            "__parameter_contract": {
                "row_shape": "nominal_reference_error_u",
                "nominal_value": "100.001 ms",
                "reference_value": "100.002 ms",
                "error_value": "0.002 ms",
                "source_headers": {
                    "nominal_value": "标称值",
                    "reference_value": "标准值",
                    "error_value": "误差",
                },
            }
        }
    )

    assert consistent["detected"] is False
    assert inconsistent["detected"] is True
    assert inconsistent["severity"] == "FAIL"
    assert "标准值−误差应等于标称值" in inconsistent["reason"]


def test_explicit_nominal_reference_error_layout_accepts_table_level_plus_error_convention():
    consistent = _evaluate_nominal_reference_error_consistency(
        {
            "__parser_meta": {
                "nominal_reference_error_convention": "reference_plus_error_equals_nominal"
            },
            "__parameter_contract": {
                "row_shape": "nominal_reference_error_u",
                "nominal_value": "10.000 s",
                "reference_value": "10.020 s",
                "error_value": "-0.020 s",
                "source_headers": {
                    "nominal_value": "标称值",
                    "reference_value": "标准值",
                    "error_value": "误差",
                },
            },
        }
    )
    inconsistent = _evaluate_nominal_reference_error_consistency(
        {
            "__parser_meta": {
                "nominal_reference_error_convention": "reference_plus_error_equals_nominal"
            },
            "__parameter_contract": {
                "row_shape": "nominal_reference_error_u",
                "nominal_value": "10.001 s",
                "reference_value": "10.020 s",
                "error_value": "-0.020 s",
                "source_headers": {
                    "nominal_value": "标称值",
                    "reference_value": "标准值",
                    "error_value": "误差",
                },
            },
        }
    )

    assert consistent["detected"] is False
    assert consistent["formula"] == "reference_plus_error_equals_nominal"
    assert inconsistent["severity"] == "FAIL"
    assert "标准值＋误差应等于标称值" in inconsistent["reason"]


def test_generic_nominal_reference_error_rows_keep_inferred_convention_in_evaluation():
    rows = parse_table_to_rows(
        [
            ["标称值 (Nominal)", "标准值 (Reference)", "误差 (Error)", "其他信息"],
            ["(m/s2)", "(m/s2)", "(m/s2)", "(m/s2)"],
            ["36000", "36000.003", "-0.003", "0.30"],
            ["-36000", "-36000.000", "0.000", "0.30"],
        ],
        "5.3.2 加速度(Accelerated Speed)",
    )

    result = _evaluate_nominal_reference_error_consistency(rows[0])

    assert result["detected"] is False
    assert result["formula"] == "reference_plus_error_equals_nominal"


def test_ambiguous_nominal_reference_error_table_requires_review():
    result = _evaluate_nominal_reference_error_consistency(
        {
            "__parser_meta": {
                "nominal_reference_error_convention": "ambiguous_mixed_sign_conventions"
            },
            "__parameter_contract": {
                "row_shape": "nominal_reference_error_u",
                "nominal_value": "10.000 s",
                "reference_value": "10.020 s",
                "error_value": "-0.020 s",
                "source_headers": {
                    "nominal_value": "标称值",
                    "reference_value": "标准值",
                    "error_value": "误差",
                },
            },
        }
    )

    assert result["detected"] is True
    assert result["severity"] == "REVIEW"


def test_nominal_reference_error_contradiction_is_a_final_fail_not_review():
    selected_kb = SimpleNamespace(
        capability_target="period_range",
        semantic_subtype="",
        source={
            "file_code": "JJG 238",
            "measured": "时间间隔",
            "measure_range_text": "1 ms～1 s",
            "uncertainty": {"type": "U", "value_display": "U=0.005 ms"},
        },
    )
    param = {
        "param_name": "时间间隔测量(Time Interval Measurement)",
        "__parameter_contract": {
            "row_shape": "nominal_reference_error_u",
            "semantic_target": "period_accuracy",
            "nominal_value": "100.001 ms",
            "reference_value": "100.002 ms",
            "error_value": "0.002 ms",
            "limit_value": "±0.01 ms",
            "cert_u": "0.01 ms",
            "source_headers": {
                "nominal_value": "标称值",
                "reference_value": "标准值",
                "error_value": "误差",
            },
        },
    }

    evaluation = _evaluate_selected_kb_results(
        selection_result=None,
        selected_candidate=None,
        selected_kb=selected_kb,
        param=param,
        measure_val="100.002 ms",
        reference_val="100.001 ms",
        error_val="0.002 ms",
        cert_u="0.01 ms",
    )

    assert evaluation["error_result"]["status"] == "FAIL"
    assert _resolve_selected_kb_status(
        evaluation["range_result"],
        evaluation["error_result"],
        evaluation["u_result"],
        evaluation["source_anomaly"],
        evaluation["semantic_ambiguity"],
    ) == "FAIL"


def test_warmup_heading_frequency_conflicting_with_nominal_is_source_anomaly():
    result = _evaluate_warmup_heading_nominal_frequency_consistency(
        {
            "项目名称": "2.2开机特性(5 MHz)",
            "__parameter_contract": {"semantic_subtype": "warmup_characteristics"},
        },
        "10 MHz",
    )

    assert result["detected"] is True
    assert "parser/source anomaly" in result["reason"]


def test_frequency_standard_bare_scientific_u_matches_kb_urel_as_coefficient():
    cert_u = _relative_frequency_cert_u_for_comparison(
        {
            "__parameter_contract": {"semantic_subtype": "warmup_characteristics"},
        },
        SimpleNamespace(capability_target="reference_oscillator"),
        "3.0×10^-12",
        "Urel=1.4×10⁻¹²",
    )

    assert cert_u == "Urel=3.0×10^-12"


def test_extract_param_measure_value_does_not_reuse_range_point_for_accuracy_row():
    param = {
        "param_name": "2 计时(Time)",
        "__normalized_fields": {
            "point_value": "0.01ms~9.99999s",
            "nominal_value": "0.001 s",
            "reference_value": "0.00099 s",
            "error_value": "0.00001 s",
        },
        "__parameter_contract": {
            "row_shape": "item_nominal_reference_error_u",
            "semantic_target": "period_range",
        },
        "__parser_meta": {
            "header_rules": {
                "point_value": "量程 (Range)",
                "reference_value": "标准值 (Reference)",
                "error_value": "误差 (Error)",
            }
        },
    }

    assert _extract_param_measure_value(param) == ""


def test_period_accuracy_row_with_range_point_can_pass_without_source_anomaly():
    candidate_source = {
        "measure_range_text": "≥1.5 μs～24 h",
        "measured": "时间间隔",
        "uncertainty": {"value_display": "0.58%"},
        "file_code": "JJG238",
    }
    selected_candidate = SimpleNamespace(
        source=candidate_source,
        condition_axis="period_band",
        capability_target="period_range",
        result_quantity="time_interval",
    )
    selected_kb = SimpleNamespace(
        capability_target="period_range",
        semantic_subtype="",
        source=candidate_source,
        result_quantity="time_interval",
    )
    selection_result = SimpleNamespace(
        cert_point=SimpleNamespace(
            semantic_target="period_range",
            semantic_subtype="",
        ),
        audit=SimpleNamespace(
            selected_target_relation="exact",
            used_fallback_candidate_target=False,
        ),
    )
    param = {
        "param_name": "2 计时(Time)",
        "__normalized_fields": {
            "point_value": "0.01ms~9.99999s",
            "nominal_value": "0.001 s",
            "reference_value": "0.00099 s",
            "error_value": "0.00001 s",
            "limit_value": "±0.00001 s",
            "cert_u": "0.00001 s",
        },
        "__parameter_contract": {
            "row_shape": "item_nominal_reference_error_u",
            "semantic_target": "period_range",
            "reference_value": "0.00099 s",
            "error_value": "0.00001 s",
            "limit_value": "±0.00001 s",
            "cert_u": "0.00001 s",
        },
        "__parser_meta": {
            "header_rules": {
                "point_value": "量程 (Range)",
                "reference_value": "标准值 (Reference)",
                "error_value": "误差 (Error)",
                "cert_u": "U (k=2)",
            }
        },
    }

    measure_val = _extract_param_measure_value(param)
    assert measure_val == ""

    evaluation = _evaluate_selected_kb_results(
        selection_result=selection_result,
        selected_candidate=selected_candidate,
        selected_kb=selected_kb,
        param=param,
        measure_val=measure_val,
        reference_val="0.00099 s",
        error_val="0.00001 s",
        cert_u="0.00001 s",
    )

    assert evaluation["source_anomaly"]["detected"] is False
    assert evaluation["range_result"]["status"] == "PASS"
    assert evaluation["error_result"]["status"] == "PASS"
    assert evaluation["u_result"]["status"] == "PASS"
    assert _resolve_selected_kb_status(
        evaluation["range_result"],
        evaluation["error_result"],
        evaluation["u_result"],
        evaluation["source_anomaly"],
        evaluation["semantic_ambiguity"],
    ) == "PASS"


@pytest.mark.parametrize("reference,expected_anomaly", [
    ("10.0000007 μs", False),
    ("10.000007 μs", True),
])
def test_period_source_consistency_uses_certificate_reference_even_when_range_uses_nominal(reference, expected_anomaly):
    selected_kb = SimpleNamespace(
        capability_target="period_range",
        semantic_subtype="",
        source={
            "file_code": "JJF1902", "measured": "连续脉冲周期", "measure_range_text": "1 ns～10 s",
            "uncertainty": {"value_display": "U=2.4ns"},
        },
    )
    nominal = "10.00000000 μs"
    param = {
        "param_name": "3 连续脉冲周期 (续表)",
        "__parameter_contract": {
            "row_shape": "nominal_reference_error_u", "semantic_target": "period_accuracy",
            "nominal_value": nominal, "reference_value": reference, "error_value": "0.0007 ns",
            "limit_value": "±0.030 ns", "cert_u": "0.0006 ns",
        },
        "__parser_meta": {"nominal_reference_error_convention": "reference_minus_error_equals_nominal"},
    }

    evaluation = _evaluate_selected_kb_results(
        selection_result=None, selected_candidate=None, selected_kb=selected_kb, param=param,
        measure_val=reference, reference_val=nominal, error_val="0.0007 ns", cert_u="0.0006 ns",
        rule_context=resolve_parameter_rule_context(pdf_category="时间间隔发生器", criterion="JJF 1902-2021"),
    )

    assert evaluation["source_anomaly"]["detected"] is expected_anomaly


def test_reference_oscillator_evaluation_does_not_treat_frequency_point_as_error_limit():
    selected_kb = SimpleNamespace(
        capability_target="reference_oscillator",
        semantic_subtype="relative_frequency_deviation",
        measured="晶振频率",
        source={
            "file_code": "JJF 2196",
            "measured": "晶振频率",
            "measure_range_text": "相对频率偏差：10 MHz",
            "raw": "相对频率偏差：10 MHz",
            "uncertainty": {"type": "Urel", "value_display": "Urel=1.0×10⁻¹¹"},
        },
    )

    evaluation = _evaluate_selected_kb_results(
        selection_result=None,
        selected_candidate=None,
        selected_kb=selected_kb,
        param={
            "param_name": "2.1 相对频率偏差(Relative Frequency Deviation)",
            "__parameter_contract": {
                "item_label": "10 MHz",
                "error_value": "-4.1×10^-7",
                "cert_u": "1.0×10^-11",
            },
        },
        measure_val="",
        reference_val="10 MHz",
        error_val="-4.1×10^-7",
        cert_u="1.0×10^-11",
    )

    assert evaluation["display_limit"] == "N/A"
    assert evaluation["error_result"]["status"] == "PASS"
    assert "误差或限值缺失 -> Skip" in evaluation["error_result"]["reason"]


def test_reference_oscillator_metric_interval_uses_metric_probe_for_range_check():
    selected_kb = SimpleNamespace(
        capability_target="reference_oscillator",
        semantic_subtype="relative_frequency_deviation",
        measured="频率",
        source={
            "file_code": "JJF 1984",
            "measured": "频率",
            "measure_range_text": "相对频率偏差：±(1×10^-5～1×10^-10)",
            "raw": "相对频率偏差：±(1×10^-5～1×10^-10)",
            "uncertainty": {"type": "Urel", "value_display": "Urel=1.0×10⁻¹¹"},
        },
    )

    evaluation = _evaluate_selected_kb_results(
        selection_result=None,
        selected_candidate=None,
        selected_kb=selected_kb,
        param={
            "param_name": "2.3 相对频率偏差(Relative Frequency Deviation)",
            "__parameter_contract": {
                "condition_value": "10 MHz",
                "measure_value": "10 MHz",
                "error_value": "4×10^-10",
                "cert_u": "1.0×10^-10",
            },
        },
        measure_val="10 MHz",
        reference_val="10 MHz",
        error_val="4×10^-10",
        cert_u="1.0×10^-10",
    )

    assert evaluation["range_probe_value"] == "4×10^-10"
    assert evaluation["range_result"]["status"] == "PASS"


def test_capability_effective_after_calibration_requires_review():
    from langchain_app.checks.parameter.judgment.evaluation import _resolve_selected_kb_status

    selected_kb = SimpleNamespace(
        capability_target="reference_oscillator", semantic_subtype="relative_frequency_deviation",
        measured="频率", source={
            "file_code": "JJF1957", "measured": "频率",
            "measure_range_text": "相对频率偏差：±(2×10^-10～1×10^-11)",
            "uncertainty": {"type": "Urel", "value_display": "Urel=1.6×10⁻¹¹"},
            "meta": {"生效日期": "2025-11-27"},
        },
    )
    param = {
        "param_name": "相对频率偏差",
        "__calibration_date": "2025-01-26",
        "__parameter_contract": {"condition_value": "10 MHz", "error_value": "3×10^-11"},
    }
    # 1) Numeric evaluation is preserved even when strict date review triggers;
    #    real U < CMC FAIL must still dominate over date REVIEW.
    evaluation = _evaluate_selected_kb_results(
        selection_result=None, selected_candidate=None, selected_kb=selected_kb,
        param=param, measure_val="10 MHz", reference_val="10 MHz",
        error_val="3×10^-11", cert_u="3×10^-12",
    )
    assert evaluation["range_result"]["status"] == "PASS"
    assert evaluation["u_result"]["status"] == "FAIL"
    assert evaluation["capability_date_result"]["status"] == "REVIEW"
    assert "2025-11-27" in evaluation["capability_date_result"]["reason"]
    assert _resolve_selected_kb_status(
        evaluation["range_result"],
        evaluation["error_result"],
        evaluation["u_result"],
        evaluation["source_anomaly"],
        evaluation["semantic_ambiguity"],
        capability_date_result=evaluation["capability_date_result"],
    ) == "FAIL"

    # 2) In strict mode a later effective date produces REVIEW; warn_only turns it into WARN -> PASS.
    eval_pass_strict = _evaluate_selected_kb_results(
        selection_result=None, selected_candidate=None, selected_kb=selected_kb,
        param=param, measure_val="10 MHz", reference_val="10 MHz",
        error_val="3×10^-11", cert_u="3×10^-11",
        cnas_effective_date_policy="strict",
    )
    assert _resolve_selected_kb_status(
        eval_pass_strict["range_result"],
        eval_pass_strict["error_result"],
        eval_pass_strict["u_result"],
        eval_pass_strict["source_anomaly"],
        eval_pass_strict["semantic_ambiguity"],
        capability_date_result=eval_pass_strict["capability_date_result"],
    ) == "REVIEW"

    eval_pass_warn = _evaluate_selected_kb_results(
        selection_result=None, selected_candidate=None, selected_kb=selected_kb,
        param=param, measure_val="10 MHz", reference_val="10 MHz",
        error_val="3×10^-11", cert_u="3×10^-11",
        cnas_effective_date_policy="warn_only",
    )
    assert eval_pass_warn["capability_date_result"]["status"] == "WARN"
    assert eval_pass_warn["capability_date_result"]["reason_code"] == "CAPABILITY_EFFECTIVE_AFTER_CALIBRATION"
    assert "2025-11-27" in eval_pass_warn["capability_date_result"]["reason"]
    assert _resolve_selected_kb_status(
        eval_pass_warn["range_result"],
        eval_pass_warn["error_result"],
        eval_pass_warn["u_result"],
        eval_pass_warn["source_anomaly"],
        eval_pass_warn["semantic_ambiguity"],
        capability_date_result=eval_pass_warn["capability_date_result"],
    ) == "PASS"

    param["__calibration_date"] = "2025-11-27"
    evaluation = _evaluate_selected_kb_results(
        selection_result=None, selected_candidate=None, selected_kb=selected_kb,
        param=param, measure_val="10 MHz", reference_val="10 MHz",
        error_val="3×10^-11", cert_u="3×10^-12",
    )
    assert evaluation["capability_date_result"]["status"] == "PASS"
    assert evaluation["u_result"]["status"] == "FAIL"


def test_missing_capability_date_uses_verified_source_or_requires_review(monkeypatch):
    from langchain_app.checks.parameter.judgment.evaluation import _capability_date_review
    import langchain_app.services.cnas_date_evidence as evidence

    metadata = {"source_type": "cnas", "source_file": "scope.txt"}
    param = {"__calibration_date": "2025-01-26"}
    monkeypatch.setattr(evidence, "find_date_evidence", lambda _: {"生效日期": "2025-11-27"})
    assert "晚于校准日期" in _capability_date_review(param, {"meta": metadata})
    monkeypatch.setattr(evidence, "find_date_evidence", lambda _: {})
    assert "无法确认" in _capability_date_review(param, {"meta": metadata})


def test_uncertainty_close_to_display_precision_is_review():
    selected_kb = SimpleNamespace(
        capability_target="power_accuracy", semantic_subtype="voltage_amplitude", measured="幅度",
        source={"file_code": "JJG840", "measured": "幅度", "measure_range_text": "100mV～100V",
                "uncertainty": {"value_display": "Urel=0.05%"}},
    )
    param = {"param_name": "方波输出幅度", "__parameter_contract": {
        "semantic_target": "power_accuracy", "semantic_subtype": "voltage_amplitude",
        "measure_value": "10.023 Vp-p", "reference_value": "10.023 Vp-p",
        "error_value": "-0.023 Vp-p", "cert_u": "0.005 Vp-p",
    }}
    evaluation = _evaluate_selected_kb_results(
        selection_result=None, selected_candidate=None, selected_kb=selected_kb, param=param,
        measure_val="10.023 Vp-p", reference_val="10.023 Vp-p",
        error_val="-0.023 Vp-p", cert_u="0.005 Vp-p",
    )
    assert evaluation["u_result"]["status"] == "REVIEW"
    assert evaluation["u_result"]["comparison_mode"] == "rounding_ambiguity"

    from langchain_app.checks.parameter.reporting.batch import _uncertainty_review_reason_code

    assert _uncertainty_review_reason_code(evaluation["u_result"]) == "UNCERTAINTY_ROUNDING_AMBIGUITY"


@pytest.mark.parametrize(
    ("limit", "expected_status"),
    [("±0.011 Vp-p", "PASS"), ("<0 Vp-p", "FAIL"), ("±0.011 Hz", "REVIEW")],
)
def test_zero_error_is_compared_against_explicit_certificate_limit(limit, expected_status):
    selected_kb = SimpleNamespace(
        capability_target="power_accuracy", semantic_subtype="voltage_amplitude", measured="幅度",
        source={"file_code": "JJG840", "measured": "幅度", "measure_range_text": "100mV～100V",
                "uncertainty": {"value_display": "Urel=0.05%"}},
    )
    param = {"param_name": "正弦波输出幅度", "__parameter_contract": {
        "semantic_target": "power_accuracy", "semantic_subtype": "voltage_amplitude",
        "measure_value": "1.000 Vp-p", "reference_value": "1.000 Vp-p",
        "error_value": "0.000 Vp-p", "limit_value": limit,
        "cert_u": "0.001 Vp-p",
    }}

    evaluation = _evaluate_selected_kb_results(
        selection_result=None, selected_candidate=None, selected_kb=selected_kb, param=param,
        measure_val="1.000 Vp-p", reference_val="1.000 Vp-p", error_val="0.000 Vp-p", cert_u="0.001 Vp-p",
    )

    assert evaluation["error_result"]["status"] == expected_status
    assert evaluation["error_result"]["comparison_target_source"] == "certificate_error_limit"
    assert evaluation["error_result"].get("comparison_mode") != "not_applicable_zero_error"


def test_allowable_error_display_and_check_use_certificate_limit_only():
    selected_kb = SimpleNamespace(
        capability_target="frequency_accuracy",
        semantic_subtype="",
        measured="频率",
        source={
            "file_code": "JJF 2196",
            "measured": "频率",
            "measure_range_text": "10 Hz～18 GHz",
            "raw": "频率 10 Hz～18 GHz 允许误差 ±0.0020 kHz",
            "uncertainty": {"type": "Urel", "value_display": "Urel=6.5×10⁻¹¹"},
        },
    )

    evaluation = _evaluate_selected_kb_results(
        selection_result=None,
        selected_candidate=None,
        selected_kb=selected_kb,
        param={
            "param_name": "4 频率测量误差(Frequency Measurement Error)",
            "__parameter_contract": {
                "measure_value": "10.00005 MHz",
                "error_value": "0.005 kHz",
                "cert_u": "0.0006 kHz",
            },
        },
        measure_val="10.00005 MHz",
        reference_val="",
        error_val="0.005 kHz",
        cert_u="0.0006 kHz",
    )

    assert evaluation["kb_error"] == "±0.0020 kHz"
    assert evaluation["display_limit"] == "N/A"
    assert evaluation["error_result"]["status"] == "PASS"
    assert "误差或限值缺失 -> Skip" in evaluation["error_result"]["reason"]


def test_symmetric_error_limit_reason_uses_greater_than_when_over_limit():
    result = verify_error_logic("0.005 kHz", "±0.0020 kHz", "10.00005 MHz")

    assert '"status": "FAIL"' in result
    assert "abs(0.005 kHz) > ±0.0020 kHz" in result


def test_source_anomaly_does_not_override_real_fail():
    status = _resolve_selected_kb_status(
        {"status": "PASS"},
        {"status": "FAIL"},
        {"status": "PASS"},
        {"detected": True, "reason": "parser/source anomaly"},
    )

    assert status == "FAIL"


def test_validator_error_is_not_downgraded_to_pass():
    status = _resolve_selected_kb_status(
        {"status": "PASS"},
        {"status": "ERROR"},
        {"status": "PASS"},
        {"detected": False},
    )

    assert status == "ERROR"


def test_real_fail_takes_priority_over_validator_error():
    status = _resolve_selected_kb_status(
        {"status": "FAIL"},
        {"status": "ERROR"},
        {"status": "PASS"},
        {"detected": False},
    )

    assert status == "FAIL"


def test_summarize_check_result_prefers_short_human_readable_text():
    assert (
        _summarize_check_result("范围", {"status": "PASS", "reason": "范围核验:PASS(10 MHz 在 [1 MHz, 20 MHz])"})
        == "范围符合（对比值: 10 MHz；允许区间: [1 MHz, 20 MHz]）"
    )
    assert _summarize_check_result("误差", {"status": "PASS", "reason": "误差或限值缺失 -> Skip"}) == "误差项缺少证书允许误差，已跳过"
    assert (
        _summarize_check_result(
            "不确定度",
            {
                "status": "FAIL",
                "reason": "证书不确定度(1) < 知识库要求(2)",
                "cert_u_display": "1.0×10^-12",
                "kb_u_display": "Urel=1.6×10^-11",
            },
        )
        == "不确定度不满足要求（证书U: 1.0×10^-12；要求: Urel=1.6×10^-11）"
    )


def test_summarize_check_result_uses_metric_interval_wording_for_symmetric_range_fail():
    assert (
        _summarize_check_result(
            "范围",
            {
                "status": "FAIL",
                "reason": "对称范围核验:FAIL(1.0×10^-8 不在 [1×10^-11, 2×10^-10])",
            },
        )
        == "指标值超出允许区间（指标值: 1.0×10^-8；允许区间: [1×10^-11, 2×10^-10]）"
    )


def test_simplify_review_reason_text_uses_short_chinese_summary():
    text = _simplify_review_reason_text("same basis but no compatible candidate")

    assert text == "同规程下没有可直接匹配的KB条目，需人工核验"


def test_review_summary_uses_structured_reason_type_instead_of_reason_text_guessing():
    row = ParamCheckRow(
        basis_code="JJF2196",
        batch_label="Batch 1",
        batch_index=1,
        row_index=1,
        cert_index=1,
        param_name="4 频率测量误差(Frequency Measurement Error)",
        point_key="k1",
        match_value="10.00005 MHz",
        point_value="1",
        status="REVIEW",
        reason="truncated summary text",
        kb_code="JJF2196",
        kb_item="频率",
        range_text="10 Hz～18 GHz",
        cert_error="0.005 kHz",
        limit_text="±0.020 kHz",
        cert_u="0.001 kHz",
        kb_u="Urel=6.5×10⁻¹¹",
        raw_row={"判定": "REVIEW", "说明": "truncated summary text"},
        review_reason_type="source_field_gap",
    )

    summary = _summarize_structured_rows([row])
    merged = _merge_param_rows([row])

    assert summary["field_gap_review"] == 1
    assert summary["other_review"] == 0
    assert merged[0].review_reason_type == "source_field_gap"


def test_review_summary_prefers_evaluation_record_over_reason_text():
    row_dict = _build_table_row_dict(
        point_value="1",
        param_name="4 频率测量误差(Frequency Measurement Error)",
        condition_text="N/A",
        kb_code="JJF2196",
        kb_item="频率",
        match_value="10.00038 MHz",
        range_text="10 Hz～18 GHz",
        cert_error="0.38 kHz",
        limit_text="±0.68 kHz",
        cert_u="0.003 kHz",
        kb_u="Urel=6.5×10⁻¹¹",
        status="REVIEW",
        reason="truncated summary text",
    )
    record = _build_evaluation_record(
        basis_code="JJF2196",
        batch_label="Batch 1",
        batch_index=1,
        row_index=1,
        cert_index=1,
        param_name="4 频率测量误差(Frequency Measurement Error)",
        point_key="k2",
        match_value="10.00038 MHz",
        point_value="1",
        status="REVIEW",
        reason="truncated summary text",
        anomaly_flags=("source_anomaly",),
        display_fields=row_dict,
    )

    row = _record_to_param_check_row(record)
    summary = _summarize_structured_rows([row])
    merged = _merge_param_rows([row])

    assert summary["field_gap_review"] == 1
    assert summary["other_review"] == 0
    assert merged[0].review_reason_type == "source_field_gap"


def test_evaluation_record_maps_fallback_cross_target_review_to_semantic_ambiguity():
    row_dict = _build_table_row_dict(
        point_value="10.00000 min",
        param_name="5 周期测量误差(Period Measurement Error)",
        condition_text="N/A",
        kb_code="JJF2196",
        kb_item="周期",
        match_value="10.00000 min",
        range_text="1 ns～10 s",
        cert_error="0.02 s",
        limit_text="±0.10 s",
        cert_u="0.01 s",
        kb_u="Urel=6.5×10⁻¹¹",
        status="REVIEW",
        reason="short note",
    )
    record = _build_evaluation_record(
        basis_code="JJF2196",
        batch_label="Batch 1",
        batch_index=1,
        row_index=1,
        cert_index=1,
        param_name="5 周期测量误差(Period Measurement Error)",
        point_key="k3",
        match_value="10.00000 min",
        point_value="10.00000 min",
        status="REVIEW",
        reason="short note",
        anomaly_flags=("fallback_cross_target",),
        selected_target_relation="fallback_cross_target",
        display_fields=row_dict,
    )

    assert record.review_reason_type == "semantic_ambiguity"


def test_period_range_axis_display_prefers_reference_value():
    candidate = SimpleNamespace(condition_axis="period_band", capability_target="period_range")

    assert _format_cert_axis_for_candidate(candidate, "0 min", "1.000000 h", "", "") == "3600 s"


def test_period_range_axis_display_ignores_noisy_point_text():
    candidate = SimpleNamespace(condition_axis="period_band", capability_target="period_range")
    noisy_point_text = "{\"schema_version\": 2, \"reference_value\": \"10.00000 min\", \"error_value\": \"0.02 s\"}"

    assert _format_cert_axis_for_candidate(candidate, "10 min", "10.00000 min", "", noisy_point_text) == "600 s"
def test_pdf_table_warning_forces_document_review_before_standard_rows():
    from langchain_app.checks.parameter.reporting.batch import _resolve_document_parameter_review_reason

    data = {"__document_parser_meta": {"table_cell_warnings": [
        {"page": 5, "section": "输出幅度", "warning_code": "TABLE_SOURCE_UNCONFIRMED"}
    ]}}
    reason = _resolve_document_parameter_review_reason(data, [{"__parser_meta": {"parse_source": "standard_table"}}])
    assert "第5页" in reason
    assert "输出幅度" in reason
    assert "TABLE_SOURCE_UNCONFIRMED" in reason


def test_local_table_warning_only_reviews_matching_measurement_table():
    from langchain_app.checks.parameter.reporting.batch import (
        _build_review_rows_for_params,
        _resolve_document_parameter_review_reason,
    )
    from langchain_app.checks.parameter.reporting.report_render import _classify_review_reason

    affected = {
        "param_name": "3 正弦波输出幅度(Sine Wave Amplitude)",
        "测量值": "3 正弦波输出幅度(Sine Wave Amplitude)",
        "__parser_meta": {"parse_source": "html_table", "source_page": 5, "source_table": 0},
    }
    unrelated = {
        "param_name": "2 输出频率(Output Frequency)",
        "测量值": "2 输出频率(Output Frequency)",
        "__parser_meta": {"parse_source": "html_table", "source_page": 5, "source_table": 1},
    }
    same_name_other_page = {
        "param_name": "3 正弦波输出幅度(Sine Wave Amplitude)",
        "测量值": "3 正弦波输出幅度(Sine Wave Amplitude)",
        "__parser_meta": {"parse_source": "html_table", "source_page": 4, "source_table": 0},
    }
    root = {"__document_parser_meta": {"table_cell_warnings": [{
        "page": 5,
        "table": 0,
        "section": "3 正弦波输出幅度(Sine Wave Amplitude)(Cont'd)",
        "warning_code": "TABLE_WAVE_AMPLITUDE_SOURCE_UNCONFIRMED",
        "reason": "unsupported_html_spans",
    }]}}

    document_reason = _resolve_document_parameter_review_reason(
        root, [affected, unrelated, same_name_other_page]
    )

    assert document_reason == ""
    assert affected["__table_cell_warnings"][0]["scope"] == "table"
    assert "__table_cell_warnings" not in unrelated
    assert "__table_cell_warnings" not in same_name_other_page
    review_row = _build_review_rows_for_params(
        [affected], basis_code="JJF0001", reason="", batch_index=1
    )[0]
    assert review_row.status == "REVIEW"
    assert review_row.review_reason_type == "source_field_gap"
    assert review_row.review_reason_code == "TABLE_WAVE_AMPLITUDE_SOURCE_UNCONFIRMED"
    assert review_row.review_scope == "table"
    assert review_row.evidence_location == "PDF 第5页 / 表1 / 3 正弦波输出幅度(Sine Wave Amplitude)(Cont'd)"
    assert review_row.evaluation_record.anomaly_flags == ()
    assert _classify_review_reason(review_row.reason) == "source_field_gap"
    second_basis_row = _build_review_rows_for_params(
        [affected], basis_code="JJF0002", reason="", batch_index=2
    )[0]
    assert second_basis_row.review_reason_code == review_row.review_reason_code


def test_missing_row_location_keeps_document_review_conservative():
    from langchain_app.checks.parameter.reporting.batch import _resolve_document_parameter_review_reason

    root = {"__document_parser_meta": {"table_cell_warnings": [{
        "page": 5,
        "table": 0,
        "warning_code": "TABLE_SOURCE_UNCONFIRMED",
    }]}}
    params = [{"param_name": "未知参数", "__parser_meta": {"parse_source": "html_table"}}]

    reason = _resolve_document_parameter_review_reason(root, params)

    assert "无法可靠映射" in reason
    assert "第5页" in reason
    assert "TABLE_SOURCE_UNCONFIRMED" in reason


def test_row_conflict_scopes_only_verified_raw_row_and_falls_back_for_legacy():
    from langchain_app.checks.parameter.reporting.batch import _resolve_document_parameter_review_reason

    warning = {"page": 6, "table": 0, "row": 4, "warning_code": "TABLE_CELL_SOURCE_CONFLICT"}
    root = {"__document_parser_meta": {"table_cell_warnings": [warning]}}
    rows = [{"param_name": name, "__parser_meta": {"parse_source": "html_table", "source_page": 6,
             "source_table": 0, "source_table_raw_row": raw}} for name, raw in [("EVM", 2), ("Phase", 4)]]
    assert _resolve_document_parameter_review_reason(root, rows) == ""
    assert "__table_cell_warnings" not in rows[0]
    assert rows[1]["__table_cell_warnings"][0]["scope"] == "row"
    from langchain_app.checks.parameter.reporting.batch import _build_review_rows_for_params
    for basis in ("JJF0001", "JJF0002"):
        result = _build_review_rows_for_params([rows[1]], basis_code=basis, reason="")[0]
        assert result.review_scope == "row"
        assert "原表第5行" in result.evidence_location

    legacy = [{"param_name": "EVM", "__parser_meta": {"parse_source": "html_table", "source_page": 6, "source_table": 0}},
              {"param_name": "Phase", "__parser_meta": {"parse_source": "html_table", "source_page": 6, "source_table": 0}}]
    assert _resolve_document_parameter_review_reason(root, legacy) == ""
    assert all(row["__table_cell_warnings"][0]["scope"] == "table" for row in legacy)

    absent = [{"param_name": "EVM", "__parser_meta": {"parse_source": "html_table", "source_page": 6,
               "source_table": 0, "source_table_raw_row": 2}}]
    assert _resolve_document_parameter_review_reason(root, absent) == ""
    assert absent[0]["__table_cell_warnings"][0]["scope"] == "table"

    duplicate = [{"param_name": name, "__parser_meta": {"parse_source": "html_table", "source_page": 6,
                  "source_table": 0, "source_table_raw_row": 4}} for name in ("a", "b")]
    assert _resolve_document_parameter_review_reason(root, duplicate) == ""
    assert all(row["__table_cell_warnings"][0]["scope"] == "table" for row in duplicate)
