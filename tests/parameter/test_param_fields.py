"""param_fields 字段提取层抽取后的行为/烟雾测试。

worktree 无样本数据，这些合成用例的首要目的是逐一执行每个提取器，
捕获因遗漏导入导致的 NameError；同时锁定若干确定性返回值。
"""

from langchain_app.checks.parameter.parsing.param_fields import (
    _build_measure_context_from_detail,
    _extract_param_condition_text,
    _extract_param_measure_value,
    _header_looks_like_condition_axis,
    _value_looks_like_condition_axis,
    _point_value_can_serve_as_measure,
    _extract_param_reference_value,
    _extract_frequency_token_from_text,
    _extract_param_error_value,
    _extract_param_point_value,
    _looks_like_condition_frequency_value,
    _format_delta_value,
    _derive_power_error_from_point_and_reference,
    _extract_param_limit_value,
    _extract_param_cert_u,
)


SENSITIVITY_PARAM = {
    "项目名称": "触发灵敏度 trigger sensitivity",
    "数据明细": {
        "频率 Frequency": "100 MHz",
        "灵敏度 Sensitivity": "-20 dBm",
        "标准值 Reference": "9 dBm",
        "允许范围 Limit": "≤-15 dBm",
        "U(k=2)": "0.2 dB",
        "通道 Channel": "CH1",
    },
}

RO_PARAM = {
    "项目名称": "相对频率偏差 relative frequency deviation",
    "数据明细": {"内晶振输出频率": "10 MHz", "标准值": "10 MHz"},
}

POWER_PARAM = {
    "项目名称": "功率 power",
    "数据明细": {"点位 Point": "5 dBm", "标准值 Reference": "7 dBm"},
}


def test_all_extractors_run_without_nameerror():
    for param in (SENSITIVITY_PARAM, RO_PARAM, POWER_PARAM):
        assert isinstance(_extract_param_condition_text(param), str)
        assert isinstance(_extract_param_measure_value(param), str)
        assert isinstance(_extract_param_reference_value(param), str)
        assert isinstance(_extract_param_error_value(param), str)
        assert isinstance(_extract_param_point_value(param), str)
        assert isinstance(_extract_param_limit_value(param), str)
        assert isinstance(_extract_param_cert_u(param), str)
        assert isinstance(_build_measure_context_from_detail(param.get("数据明细", {}), param["项目名称"]), str)


def test_nominal_standard_error_table_preserves_the_error_operands():
    param = {
        "项目名称": "连续脉冲周期",
        "__parameter_contract": {
            "row_shape": "nominal_reference_error_u",
            "nominal_value": "10.00000000 μs",
            "reference_value": "10.000007 μs",
            "error_value": "0.007 ns",
        },
    }

    assert _extract_param_reference_value(param) == "10.00000000 μs"
    assert _extract_param_measure_value(param) == "10.000007 μs"


def test_extract_limit_and_cert_u_values():
    assert _extract_param_limit_value(SENSITIVITY_PARAM) == "≤-15 dBm"
    assert _extract_param_cert_u(SENSITIVITY_PARAM) == "U=0.2 dB"


def test_extract_point_value_normalizes_channel():
    assert _extract_param_point_value(SENSITIVITY_PARAM) == "CH1"


def test_reference_oscillator_measure_and_reference_value():
    assert _extract_param_measure_value(RO_PARAM) == "10 MHz"
    assert _extract_param_reference_value(RO_PARAM) == "10 MHz"


def test_derive_power_error_from_point_and_reference():
    assert _derive_power_error_from_point_and_reference(POWER_PARAM) == "2 dB"
    assert _derive_power_error_from_point_and_reference(RO_PARAM) == ""


def test_small_predicates_and_formatters():
    assert _header_looks_like_condition_axis("Frequency") is True
    assert _header_looks_like_condition_axis("误差") is False
    assert _value_looks_like_condition_axis("10 Hz ~ 1 MHz") is True
    assert _value_looks_like_condition_axis("5 dBm") is False
    assert _looks_like_condition_frequency_value("100 MHz") is True
    assert _looks_like_condition_frequency_value("-90 dBc/Hz") is False
    assert _extract_frequency_token_from_text("载波 10 MHz") == "10 MHz"
    assert _extract_frequency_token_from_text("100 Hz") == ""
    assert _format_delta_value(0.0, "dB") == "0 dB"
    assert _point_value_can_serve_as_measure({}, "12.5 dBm") is True
    assert _point_value_can_serve_as_measure({}, "CH1") is False
