import json
from types import SimpleNamespace

from langchain_app.checks.parameter.judgment.evaluation import (
    _evaluate_nominal_reference_error_consistency,
    _evaluate_reference_measure_error_consistency,
    _evaluate_selected_kb_results,
    _resolve_selected_kb_status,
)
from langchain_app.checks.parameter.judgment.validator import verify_range_logic
from langchain_app.checks.parameter.knowledge.semantic import infer_kb_capability, select_basis_with_audit
from langchain_app.checks.parameter.reporting.report_render import _summarize_range_check, _summarize_uncertainty_check
from langchain_app.checks.parameter.rule_sets.router import resolve_parameter_rule_context
from langchain_app.services.md_parser_pipeline import parse_table_to_rows
from langchain_app.utils.config import AppConfig


def test_three_column_nominal_measured_error_does_not_self_subtract():
    selected_kb = SimpleNamespace(
        capability_target="period_accuracy",
        semantic_subtype="pulse_period",
        measured="连续脉冲周期",
        source={
            "file_code": "JJF1902",
            "measured": "连续脉冲周期",
            "measure_range_text": "1ns～10s",
            "uncertainty": {"type": "U", "value_display": "U=2.4ns"},
        },
    )
    real_three_col_param = {
        "param_name": "2 连续脉冲周期(Continuous Pulse Cycle)",
        "__parameter_contract": {
            "row_shape": "generic_structured_row",
            "semantic_target": "period_accuracy",
            "nominal_value": "5 ns",
            "reference_value": "",
            "measure_value": "3.1 ns",
            "error_value": "1.9 ns",
            "cert_u": "2.4 ns",
            "source_headers": {
                "nominal_value": "标称值 (Nominal)",
                "measure_value": "测量值 (Measurement Value)",
                "error_value": "误差 (Error)",
                "cert_u": "U (k=2)",
            },
        },
    }
    duplicate_header_param = {
        "param_name": "2 连续脉冲周期(Continuous Pulse Cycle)",
        "__parameter_contract": {
            "row_shape": "generic_structured_row",
            "semantic_target": "period_accuracy",
            "nominal_value": "5 ns",
            "reference_value": "5 ns",
            "measure_value": "3.1 ns",
            "error_value": "1.9 ns",
            "cert_u": "2.4 ns",
            "source_headers": {
                "nominal_value": "标称值 (Nominal)",
                "reference_value": "标称值 (Nominal)",
                "measure_value": "测量值 (Measurement Value)",
                "error_value": "误差 (Error)",
                "cert_u": "U (k=2)",
            },
        },
    }
    for param in (real_three_col_param, duplicate_header_param):
        ev = _evaluate_selected_kb_results(
            selection_result=None,
            selected_candidate=None,
            selected_kb=selected_kb,
            param=param,
            measure_val="3.1 ns",
            reference_val="5 ns",
            error_val="1.9 ns",
            cert_u="2.4 ns",
        )
        assert not ev["source_anomaly"].get("detected")
        assert ev["range_result"]["status"] == "PASS"
        assert ev["u_result"]["status"] == "PASS"


def test_logarithmic_power_table_skips_insufficient_evidence_source_anomaly():
    param = {
        "param_name": "3.2.2 功率准确度",
        "__parameter_contract": {
            "row_shape": "nominal_reference_error_u",
            "nominal_value": "-60 dBm",
            "reference_value": "-60.12 dBm",
            "error_value": "0.12 dB",
            "cert_u": "0.20 dB",
        },
        "__parser_meta": {
            "nominal_reference_error_convention": "insufficient_evidence",
        },
    }
    res = _evaluate_nominal_reference_error_consistency(param)
    assert res["detected"] is False


