from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest

from langchain_app.checks.parameter.knowledge.semantic import (
    infer_kb_capability,
    select_basis_with_audit,
)
from langchain_app.checks.parameter.judgment.evaluation import (
    _evaluate_selected_kb_results,
    _resolve_selected_kb_status,
)
from langchain_app.checks.parameter.profiles.registry import get_profile
from langchain_app.checks.parameter.reporting.batch import run_agentic_batch
from langchain_app.checks.parameter.rule_sets.oscilloscope_matching import (
    adapt_oscilloscope_kb_entries,
    adapt_oscilloscope_parameter,
    is_oscilloscope_rule_context,
    resolve_oscilloscope_error_probe,
    resolve_oscilloscope_report_cert_error,
    resolve_oscilloscope_report_match_value,
    resolve_oscilloscope_uncovered_review_reason,
    resolve_oscilloscope_formula_uncertainty,
)
from langchain_app.checks.parameter.rule_sets.router import resolve_parameter_rule_context


def _kb(measured: str, measure_range: str, u_text: str = "Urel=0.1%") -> dict:
    return {
        "file_code": "GJB 7691",
        "measured": measured,
        "measure_range_text": measure_range,
        "u_text": u_text,
        "uncertainty": u_text,
    }


GJB_7691_KB = [
    _kb("电压", "1mV/div～10mV/div", "Urel=0.27%Ux+0.01mV"),
    _kb("电压", "10mV/div～20V/div", "Urel=0.28%"),
    _kb("时基", "1ns/div～10s/div", "Urel=0.1%"),
    _kb("上升时间", "251ps～0.5ms", "Urel=1.6%"),
    _kb("频带宽度", "0.1MHz～300MHz", "Urel=2.3%"),
    _kb("输入阻抗", "800kΩ～1.2MΩ", "Urel=0.12%"),
    _kb("输入阻抗", "(40～90)Ω", "Urel=0.12%"),
    _kb("校准信号频率", "5Hz～300kHz", "Urel=1.0×10⁻⁴"),
    _kb("校准信号电平", "1V～10V", "U=0.1%Ux+3mV"),
]


OSC_CONTEXT = resolve_parameter_rule_context(
    instrument_name="数字存储示波器",
    criterion="GJB 7691",
)


def _select(param: dict):
    adapted = adapt_oscilloscope_parameter(param)
    contract = adapted["__parameter_contract"]
    return select_basis_with_audit(
        param_name=adapted["param_name"],
        point_text=str(adapted),
        cert_u=contract.get("cert_u", ""),
        kb_entries=adapt_oscilloscope_kb_entries(GJB_7691_KB),
        basis_code="GJB 7691",
        section_label=adapted["param_name"],
        measure_value=contract.get("measure_value", ""),
        reference_value=contract.get("reference_value", ""),
        error_value=contract.get("error_value", ""),
        point_value=contract.get("item_label", ""),
        parameter_contract=contract,
        parser_meta=adapted.get("__parser_meta", {}),
        semantic_whitelist=OSC_CONTEXT.semantic_whitelist,
    )


def _selected_range(param: dict) -> str:
    result = _select(param)
    assert result.selected, result.audit.rationale
    return result.selected[0].source["measure_range_text"]


@pytest.mark.parametrize(
    ("scale", "expected_range"),
    [
        ("2 mV/div", "1mV/div～10mV/div"),
        # The published endpoints overlap at 10 mV/div; select the narrower
        # low-scale capability deterministically.
        ("10 mV/div", "1mV/div～10mV/div"),
        ("20 mV/div", "10mV/div～20V/div"),
        ("5 V/div", "10mV/div～20V/div"),
    ],
)
def test_amplitude_matches_voltage_by_vertical_scale_not_reference(scale, expected_range):
    param = {
        "param_name": "幅度测量准确度 (Amplitude Measurement Accuracy)",
        "通道 (Channel)": "CH1",
        "偏转因数 (Deflection)": scale,
        # This total voltage deliberately falls outside the low V/div record.
        "标准值 (Reference)": "60.00 mV",
        "指示值 (Indicated)": "59.8 mV",
        "误差 (Error)": "-0.2 mV",
        "允许误差 (Limit)": "±0.9 mV",
        "U (k=2)": "0.3 mV",
    }
    assert _selected_range(param) == expected_range


