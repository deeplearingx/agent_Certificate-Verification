"""input_sensitivity_rules 抽取后的行为锁定测试（纯函数，无需样本数据）。"""

from types import SimpleNamespace

from langchain_app.checks.parameter.rule_sets.input_sensitivity_rules import (
    _is_input_sensitivity_match_item,
    _looks_like_garbled_text,
    _is_input_sensitivity_check_param_name,
    _should_auto_pass_input_sensitivity_row,
    _should_fail_input_sensitivity_row_for_garble,
    _resolve_input_sensitivity_business_override,
    _convert_sensitivity_token_for_range,
    _verify_input_sensitivity_composite_range,
)


def test_looks_like_garbled_text():
    assert _looks_like_garbled_text("") is True
    assert _looks_like_garbled_text("锝鍔") is True          # mojibake
    assert _looks_like_garbled_text("□ ?") is True           # 多个怪字符
    assert _looks_like_garbled_text("-22.1 dBm") is False     # 正常文本


def test_is_input_sensitivity_check_param_name():
    assert _is_input_sensitivity_check_param_name("Trigger Sensitivity") is True
    assert _is_input_sensitivity_check_param_name("输入灵敏度") is True
    assert _is_input_sensitivity_check_param_name("Power accuracy") is False
    assert _is_input_sensitivity_check_param_name("") is False


def test_is_input_sensitivity_match_item():
    assert _is_input_sensitivity_match_item("input_sensitivity") is True
    # 注意：本函数关键词表含「输入灵敏度」「trigger sensitivity」，但不含「触发灵敏度」
    assert _is_input_sensitivity_match_item("输入灵敏度", "") is True
    assert _is_input_sensitivity_match_item("trigger sensitivity") is True
    assert _is_input_sensitivity_match_item("frequency_accuracy") is False


def test_auto_pass_and_fail_garble_predicates():
    # 正常测量值 -> 自动 PASS、不因乱码 FAIL
    assert _should_auto_pass_input_sensitivity_row("Trigger Sensitivity", "-22.1 dBm") is True
    assert _should_fail_input_sensitivity_row_for_garble("Trigger Sensitivity", "-22.1 dBm") is False
    # 乱码 -> FAIL、不自动 PASS
    assert _should_auto_pass_input_sensitivity_row("Trigger Sensitivity", "锝鍔") is False
    assert _should_fail_input_sensitivity_row_for_garble("Trigger Sensitivity", "锝鍔") is True
    # 空测量值 -> 视为缺失，按乱码 FAIL
    assert _should_fail_input_sensitivity_row_for_garble("Trigger Sensitivity", "") is True
    # 非灵敏度参数 -> 两个谓词都不介入
    assert _should_auto_pass_input_sensitivity_row("Power accuracy", "-22.1 dBm") is False
    assert _should_fail_input_sensitivity_row_for_garble("Power accuracy", "锝鍔") is False


def test_business_override_pass_fail_and_none():
    sel = SimpleNamespace(cert_point=SimpleNamespace(semantic_target="input_sensitivity"))

    ok = _resolve_input_sensitivity_business_override(
        param_name="Trigger Sensitivity", selection_result=sel,
        measure_val="-22.1 dBm", cert_u="0.2 dB", error_val="", limit_val="",
    )
    assert ok is not None and ok[0] == "PASS"

    bad = _resolve_input_sensitivity_business_override(
        param_name="Trigger Sensitivity", selection_result=sel,
        measure_val="锝鍔", cert_u="", error_val="", limit_val="",
    )
    assert bad is not None and bad[0] == "FAIL"

    # 既非灵敏度语义、又非灵敏度参数名 -> 不介入
    sel_other = SimpleNamespace(cert_point=SimpleNamespace(semantic_target="power_accuracy"))
    none_result = _resolve_input_sensitivity_business_override(
        param_name="Power accuracy", selection_result=sel_other,
        measure_val="10 dBm", cert_u="0.02 dB", error_val="0.1 dB", limit_val="",
    )
    assert none_result is None


def test_convert_sensitivity_token_dbm_to_volts():
    converted, notes = _convert_sensitivity_token_for_range("-15 dBm", "0 V ~ 1 V")
    assert converted.endswith("V")
    assert any("换算" in n for n in notes)


def test_composite_range_unparseable_is_review():
    result = _verify_input_sensitivity_composite_range("", "", "")
    assert result["status"] == "REVIEW"
    assert result["calc_type"] == "range"


def test_composite_input_sensitivity_range_has_no_hidden_margin():
    result = _verify_input_sensitivity_composite_range(
        "100 kHz",
        "1.0001 V",
        "1mV～1V(0.1Hz～100kHz)",
    )

    assert result["status"] == "FAIL"