def test_cnas_effective_date_policy_warn_only_never_hides_fail():
    selected_kb = SimpleNamespace(
        capability_target="frequency_accuracy",
        semantic_subtype="carrier_frequency_error",
        measured="回放信号频率",
        source={
            "file_code": "JJF1922",
            "measured": "回放信号频率",
            "measure_range_text": "1GHz～3GHz",
            "uncertainty": {"type": "Urel", "value_display": "Urel=1.8×10⁻⁷"},
            "meta": {"生效日期": "2025-11-27"},
        },
    )
    param = {
        "param_name": "2 信号回放-频率准确度",
        "__calibration_date": "2025-04-10",
        "__parameter_contract": {
            "semantic_target": "frequency_accuracy",
            "nominal_value": "1575.42 MHz",
            "reference_value": "1575.42 MHz",
            "measure_value": "1575.420002 MHz",
            "error_value": "-2 Hz",
            "cert_u": "10 Hz",
        },
    }
    ev_fail = _evaluate_selected_kb_results(
        selection_result=None,
        selected_candidate=None,
        selected_kb=selected_kb,
        param=param,
        measure_val="1575.420002 MHz",
        reference_val="1575.42 MHz",
        error_val="-2 Hz",
        cert_u="10 Hz",
        cnas_effective_date_policy="warn_only",
    )
    assert ev_fail["u_result"]["status"] == "FAIL"
    assert ev_fail["capability_date_result"]["status"] == "WARN"
    assert _resolve_selected_kb_status(
        ev_fail["range_result"],
        ev_fail["error_result"],
        ev_fail["u_result"],
        ev_fail["source_anomaly"],
        ev_fail["semantic_ambiguity"],
        capability_date_result=ev_fail["capability_date_result"],
    ) == "FAIL"


def test_cnas_effective_date_policy_from_env(monkeypatch):
    monkeypatch.setenv("CNAS_EFFECTIVE_DATE_POLICY", "warn_only")
    assert AppConfig.from_env().cnas_effective_date_policy == "warn_only"
    monkeypatch.setenv("CNAS_EFFECTIVE_DATE_POLICY", "invalid_mode")
    assert AppConfig.from_env().cnas_effective_date_policy == "strict"


def test_newly_registered_cnas_capabilities_and_compliance_guards():
    cap_gain = infer_kb_capability({"measured": "增益", "measure_range_text": "0dB～60dB", "u_text": "U=0.84dB"})
    assert cap_gain.capability_target == "power_accuracy"
    assert cap_gain.semantic_subtype == "power_gain"

    cap_maxp = infer_kb_capability({"measured": "最大输出功率", "measure_range_text": "-90dBm～-20dBm", "u_text": "U=0.84dB"})
    assert cap_maxp.capability_target == "power_accuracy"
    assert cap_maxp.semantic_subtype == "power_range"

    cap_sens = infer_kb_capability({"measured": "接收灵敏度", "measure_range_text": "-130dBm～-90dBm", "u_text": "U=0.5dB"})
    assert cap_sens.capability_target == "input_sensitivity"

    cap_pr = infer_kb_capability({"measured": "伪距率分辨力", "measure_range_text": "(0.01～0.1)m/s", "u_text": "U=0.004m/s"})
    assert cap_pr.capability_target == "dynamic_range"

    cap_stab = infer_kb_capability({"measured": "频率稳定度", "measure_range_text": "10MHz(闸门时间：1s)", "u_text": "Urel=1×10⁻¹¹"})
    assert cap_stab.capability_target == "reference_oscillator"
    assert cap_stab.semantic_subtype == "frequency_stability"

    cap_sens_2197 = infer_kb_capability({"measured": "输入灵敏度", "measure_range_text": "0.1V～0.8V", "u_text": "U=30mV"})
    assert cap_sens_2197.capability_target == "input_sensitivity"

    # Negative compliance guard: noise_factor 1.1 dB vs [3dB, 10dB] must stay REVIEW (capability gap), never PASS
    kb_nf = [{
        "file_code": "JJF电子0029",
        "measured": "噪声系数",
        "measure_range_text": "3dB～10dB",
        "uncertainty": {"type": "U", "value_display": "U=0.3dB"},
    }]
    sel_nf = select_basis_with_audit(
        param_name="5 噪声系数(Noise Factor)",
        point_text="1.1 dB",
        cert_u="0.3 dB",
        kb_entries=kb_nf,
        basis_code="JJF(电子)0029-2019",
        measure_value="1.1 dB",
        parameter_contract={"semantic_target": "noise_factor", "measure_value": "1.1 dB", "cert_u": "0.3 dB"},
    )
    assert not sel_nf.selected

    # Negative compliance guard: JJG 840 幅度平坦度 has no KB entry -> must stay unmapped
    kb_840 = [{"file_code": "JJG840", "measured": "幅度", "measure_range_text": "100mV～100V", "uncertainty": {"type": "rel", "value_display": "Urel=0.05%"}}]
    sel_flat = select_basis_with_audit(
        param_name="7 幅度平坦度(Amplitude Flatness)",
        point_text="0.2 dB",
        cert_u="0.05 dB",
        kb_entries=kb_840,
        basis_code="JJG 840-2015",
        measure_value="0.2 dB",
        parameter_contract={"semantic_target": "amplitude_flatness", "measure_value": "0.2 dB", "cert_u": "0.05 dB"},
    )
    assert not sel_flat.selected


