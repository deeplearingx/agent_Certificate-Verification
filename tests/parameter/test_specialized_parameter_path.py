from __future__ import annotations

from types import SimpleNamespace

import pytest

from langchain_app.checks.parameter.reporting.batch import run_agentic_batch
from langchain_app.checks.parameter.rule_sets.adapters import (
    DEFAULT_PARAMETER_ADAPTER,
    resolve_instrument_parameter_adapter,
    uses_specialized_parameter_path,
)
from langchain_app.checks.parameter.rule_sets.function_generator_matching import (
    adapt_function_generator_parameter,
    prepare_function_generator_parameters,
    resolve_function_generator_uncovered_review_reason,
)
from langchain_app.checks.parameter.rule_sets.oscilloscope_matching import (
    adapt_oscilloscope_parameter,
    prepare_oscilloscope_parameters,
    resolve_oscilloscope_report_condition_text,
    resolve_oscilloscope_report_cert_error,
    resolve_oscilloscope_report_match_value,
)
from langchain_app.checks.parameter.judgment.validator import (
    verify_range_logic,
    verify_uncertainty_logic,
)
from langchain_app.checks.parameter.judgment.evaluation import (
    _duty_cycle_cert_u_is_absolute_percentage_points,
    _resolve_uncertainty_reference_value,
)
from langchain_app.checks.parameter.knowledge.semantic import KbCapability
from langchain_app.checks.parameter.knowledge.selector import normalize_kb_candidate

import json
from langchain_app.checks.parameter.rule_sets.router import (
    resolve_parameter_rule_context,
)


@pytest.mark.parametrize(
    ("instrument_name", "criterion", "expected_profile"),
    [
        ("函数信号发生器", "JJG 840-2015", "scope_function.function_generator"),
        ("数字存储示波器", "GJB 7691", "scope_function.oscilloscope"),
        ("频率计", "JJF 2196-2025", "time_frequency.counter"),
        ("通用计数器", "JJF 2196-2025", "time_frequency.counter"),
        ("", "JJF 2196-2025", "time_frequency.counter"),
        ("Universal Frequency Counter", "JJF 2196-2025", "time_frequency.counter"),
    ],
)
def test_supported_certificates_use_isolated_specialized_path(
    instrument_name: str,
    criterion: str,
    expected_profile: str,
):
    context = resolve_parameter_rule_context(
        instrument_name=instrument_name,
        criterion=criterion,
        pdf_category=("函数" if expected_profile.endswith("function_generator") else ""),
    )

    assert expected_profile in context.profile_ids
    assert uses_specialized_parameter_path(context)
    assert resolve_instrument_parameter_adapter(context, criterion).profile_id == expected_profile


@pytest.mark.parametrize(
    ("instrument_name", "criterion"),
    [
        ("时间间隔测量仪", "JJF 0000"),
        ("铷原子频率标准", "JJF 0000"),
        ("GNSS信号模拟器", "JJF 1471"),
        ("射频信号源", "JJF 0000"),
        ("温度记录仪", "JJF 0000"),
    ],
)
def test_other_certificates_stay_on_mainline_batch_path(
    instrument_name: str,
    criterion: str,
):
    context = resolve_parameter_rule_context(
        instrument_name=instrument_name,
        criterion=criterion,
    )

    assert not uses_specialized_parameter_path(context)
    assert resolve_instrument_parameter_adapter(context, criterion) is DEFAULT_PARAMETER_ADAPTER


@pytest.mark.parametrize(
    ("instrument_name", "expected_profile"),
    [
        ("函数信号发生器", "scope_function.function_generator"),
        ("数字存储示波器", "scope_function.oscilloscope"),
        ("数字频率计", "time_frequency.counter"),
    ],
)
def test_specialized_adapter_is_not_disabled_by_missing_criterion(
    instrument_name: str,
    expected_profile: str,
):
    context = resolve_parameter_rule_context(instrument_name=instrument_name)

    assert uses_specialized_parameter_path(context)
    assert resolve_instrument_parameter_adapter(context, "N/A").profile_id == expected_profile


