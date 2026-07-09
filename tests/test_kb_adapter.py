"""kb_adapter KB 候选适配层抽取后的行为/烟雾测试。"""

from types import SimpleNamespace

from langchain_app.checks.parameter.knowledge.kb_adapter import (
    _candidate_matches_frequency_point,
    _format_kb_measured_display,
    _fallback_select_kb_entry,
    _extract_kb_error_limit,
    _format_uncertainty_text,
    _format_normalized_axis_value,
    _format_candidate_band_summary,
    _audit_axis_labels_for_candidate,
    _format_cert_axis_for_candidate,
)


def test_extract_kb_error_limit():
    assert _extract_kb_error_limit({"error_limit_text": "±1e-7"}) == "±1e-7"
    assert _extract_kb_error_limit({"允许误差": "≤5 mV"}) == "≤5 mV"
    assert _extract_kb_error_limit({}) == "N/A"
    assert _extract_kb_error_limit({"raw": "x"}, strict_keys_only=True) == "N/A"


def test_format_uncertainty_text():
    assert _format_uncertainty_text({"value_display": "U=0.2dB"}) == "U=0.2dB"
    assert _format_uncertainty_text({"type": "rel", "expr": "1.6e-12"}) == "Urel=1.6e-12"
    assert _format_uncertainty_text("0.5 Hz") == "0.5 Hz"
    assert _format_uncertainty_text(None) == "N/A"


def test_format_kb_measured_display():
    assert _format_kb_measured_display("频率", "10 Hz~1 MHz") == "频率（10 Hz~1 MHz）"
    assert _format_kb_measured_display("x", "1 mV~1 V(0.1 Hz~100 kHz)", "input_sensitivity") == "频率测量范围及输入灵敏度"
    assert _format_kb_measured_display("", "") == "N/A"


def test_candidate_matches_frequency_point():
    assert _candidate_matches_frequency_point("10 MHz", {"measure_range_text": "1 Hz ~ 100 MHz"}) is True
    assert _candidate_matches_frequency_point("1 GHz", {"measure_range_text": "1 Hz ~ 100 MHz"}) is False
    # 非频率点位 → 不约束，True
    assert _candidate_matches_frequency_point("CH1", {"measure_range_text": "1 Hz ~ 100 MHz"}) is True


def test_fallback_select_kb_entry():
    items = [
        {"measured": "频率范围 frequency range", "file_code": "JJG 1"},
        {"measured": "输入灵敏度 input sensitivity 触发", "file_code": "JJG 2"},
    ]
    picked = _fallback_select_kb_entry("触发灵敏度 sensitivity", "", "", "", items)
    assert picked is not None and picked["file_code"] == "JJG 2"
    # 无候选 → None
    assert _fallback_select_kb_entry("x", "", "", "", []) is None


def test_axis_formatters():
    assert _format_normalized_axis_value(100.0, "frequency_band") == "100 Hz"
    assert _format_normalized_axis_value(None, "frequency_band") == "N/A"

    rng = SimpleNamespace(condition_axis="frequency_band", band_kind="range",
                          band_lower=100.0, band_upper=200.0)
    assert _format_candidate_band_summary(rng) == "[100 Hz, 200 Hz]"
    assert _format_candidate_band_summary(None) == "N/A"

    labels = _audit_axis_labels_for_candidate(None)
    assert isinstance(labels, tuple) and len(labels) == 2

    cand = SimpleNamespace(condition_axis="frequency_band", capability_target="frequency_accuracy")
    out = _format_cert_axis_for_candidate(cand, "10 MHz", "", "", "")
    assert "Hz" in out
    assert _format_cert_axis_for_candidate(None, "", "", "", "") == "N/A"