def test_report_render_preserves_review_reasons():
    r_msg = _summarize_range_check({"status": "REVIEW", "reason": "KB 范围单位与测量值不兼容"})
    assert "KB 范围单位与测量值不兼容" in r_msg
    u_msg = _summarize_uncertainty_check({"status": "REVIEW", "reason": "缺少标准值用于折算 Urel"})
    assert "缺少标准值用于折算 Urel" in u_msg


def test_specialized_profile_skips_missing_error_limit_instead_of_forcing_review():
    selected_kb = SimpleNamespace(
        capability_target="frequency_range",
        semantic_subtype="",
        measured="频率",
        source={
            "file_code": "JJG841",
            "measured": "频率",
            "measure_range_text": "10Hz～50GHz",
            "uncertainty": {"type": "Urel", "value_display": "Urel=2×10⁻¹¹"},
        },
    )
    param = {
        "param_name": "4 频率测量(Frequency Measurement)",
        "__parameter_contract": {
            "row_shape": "condition_measure_u",
            "semantic_target": "frequency_range",
            "condition_axis": "gate_time",
            "condition_value": "1 s",
            "reference_value": "40.0000000 GHz",
            "measure_value": "40.00000001131 GHz",
            "error_value": "0.00001131 MHz",
            "cert_u": "0.0014 MHz",
        },
    }
    rule_context = resolve_parameter_rule_context(
        instrument_name="微波频率计",
        criterion="JJG 841-2012",
    )
    ev = _evaluate_selected_kb_results(
        selection_result=None,
        selected_candidate=None,
        selected_kb=selected_kb,
        param=param,
        measure_val="40.00000001131 GHz",
        reference_val="40.0000000 GHz",
        error_val="0.00001131 MHz",
        cert_u="0.0014 MHz",
        rule_context=rule_context,
    )
    assert not ev["source_anomaly"].get("detected")
    assert ev["error_result"]["status"] == "PASS"
    assert "skip" in str(ev["error_result"].get("reason", "")).lower()
    assert ev["range_result"]["status"] == "PASS"
    assert ev["u_result"]["status"] == "PASS"


def test_display_rounding_tolerance_handles_8_digit_seconds_without_hiding_typos():
    ok = _evaluate_reference_measure_error_consistency("5 s", "5.00000084 s", "-836 ns")
    assert ok["detected"] is False
    assert ok.get("display_rounding_consistent") is True

    bad = _evaluate_reference_measure_error_consistency("5 s", "5.00000090 s", "-836 ns")
    assert bad["detected"] is True


def test_jjf2197_comparison_uncertainty_binds_measure_value_and_cert_u():
    rows = parse_table_to_rows(
        [
            ["取样时间τ(Sampling Time)", "测量带宽 (Measuring Bandwidth)", "比对不确定度 (Comparison Uncertainty)", "U (k=2)"],
            ["1 s", "10 Hz", "2.2×10^-12", "1.4×10^-12"],
        ],
        "2 比对不确定度(Comparison Uncertainty)",
    )
    assert len(rows) == 1
    contract = rows[0]["__parameter_contract"]
    assert contract["measure_value"] == "2.2×10^-12"
    assert contract["cert_u"] == "1.4×10^-12"