def test_counter_specialized_path_repairs_rows_and_uses_direct_decision():
    context = resolve_parameter_rule_context(
        instrument_name="数字频率计",
        criterion="JJF 2196-2025",
    )
    params = [
        {
            "param_name": "3 输入灵敏度检查(Input Sensitivity Check)",
            "测量值": "3 输入灵敏度检查(Input Sensitivity Check)",
            "数据明细": {
                "通道 (Channel)": "CH1",
                "频率 (Frequency)": "100 kHz",
                "灵敏度 (Sensitivity)": "9.2 mV",
            },
        }
    ]

    result = run_agentic_batch(
        llm_client=None,
        llm_client_error=None,
        batch_params=params,
        kb_items=[],
        instrument="数字频率计",
        criterion="JJF 2196-2025",
        cfg=SimpleNamespace(model="", temperature=0.0, topk=3),
        batch_index=1,
        rule_context=context,
    )

    assert len(result.rows) == 1
    row = result.rows[0]
    assert row.status == "PASS"
    assert row.raw_row["specialized_parameter_path"] is True
    assert row.raw_row["special_rule_id"] == (
        "time_frequency.counter.input_sensitivity_data_quality"
    )
    assert row.raw_row["KB编号"] == "不适用"
    assert row.raw_row["KB条目"] == "输入灵敏度数据质量检查"
    assert row.raw_row["证书匹配项"] == "9.2 mV"
    assert "不执行范围、误差和不确定度比较" in row.reason


@pytest.mark.parametrize(
    ("title", "expected_target", "expected_subtype", "reference", "indicated"),
    [
        (
            "4 频率测量误差(Frequency Measurement Error)",
            "frequency_accuracy",
            "counter_frequency_measurement",
            "100 MHz",
            "100.00002 MHz",
        ),
        (
            "5 周期测量误差(Period Measurement Error)",
            "period_accuracy",
            "counter_period_measurement",
            "10 ns",
            "10.002 ns",
        ),
    ],
)
def test_counter_accuracy_subtypes_execute_declared_reference_probe(
    title: str,
    expected_target: str,
    expected_subtype: str,
    reference: str,
    indicated: str,
):
    context = resolve_parameter_rule_context(
        instrument_name="数字频率计",
        criterion="JJF 2196-2025",
    )
    adapter = resolve_instrument_parameter_adapter(context, "JJF 2196-2025")
    source = {
        "param_name": title,
        "项目名称": title,
        "标准值 (Reference)": reference,
        "指示值 (Indicated)": indicated,
        "误差 (Error)": "0.02 Hz",
        "允许误差 (Limit)": "±0.20 Hz",
        "U (k=2)": "0.01 Hz",
    }

    adapted = adapter.adapt_parameter(source, context)
    contract = adapted["__parameter_contract"]
    assert context.probe_for(expected_subtype)
    assert context.comparison_mode_for(expected_subtype)
    assert contract["semantic_target"] == expected_target
    assert contract["semantic_subtype"] == expected_subtype
    assert contract["condition_value"] == reference
    assert contract["reference_value"] == reference
    assert contract["measure_value"] == indicated


def test_oscilloscope_trigger_sensitivity_does_not_use_counter_direct_pass_rule():
    context = resolve_parameter_rule_context(
        instrument_name="数字存储示波器",
        criterion="GJB 7691",
        pdf_category="示波器",
    )
    params = [
        {
            "param_name": "9 触发灵敏度(Trigger Sensitivity)",
            "测量值": "9 触发灵敏度(Trigger Sensitivity)",
            "数据明细": {
                "通道 (Channel)": "CH1",
                "频率 (Frequency)": "100 MHz",
                "灵敏度 (Sensitivity)": "1.0 div",
            },
        }
    ]

    result = run_agentic_batch(
        llm_client=None,
        llm_client_error=None,
        batch_params=params,
        kb_items=[],
        instrument="数字存储示波器",
        criterion="GJB 7691",
        cfg=SimpleNamespace(model="", temperature=0.0, topk=3),
        batch_index=1,
        rule_context=context,
    )

    assert len(result.rows) == 1
    assert result.rows[0].status == "REVIEW"
    assert "CNAS能力数据中无“触发灵敏度”对应条目" in result.rows[0].reason


