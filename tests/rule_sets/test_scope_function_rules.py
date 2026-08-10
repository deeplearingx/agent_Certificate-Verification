"""scope_function 专属判定（示波器单边限）样板测试。

覆盖两层：
  1) 纯函数 verify_oscilloscope_one_sided 的 PASS/FAIL/REVIEW 分支；
  2) 经 evaluate_range 派发的端到端：命中示波器专属目标走单边限，未命中走通用。
无需 chromadb / 真实数据。
"""

import json
from pathlib import Path
from types import SimpleNamespace

from langchain_app.checks.parameter.rule_sets.scope_function_rules import (
    one_sided_mode,
    verify_oscilloscope_one_sided,
)
from langchain_app.checks.parameter.rule_sets.semantic_rules import (
    RangeEvalContext,
    evaluate_range,
)


def _kb(target):
    return SimpleNamespace(capability_target=target, source={}, measured="")


def _ctx(**kw):
    base = dict(
        param={}, selected_kb=_kb("frequency_bandwidth"), selected_candidate=None,
        range_probe_value="", reference_val="", measure_val="", error_val="",
        kb_measured="", kb_range="", rule_context=None,
    )
    base.update(kw)
    return RangeEvalContext(**base)


# ---- 纯函数层 ----

def test_one_sided_mode_detection():
    assert one_sided_mode("≥100") == "lower"
    assert one_sided_mode(">=100 MHz") == "lower"
    assert one_sided_mode("≤3.5") == "upper"
    assert one_sided_mode("<=3.5 ns") == "upper"
    assert one_sided_mode("±1.44") == ""  # 对称限不是单边限


def test_bandwidth_lower_bound_pass():
    r = verify_oscilloscope_one_sided("150 MHz", "≥100")
    assert r["status"] == "PASS"


def test_bandwidth_lower_bound_fail():
    r = verify_oscilloscope_one_sided("80 MHz", "≥100")
    assert r["status"] == "FAIL"


def test_rise_time_upper_bound_pass():
    r = verify_oscilloscope_one_sided("2.33 ns", "≤3.5")
    assert r["status"] == "PASS"


def test_rise_time_upper_bound_fail():
    r = verify_oscilloscope_one_sided("4.0 ns", "≤3.5")
    assert r["status"] == "FAIL"


def test_non_one_sided_returns_review():
    r = verify_oscilloscope_one_sided("150 MHz", "±10")
    assert r["status"] == "REVIEW"
    assert "非单边限" in r["reason"]


# ---- 派发层 ----

def test_dispatch_bandwidth_pass():
    amb, rr = evaluate_range(_ctx(
        selected_kb=_kb("frequency_bandwidth"), measure_val="150 MHz", kb_range="≥100",
    ))
    assert rr["status"] == "PASS"


def test_dispatch_rise_time_fail():
    amb, rr = evaluate_range(_ctx(
        param={"__parameter_contract": {"limit_value": "≤3.5 ns"}},
        selected_kb=_kb("rise_time"), measure_val="4.0 ns", kb_range="≤3.5",
    ))
    assert rr["status"] == "FAIL"


def test_dispatch_non_scope_target_falls_back_to_generic():
    # 非示波器专属目标 → scope handler 返回 None → 走通用 verify_range_logic
    amb, rr = evaluate_range(_ctx(
        selected_kb=_kb("frequency_accuracy"), range_probe_value="5", kb_range="0~10",
    ))
    assert rr["status"] == "PASS"


def test_dispatch_scope_target_but_symmetric_spec_falls_back():
    # 命中示波器目标但规格是对称限（非单边）→ handler 交回通用判定
    amb, rr = evaluate_range(_ctx(
        selected_kb=_kb("frequency_bandwidth"), range_probe_value="5",
        measure_val="5", kb_range="0~10",
    ))
    assert rr["status"] == "PASS"


def test_scope_function_fixtures_cover_and_execute_all_three_statuses():
    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "fixtures"
        / "parameter"
        / "scope_function"
        / "param_rows.json"
    )
    rows = json.loads(fixture_path.read_text(encoding="utf-8"))
    covered = {"frequency_bandwidth": set(), "rise_time": set(), "overshoot": set()}

    for row in rows:
        expected = row["__expected"]
        target = expected["semantic_target"]
        if target not in covered:
            continue
        fields = row["__normalized_fields"]
        result = verify_oscilloscope_one_sided(
            fields.get("measure_value", ""),
            fields.get("limit_value", ""),
        )
        expected_status = expected["intent"].upper()
        assert result["status"] == expected_status, expected["note"]
        covered[target].add(expected_status)

    assert covered == {
        "frequency_bandwidth": {"PASS", "FAIL", "REVIEW"},
        "rise_time": {"PASS", "FAIL", "REVIEW"},
        "overshoot": {"PASS", "FAIL", "REVIEW"},
    }


def test_scope_function_generic_targets_have_three_state_fixtures():
    fixture_path = Path(__file__).parents[1] / "fixtures" / "parameter" / "scope_function" / "param_rows.json"
    rows = json.loads(fixture_path.read_text(encoding="utf-8"))
    covered = {"amplitude_flatness": set(), "duty_cycle": set()}

    for row in rows:
        expected = row["__expected"]
        target = expected["semantic_target"]
        if target in covered:
            covered[target].add(expected["intent"].upper())

    assert covered == {
        "amplitude_flatness": {"PASS", "FAIL", "REVIEW"},
        "duty_cycle": {"PASS", "FAIL", "REVIEW"},
    }
