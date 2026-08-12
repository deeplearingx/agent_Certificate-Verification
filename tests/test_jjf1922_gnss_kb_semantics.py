from langchain_app.checks.parameter.foundation.contracts import infer_semantic_subtype
from langchain_app.checks.parameter.knowledge.semantic import infer_kb_capability
from langchain_app.checks.parameter.parsing.parser_domain import (
    _parse_range_to_base_units,
    _parse_value_to_base_unit,
)


def _entry(measured: str, measure_range: str, uncertainty: str):
    return {
        "measured": measured,
        "measure_range_text": measure_range,
        "uncertainty": {"raw": uncertainty, "value_display": uncertainty},
        "file_code": "JJF1922",
        "standard_name": "GNSS导航信号采集回放仪校准规范 JJF 1922",
    }


def test_jjf1922_gnss_capability_labels_have_deterministic_targets():
    cases = [
        ("采集信号输入功率范围", "-110 dBm～-50 dBm", "U=0.7dB", "dynamic_range"),
        ("3dB采集带宽", "10 MHz～80 MHz", "Urel=1.8%", "frequency_range"),
        ("带内杂散", "-90 dBc～-30 dBc", "U=0.82dB", "spectral_purity"),
        ("回放信号频率", "1 GHz～3 GHz", "Urel=1.8×10⁻⁷", "frequency_accuracy"),
        ("回放信号功率电平", "-110 dBm～-30 dBm", "U=0.8dB", "power_accuracy"),
        ("回放信号相位噪声", "-140 dBc/Hz～-65 dBc/Hz", "U=2.8dB", "phase_noise"),
    ]

    for measured, measure_range, uncertainty, expected_target in cases:
        assert infer_kb_capability(_entry(measured, measure_range, uncertainty)).capability_target == expected_target


def test_playback_power_level_without_error_column_is_range_subtype():
    subtype, _, _ = infer_semantic_subtype(
        "power_accuracy",
        section_label="信号回放-输出功率准确度 (Signal Playback-Output Power Accuracy)",
        condition_axis="carrier_frequency",
        condition_value="1575.42 MHz",
        measure_value="-17.3 dBm",
        reference_value="-17.3 dBm",
        unit_family="voltage_power",
    )
    assert subtype == "power_range"


def test_power_linearity_is_not_output_power_level_subtype():
    cert_subtype, _, _ = infer_semantic_subtype(
        "power_accuracy",
        section_label="信号回放-功率线性度 (Signal Playback-Power Linearity)",
        condition_axis="carrier_frequency",
        condition_value="1575.42 MHz",
        measure_value="1575.42 MHz",
        reference_value="1575.42 MHz",
        unit_family="voltage_power",
    )
    kb_subtype = infer_kb_capability(
        _entry("回放信号功率电平", "-110 dBm～-30 dBm", "U=0.8dB")
    ).semantic_subtype

    assert cert_subtype == "power_linearity"
    assert kb_subtype == "power_range"
    assert cert_subtype != kb_subtype


def test_dbm_capability_scope_values_preserve_signed_logarithmic_scale():
    assert _parse_range_to_base_units("-110 dBm～-30 dBm", "dbm") == (-110.0, -30.0)
    assert _parse_range_to_base_units("(-130～-20)dBm", "dbm") == (-130.0, -20.0)
    assert _parse_value_to_base_unit("-17.3 dBm", "dbm") == -17.3


def test_ratio_db_capability_range_allows_a_shared_right_hand_unit():
    assert _parse_range_to_base_units("3～10dB", "ratio_db") == (3.0, 10.0)


def test_gnss_receiver_channel_count_is_a_count_capability():
    capability = infer_kb_capability(_entry("接收通道数", "10个～100个", "U=1"))

    assert capability.capability_target == "count_accuracy"
    assert capability.result_quantity == "count"