def test_oscilloscope_overshoot_no_kb_row_does_not_report_result_as_error():
    context = resolve_parameter_rule_context(
        instrument_name="数字存储示波器",
        criterion="GJB 7691",
        pdf_category="示波器",
    )
    params = [
        {
            "param_name": "6 上升时间及过冲(Rise Time & Overshoot)",
            "项目名称": "6 上升时间及过冲(Rise Time & Overshoot)",
            "数据明细": {
                "通道 (Channel)": "CH1",
                "参数 (Parameter)": "Overshoot",
                "指示值 (Indicated)": "1.1 ns",
                "U (k=2)": "0.4 ns",
            },
        }
    ]

    result = run_agentic_batch(
        llm_client=None,
        llm_client_error=None,
        batch_params=params,
        kb_items=[],
        instrument="数字存储示波器",
        criterion="GJB 7691",
        cfg=SimpleNamespace(model="", temperature=0.0, topk=3),
        batch_index=1,
        rule_context=context,
    )

    assert len(result.rows) == 1
    raw = result.rows[0].raw_row
    assert result.rows[0].status == "REVIEW"
    assert raw["证书匹配项"] == "1.1 %"
    assert raw["证书误差"] == "N/A"
    assert raw["证书U"] == "0.4 %"


def _function_row(*, title: str, standard: str, nominal: str = "", cert_u: str = ""):
    return {
        "param_name": title,
        "项目名称": title,
        "__normalized_fields": {"measure_value": "1 kHz", "reference_value": standard},
        "__parameter_contract": {
            "row_shape": "condition_measure_limit_u",
            "semantic_target": "power_accuracy",
            "condition_axis": "carrier_frequency",
            "condition_value": "1 kHz",
            "measure_value": "1 kHz",
            "nominal_value": nominal,
            "reference_value": standard,
            "cert_u": cert_u,
            "source_headers": {"measure_value": "频率(Frequency)"},
        },
    }


def test_function_generator_amplitude_uses_standard_value_as_measurement():
    adapted = adapt_function_generator_parameter(
        _function_row(
            title="3 正弦波输出幅度(Sine Wave Amplitude)",
            nominal="10.00 Vp-p",
            standard="10.076 Vp-p",
            cert_u="0.008 Vp-p",
        )
    )
    contract = adapted["__parameter_contract"]
    assert contract["semantic_target"] == "power_accuracy"
    assert contract["semantic_subtype"] == "voltage_amplitude"
    assert contract["measure_value"] == "10.076 Vp-p"
    assert contract["reference_value"] == "10.076 Vp-p"
    assert contract["nominal_value"] == "10.00 Vp-p"
    assert contract["row_shape"] == "nominal_reference_error_u"
    assert contract["condition_value"] == "1 kHz"


@pytest.mark.parametrize(
    ("standard", "expected_target", "suffix"),
    [("9.0 ns", "rise_time", "上升时间"), ("2.0 %", "overshoot", "过冲")],
)
def test_function_generator_grouped_rise_overshoot_rows_are_split_by_unit(
    standard: str,
    expected_target: str,
    suffix: str,
):
    adapted = adapt_function_generator_parameter(
        _function_row(
            title="8 方波上升时间(Square Wave Rise Time)",
            standard=standard,
            cert_u="0.3 ns" if expected_target == "rise_time" else "0.5 %",
        )
    )
    assert adapted["__parameter_contract"]["semantic_target"] == expected_target
    assert adapted["__parameter_contract"]["measure_value"] == standard
    assert adapted["param_name"].endswith(f"/ {suffix}")


