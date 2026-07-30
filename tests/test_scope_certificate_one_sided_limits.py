from types import SimpleNamespace

import pytest

from langchain_app.checks.parameter.judgment.evaluation import (
    _certificate_one_sided_limit_result,
    _evaluate_selected_kb_results,
    _resolve_selected_kb_status,
)
from langchain_app.checks.parameter.reporting.report_render import (
    _summarize_error_check,
)
from langchain_app.checks.parameter.rule_sets.router import (
    resolve_parameter_rule_context,
)


def _selection_result(target):
    return SimpleNamespace(
        cert_point=SimpleNamespace(
            semantic_target=target,
            semantic_subtype="",
        ),
        audit=SimpleNamespace(
            selected_target_relation="exact",
            used_fallback_candidate_target=False,
        ),
    )


def _selected_kb(target):
    if target == "rise_time":
        measured = "前后过渡时间"
        measure_range_text = "1 ns～1 s"
        uncertainty = {"type": "Urel", "value_display": "Urel=2.6%"}
    else:
        measured = "过冲"
        measure_range_text = "0～20%"
        uncertainty = {"type": "U", "value_display": "U=0.5%"}
    return SimpleNamespace(
        capability_target=target,
        semantic_subtype="",
        measured=measured,
        source={
            "file_code": "JJG 840",
            "measured": measured,
            "measure_range_text": measure_range_text,
            "uncertainty": uncertainty,
        },
    )


def _evaluate(target, measure_value, limit_value, cert_u):
    selected_kb = _selected_kb(target)
    param = {
        "param_name": "方波上升时间" if target == "rise_time" else "过冲",
        "__normalized_fields": {
            "measure_value": measure_value,
            "reference_value": measure_value,
            "limit_value": limit_value,
            "cert_u": cert_u,
        },
        "__parameter_contract": {
            "semantic_target": target,
            "measure_value": measure_value,
            "reference_value": measure_value,
            "limit_value": limit_value,
            "cert_u": cert_u,
        },
    }
    rule_context = resolve_parameter_rule_context(
        instrument_name="函数信号发生器",
        criterion="JJG 840",
    )
    evaluation = _evaluate_selected_kb_results(
        selection_result=_selection_result(target),
        selected_candidate=selected_kb,
        selected_kb=selected_kb,
        param=param,
        measure_val=measure_value,
        reference_val=measure_value,
        error_val="",
        cert_u=cert_u,
        rule_context=rule_context,
    )
    status = _resolve_selected_kb_status(
        evaluation["range_result"],
        evaluation["error_result"],
        evaluation["u_result"],
        evaluation["source_anomaly"],
        evaluation["semantic_ambiguity"],
    )
    return evaluation, status


@pytest.mark.parametrize(
    ("target", "measure_value", "limit_value", "cert_u"),
    [
        ("rise_time", "2.6 ns", "≤4 ns", "0.1 ns"),
        ("rise_time", "2.8 ns", "≤4 ns", "0.1 ns"),
        ("overshoot", "2.4 %", "<4 %", "0.5 %"),
        ("overshoot", "1.6 %", "<4 %", "0.5 %"),
    ],
)
def test_real_certificate_one_sided_points_pass(
    target,
    measure_value,
    limit_value,
    cert_u,
):
    evaluation, status = _evaluate(
        target,
        measure_value,
        limit_value,
        cert_u,
    )

    assert evaluation["range_result"]["status"] == "PASS"
    assert evaluation["error_result"]["status"] == "PASS"
    assert (
        evaluation["error_result"]["comparison_mode"]
        == "certificate_one_sided_acceptance"
    )
    assert evaluation["error_result"]["error_value"] == measure_value
    assert evaluation["error_result"]["limit_value"] == limit_value
    assert "Skip" not in evaluation["error_result"]["reason"]
    assert status == "PASS"


@pytest.mark.parametrize(
    ("target", "measure_value", "limit_value", "cert_u"),
    [
        # Both points remain inside the CNAS range and satisfy the CMC
        # requirement; only the certificate one-sided acceptance limit fails.
        ("rise_time", "5 ns", "≤4 ns", "0.2 ns"),
        ("overshoot", "5 %", "<4 %", "0.5 %"),
    ],
)
def test_certificate_one_sided_failure_is_not_hidden_by_kb_range_pass(
    target,
    measure_value,
    limit_value,
    cert_u,
):
    evaluation, status = _evaluate(
        target,
        measure_value,
        limit_value,
        cert_u,
    )

    assert evaluation["range_result"]["status"] == "PASS"
    assert evaluation["u_result"]["status"] == "PASS"
    assert evaluation["error_result"]["status"] == "FAIL"
    assert status == "FAIL"


def test_report_explains_certificate_one_sided_check_instead_of_error_skip():
    evaluation, _ = _evaluate("rise_time", "2.6 ns", "≤4 ns", "0.1 ns")

    summary = _summarize_error_check(evaluation["error_result"])

    assert summary == "证书单边验收比较PASS（证书测量值: 2.6 ns；证书验收限: ≤4 ns）"


def test_missing_error_and_missing_limit_are_not_applicable_for_rise_time():
    evaluation, status = _evaluate("rise_time", "9.0 ns", "", "0.3 ns")

    assert evaluation["range_result"]["status"] == "PASS"
    assert evaluation["error_result"]["status"] == "PASS"
    assert (
        evaluation["error_result"]["comparison_mode"]
        == "not_applicable_missing_error"
    )
    assert evaluation["u_result"]["status"] == "PASS"
    assert status == "PASS"
    assert _summarize_error_check(evaluation["error_result"]) == (
        "误差比较不适用（证书未提供error_value，本项跳过）"
    )


def test_explicit_lower_bound_is_compared_without_instrument_assumptions():
    evaluation, status = _evaluate("rise_time", "2.6 ns", "≥4 ns", "0.1 ns")

    assert evaluation["range_result"]["status"] == "PASS"
    assert evaluation["error_result"]["status"] == "FAIL"
    assert status == "FAIL"


def test_certificate_one_sided_adapter_is_not_scoped_to_instrument_family():
    generic_context = resolve_parameter_rule_context(
        instrument_name="未识别仪器",
        criterion="未知依据",
    )

    result = _certificate_one_sided_limit_result(
        measure_value="5 ns",
        limit_value="≤4 ns",
    )

    assert generic_context.rule_set.family == "generic"
    assert result is not None
    assert result["status"] == "FAIL"