def test_period_measurement_and_sensitivity_routes_to_input_sensitivity():
    rows = parse_table_to_rows(
        [
            ["周期 (Period)", "灵敏度 (Sensitivity)", "U (k=2)"],
            ["0.1 μs", "13.0 mV", "0.3 mV"],
        ],
        "5 周期测量范围及灵敏度(Period Measurement and Sensitivity)",
    )
    assert len(rows) == 1
    contract = rows[0]["__parameter_contract"]
    assert contract["semantic_target"] == "input_sensitivity"

    kb_sens = [{
        "file_code": "JJG841",
        "measured": "周期测量范围及输入灵敏度",
        "measure_range_text": "1mV～1V(>10μs～0.5s)",
        "uncertainty": {"type": "U", "value_display": "U=0.2dB"},
    }]
    sel = select_basis_with_audit(
        param_name="5 周期测量范围及灵敏度(Period Measurement and Sensitivity)",
        point_text="0.1 μs",
        cert_u="0.3 mV",
        kb_entries=kb_sens,
        basis_code="JJG 841-2012",
        measure_value=contract["measure_value"],
        error_value=contract["error_value"],
        parameter_contract=contract,
    )
    assert sel.selected
    assert sel.selected[0].capability_target == "input_sensitivity"


def test_analytics_classify_parameter_ignores_trailing_per_basis_review():
    from api.analytics import classify_check

    report_text = """# 【主结果】多依据参数核验结果汇总
## 📊 最终核验统计
- **通过(PASS)**: 13 个测量点
- **失败(FAIL)**: 0 个测量点
- **总数**: 13 个测量点

---

## 依据级明细
## 📊 最终核验统计
- **通过(PASS)**: 5 个测量点
- **需人工复核(REVIEW)**: 8 个测量点
"""
    # Simulate only 1 merged 最终核验统计 followed by per-basis section without repeating 最终核验统计
    merged_only = report_text.replace("## 📊 最终核验统计\n- **通过(PASS)**: 5 个测量点\n- **需人工复核(REVIEW)**: 8 个测量点", "## 依据: JJF 1686\n- **通过(PASS)**: 5 个测量点\n- **需人工复核(REVIEW)**: 8 个测量点")
    assert classify_check("parameter", merged_only) == "PASS"


def test_jjf1725_and_jjf1902_voltage_amplitude_capabilities_select_cleanly():
    cap_1725 = infer_kb_capability({"measured": "输出幅度", "measure_range_text": "2V～10V", "u_text": "Urel=4.0%"})
    assert cap_1725.capability_target == "power_accuracy"
    assert cap_1725.semantic_subtype == "voltage_amplitude"

    cap_1902 = infer_kb_capability({"measured": "脉冲幅度", "measure_range_text": "0.5V～10V", "u_text": "Urel=2.8%"})
    assert cap_1902.capability_target == "power_accuracy"
    assert cap_1902.semantic_subtype == "voltage_amplitude"

    sel = select_basis_with_audit(
        param_name="2 输出幅度(Output Amplitude)",
        point_text="5.11 V",
        cert_u="0.20 V",
        kb_entries=[{"file_code": "JJF1725", "measured": "输出幅度", "measure_range_text": "2V～10V", "uncertainty": {"value_display": "Urel=4.0%"}}],
        basis_code="JJF 1725-2018",
        measure_value="5.11 V",
        parameter_contract={"semantic_target": "power_accuracy", "semantic_subtype": "voltage_amplitude", "measure_value": "5.11 V", "cert_u": "0.20 V", "unit_family": "voltage_power"},
    )
    assert sel.selected
    assert sel.selected[0].semantic_subtype == "voltage_amplitude"


def test_jjf2197_comparison_uncertainty_maps_to_frequency_family_and_selects_kb():
    rows = parse_table_to_rows(
        [
            ["取样时间τ(Sampling Time)", "测量带宽 (Measuring Bandwidth)", "比对不确定度 (Comparison Uncertainty)", "U (k=2)"],
            ["1 s", "10 Hz", "2.2×10^-12", "1.4×10^-12"],
        ],
        "2 比对不确定度(Comparison Uncertainty)",
    )
    assert len(rows) == 1
    contract = rows[0]["__parameter_contract"]
    assert contract["semantic_subtype"] == "comparison_uncertainty"
    assert contract["unit_family"] == "frequency"

    sel = select_basis_with_audit(
        param_name="2 比对不确定度(Comparison Uncertainty)",
        point_text="2.2×10^-12",
        cert_u="1.4×10^-12",
        kb_entries=[{"file_code": "JJF2197", "measured": "频率", "measure_range_text": "比对不确定度：1MHz、5MHz、10MHz", "uncertainty": {"value_display": "Urel=1.4×10⁻¹²～2×10⁻¹⁵"}}],
        basis_code="JJF 2197-2025",
        measure_value=contract["measure_value"],
        parameter_contract=contract,
    )
    assert sel.selected
    assert sel.selected[0].semantic_subtype == "comparison_uncertainty"