def test_function_generator_parser_continuation_row_is_removed_narrowly():
    fake = _function_row(
        title="5 三角波输出幅度(Triangle Wave Amplitude)",
        standard="",
        cert_u="0.007 Vp-p",
    )
    fake["__parameter_contract"]["row_shape"] = "condition_measure_u"
    real = _function_row(
        title="5 三角波输出幅度(Triangle Wave Amplitude)",
        nominal="10.0 Vp-p",
        standard="10.053 Vp-p",
        cert_u="0.007 Vp-p",
    )
    assert prepare_function_generator_parameters([fake, real]) == [real]


def test_function_generator_amplitude_inherits_vpp_unit_from_u_header():
    row = _function_row(
        title="5 三角波输出幅度(Triangle Wave Amplitude)",
        nominal="10.0",
        standard="10.077",
        cert_u="0.007 Vp-p",
    )
    row["__parameter_contract"].update(
        {"error_value": "-0.077", "limit_value": "±0.202"}
    )
    adapted = adapt_function_generator_parameter(row)
    contract = adapted["__parameter_contract"]
    assert contract["nominal_value"] == "10.0 Vp-p"
    assert contract["reference_value"] == "10.077 Vp-p"
    assert contract["measure_value"] == "10.077 Vp-p"
    assert contract["error_value"] == "-0.077 Vp-p"
    assert contract["limit_value"] == "±0.202 Vp-p"


def test_function_generator_amplitude_repairs_missing_unit_row_and_drops_separator():
    separator = _function_row(
        title="3 正弦波输出幅度(Sine Wave Amplitude)(at 1kHz)",
        standard="",
    )
    separator["__parameter_contract"].update(
        {
            "row_shape": "generic_structured_row",
            "item_label": "CH1",
            "condition_value": "",
            "measure_value": "50 Ω",
            "cert_u": "",
        }
    )
    real = _function_row(
        title="3 正弦波输出幅度(Sine Wave Amplitude)(at 1kHz)(Cont'd)",
        nominal="10.000",
        standard="9.993",
        cert_u="0.005",
    )
    real["输出电阻 (Impedance)"] = "50 Ω"
    real["__parameter_contract"].update(
        {"error_value": "0.007", "limit_value": "±0.101", "item_label": "CH1"}
    )

    prepared = prepare_function_generator_parameters([separator, real])
    assert len(prepared) == 1
    adapted = adapt_function_generator_parameter(prepared[0])
    contract = adapted["__parameter_contract"]
    assert adapted["param_name"].endswith("(at 1kHz)")
    assert contract["measure_value"] == "9.993 Vp-p"
    assert contract["error_value"] == "0.007 Vp-p"
    assert contract["limit_value"] == "±0.101 Vp-p"
    assert contract["cert_u"] == "0.005 Vp-p"


def test_function_generator_flatness_uses_flatness_not_frequency_as_measurement():
    row = _function_row(
        title="7 幅度平坦度(Amplitude Flatness)(50Ω)(Sine Wave)(Cont'd)",
        standard="",
        cert_u="0.12 dB",
    )
    row.update(
        {
            "通道 (Channel)": "CH2",
            "频率 (Frequency)": "120 MHz",
            "输出幅度 (Amplitude)": "4.0 Vp-p",
            "平坦度 (Flatness)": "0.21 dB",
            "列5": "±0.50 dB",
        }
    )
    row["__parameter_contract"].update(
        {
            "measure_value": "120 MHz",
            "condition_value": "120 MHz",
            "item_label": "CH2",
        }
    )

    prepared = prepare_function_generator_parameters([row])
    adapted = adapt_function_generator_parameter(prepared[0])
    contract = adapted["__parameter_contract"]
    assert adapted["param_name"].endswith("(Sine Wave)")
    assert contract["semantic_target"] == "amplitude_flatness"
    assert contract["measure_value"] == "0.21 dB"
    assert contract["condition_value"] == "120 MHz; 输出幅度 (Amplitude): 4.0 Vp-p"
    assert contract["limit_value"] == "±0.50 dB"
    assert resolve_function_generator_uncovered_review_reason(adapted) == (
        "CNAS能力数据中无“幅度平坦度”对应条目，需人工核验"
    )


