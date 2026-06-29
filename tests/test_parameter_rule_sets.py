from langchain_app.checks.parameter.rule_sets import resolve_parameter_rule_context
from langchain_app.checks.parameter.rule_sets.common import InstrumentRuleSet
from langchain_app.checks.parameter.knowledge.selector import normalize_cert_point


def test_rule_router_selects_gnss_flow_with_signal_quality_targets():
    context = resolve_parameter_rule_context(instrument_name="GNSS signal simulator")

    assert context.rule_set.family == "time_frequency"
    assert context.rule_set.rule_set_id == "rule_set.time_frequency.gnss"
    assert "modulation_quality" in context.semantic_whitelist
    assert "position_consistency" in context.semantic_whitelist
    assert "impedance_accuracy" not in context.semantic_whitelist
    assert "input_sensitivity" not in context.semantic_whitelist
    assert "period_accuracy" not in context.semantic_whitelist


def test_time_frequency_rule_set_declares_stage_a_field_probes():
    # 阶段 B：time_frequency 族已声明 reference_oscillator / input_sensitivity 的探针与比较模式，
    # 并可经 rule_context 读取（行为中性，仅供诊断与后续分流）。
    context = resolve_parameter_rule_context(instrument_name="GNSS signal simulator")
    assert context.rule_set.family == "time_frequency"
    assert context.probe_for("reference_oscillator") == "reference_oscillator_frequency_probe"
    assert context.probe_for("input_sensitivity") == ""
    assert context.comparison_mode_for("input_sensitivity") == ""
    # 未声明的 subtype 回落空串（走通用）
    assert context.probe_for("frequency_accuracy") == ""


def test_counter_profile_keeps_input_sensitivity_probe():
    context = resolve_parameter_rule_context(instrument_name="微波频率计数器")

    assert context.rule_set.rule_set_id == "rule_set.time_frequency.counter"
    assert context.probe_for("input_sensitivity") == "sensitivity_composite_probe"
    assert context.comparison_mode_for("input_sensitivity") == "input_sensitivity_composite_range"


def test_function_generator_does_not_enable_oscilloscope_only_targets():
    context = resolve_parameter_rule_context(instrument_name="函数发生器")

    assert context.rule_set.rule_set_id == "rule_set.scope_function.function_generator"
    # frequency_bandwidth 是示波器专属，函数发生器不启用，也不暴露其比较模式。
    assert "frequency_bandwidth" not in context.semantic_whitelist
    assert context.comparison_mode_for("frequency_bandwidth") == ""
    # rise_time(方波上升时间)/overshoot(过冲) 是 scope_function 族共享目标，
    # JJG 840-2015 函数发生器证书确有这两项，应启用并具备单边上限比较模式。
    assert "rise_time" in context.semantic_whitelist
    assert "overshoot" in context.semantic_whitelist
    assert context.comparison_mode_for("rise_time") == "one_sided_upper"
    assert context.comparison_mode_for("overshoot") == "one_sided_upper"


def test_rule_router_selects_gnss_flow_from_criterion():
    context = resolve_parameter_rule_context(criterion="JJF 1471 calibration specification")

    assert context.rule_set.family == "time_frequency"
    assert context.rule_set.rule_set_id == "rule_set.time_frequency.gnss"
    assert "phase_noise" in context.semantic_whitelist
    assert "power_accuracy" in context.semantic_whitelist


def test_selector_rejects_semantic_target_outside_current_rule_set():
    cert_point, _ = normalize_cert_point(
        basis_code="JJF 0000",
        section_label="Power accuracy",
        param_name="Power accuracy",
        point_text="output power 10 dBm error 0.1 dB U 0.02 dB",
        cert_u="0.02 dB",
        parameter_contract={
            "semantic_target": "power_accuracy",
            "confidence": 0.95,
            "measure_value": "10 dBm",
            "error_value": "0.1 dB",
            "cert_u": "0.02 dB",
        },
        semantic_whitelist=("period_accuracy", "period_range"),
    )

    assert cert_point.semantic_target == "unknown"
    assert cert_point.required_fields_ok is False
    assert any("not allowed by instrument rule set" in note for note in cert_point.normalization_notes)


