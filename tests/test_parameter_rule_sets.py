from langchain_app.checks.parameter.rule_sets import resolve_parameter_rule_context
from langchain_app.checks.parameter.selector import normalize_cert_point


def test_rule_router_selects_gnss_flow_with_signal_quality_targets():
    context = resolve_parameter_rule_context(instrument_name="GNSS signal simulator")

    assert context.rule_set.family == "time_frequency"
    assert context.rule_set.rule_set_id == "rule_set.time_frequency.gnss"
    assert "modulation_quality" in context.semantic_whitelist
    assert "position_consistency" in context.semantic_whitelist
    assert "impedance_accuracy" not in context.semantic_whitelist


def test_rule_router_selects_rf_microwave_flow_from_criterion():
    context = resolve_parameter_rule_context(criterion="JJF 1471 calibration specification")

    assert context.rule_set.family == "rf_microwave"
    assert context.rule_set.rule_set_id == "rule_set.rf_microwave.signal_source"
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