def test_function_generator_reports_flatness_reference_without_using_it_as_a_limit():
    context = resolve_parameter_rule_context(instrument_name="函数信号发生器", criterion="JJG 840-2015")
    adapter = resolve_instrument_parameter_adapter(context, "JJG 840-2015")
    param = _function_row(title="7 幅度平坦度 (Amplitude Flatness)", standard="", cert_u="")
    param.update({
        "频率 (Frequency)": "1 kHz", "输出幅度 (Amplitude)": "100 mVp-p",
        "平坦度 (Flatness)": "0.00 dB", "列5": "(Ref.)",
    })

    adapted = adapter.adapt_parameter(param, context)

    contract = adapted["__parameter_contract"]
    assert contract["condition_value"] == "1 kHz; 输出幅度 (Amplitude): 100 mVp-p"
    assert not contract.get("limit_value") and not contract.get("cert_u")
    assert adapter.resolve_report_condition_text(adapted, contract["condition_value"]) == (
        "1 kHz; 输出幅度 (Amplitude): 100 mVp-p; 参考点 (Ref.)"
    )


def test_function_generator_grouped_overshoot_repairs_wrong_inherited_time_unit():
    row = _function_row(
        title="8 方波上升时间(Square Wave Rise Time)",
        standard="2.4 ns",
        cert_u="0.5 ns",
    )
    row["列1"] = "过冲"
    row["__parameter_contract"]["limit_value"] = "<4 ns"
    adapted = adapt_function_generator_parameter(row)
    contract = adapted["__parameter_contract"]
    assert contract["semantic_target"] == "overshoot"
    assert contract["measure_value"] == "2.4 %"
    assert contract["limit_value"] == "<4 %"
    assert contract["cert_u"] == "0.5 %"


def test_oscilloscope_overshoot_restores_percent_roles_and_title_suffix():
    title = "6 上升时间及过冲(Rise Time & Overshoot)(Cont'd)"
    row = {
        "param_name": title,
        "项目名称": title,
        "通道 (Channel)": "CH1",
        "参数 (Parameter)": "Overshoot",
        "指示值 (Indicated)": "1.1 ns",
        "U (k=2)": "0.4 ns",
    }
    prepared = prepare_oscilloscope_parameters([row])
    adapted = adapt_oscilloscope_parameter(prepared[0])
    contract = adapted["__parameter_contract"]
    assert adapted["param_name"].endswith("/ 过冲")
    assert "Cont'd" not in adapted["param_name"]
    assert contract["semantic_target"] == "overshoot"
    assert contract["measure_value"] == "1.1 %"
    assert contract["cert_u"] == "0.4 %"
    assert resolve_oscilloscope_report_cert_error(adapted, {}, "1.1 ns") == "N/A"


@pytest.mark.parametrize(
    ("reference_value", "expected_kb_u"),
    [("50.00 %", 0.0005), ("20.00 %", 0.0002), ("90.00 %", 0.0009)],
)
def test_duty_cycle_certificate_u_is_absolute_percentage_points(
    reference_value: str,
    expected_kb_u: float,
):
    payload = json.loads(
        verify_uncertainty_logic(
            reference_value,
            "0.12 %",
            "Urel=0.1%",
            relative_reference_label="标准值/参考值",
            cert_percent_is_absolute_points=True,
        )
    )

    assert payload["status"] == "PASS"
    assert payload["comparison_mode"] == "normalized_abs"
    assert payload["cert_u"] == pytest.approx(0.0012)
    assert payload["kb_u"] == pytest.approx(expected_kb_u)