def test_dc_offset_uses_oscilloscope_voltage_alias_and_vertical_scale():
    param = {
        "param_name": "直流偏置准确度 (DC Offset Accuracy)",
        "通道": "CH2",
        "偏转因数": "5 mV/div",
        "标准值": "0 mV",
        "指示值": "0.01 mV",
        "误差": "0.01 mV",
        "允许误差": "±0.2 mV",
        "U (k=2)": "0.1 mV",
    }
    result = _select(param)
    assert result.cert_point.semantic_target == "power_accuracy"
    assert result.cert_point.semantic_subtype == "oscilloscope_vertical_scale"
    assert result.selected[0].measured == "电压"
    assert result.selected[0].source["measure_range_text"] == "1mV/div～10mV/div"


def test_amplitude_without_vertical_scale_never_falls_back_to_standard_voltage():
    param = {
        "param_name": "幅度测量准确度 (Amplitude Measurement Accuracy)",
        "通道": "CH1",
        "标准值": "6 mV",
        "指示值": "5.99 mV",
        "误差": "-0.01 mV",
        "允许误差": "±0.15 mV",
        "U (k=2)": "0.03 mV",
    }
    result = _select(param)
    assert result.cert_point.semantic_target == "oscilloscope_unmatched"
    assert result.selected == []


@pytest.mark.parametrize(
    ("nominal", "reference", "expected_range"),
    [
        ("1", "1.0082", "800kΩ～1.2MΩ"),
        ("50", "50.2", "(40～90)Ω"),
    ],
)
def test_input_impedance_matches_by_nominal_impedance(nominal, reference, expected_range):
    param = {
        "param_name": "输入阻抗 (Input Impedance)",
        "通道": "CH4",
        "偏转因数": "10",
        "标称值": nominal,
        "标准值": reference,
        "误差": "-0.2",
        "允许误差": "±10.0",
        "U (k=2)": "1.2",
    }
    assert _selected_range(param) == expected_range


@pytest.mark.parametrize(
    ("nominal", "expected_display"),
    [("1", "1 MΩ"), ("1 MΩ", "1 MΩ"), ("50", "50 Ω"), ("50 Ω", "50 Ω")],
)
def test_input_impedance_report_match_value_keeps_canonical_unit(
    nominal,
    expected_display,
):
    adapted = adapt_oscilloscope_parameter(
        {
            "param_name": "输入阻抗 (Input Impedance)",
            "通道": "CH1",
            "标称值": nominal,
            "标准值": "1.001" if nominal.startswith("1") else "50.1",
            "误差": "0.1",
            "允许误差": "1.0",
            "U (k=2)": "0.1",
        }
    )

    assert (
        resolve_oscilloscope_report_match_value(adapted, nominal)
        == expected_display
    )


def test_rise_time_one_sided_acceptance_is_not_rendered_as_certificate_error():
    adapted = adapt_oscilloscope_parameter(
        {
            "param_name": "上升时间及过冲 (Rise Time & Overshoot)",
            "通道": "CH1",
            "参数": "Rise-Time",
            "指示值": "1.77 ns",
            "允许误差": "≤4.00 ns",
            "U (k=2)": "0.15 ns",
        }
    )

    assert resolve_oscilloscope_error_probe(adapted, "1.77 ns") == ""
    assert resolve_oscilloscope_report_cert_error(
        adapted,
        {"comparison_mode": "certificate_one_sided_acceptance"},
        "1.77 ns",
    ) == "N/A"
    assert resolve_oscilloscope_report_cert_error(
        adapted,
        {"comparison_mode": "ordinary_error_limit"},
        "0.1 ns",
    ) == "0.1 ns"


