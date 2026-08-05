"""probe_resolution 探针解析层抽取后的行为/烟雾测试。

worktree 无样本数据，合成用例首要目的是逐一执行每个解析器，
捕获遗漏导入的 NameError；同时锁定纯函数的确定性返回值。
"""

from types import SimpleNamespace

from langchain_app.checks.parameter.judgment.probe_resolution import (
    _is_plain_hz_error,
    _is_plain_cert_u_header,
    _resolve_effective_probe_subtype,
    _resolve_uncertainty_probe_value,
    _uncertainty_representation_kind,
    _resolve_uncertainty_comparability,
    _absolute_probe_text,
    _resolve_range_probe_value,
)


def _kb(target="frequency_accuracy", subtype="", source=None, measured="",
        unit_family="frequency", result_quantity=""):
    return SimpleNamespace(
        capability_target=target,
        semantic_subtype=subtype,
        source=source or {},
        measured=measured,
        unit_family=unit_family,
        result_quantity=result_quantity,
    )


def test_is_plain_hz_error():
    assert _is_plain_hz_error("5 Hz") is True
    assert _is_plain_hz_error("5 MHz") is False
    assert _is_plain_hz_error("") is False


def test_is_plain_cert_u_header():
    assert _is_plain_cert_u_header("U") is True
    assert _is_plain_cert_u_header("U(k=2)") is True
    assert _is_plain_cert_u_header("Urel") is False
    assert _is_plain_cert_u_header("Frequency") is False


def test_uncertainty_representation_kind():
    assert _uncertainty_representation_kind("Urel=1e-7") == "relative"
    assert _uncertainty_representation_kind("50%") == "relative"
    assert _uncertainty_representation_kind("0.5 Hz") == "frequency_linear"
    assert _uncertainty_representation_kind("0.2 dB") == "power_db"
    assert _uncertainty_representation_kind("") == "unknown"


def test_absolute_probe_text():
    assert _absolute_probe_text("-22.1 dBm") == "22.1 dBm"
    assert _absolute_probe_text("") == ""
    assert _absolute_probe_text("abc") == "abc"  # 无法解析数值则原样返回


def test_resolve_uncertainty_comparability_defaults_compare():
    out = _resolve_uncertainty_comparability(None, None, cert_u="", kb_u="", probe_value="")
    assert out["decision"] == "compare"
    assert out["comparable"] is True


def test_resolve_range_probe_value_paths():
    # 无 KB → 直接返回测量值
    assert _resolve_range_probe_value(None, "10 MHz", "1 Hz") == "10 MHz"
    # period_range → 优先参考值
    assert _resolve_range_probe_value(
        _kb(target="period_range"), "10 ms", "0.1 ms", reference_val="9 ms"
    ) == "9 ms"


def test_voltage_amplitude_uses_reference_for_range_and_uncertainty_probes():
    kb = _kb(
        target="power_accuracy",
        subtype="voltage_amplitude",
        measured="幅度",
        unit_family="voltage_power",
        result_quantity="voltage_amplitude",
    )
    param = {
        "__parameter_contract": {
            "semantic_target": "power_accuracy",
            "semantic_subtype": "voltage_amplitude",
            "condition_axis": "carrier_frequency",
            "condition_value": "1 kHz",
            "nominal_value": "10.00 Vp-p",
            "reference_value": "10.076 Vp-p",
            "measure_value": "10.076 Vp-p",
            "error_value": "-0.076 Vp-p",
            "unit_family": "voltage_power",
        }
    }

    assert (
        _resolve_range_probe_value(
            kb,
            "10.076 Vp-p",
            "-0.076 Vp-p",
            param=param,
            reference_val="10.076 Vp-p",
        )
        == "10.076 Vp-p"
    )
    assert (
        _resolve_uncertainty_probe_value(
            param,
            "10.076 Vp-p",
            "-0.076 Vp-p",
            selected_kb=kb,
            reference_val="10.076 Vp-p",
        )
        == "10.076 Vp-p"
    )