def test_discrete_frequency_points_guard_cross_dimension_probes():
    candidate = SimpleNamespace(
        condition_axis="frequency_band",
        band_kind="discrete",
        discrete_points=(1000000.0, 5000000.0, 10000000.0),
        capability_target="reference_oscillator",
        result_quantity="comparison_uncertainty",
    )
    range_str = "比对不确定度：1MHz、5MHz、10MHz"

    for selected in (candidate, None):
        review_res = json.loads(verify_range_logic("1 s", range_str, selected_candidate=selected))
        assert review_res["status"] == "REVIEW"

        pass_res = json.loads(verify_range_logic("10 MHz", range_str, selected_candidate=selected))
        assert pass_res["status"] == "PASS"

        fail_res = json.loads(verify_range_logic("20 MHz", range_str, selected_candidate=selected))
        assert fail_res["status"] == "FAIL"


def test_counter_adapter_handles_frequency_measurement_and_sensitivity_without_touching_trigger():
    from langchain_app.checks.parameter.rule_sets.counter_matching import (
        adapt_counter_parameter,
        resolve_counter_direct_decision,
    )

    counter_row = {
        "项目名称": "3 频率测量范围及灵敏度(Frequency Measurement and Sensitivity)",
        "测量值": "3 频率测量范围及灵敏度(Frequency Measurement and Sensitivity)",
        "数据明细": {
            "通道 (Channel)": "1",
            "频率 (Frequency)": "10 MHz",
            "灵敏度 (Sensitivity)": "8.8 mV",
            "允许范围 (Limit)": "≤14 mV",
            "U (k=2)": "0.3 mV",
        },
        "__parameter_contract": {"semantic_target": "input_sensitivity"},
    }
    adapted = adapt_counter_parameter(counter_row)
    contract = adapted["__parameter_contract"]
    assert contract["semantic_subtype"] == "counter_input_sensitivity"
    assert contract["condition_value"] == "10 MHz"
    assert contract["measure_value"] == "8.8 mV"
    decision = resolve_counter_direct_decision(adapted)
    assert decision is not None and decision["status"] == "PASS"

    trigger_row = {
        "项目名称": "9 触发灵敏度(Trigger Sensitivity)",
        "测量值": "9 触发灵敏度(Trigger Sensitivity)",
        "数据明细": {"通道": "CH1", "频率": "100 MHz", "灵敏度": "0.4 div"},
    }
    trigger_adapted = adapt_counter_parameter(trigger_row)
    assert (trigger_adapted.get("__parameter_contract") or {}).get("semantic_subtype") != "counter_input_sensitivity"
    assert resolve_counter_direct_decision(trigger_adapted) is None


def test_counter_relative_frequency_deviation_uses_measure_value_probe_when_error_cleared():
    from langchain_app.checks.parameter.judgment.probe_resolution import _resolve_range_probe_value
    from langchain_app.checks.parameter.rule_sets.counter_matching import adapt_counter_parameter

    row = {
        "项目名称": "2.3 相对频率偏差(Relative Frequency Deviation)",
        "测量值": "2.3 相对频率偏差(Relative Frequency Deviation)",
        "数据明细": {
            "输出频率 (Frequency)": "10 MHz",
            "相对频率偏差 (Relative Frequency Deviation)": "4×10^-10",
            "U (k=2)": "1.0×10^-10",
        },
        "__normalized_fields": {"measure_value": "10 MHz", "error_value": "4×10^-10", "cert_u": "1.0×10^-10"},
        "__parameter_contract": {
            "semantic_target": "reference_oscillator",
            "semantic_subtype": "relative_frequency_deviation",
            "condition_value": "10 MHz",
            "measure_value": "10 MHz",
            "error_value": "4×10^-10",
            "cert_u": "1.0×10^-10",
        },
    }
    adapted = adapt_counter_parameter(row)
    kb = infer_kb_capability(
        {
            "file_code": "JJF1984",
            "measured": "频率",
            "measure_range_text": "相对频率偏差：±(1×10⁻⁵～1×10⁻¹⁰)",
            "uncertainty": {"value_display": "Urel=1×10⁻¹¹"},
        }
    )
    probe = _resolve_range_probe_value(
        param=adapted,
        selected_kb=kb,
        reference_val="",
        measure_val=adapted["__parameter_contract"]["measure_value"],
        error_val="",
    )
    assert probe == "4×10^-10"