@pytest.mark.parametrize(
    ("title", "item"),
    [
        ("Rise-Time/Overshoot Performance", "Rise Time"),
        ("Rising Time and Overshoot", "Rising-Time"),
        ("上升时间及过冲", "上升时间"),
    ],
)
def test_rise_time_title_variants_use_the_same_oscilloscope_contract(title, item):
    adapted = adapt_oscilloscope_parameter(
        {
            "param_name": title,
            "通道": "CH1",
            "参数": item,
            "指示值": "1.77 ns",
            "允许误差": "≤4.00 ns",
            "U (k=2)": "0.15 ns",
        }
    )

    assert adapted["__parameter_contract"]["semantic_target"] == "rise_time"


def test_trigger_sensitivity_review_reason_states_cnas_coverage_gap():
    trigger = adapt_oscilloscope_parameter(
        {
            "param_name": "触发灵敏度 (Trigger Sensitivity)",
            "通道": "CH1",
            "频率": "100 MHz",
            "指示值": "0.4 div",
            "允许范围": "≤1 div",
            "U (k=2)": "0.1 div",
        }
    )
    overshoot = adapt_oscilloscope_parameter(
        {
            "param_name": "过冲 (Overshoot)",
            "参数": "Overshoot",
            "指示值": "1.1 %",
            "U (k=2)": "0.4 %",
        }
    )

    assert resolve_oscilloscope_uncovered_review_reason(trigger) == (
        "GJB 7691 CNAS能力数据中无“触发灵敏度”对应条目，需人工核验"
    )
    assert resolve_oscilloscope_uncovered_review_reason(overshoot) == ""


def test_batch_report_applies_all_oscilloscope_traceability_overrides():
    result = run_agentic_batch(
        llm_client=None,
        llm_client_error=None,
        batch_params=[
            {
                "param_name": "上升时间及过冲 (Rise Time & Overshoot) / 上升时间",
                "通道": "CH1",
                "参数": "Rise-Time",
                "指示值": "1.77 ns",
                "允许误差": "≤4.00 ns",
                "U (k=2)": "0.15 ns",
                # Reproduce a stale parser role: it must not turn the
                # one-sided acceptance value into a certificate error.
                "__normalized_fields": {"error_value": "1.77 ns"},
            },
            {
                "param_name": "输入阻抗 (Input Impedance)",
                "通道": "CH1",
                "标称值": "1",
                "标准值": "1.0016",
                "误差": "-1.6",
                "允许误差": "20.0",
                "U (k=2)": "1.2",
            },
            {
                "param_name": "触发灵敏度 (Trigger Sensitivity)",
                "通道": "CH1",
                "频率": "100 MHz",
                "指示值": "0.4 div",
                "允许范围": "≤1 div",
                "U (k=2)": "0.1 div",
            },
        ],
        kb_items=GJB_7691_KB,
        instrument="数字存储示波器",
        criterion="GJB 7691",
        cfg=SimpleNamespace(model="", temperature=0.0, topk=3),
        batch_index=1,
        rule_context=OSC_CONTEXT,
    )

    rise, impedance, trigger = result.rows
    assert rise.status == "PASS"
    assert rise.raw_row["证书误差"] == "N/A"
    assert "证书单边验收比较PASS" in rise.raw_row["说明"]
    assert "误差比较PASS" not in rise.raw_row["说明"]
    # Standard value is 1.0016 MΩ, so KB_U is 1.20192 kΩ.  The certificate
    # publishes only 1.2 kΩ and must strictly FAIL (no rounding tolerance).
    assert impedance.status == "FAIL"
    assert impedance.raw_row["证书匹配项"] == "1 MΩ"
    assert "不确定度比较FAIL" in impedance.raw_row["说明"]
    assert trigger.status == "REVIEW"
    assert trigger.raw_row["说明"] == (
        "GJB 7691 CNAS能力数据中无“触发灵敏度”对应条目，需人工核验"
    )
    assert trigger.review_reason_type == "kb_coverage_gap"


