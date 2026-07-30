"""函数发生器（scope_function 族 function_generator profile）参数核验解耦测试。

验证三件事：
  1) 复用：方波上升时间复用既有 rise_time 单边限判定；
  2) 新增：过冲 overshoot 单边上限判定（支持裸 < 运算符）；
  3) 隔离：function_generator 白名单含 rise_time/overshoot 但不含示波器专属
     frequency_bandwidth；判定逻辑按 capability_target 门控，互不串扰。
均为合成测试，不依赖 chromadb / 真实数据。
"""

from types import SimpleNamespace

import pytest

from langchain_app.checks.parameter.rule_sets.scope_function_rules import (
    one_sided_mode,
    verify_oscilloscope_one_sided,
)
from langchain_app.checks.parameter.rule_sets.semantic_rules import (
    RangeEvalContext,
    evaluate_range,
)
from langchain_app.checks.parameter.profiles.registry import PROFILE_REGISTRY
from langchain_app.checks.parameter.rule_sets.router import _FAMILY_BUILDERS
from langchain_app.checks.parameter.knowledge.semantic import (
    infer_kb_capability,
    infer_param_semantics,
)


def _kb(target):
    return SimpleNamespace(capability_target=target, source={}, measured="")


def _ctx(**kw):
    base = dict(
        param={}, selected_kb=_kb("overshoot"), selected_candidate=None,
        range_probe_value="", reference_val="", measure_val="", error_val="",
        kb_measured="", kb_range="", rule_context=None,
    )
    base.update(kw)
    return RangeEvalContext(**base)


def _whitelist(profile_id):
    profile = next(p for p in PROFILE_REGISTRY if p.profile_id == profile_id)
    return set(_FAMILY_BUILDERS[profile.family](profile).semantic_whitelist())


# ---- 运算符识别：新增裸 < / > ----

def test_one_sided_mode_supports_bare_operators():
    assert one_sided_mode("<4") == "upper"
    assert one_sided_mode(">100") == "lower"
    assert one_sided_mode("≤4") == "upper"
    assert one_sided_mode("±2") == ""  # 对称限仍非单边


# ---- 过冲 overshoot 单边上限判定 ----

def test_overshoot_pass_with_bare_less_than():
    r = verify_oscilloscope_one_sided("2.4 %", "<4")
    assert r["status"] == "PASS"


def test_overshoot_fail_over_upper_bound():
    r = verify_oscilloscope_one_sided("5 %", "<4")
    assert r["status"] == "FAIL"


# ---- 派发层：函数发生器目标命中各自 handler ----

def test_dispatch_overshoot_pass():
    amb, rr = evaluate_range(_ctx(selected_kb=_kb("overshoot"), measure_val="2.4 %", kb_range="<4"))
    assert rr["status"] == "PASS"


def test_dispatch_function_gen_rise_time_reuses_handler():
    # 方波上升时间复用既有 rise_time：2.6 ns ≤4 → PASS
    amb, rr = evaluate_range(_ctx(selected_kb=_kb("rise_time"), measure_val="2.6 ns", kb_range="≤4"))
    assert rr["status"] == "PASS"


def test_dispatch_overshoot_symmetric_spec_falls_back():
    # 命中 overshoot 但给对称限 → 交回通用引擎（这里给可判定的范围，通用判 PASS）
    amb, rr = evaluate_range(_ctx(
        selected_kb=_kb("overshoot"), range_probe_value="2", measure_val="2", kb_range="0~4",
    ))
    assert rr["status"] == "PASS"


# ---- 解耦/隔离：profile 白名单边界 ----

def test_function_generator_whitelist_has_rise_time_and_overshoot():
    wl = _whitelist("scope_function.function_generator")
    assert {"rise_time", "overshoot", "amplitude_flatness", "duty_cycle"} <= wl
    assert {"frequency_accuracy", "period_accuracy", "power_accuracy"} <= wl


def test_function_generator_excludes_scope_only_bandwidth():
    # 频带宽度是示波器专属，不应泄漏进函数发生器白名单
    assert "frequency_bandwidth" not in _whitelist("scope_function.function_generator")
    assert "frequency_bandwidth" in _whitelist("scope_function.oscilloscope")


def test_function_generator_excludes_other_family_targets():
    wl = _whitelist("scope_function.function_generator")
    # 时频族/灵敏度等其它族语义目标不在函数发生器白名单内
    assert "input_sensitivity" not in wl
    assert "reference_oscillator" not in wl
    rf_whitelist = _whitelist("rf_microwave.signal_source")
    assert "amplitude_flatness" not in rf_whitelist
    assert "duty_cycle" not in rf_whitelist


# ---- 端到端识别路由：JJG 840 函数发生器真实章节标题 ----
# 早期 scope 样板的测试绕过了识别层，使 "上升时间→period_range" 的串台 bug 未被发现；
# 这里直接断言识别路由，守护回归。

@pytest.mark.parametrize(
    "title, expected",
    [
        ("方波上升时间(Square Wave Rise Time)", "rise_time"),
        ("上升时间(Rise Time)", "rise_time"),
        ("过冲(Overshoot)", "overshoot"),
        ("幅度平坦度(Amplitude Flatness)", "amplitude_flatness"),
        ("脉冲波占空比(Pulse Wave Duty Cycle)", "duty_cycle"),
        ("输出频率(Output Frequency)", "frequency_accuracy"),
        ("正弦波输出幅度(Sine Wave Amplitude)", "power_accuracy"),
        ("频带宽度(Frequency Bandwidth)", "frequency_bandwidth"),
    ],
)
def test_recognition_routes_function_generator_titles(title, expected):
    sem = infer_param_semantics(title, "标准值 2.6 ns 允许范围 ≤4")
    assert sem.semantic_target == expected


@pytest.mark.parametrize(
    "measured, expected",
    [
        ("幅度", "power_accuracy"),
        ("幅度平坦度", "amplitude_flatness"),
        ("前后过渡时间", "rise_time"),
        ("过冲", "overshoot"),
        ("脉冲占空比", "duty_cycle"),
    ],
)
def test_cnas_measured_names_route_to_exact_function_generator_targets(measured, expected):
    capability = infer_kb_capability(
        {
            "file_code": "JJG 840",
            "仪器名称": "*函数信号发生器",
            "measured": measured,
            "measure_range_text": "1 %～99 %" if "占空比" in measured else "1 ns～1 s",
            "u_text": "Urel=0.1 %",
        }
    )

    assert capability.capability_target == expected


def test_plain_cnas_amplitude_requires_function_generator_context():
    capability = infer_kb_capability(
        {
            "file_code": "JJF 9999",
            "仪器名称": "调制度测量仪",
            "measured": "幅度",
            "measure_range_text": "1 %～100 %",
            "u_text": "Urel=1 %",
        }
    )

    assert capability.semantic_subtype != "voltage_amplitude"
    assert capability.primary_quantity != "voltage_amplitude"


@pytest.mark.parametrize("measured", ["幅度平坦度", "直流偏置"])
def test_function_generator_amplitude_alias_does_not_capture_neighbor_quantities(measured):
    capability = infer_kb_capability(
        {
            "file_code": "JJG 840",
            "仪器名称": "*函数信号发生器",
            "measured": measured,
            "measure_range_text": "10mV～100mV",
            "u_text": "Urel=0.1 %",
        }
    )

    assert capability.semantic_subtype != "voltage_amplitude"
    assert capability.primary_quantity != "voltage_amplitude"
