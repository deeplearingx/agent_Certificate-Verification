"""semantic-auditor 结构化触发策略测试（trigger_policy）。"""

from types import SimpleNamespace

from langchain_app.checks.parameter.llm_assist.trigger_policy import (
    SignalContext,
    detect_signals,
    evaluate_auditor_trigger,
    REPLAYABLE_SIGNALS,
)


def _sel(*, relation="", rationale="", semantic_target="frequency_accuracy", unit_family="frequency", notes=()):
    audit = SimpleNamespace(selected_target_relation=relation, rationale=rationale)
    cert_point = SimpleNamespace(semantic_target=semantic_target, unit_family=unit_family, normalization_notes=notes)
    return SimpleNamespace(audit=audit, cert_point=cert_point)


def _ctx(selection_result, *, parser_meta=None, selected_kb=None, range_result=None, error_result=None, u_result=None):
    return SignalContext(
        selection_result=selection_result,
        parser_meta=parser_meta or {"section_rule": "frequency_accuracy"},
        selected_kb=selected_kb, range_result=range_result, error_result=error_result, u_result=u_result,
    )


def test_no_signal_when_clean():
    assert detect_signals(_ctx(_sel())) == ()


def test_fallback_cross_target_signal():
    sigs = detect_signals(_ctx(_sel(relation="fallback_cross_target")))
    assert [s.name for s in sigs] == ["fallback_cross_target"]
    assert sigs[0].replayable is True and sigs[0].detail


def test_candidate_target_mismatch_signal():
    kb = SimpleNamespace(capability_target="power_accuracy")
    sigs = detect_signals(_ctx(_sel(semantic_target="frequency_accuracy"), selected_kb=kb))
    assert "candidate_target_mismatch" in [s.name for s in sigs]


def test_unknown_unit_family_signal():
    sigs = detect_signals(_ctx(_sel(unit_family="unknown")))
    assert "unknown_unit_family" in [s.name for s in sigs]


def test_uncertainty_only_incompatibility_is_non_replayable():
    sigs = detect_signals(_ctx(
        _sel(),
        range_result={"status": "PASS"}, error_result={"status": "PASS"}, u_result={"status": "REVIEW"},
    ))
    s = next(s for s in sigs if s.name == "uncertainty_only_incompatibility")
    assert s.replayable is False
    assert "uncertainty_only_incompatibility" not in REPLAYABLE_SIGNALS


def test_trigger_off_mode():
    d = evaluate_auditor_trigger(_ctx(_sel(relation="fallback_cross_target")), auditor_mode="off")
    assert d.should_trigger is False and d.gate_reason == "auditor mode off"


def test_trigger_requires_min_signals():
    # 单个可重放信号，min_signals=2 → 不触发，但信号已记录
    d = evaluate_auditor_trigger(_ctx(_sel(relation="fallback_cross_target")), auditor_mode="shadow", min_signals=2)
    assert d.should_trigger is False
    assert d.replayable_count == 1 and "fallback_cross_target" in d.signal_names


def test_trigger_fires_with_two_replayable():
    kb = SimpleNamespace(capability_target="power_accuracy")
    ctx = _ctx(
        _sel(relation="fallback_cross_target", semantic_target="frequency_accuracy"),
        parser_meta={"section_rule": "power_accuracy"},  # → semantic_section_conflict
        selected_kb=kb,  # → candidate_target_mismatch
    )
    d = evaluate_auditor_trigger(ctx, auditor_mode="shadow", min_signals=2)
    assert d.should_trigger is True
    assert d.replayable_count >= 2


def test_trigger_blocked_by_source_anomaly():
    d = evaluate_auditor_trigger(
        _ctx(_sel(relation="fallback_cross_target")),
        auditor_mode="shadow", min_signals=1, source_anomaly={"detected": True},
    )
    assert d.should_trigger is False and d.gate_reason == "no replayable signal"


def test_trigger_blocked_when_target_unknown():
    d = evaluate_auditor_trigger(_ctx(_sel(semantic_target="unknown")), auditor_mode="shadow")
    assert d.should_trigger is False and d.gate_reason == "semantic target unknown"