def test_time_rows_match_timebase_by_scale_and_convert_div_for_timebase_accuracy():
    delta = {
        "param_name": "△T时间测量准确度 (Delta Time Measurement Accuracy)",
        "偏转因数": "100 ns/div",
        "标准值": "800 ns",
        "指示值": "799.9 ns",
        "误差": "-0.1 ns",
        "U (k=2)": "0.1 ns",
    }
    assert _selected_range(delta) == "1ns/div～10s/div"
    delta_contract = adapt_oscilloscope_parameter(delta)["__parameter_contract"]
    assert delta_contract["condition_value"] == "100 ns/div"
    assert delta_contract["reference_value"] == "800 ns"

    timebase = {
        "param_name": "时基准确度 (Time Base Accuracy)",
        "偏转因数": "100 ns/div",
        "频标周期": "10 ms",
        "指示值": "0.2 div",
        "允许范围": "±1.0 div",
        "U": "0.1 div",
    }
    assert _selected_range(timebase) == "1ns/div～10s/div"
    timebase_contract = adapt_oscilloscope_parameter(timebase)["__parameter_contract"]
    assert timebase_contract["error_value"] == "20 ns"
    assert timebase_contract["limit_value"] == "100 ns"
    assert timebase_contract["cert_u"] == "10 ns"

    adapted_timebase = adapt_oscilloscope_parameter(timebase)
    selection = _select(adapted_timebase)
    evaluation = _evaluate_selected_kb_results(
        selection_result=selection,
        selected_candidate=selection.selected_candidate,
        selected_kb=selection.selected[0],
        param=adapted_timebase,
        measure_val=timebase_contract["measure_value"],
        reference_val=timebase_contract["reference_value"],
        error_val=timebase_contract["error_value"],
        cert_u=timebase_contract["cert_u"],
        rule_context=OSC_CONTEXT,
    )
    # Urel uses the indicated measurement: 0.2 div * 100 ns/div = 20 ns;
    # 0.1% * 20 ns = 0.02 ns.  The scale itself remains the range probe.
    assert evaluation["uncertainty_probe_value"] == "20 ns"
    assert evaluation["u_result"]["status"] == "PASS"
    assert evaluation["u_result"]["kb_u"] == pytest.approx(0.001)
    assert evaluation["u_result"]["kb_u_display"] == "2e-11 (折算值)"


def test_bandwidth_rise_time_and_calibration_signal_use_their_measurement_axes():
    bandwidth = {
        "param_name": "频带宽度 (Frequency Bandwidth)",
        "通道": "CH1",
        "偏转因数": "1 mV/div",
        "频带宽度 (Bandwidth)": "149 MHz",
        "允许误差": "≥100 MHz",
        "U (k=2)": "2 MHz",
    }
    assert _selected_range(bandwidth) == "0.1MHz～300MHz"

    rise = {
        "param_name": "上升时间及过冲 (Rise Time & Overshoot)",
        "通道": "CH1",
        "参数": "Rise-Time",
        "指示值": "2.33 ns",
        "允许误差": "≤4 ns",
        "U (k=2)": "0.15 ns",
    }
    assert _selected_range(rise) == "251ps～0.5ms"

    frequency = {
        "param_name": "校准信号 (Calibration Signal)",
        "参数": "Frequency",
        "标称值": "1 kHz",
        "标准值": "1.009 kHz",
        "误差": "-0.009 kHz",
        "U (k=2)": "0.0001 kHz",
    }
    assert _selected_range(frequency) == "5Hz～300kHz"

    level = {
        "param_name": "校准信号 (Calibration Signal)",
        "参数": "Amplitude",
        "标称值": "2.5 Vp-p",
        "标准值": "2.495 Vp-p",
        "误差": "0.005 Vp-p",
        "U (k=2)": "0.006 V",
    }
    assert _selected_range(level) == "1V～10V"


