from types import SimpleNamespace

import pytest

from langchain_app.checks.parameter.judgment.evaluation import (
    _evaluate_selected_kb_results,
    _resolve_selected_kb_status,
)
from langchain_app.checks.parameter.rule_sets.router import (
    resolve_parameter_rule_context,
)


PROFILE_CASES = (
    ("oscilloscope", "GJB 7691", "scope_function"),
    ("counter", "", "time_frequency"),
    ("射频信号源", "", "rf_microwave"),
    ("unregistered instrument", "unknown criterion", "generic"),
)


def _evaluate(
    *,
    instrument_name: str,
    criterion: str,
    error_value: str,
    limit_value: str,
):
    reference_value = "999 Hz" if error_value == "1 Hz" else "1 kHz"
    contract = {
        "semantic_target": "frequency_accuracy",
        "measure_value": "1 kHz",
        "reference_value": reference_value,
        "error_value": error_value,
        "limit_value": limit_value,
        "cert_u": "Urel=2%",
    }
    param = {
        "param_name": "frequency",
        "__normalized_fields": dict(contract),
        "__parameter_contract": dict(contract),
    }
    selected_kb = SimpleNamespace(
        capability_target="frequency_accuracy",
        semantic_subtype="",
        measured="frequency",
        source={
            "file_code": "TEST",
            "measured": "frequency",
            "measure_range_text": "1 Hz～10 MHz",
            "uncertainty": {"type": "Urel", "value_display": "Urel=1%"},
        },
    )
    selection_result = SimpleNamespace(
        cert_point=SimpleNamespace(
            semantic_target="frequency_accuracy",
            semantic_subtype="",
        ),
        audit=SimpleNamespace(
            selected_target_relation="exact",
            used_fallback_candidate_target=False,
        ),
    )
    rule_context = resolve_parameter_rule_context(
        instrument_name=instrument_name,
        criterion=criterion,
    )
    evaluation = _evaluate_selected_kb_results(
        selection_result=selection_result,
        selected_candidate=selected_kb,
        selected_kb=selected_kb,
        param=param,
        measure_val="1 kHz",
        reference_val=reference_value,
        error_val=error_value,
        cert_u="Urel=2%",
        rule_context=rule_context,
    )
    status = _resolve_selected_kb_status(
        evaluation["range_result"],
        evaluation["error_result"],
        evaluation["u_result"],
        evaluation["source_anomaly"],
        evaluation["semantic_ambiguity"],
    )
    return rule_context.rule_set.family, evaluation, status


@pytest.mark.parametrize(
    ("instrument_name", "criterion", "expected_family"),
    PROFILE_CASES,
)
@pytest.mark.parametrize(
    ("error_value", "expected_mode"),
    (
        ("", "not_applicable_missing_error"),
        ("0 Hz", "not_applicable_zero_error"),
    ),
)
def test_missing_or_zero_error_uses_range_and_uncertainty_for_every_family(
    instrument_name,
    criterion,
    expected_family,
    error_value,
    expected_mode,
):
    family, evaluation, status = _evaluate(
        instrument_name=instrument_name,
        criterion=criterion,
        error_value=error_value,
        limit_value="",
    )

    assert family == expected_family
    assert evaluation["range_result"]["status"] == "PASS"
    assert evaluation["error_result"]["status"] == "PASS"
    assert evaluation["error_result"]["comparison_mode"] == expected_mode
    assert evaluation["u_result"]["status"] == "PASS"
    assert status == "PASS"


@pytest.mark.parametrize(
    ("instrument_name", "criterion", "expected_family"),
    PROFILE_CASES,
)
def test_nonzero_error_with_certificate_limit_compares_all_three_for_every_family(
    instrument_name,
    criterion,
    expected_family,
):
    family, evaluation, status = _evaluate(
        instrument_name=instrument_name,
        criterion=criterion,
        error_value="1 Hz",
        limit_value="±2 Hz",
    )

    assert family == expected_family
    assert evaluation["range_result"]["status"] == "PASS"
    assert evaluation["error_result"]["status"] == "PASS"
    assert evaluation["u_result"]["status"] == "PASS"
    assert status == "PASS"


@pytest.mark.parametrize(
    ("instrument_name", "criterion", "expected_family"),
    PROFILE_CASES,
)
def test_nonzero_error_without_certificate_limit_is_review_for_every_family(
    instrument_name,
    criterion,
    expected_family,
):
    family, evaluation, status = _evaluate(
        instrument_name=instrument_name,
        criterion=criterion,
        error_value="1 Hz",
        limit_value="",
    )

    assert family == expected_family
    assert evaluation["range_result"]["status"] == "PASS"
    assert evaluation["error_result"]["status"] == "REVIEW"
    assert evaluation["u_result"]["status"] == "PASS"
    assert status == "REVIEW"


@pytest.mark.parametrize(
    ("instrument_name", "criterion", "expected_family"),
    PROFILE_CASES,
)
def test_zero_error_remains_not_applicable_even_with_one_sided_limit(
    instrument_name,
    criterion,
    expected_family,
):
    family, evaluation, status = _evaluate(
        instrument_name=instrument_name,
        criterion=criterion,
        error_value="0 Hz",
        limit_value="≤2 Hz",
    )

    assert family == expected_family
    assert evaluation["error_result"]["status"] == "PASS"
    assert (
        evaluation["error_result"]["comparison_mode"]
        == "not_applicable_zero_error"
    )
    assert status == "PASS"
