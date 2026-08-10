import json

import pytest

from langchain_app.checks.parameter.judgment.evaluation import (
    _evaluate_reference_measure_error_consistency,
)
from langchain_app.checks.parameter.judgment.one_sided import (
    verify_one_sided_limit,
)
from langchain_app.checks.parameter.judgment.validator import (
    verify_error_logic,
    verify_range_logic,
    verify_uncertainty_logic,
)
from langchain_app.checks.parameter.rule_sets.scope_function_rules import (
    verify_oscilloscope_one_sided,
)


def _payload(raw: str):
    return json.loads(raw)


@pytest.mark.parametrize(
    ("error_value", "expected"),
    (
        ("1.0000 V", "PASS"),
        ("1.0001 V", "FAIL"),
        ("-1.0001 V", "FAIL"),
    ),
)
def test_error_limit_has_zero_hidden_tolerance(error_value, expected):
    result = _payload(verify_error_logic(error_value, "±1.0000 V"))
    assert result["status"] == expected


@pytest.mark.parametrize(
    ("measure_value", "expected"),
    (
        ("100.0000 Hz", "PASS"),
        ("100.0001 Hz", "FAIL"),
    ),
)
def test_continuous_range_has_zero_hidden_tolerance(measure_value, expected):
    result = _payload(verify_range_logic(measure_value, "0 Hz～100 Hz"))
    assert result["status"] == expected


def test_discrete_range_requires_exact_point_match():
    assert _payload(verify_range_logic("100 Hz", "100 Hz, 200 Hz"))["status"] == "PASS"
    assert _payload(verify_range_logic("100.0001 Hz", "100 Hz, 200 Hz"))["status"] == "FAIL"


@pytest.mark.parametrize(
    ("measure_value", "limit_value", "expected"),
    (
        ("4.0000 %", "<4 %", "FAIL"),
        ("3.9999 %", "<4 %", "PASS"),
        ("4.0000 %", "≤4 %", "PASS"),
        ("4.0000 %", ">4 %", "FAIL"),
        ("4.0001 %", ">4 %", "PASS"),
        ("4.0000 %", "≥4 %", "PASS"),
    ),
)
def test_one_sided_limits_preserve_strict_and_inclusive_operators(
    measure_value,
    limit_value,
    expected,
):
    assert verify_one_sided_limit(measure_value, limit_value)["status"] == expected


def test_scope_function_one_sided_adapter_also_preserves_strict_operator():
    assert verify_oscilloscope_one_sided("4.0000 %", "<4 %")["status"] == "FAIL"
    assert verify_oscilloscope_one_sided("4.0000 %", "≤4 %")["status"] == "PASS"


def test_scalar_uncertainty_has_zero_hidden_tolerance():
    assert _payload(verify_uncertainty_logic("10 V", "1.0000 V", "1.0000 V"))["status"] == "PASS"
    assert _payload(verify_uncertainty_logic("10 V", "0.9999 V", "1.0000 V"))["status"] == "FAIL"


@pytest.mark.parametrize(
    ("cert_u", "kb_u", "expected"),
    (
        ("U=1.8 V～2.0 V", "U=1.5 V～1.8 V", "PASS"),
        ("U=1.7999 V～2.0 V", "U=1.5 V～1.8 V", "FAIL"),
        ("U=1.0 V～2.0 V", "U=1.5 V～1.8 V", "FAIL"),
    ),
)
def test_interval_uncertainty_requires_cert_lower_not_below_kb_upper(
    cert_u,
    kb_u,
    expected,
):
    result = _payload(verify_uncertainty_logic("10 V", cert_u, kb_u))
    assert result["comparison_mode"] == "interval_bounds"
    assert result["status"] == expected


def test_source_error_consistency_has_zero_hidden_tolerance():
    exact = _evaluate_reference_measure_error_consistency(
        reference_value="9.0000 V",
        measure_value="9.0000 V",
        error_value="1.0000 V",
        nominal_value="10.0000 V",
    )
    outside = _evaluate_reference_measure_error_consistency(
        reference_value="9.0000 V",
        measure_value="9.0000 V",
        error_value="1.0001 V",
        nominal_value="10.0000 V",
    )

    assert exact["detected"] is False
    assert outside["detected"] is True
    assert outside["tolerance"] == 0.0


@pytest.mark.parametrize(
    ("nominal_value", "reference_value", "error_value"),
    (
        ("2 kHz", "2.000002 kHz", "-0.002 Hz"),
        ("1 kHz", "1.000001 kHz", "-0.001 Hz"),
        ("10.00 Vp-p", "10.076 Vp-p", "-0.076 Vp-p"),
    ),
)
def test_source_error_consistency_uses_exact_decimal_unit_conversion(
    nominal_value,
    reference_value,
    error_value,
):
    result = _evaluate_reference_measure_error_consistency(
        reference_value=reference_value,
        measure_value=reference_value,
        error_value=error_value,
        nominal_value=nominal_value,
    )

    assert result["detected"] is False


def test_source_error_consistency_still_rejects_exact_decimal_mismatch():
    result = _evaluate_reference_measure_error_consistency(
        reference_value="2.000002 kHz",
        measure_value="2.000002 kHz",
        error_value="-0.0021 Hz",
        nominal_value="2 kHz",
    )

    assert result["detected"] is True
    assert result["tolerance"] == 0.0