def test_selector_accepts_semantic_target_inside_current_rule_set():
    cert_point, _ = normalize_cert_point(
        basis_code="JJF 0000",
        section_label="Power accuracy",
        param_name="Power accuracy",
        point_text="output power 10 dBm error 0.1 dB U 0.02 dB",
        cert_u="0.02 dB",
        parameter_contract={
            "semantic_target": "power_accuracy",
            "confidence": 0.95,
            "measure_value": "10 dBm",
            "error_value": "0.1 dB",
            "cert_u": "0.02 dB",
        },
        semantic_whitelist=("power_accuracy", "phase_noise"),
    )

    assert cert_point.semantic_target == "power_accuracy"
    assert cert_point.required_fields_ok is True


# ---- 阶段 A：仪器专属策略字段的向后兼容默认值 ----

def test_report_lines_surface_declared_stage_a_fields():
    # time_frequency 声明了 field_probes/comparison_modes → 应出现在报告 trace
    tf = resolve_parameter_rule_context(instrument_name="GNSS signal simulator")
    tf_text = "\n".join(tf.report_lines())
    assert "字段探针(field_probes)" in tf_text
    assert "比较模式(comparison_modes)" in tf_text

    # generic 未声明 → 不应出现这些行（默认 kb_gap_policy=review 也不展示，避免噪声）
    gen = resolve_parameter_rule_context(instrument_name="完全未知的奇怪仪器XYZ")
    gen_text = "\n".join(gen.report_lines())
    assert "field_probes" not in gen_text
    assert "comparison_modes" not in gen_text
    assert "kb_gap_policy" not in gen_text


def test_rule_set_stage_a_fields_default_to_common_path():
    """未声明专属策略的族（generic），四个字段应取空/通用默认，不改变现有行为。"""
    # 用无法识别的仪器名 → 落到 generic.default（未声明 field_probes/comparison_modes）
    context = resolve_parameter_rule_context(instrument_name="完全未知的奇怪仪器XYZ")
    rs = context.rule_set

    assert rs.family == "generic"
    assert rs.field_probes == {}
    assert rs.comparison_modes == {}
    assert rs.kb_gap_policy == "review"
    assert rs.llm_context_hint == ""
    # 未配置的 subtype 返回空串 = 走通用探针/比较器
    assert rs.probe_for("relative_frequency_deviation") == ""
    assert rs.comparison_mode_for("relative_frequency_deviation") == ""
    # context 透传与 rule_set 一致
    assert context.kb_gap_policy == "review"
    assert context.llm_context_hint == ""


def test_rule_set_stage_a_fields_are_configurable_and_in_summary():
    """显式配置专属策略时应生效，并出现在 to_summary 追踪里。"""
    rs = InstrumentRuleSet(
        rule_set_id="rule_set.demo",
        display_name="demo",
        family="time_frequency",
        semantic_targets=("frequency_accuracy",),
        field_probes={"daily_rate": "stopwatch_daily_rate_probe"},
        comparison_modes={"frequency_stability": "allan_deviation"},
        kb_gap_policy="error",
        llm_context_hint="注意秒表日差按 limit_error 处理。",
    )

    assert rs.probe_for("daily_rate") == "stopwatch_daily_rate_probe"
    assert rs.comparison_mode_for("frequency_stability") == "allan_deviation"

    summary = rs.to_summary()
    assert summary["field_probes"] == {"daily_rate": "stopwatch_daily_rate_probe"}
    assert summary["comparison_modes"] == {"frequency_stability": "allan_deviation"}
    assert summary["kb_gap_policy"] == "error"
    assert summary["llm_context_hint"].startswith("注意秒表日差")

