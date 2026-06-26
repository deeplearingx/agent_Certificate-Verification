"""reference_oscillator_rules 抽取后的行为锁定测试（纯函数，无需样本数据）。"""

from types import SimpleNamespace

from langchain_app.checks.parameter.rule_sets.reference_oscillator_rules import (
    _is_reference_oscillator_param_name,
    _is_plausible_reference_oscillator_frequency,
    _is_reference_frequency_param,
    _extract_reference_oscillator_frequency_value,
    _evaluate_reference_oscillator_probe_ambiguity,
    _maybe_override_reference_oscillator_range_result,
    _is_carrier_frequency_error_capability,
)


def _kb(target, source=None, measured=""):
    return SimpleNamespace(capability_target=target, source=source or {}, measured=measured)


def test_is_plausible_reference_oscillator_frequency():
    assert _is_plausible_reference_oscillator_frequency("10 MHz") is True
    assert _is_plausible_reference_oscillator_frequency("1 Hz") is False
    assert _is_plausible_reference_oscillator_frequency("") is False


def test_is_reference_oscillator_param_name():
    assert _is_reference_oscillator_param_name("内晶振输出频率") is True
    assert _is_reference_oscillator_param_name("Reference oscillator") is True
    assert _is_reference_oscillator_param_name("Power accuracy") is False


def test_is_reference_frequency_param():
    assert _is_reference_frequency_param("Relative Frequency Deviation", "", "") is True
    assert _is_reference_frequency_param("功率准确度", "10 dBm", "") is False


def test_is_carrier_frequency_error_capability():
    kb = _kb("frequency_accuracy", {"measure_range_text": "载波频率偏差 10 MHz"})
    assert _is_carrier_frequency_error_capability(kb) is True
    # 语义目标不是 frequency_accuracy → False
    assert _is_carrier_frequency_error_capability(_kb("reference_oscillator")) is False
    assert _is_carrier_frequency_error_capability(None) is False


def test_extract_reference_oscillator_frequency_value():
    src = {"内晶振输出频率": "10 MHz", "通道": "CH1"}
    assert _extract_reference_oscillator_frequency_value(src) == "10 MHz"
    # 仅点位值不作为频率
    assert _extract_reference_oscillator_frequency_value({"通道": "CH1"}) == ""


def test_probe_ambiguity_detection():
    rng = "10 Hz ~ 1 MHz"
    kb = _kb("reference_oscillator", {"measure_range_text": rng})

    # 非 RO 语义目标 → 不检测
    assert _evaluate_reference_oscillator_probe_ambiguity(
        param={}, selected_kb=_kb("frequency_accuracy", {"measure_range_text": rng}),
        selected_candidate=None, range_probe_value=rng, reference_val="", measure_val="",
    )["detected"] is False

    # RO + 范围回落到 KB 适用点 + 无合理 MHz/GHz 探针 → 检测到歧义
    amb = _evaluate_reference_oscillator_probe_ambiguity(
        param={}, selected_kb=kb, selected_candidate=None,
        range_probe_value=rng, reference_val="", measure_val="100 Hz",
    )
    assert amb["detected"] is True

    # RO 但证书有合理 10 MHz 探针 → 不再歧义
    amb2 = _evaluate_reference_oscillator_probe_ambiguity(
        param={}, selected_kb=kb, selected_candidate=None,
        range_probe_value=rng, reference_val="", measure_val="10 MHz",
    )
    assert amb2["detected"] is False


def test_maybe_override_range_result_to_review():
    rng = "10 Hz ~ 1 MHz"
    kb = _kb("reference_oscillator", {"measure_range_text": rng})
    passed = {"status": "PASS", "reason": "ok", "calc_type": "range"}

    # 歧义检测到 + 原 PASS + 存在低频显示探针 → 改写为 REVIEW
    overridden = _maybe_override_reference_oscillator_range_result(
        param={}, selected_kb=kb, selected_candidate=None, range_probe_value=rng,
        range_result=passed, semantic_ambiguity={"detected": True},
        reference_val="", measure_val="100 Hz",
    )
    assert overridden["status"] == "REVIEW"

    # 非 RO → 原样返回
    same = _maybe_override_reference_oscillator_range_result(
        param={}, selected_kb=_kb("frequency_accuracy"), selected_candidate=None,
        range_probe_value=rng, range_result=passed, semantic_ambiguity={"detected": True},
        reference_val="", measure_val="100 Hz",
    )
    assert same is passed
