"""evaluate_range 派发等价性测试：三类分支结果与原内联逻辑一致。"""

from types import SimpleNamespace

from langchain_app.checks.parameter.rule_sets.semantic_rules import (
    RangeEvalContext,
    evaluate_range,
)


def _kb(target, source=None, measured=""):
    return SimpleNamespace(capability_target=target, source=source or {}, measured=measured)


def _ctx(**kw):
    base = dict(
        param={}, selected_kb=_kb("frequency_accuracy"), selected_candidate=None,
        range_probe_value="", reference_val="", measure_val="", error_val="",
        kb_measured="", kb_range="N/A", rule_context=None,
    )
    base.update(kw)
    return RangeEvalContext(**base)


def test_generic_branch_uses_verify_range_logic_pass():
    # 普通频率：测量点在 KB 范围内 → PASS（走通用 verify_range_logic）
    amb, rr = evaluate_range(_ctx(range_probe_value="5", kb_range="0~10"))
    assert amb == {"detected": False, "reason": ""}
    assert rr["status"] == "PASS"


def test_generic_branch_fail_when_out_of_range():
    amb, rr = evaluate_range(_ctx(range_probe_value="50", kb_range="0~10"))
    assert rr["status"] == "FAIL"


def test_input_sensitivity_strategy_branch():
    # KB 命中项含 sensitivity → 复合范围策略；无法解析 → REVIEW
    amb, rr = evaluate_range(_ctx(
        kb_measured="Trigger Sensitivity", kb_range="", measure_val="", error_val="",
    ))
    assert rr["calc_type"] == "range"
    assert rr["status"] == "REVIEW"


def test_modulation_quality_range_is_capability_coverage_not_certificate_limit():
    _, in_scope = evaluate_range(_ctx(
        selected_kb=_kb("modulation_quality"),
        range_probe_value="10.18 %",
        kb_range="2 %～20 %",
    ))
    _, below_scope = evaluate_range(_ctx(
        selected_kb=_kb("modulation_quality"),
        range_probe_value="1.35 %",
        kb_range="2 %～20 %",
    ))

    assert in_scope["status"] == "PASS"
    assert in_scope["calc_type"] == "capability_coverage"
    assert below_scope["status"] == "REVIEW"
    assert below_scope["calc_type"] == "capability_coverage_gap"


def test_capability_scope_treats_na_limit_as_missing_certificate_limit():
    # “允许误差=N/A”是缺失占位符，不得跳过 KB 能力覆盖判定。
    _, result = evaluate_range(_ctx(
        param={
            "__parameter_contract": {"limit_value": "N/A"},
            "__normalized_fields": {"limit_value": "N/A"},
        },
        selected_kb=_kb("modulation_quality"),
        range_probe_value="1.35 %",
        kb_range="2 %～20 %",
    ))

    assert result["status"] == "REVIEW"
    assert result["calc_type"] == "capability_coverage_gap"


def test_dynamic_range_outside_kb_scope_is_coverage_gap_not_fail():
    _, result = evaluate_range(_ctx(
        selected_kb=_kb("dynamic_range"),
        range_probe_value="120000 m/s",
        kb_range="0～36000 m/s",
    ))

    assert result["status"] == "REVIEW"
    assert result["calc_type"] == "capability_coverage_gap"


def test_reference_oscillator_override_to_review():
    rng = "10 Hz ~ 1 MHz"
    kb = _kb("reference_oscillator", {"measure_range_text": rng})
    # RO + 范围回落 KB 适用点 + 仅低频显示探针 → 原 PASS 被改写为 REVIEW
    amb, rr = evaluate_range(_ctx(
        selected_kb=kb, range_probe_value=rng, kb_range=rng, measure_val="100 Hz",
    ))
    assert amb["detected"] is True
    assert rr["status"] == "REVIEW"


def test_reference_oscillator_no_override_when_plausible_probe():
    rng = "10 Hz ~ 1 MHz"
    kb = _kb("reference_oscillator", {"measure_range_text": rng})
    # 证书有合理 10 MHz 探针 → 无歧义，范围结论按通用判定（10 MHz 在范围外 → FAIL，不被改写）
    amb, rr = evaluate_range(_ctx(
        selected_kb=kb, range_probe_value=rng, kb_range=rng, measure_val="10 MHz",
    ))
    assert amb["detected"] is False