def test_calibration_frequency_urel_uses_standard_value_and_strictly_fails():
    frequency = {
        "param_name": "校准信号 (Calibration Signal)",
        "参数": "Frequency",
        "标称值": "1 kHz",
        "标准值": "1.009 kHz",
        "误差": "-0.009 kHz",
        "U (k=2)": "0.0001 kHz",
    }
    adapted = adapt_oscilloscope_parameter(frequency)
    contract = adapted["__parameter_contract"]
    selection = _select(adapted)
    evaluation = _evaluate_selected_kb_results(
        selection_result=selection,
        selected_candidate=selection.selected_candidate,
        selected_kb=selection.selected[0],
        param=adapted,
        measure_val=contract["measure_value"],
        reference_val=contract["reference_value"],
        error_val=contract["error_value"],
        cert_u=contract["cert_u"],
        rule_context=OSC_CONTEXT,
    )

    assert evaluation["uncertainty_probe_value"] == "1.009 kHz"
    assert evaluation["error_result"]["status"] == "REVIEW"
    assert evaluation["error_result"]["comparison_mode"] == "missing_error_comparison"
    assert evaluation["u_result"]["status"] == "FAIL"
    assert evaluation["u_result"]["kb_u"] == 0.0001
    # The validator normalizes frequency to Hz for display: 1.009 kHz × 1e-4
    # is exactly 0.1009 Hz, which is greater than the 0.1 Hz certificate U.
    assert "0.1009" in evaluation["u_result"]["kb_u_display"]


@pytest.mark.parametrize(
    ("item", "reference", "error", "cert_u"),
    [
        ("Amplitude", "2.467 Vp-p", "0.033 Vp-p", "0.010 V"),
        ("Amplitude", "2.495 Vp-p", "0.005 Vp-p", "0.006 V"),
        ("Frequency", "1.0012 kHz", "-0.0012 kHz", "0.0004 kHz"),
    ],
)
def test_calibration_signal_nonzero_error_without_limit_is_review(
    item: str,
    reference: str,
    error: str,
    cert_u: str,
):
    param = {
        "param_name": "校准信号 (Calibration Signal)",
        "参数": item,
        "标称值": "2.5 Vp-p" if item == "Amplitude" else "1 kHz",
        "标准值": reference,
        "误差": error,
        "U (k=2)": cert_u,
    }
    adapted = adapt_oscilloscope_parameter(param)
    contract = adapted["__parameter_contract"]
    selection = _select(adapted)
    evaluation = _evaluate_selected_kb_results(
        selection_result=selection,
        selected_candidate=selection.selected_candidate,
        selected_kb=selection.selected[0],
        param=adapted,
        measure_val=contract["measure_value"],
        reference_val=contract["reference_value"],
        error_val=contract["error_value"],
        cert_u=contract["cert_u"],
        rule_context=OSC_CONTEXT,
    )
    status = _resolve_selected_kb_status(
        evaluation["range_result"],
        evaluation["error_result"],
        evaluation["u_result"],
        evaluation["source_anomaly"],
        evaluation["semantic_ambiguity"],
    )

    assert evaluation["range_result"]["status"] == "PASS"
    assert evaluation["error_result"]["status"] == "REVIEW"
    assert evaluation["error_result"]["comparison_mode"] == "missing_error_comparison"
    assert evaluation["u_result"]["status"] == "PASS"
    assert status == "REVIEW"