def test_overshoot_absolute_percent_uncertainties_compare_as_percentage_points():
    payload = json.loads(
        verify_uncertainty_logic(
            "2.4 %",
            "0.5 %",
            "0.5%",
            cert_percent_is_absolute_points=True,
            kb_percent_is_absolute_points=True,
        )
    )

    assert payload["status"] == "PASS"
    assert payload["cert_kind"] == "absolute"
    assert payload["kb_kind"] == "absolute"
    assert payload["cert_u"] == pytest.approx(0.005)
    assert payload["kb_u"] == pytest.approx(0.005)


def test_kb_selector_preserves_absolute_percentage_uncertainty_kind():
    candidate = normalize_kb_candidate(
        {
            "measured": "过冲",
            "measure_range_text": "0～20%",
            "uncertainty": {
                "type": "absolute",
                "value_display": "0.5%",
            },
        }
    )

    assert candidate.capability_target == "overshoot"
    assert candidate.u_kind == "U"


def test_kb_selector_preserves_relative_percentage_uncertainty_kind():
    candidate = normalize_kb_candidate(
        {
            "measured": "脉冲占空比",
            "measure_range_text": "1%～99%",
            "u_text": "0.1%",
            "uncertainty": {
                "type": "relative",
                "value_display": "0.1%",
            },
        }
    )

    assert candidate.capability_target == "duty_cycle"
    assert candidate.u_kind == "UREL"


def test_kb_selector_prefers_explicit_raw_absolute_u_over_wrong_legacy_type():
    candidate = normalize_kb_candidate(
        {
            "file_code": "JJG840",
            "measured": "过冲",
            "measure_range_text": "0～20%",
            "uncertainty": {
                "type": "rel",
                "value": "0.5%",
                "value_display": "0.5%",
                "raw": "U=0.5%",
            },
        }
    )

    assert candidate.capability_target == "overshoot"
    assert candidate.u_kind == "U"


def test_kb_selector_prefers_explicit_raw_urel_over_unknown_legacy_type():
    candidate = normalize_kb_candidate(
        {
            "file_code": "JJG840",
            "measured": "频率",
            "measure_range_text": "0.1Hz～3GHz",
            "uncertainty": {
                "type": "N/A",
                "value": "Urel=9.2×10⁻⁸",
                "value_display": "Urel=9.2×10⁻⁸",
                "raw": "Urel=9.2×10⁻⁸",
            },
        }
    )

    assert candidate.capability_target == "frequency_accuracy"
    assert candidate.u_kind == "UREL"


def test_oscilloscope_timebase_urel_uses_indicated_time_not_scale():
    selected_kb = SimpleNamespace(
        capability_target="period_accuracy",
        semantic_subtype="oscilloscope_timebase_scale",
        condition_axis="period_band",
        uncertainty_kind="UREL",
    )
    param = {
        "__parameter_contract": {
            "semantic_target": "period_accuracy",
            "semantic_subtype": "oscilloscope_timebase_scale",
            "reference_value": "100 ns/div",
            "measure_value": "20 ns",
        }
    }

    base, label = _resolve_uncertainty_reference_value(
        param=param,
        selected_kb=selected_kb,
        cert_u="10 ns",
        kb_u="0.1%",
        default_probe="20 ns",
        reference_val="100 ns/div",
        measure_val="20 ns",
    )
    payload = json.loads(
        verify_uncertainty_logic(
            base,
            "10 ns",
            "0.1%",
            relative_reference_label=label,
        )
    )

    assert base == "20 ns"
    assert label == "指示值"
    assert payload["status"] == "PASS"
    assert payload["cert_u"] == pytest.approx(10e-9)
    assert payload["kb_u"] == pytest.approx(0.02e-9)
    assert "按指示值折算" in payload["kb_u_display"]


