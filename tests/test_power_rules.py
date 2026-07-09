"""power_rules 抽取后的行为锁定测试。"""

from langchain_app.checks.parameter.rule_sets.power_rules import (
    _is_power_like_param_name,
    _looks_like_power_value,
)


def test_is_power_like_param_name():
    assert _is_power_like_param_name("Power accuracy") is True
    assert _is_power_like_param_name("输出功率") is True
    assert _is_power_like_param_name("电平准确度") is True
    assert _is_power_like_param_name("频率准确度") is False
    assert _is_power_like_param_name("") is False


def test_looks_like_power_value():
    assert _looks_like_power_value("-22.1 dBm") is True
    assert _looks_like_power_value("3 dB") is True
    assert _looks_like_power_value("10 mW") is True
    assert _looks_like_power_value("1.5 V") is True
    assert _looks_like_power_value("10 MHz") is False
    assert _looks_like_power_value("") is False
