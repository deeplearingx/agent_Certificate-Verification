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


def test_consistency_range_uses_deviation_when_measurement_is_frequency_label():
    for target, unit in (("cnr_consistency", "dB"), ("position_consistency", "m")):
        for label in ("BDS-B1", "GALILEO-L5"):
            param = {"__parameter_contract": {
                "semantic_target": target,
                "condition_value": label,
                "measure_value": label,
                "error_value": f"0.5 {unit}",
            }}
            assert _resolve_range_probe_value(
                _kb(target=target), label, f"0.5 {unit}", param=param
            ) == f"0.5 {unit}"

        param["__parameter_contract"]["error_value"] = ""
        assert _resolve_range_probe_value(_kb(target=target), label, "", param=param) == ""


def test_relative_frequency_range_does_not_fall_back_to_frequency_when_metric_missing():
    kb = _kb(
        target="reference_oscillator", subtype="relative_frequency_deviation",
        source={"measure_range_text": "相对频率偏差：±(1×10^-5～1×10^-10)"},
    )
    param = {"__parameter_contract": {
        "semantic_subtype": "relative_frequency_deviation", "condition_value": "10 MHz",
        "measure_value": "10 MHz", "error_value": "",
    }}
    assert _resolve_range_probe_value(kb, "10 MHz", "", param=param) == ""


def test_oscilloscope_condition_axis_is_range_only_and_u_uses_standard_value():
    """GJB 7691 range uses V/div; Urel/formula U uses the measured standard value."""

    param = {
        "__parameter_contract": {
            "semantic_subtype": "oscilloscope_vertical_scale",
            "condition_value": "2 mV/div",
        }
    }
    kb = _kb(
        target="power_accuracy",
        subtype="oscilloscope_vertical_scale",
        unit_family="voltage_power",
        result_quantity="voltage_amplitude",
    )

    assert _resolve_range_probe_value(
        kb,
        "11.93 mV",
        "-0.07 mV",
        param=param,
    ) == "2 mV/div"
    assert _resolve_uncertainty_probe_value(
        param,
        "11.93 mV",
        "0.06 mV",
        selected_kb=kb,
    ) == "11.93 mV"


def test_oscilloscope_delta_time_urel_uses_indicated_time_not_timebase_scale():
    param = {
        "__parameter_contract": {
            "semantic_target": "period_accuracy",
            "semantic_subtype": "oscilloscope_timebase_scale",
            "condition_value": "100 ns/div",
            "measure_value": "800 ns",
        }
    }
    kb = _kb(
        target="period_accuracy",
        subtype="oscilloscope_timebase_scale",
        unit_family="time",
        result_quantity="time",
    )

    assert _resolve_range_probe_value(
        kb,
        "800 ns",
        "0 ns",
        param=param,
    ) == "100 ns/div"
    assert _resolve_uncertainty_probe_value(
        param,
        "800 ns",
        "0 ns",
        selected_kb=kb,
    ) == "800 ns"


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