def test_duty_cycle_uncertainty_strictly_fails_below_folded_kb_u():
    payload = json.loads(
        verify_uncertainty_logic(
            "50.00 %",
            "0.04 %",
            "Urel=0.1%",
            relative_reference_label="标准值/参考值",
            cert_percent_is_absolute_points=True,
        )
    )

    assert payload["status"] == "FAIL"
    assert payload["cert_u"] == pytest.approx(0.0004)
    assert payload["kb_u"] == pytest.approx(0.0005)


def test_duty_cycle_uses_certificate_standard_value_as_urel_base():
    param = adapt_function_generator_parameter(
        _function_row(
            title="8 脉冲波占空比(Pulse Wave Duty Cycle)",
            nominal="50 %",
            standard="50.00 %",
            cert_u="0.12 %",
        )
    )
    selected_kb = KbCapability(
        measured="脉冲占空比",
        capability_target="duty_cycle",
        primary_quantity="ratio",
        result_quantity="ratio",
        condition_axis=None,
        uncertainty_kind="relative",
        semantic_subtype="duty_cycle",
        unit_family="ratio",
    )

    value, label = _resolve_uncertainty_reference_value(
        param=param,
        selected_kb=selected_kb,
        cert_u="0.12 %",
        kb_u="Urel=0.1%",
        default_probe="50.00 %",
        reference_val="50 %",
        measure_val="50.00 %",
    )

    assert value == "50.00 %"
    assert label == "标准值/参考值"


def test_duty_cycle_detects_relative_kb_from_semantics_when_display_omits_urel():
    selected_kb = KbCapability(
        measured="脉冲占空比",
        capability_target="duty_cycle",
        primary_quantity="ratio",
        result_quantity="ratio",
        condition_axis=None,
        uncertainty_kind="UREL",
        semantic_subtype="duty_cycle",
        unit_family="ratio",
    )

    assert _duty_cycle_cert_u_is_absolute_percentage_points(
        semantic_target="duty_cycle",
        cert_u="0.12 %",
        selected_kb=selected_kb,
        kb_u="0.1%",
    )


def test_selected_candidate_range_is_strict_without_hidden_tolerance():
    candidate = SimpleNamespace(
        condition_axis=None,
        band_kind="range",
        capability_target="power_accuracy",
        result_quantity="voltage_value",
        band_lower=0.0,
        band_upper=1.0,
    )

    result = json.loads(
        verify_range_logic("1.0000000001 V", "0 V～1 V", candidate)
    )

    assert result["status"] == "FAIL"


def test_mixed_impedance_range_reason_keeps_each_endpoint_unit():
    candidate = SimpleNamespace(
        condition_axis=None,
        band_kind="range",
        capability_target="input_impedance",
        result_quantity="impedance_value",
        band_lower=800_000.0,
        band_upper=1_200_000.0,
    )

    result = json.loads(
        verify_range_logic("1.0009 MΩ", "800kΩ～1.2MΩ", candidate)
    )

    assert result["status"] == "PASS"
    assert "[800kΩ, 1.2MΩ]" in result["reason"]
    assert "800000 kΩ" not in result["reason"]


def test_oscilloscope_input_impedance_report_shows_compared_reference_value():
    param = {
        "数据明细": {"偏转因数 (Defection)": "100 mV/div"},
        "__parameter_contract": {
            "semantic_subtype": "oscilloscope_input_impedance",
            "condition_value": "1 MΩ",
            "nominal_value": "1 MΩ",
            "reference_value": "1.0016 MΩ",
        }
    }

    assert (
        resolve_oscilloscope_report_match_value(param, "1 MΩ")
        == "1.0016 MΩ"
    )
    assert resolve_oscilloscope_report_condition_text(param, "N/A") == (
        "偏转因数 (Deflection): 100 mV/div; "
        "标称阻抗 (Nominal Impedance): 1 MΩ"
    )