def test_bandwidth_without_certificate_limit_still_selects_cnas_row():
    bandwidth = {
        "param_name": "4 频带宽度(Frequecy Bandwidth)(DC Coupled)",
        "通道": "CH1",
        "偏转因数": "2 mV/div",
        "频带宽度 (Bandwidth)": "149 MHz",
        "U (k=2)": "1 MHz",
    }

    result = _select(bandwidth)
    assert result.selected, result.audit.rationale
    assert result.cert_point.semantic_target == "frequency_bandwidth"
    assert result.cert_point.measure_value == "149 MHz"
    assert result.selected[0].measured == "频带宽度"
    assert result.selected[0].source["measure_range_text"] == "0.1MHz～300MHz"

    adapted = adapt_oscilloscope_parameter(bandwidth)
    contract = adapted["__parameter_contract"]
    evaluation = _evaluate_selected_kb_results(
        selection_result=result,
        selected_candidate=result.selected_candidate,
        selected_kb=result.selected[0],
        param=adapted,
        measure_val=contract["measure_value"],
        reference_val=contract["reference_value"],
        error_val=contract["error_value"],
        cert_u=contract["cert_u"],
        rule_context=OSC_CONTEXT,
    )
    status = _resolve_selected_kb_status(
        evaluation["range_result"],
        evaluation["error_result"],
        evaluation["u_result"],
        evaluation["source_anomaly"],
        evaluation["semantic_ambiguity"],
    )
    assert evaluation["range_result"]["status"] == "PASS"
    assert evaluation["error_result"]["comparison_mode"] == "not_applicable_missing_error"
    assert evaluation["u_result"]["status"] == "FAIL"
    assert status == "FAIL"


@pytest.mark.parametrize(
    "param",
    [
        {
            "param_name": "过冲 (Overshoot)",
            "参数": "Overshoot",
            "指示值": "1.1 ns",
            "U (k=2)": "0.4 ns",
        },
        {
            "param_name": "触发灵敏度 (Trigger Sensitivity)",
            "通道": "CH1",
            "频率": "100 MHz",
            "指示值": "0.4 div",
            "允许范围": "≤1 div",
            "U (k=2)": "0.1 div",
        },
        {
            "param_name": "本底噪声 (Baseline Noise) ▽",
            "通道": "CH1",
            "偏转因数": "1 mV/div",
            "指示值": "0.08 mV",
            "U (k=2)": "0.11 mV",
        },
    ],
)
def test_gjb_7691_uncovered_items_do_not_false_match(param):
    result = _select(param)
    assert result.selected == []
    if "过冲" in param["param_name"]:
        contract = adapt_oscilloscope_parameter(param)["__parameter_contract"]
        assert contract["semantic_target"] == "overshoot"
        assert contract["measure_value"] == "1.1 %"


def test_oscilloscope_adapter_is_profile_gated_and_does_not_mutate_other_rules():
    function_context = resolve_parameter_rule_context(
        instrument_name="函数信号发生器",
        criterion="JJG 840",
    )
    assert is_oscilloscope_rule_context(OSC_CONTEXT, "GJB 7691-2012") is True
    assert is_oscilloscope_rule_context(OSC_CONTEXT, "JJG 278") is False
    assert is_oscilloscope_rule_context(function_context, "JJG 840") is False
    assert "impedance_accuracy" not in function_context.semantic_whitelist
    assert "frequency_bandwidth" not in function_context.semantic_whitelist

    original = _kb("电压", "1mV/div～10mV/div")
    snapshot = deepcopy(original)
    adapted = adapt_oscilloscope_kb_entries([original])[0]
    assert original == snapshot
    assert "__instrument_capability_override" not in original
    assert "__instrument_capability_override" in adapted

    # A plain, unannotated generic KB entry keeps its previous inference.
    assert infer_kb_capability(original).capability_target == "unknown"
    assert get_profile("scope_function.function_generator").semantic_targets == function_context.semantic_whitelist


def test_oscilloscope_voltage_formula_keeps_additive_cmc_term():
    source = adapt_oscilloscope_kb_entries(
        [_kb("电压", "1mV/div～10mV/div", "Urel=0.27%Ux+0.01mV")]
    )[0]
    assert resolve_oscilloscope_formula_uncertainty(source, "6 mV", "Urel=0.27%") == "U=2.62e-05 V"

    calibration = adapt_oscilloscope_kb_entries(
        [_kb("校准信号电平", "1V～10V", "U=0.1%Ux+3mV")]
    )[0]
    assert resolve_oscilloscope_formula_uncertainty(calibration, "2.5 V", "U=0.1%") == "U=0.0055 V"