def test_output_frequency_uses_reference_for_range_and_uncertainty_probes():
    kb = _kb(
        target="frequency_accuracy",
        subtype="",
        measured="频率",
        unit_family="frequency",
        result_quantity="frequency_error_or_value",
    )
    param = {
        "__parameter_contract": {
            "semantic_target": "frequency_accuracy",
            "semantic_subtype": "output_frequency",
            "nominal_value": "120 MHz",
            "reference_value": "119.99988 MHz",
            "measure_value": "119.99988 MHz",
            "error_value": "0.12 kHz",
            "unit_family": "frequency",
        }
    }

    assert (
        _resolve_range_probe_value(
            kb,
            "119.99988 MHz",
            "0.12 kHz",
            param=param,
            reference_val="119.99988 MHz",
        )
        == "119.99988 MHz"
    )
    assert (
        _resolve_uncertainty_probe_value(
            param,
            "119.99988 MHz",
            "0.12 kHz",
            selected_kb=kb,
            reference_val="119.99988 MHz",
        )
        == "119.99988 MHz"
    )


def test_uncertainty_probe_measurement_overrides_instrument_condition_role():
    """All families convert KB Urel with the normalized standard value."""
    kb = _kb(
        target="frequency_accuracy",
        subtype="oscilloscope_calibration_frequency",
        measured="校准信号频率",
    )
    param = {
        "__parameter_contract": {
            "semantic_target": "frequency_accuracy",
            "semantic_subtype": "oscilloscope_calibration_frequency",
            "condition_axis": "frequency_band",
            "condition_value": "1 kHz",
            "nominal_value": "1 kHz",
            "reference_value": "1.009 kHz",
            "measure_value": "1.009 kHz",
            "cert_u": "0.0001 kHz",
            "unit_family": "frequency",
        }
    }

    assert (
        _resolve_uncertainty_probe_value(
            param,
            "1.009 kHz",
            "-0.009 kHz",
            selected_kb=kb,
            reference_val="1.009 kHz",
        )
        == "1.009 kHz"
    )


def test_resolvers_run_without_nameerror():
    kb = _kb()
    param = {"项目名称": "频率准确度 frequency accuracy",
             "数据明细": {"频率 Frequency": "10 MHz"}}
    assert isinstance(_resolve_effective_probe_subtype(kb, param=param, measure_val="10 MHz"), str)
    assert isinstance(_resolve_uncertainty_probe_value(param, "10 MHz", "1 Hz", selected_kb=kb), str)
    assert isinstance(_resolve_range_probe_value(kb, "10 MHz", "1 Hz", param=param), str)


def test_uncertainty_probe_reference_oscillator_param_name_branch():
    # 无 selected_kb、plain U 列头、未 unit_inherited、开机特性(reference_oscillator)参数名、
    # 测量值为空 → U 量纲继承结果列(error_value)。该分支用到 _is_reference_oscillator_param_name，
    # 覆盖以防其导入遗漏再次回归。
    param = {
        "项目名称": "2 开机特性(Warm-up Characteristics)",
        "__parser_meta": {"header_rules": {"cert_u": "U"}, "unit_inherited": False},
    }
    assert _resolve_uncertainty_probe_value(param, "", "1.0×10^-8") == "1.0×10^-8"


def test_duty_cycle_absolute_percent_is_compared_after_relative_conversion():
    selection_result = SimpleNamespace(
        cert_point=SimpleNamespace(
            semantic_target="duty_cycle",
            semantic_subtype="",
        ),
        audit=SimpleNamespace(
            selected_target_relation="exact",
            used_fallback_candidate_target=False,
        ),
    )

    result = _resolve_uncertainty_comparability(
        selection_result,
        _kb(target="duty_cycle", measured="脉冲占空比", unit_family="ratio"),
        cert_u="0.12 %",
        kb_u="Urel=0.1%",
        probe_value="50.00 %",
    )

    assert result["decision"] == "compare"
    assert result["comparable"] is True
    assert "换算为绝对百分点后比较" in result["reason"]