def test_cnr_and_position_consistency_use_capability_scope_without_false_fail():
    from langchain_app.checks.parameter.rule_sets.semantic_rules.base import RangeEvalContext
    from langchain_app.checks.parameter.rule_sets.semantic_rules.registry import evaluate_range

    for target, unit, range_text in (
        ("cnr_consistency", "dB", "2dB～10dB"),
        ("position_consistency", "m", "2m～10m"),
    ):
        kb_label = "载噪比一致性" if target == "cnr_consistency" else "定位一致性"
        kb = infer_kb_capability(
            {
                "file_code": "JJF1922",
                "measured": kb_label,
                "measure_range_text": range_text,
                "uncertainty": {"value_display": f"U=0.5{unit}"},
            }
        )
        below_ctx = RangeEvalContext(
            param={"__parameter_contract": {"semantic_target": target, "limit_value": ""}},
            selected_kb=kb,
            selected_candidate=kb,
            range_probe_value=f"0.5 {unit}",
            kb_measured=kb_label,
            kb_range=range_text,
            reference_val="",
            measure_val=f"0.5 {unit}",
            error_val="",
        )
        _, below_res = evaluate_range(below_ctx)
        assert below_res["status"] == "REVIEW"
        assert below_res["calc_type"] == "capability_coverage_gap"

        inside_ctx = RangeEvalContext(
            param={"__parameter_contract": {"semantic_target": target, "limit_value": ""}},
            selected_kb=kb,
            selected_candidate=kb,
            range_probe_value=f"3.0 {unit}",
            kb_measured=kb_label,
            kb_range=range_text,
            reference_val="",
            measure_val=f"3.0 {unit}",
            error_val="",
        )
        _, inside_res = evaluate_range(inside_ctx)
        assert inside_res["status"] == "PASS"
        assert inside_res["calc_type"] == "capability_coverage"


def test_counter_period_sensitivity_without_channel_passes_while_input_sensitivity_requires_channel():
    from langchain_app.checks.parameter.rule_sets.counter_matching import (
        adapt_counter_parameter,
        resolve_counter_direct_decision,
    )

    period_row = {
        "项目名称": "5 周期测量范围及灵敏度(Period Measurement and Sensitivity)",
        "测量值": "5 周期测量范围及灵敏度(Period Measurement and Sensitivity)",
        "数据明细": {
            "周期 (Period)": "0.1 μs",
            "灵敏度 (Sensitivity)": "13.0 mV",
            "U (k=2)": "0.3 mV",
        },
        "__parameter_contract": {"semantic_target": "input_sensitivity"},
    }
    adapted = adapt_counter_parameter(period_row)
    contract = adapted["__parameter_contract"]
    assert contract["condition_axis"] == "period_band"
    assert contract["condition_value"] == "0.1 μs"
    assert contract["measure_value"] == "13.0 mV"
    decision = resolve_counter_direct_decision(adapted)
    assert decision is not None and decision["status"] == "PASS"

    missing_channel_row = {
        "项目名称": "3 输入灵敏度检查(Input Sensitivity Check)",
        "测量值": "3 输入灵敏度检查(Input Sensitivity Check)",
        "数据明细": {
            "频率 (Frequency)": "100 kHz",
            "灵敏度 (Sensitivity)": "9.2 mV",
        },
        "__parameter_contract": {"semantic_target": "input_sensitivity"},
    }
    adapted_missing = adapt_counter_parameter(missing_channel_row)
    decision_missing = resolve_counter_direct_decision(adapted_missing)
    assert decision_missing is not None and decision_missing["status"] == "FAIL"
    assert "通道" in decision_missing["reason"]


def test_pulse_rise_and_fall_time_tables_bind_measure_value_deterministically():
    rise_rows = parse_table_to_rows(
        [
            ["脉冲宽度 (Pulse Width)", "上升时间 (Rise Time)", "U (k=2)"],
            ["2 ms", "1.9 ns", "0.4 ns"],
        ],
        "7 脉冲上升时间、下降时间(Pulse Rise Time)",
    )
    assert len(rise_rows) == 1
    assert rise_rows[0]["__normalized_fields"]["measure_value"] == "1.9 ns"
    assert rise_rows[0]["__normalized_fields"]["cert_u"] == "0.4 ns"
    assert not rise_rows[0]["__parser_meta"].get("needs_disambiguation")

    fall_rows = parse_table_to_rows(
        [
            ["脉冲宽度 (Pulse Width)", "下降时间 (Fall Time)", "U (k=2)"],
            ["2 ms", "1.7 ns", "0.4 ns"],
        ],
        "8 脉冲下降时间(Pulse Fall Time)",
    )
    assert len(fall_rows) == 1
    assert fall_rows[0]["__normalized_fields"]["measure_value"] == "1.7 ns"
    assert fall_rows[0]["__normalized_fields"]["cert_u"] == "0.4 ns"
    assert not fall_rows[0]["__parser_meta"].get("needs_disambiguation")


def test_jjf2195_daily_error_sd_derives_24h_probe_and_passes_by_policy():
    kb_items = [
        {
            "file_code": "JJF2195",
            "measured": "时间",
            "measure_range_text": "(0～10)min",
            "uncertainty": {"type": "U", "value_display": "U=0.007s"},
        },
        {
            "file_code": "JJF2195",
            "measured": "时间",
            "measure_range_text": ">10min～24h",
            "uncertainty": {"type": "U", "value_display": "U=0.011s"},
        },
    ]
    param = {
        "param_name": "2 日差(Error Per Day)",
        "__parameter_contract": {
            "semantic_target": "period_accuracy",
            "measure_value": "",
            "reference_value": "",
            "error_value": "-0.65 s/d",
            "limit_value": "±4320.00 s/d",
            "cert_u": "0.03 s/d",
            "unit_family": "time",
        },
        "__parser_meta": {
            "parse_source": "html_table",
            "section_rule": "period_accuracy",
            "section_rule_confidence": 0.99,
            "header_rules": {
                "error_value": "日差",
                "limit_value": "允许误差",
                "cert_u": "U",
            },
            "unit_inherited": True,
        },
    }
    sel = select_basis_with_audit(
        basis_code="JJF 2195-2025",
        section_label="2 日差(Error Per Day)",
        param_name=param["param_name"],
        point_text="日差 -0.65 s/d 允许误差 ±4320.00 s/d",
        cert_u="0.03 s/d",
        measure_value="",
        reference_value="",
        error_value="-0.65 s/d",
        parameter_contract=param["__parameter_contract"],
        parser_meta=param["__parser_meta"],
        kb_entries=kb_items,
    )
    assert sel.selected
    assert sel.selected[0].source["measure_range_text"] == ">10min～24h"
    assert sel.audit.selected_target_relation == "fallback_cross_target"

    ev = _evaluate_selected_kb_results(
        selection_result=sel,
        selected_candidate=sel.selected[0],
        selected_kb=sel.selected[0],
        param=param,
        measure_val="",
        reference_val="",
        error_val="-0.65 s/d",
        cert_u="0.03 s/d",
    )
    assert ev["range_result"]["status"] == "PASS"
    assert ev["error_result"]["status"] == "PASS"
    assert ev["u_result"]["status"] == "PASS"
    assert ev["u_result"]["comparison_mode"] == "skip_compare_by_policy"
    assert _resolve_selected_kb_status(
        ev["range_result"],
        ev["error_result"],
        ev["u_result"],
        ev["source_anomaly"],
        ev["semantic_ambiguity"],
    ) == "PASS"
