import pytest

from langchain_app.checks.parameter.judgment.one_sided import (
    verify_one_sided_limit,
)
from langchain_app.checks.parameter.rule_sets.scope_function_rules import (
    verify_oscilloscope_one_sided,
)


@pytest.mark.parametrize(
    ("measured", "spec", "expected"),
    [
        ("-81.2 dBc/Hz", "<-80.0 dBc/Hz", "PASS"),
        ("-44.2 dB", "≤-35.0 dB", "PASS"),
        ("-75 dB", "≤-80 dB", "FAIL"),
        ("-81.2 dBc/Hz", "<-80.0", "PASS"),
        ("75 dB", "<80 dB", "PASS"),
        ("81.2 dB", "<80 dB", "FAIL"),
    ],
)
def test_generic_one_sided_limit_preserves_negative_sign(
    measured, spec, expected
):
    result = verify_one_sided_limit(measured, spec)

    assert result["status"] == expected


@pytest.mark.parametrize(
    ("measured", "spec", "expected"),
    [
        ("-81.2 dBc/Hz", "<-80.0 dBc/Hz", "PASS"),
        ("-44.2 dB", "≤-35.0 dB", "PASS"),
        ("-75 dB", "≤-80 dB", "FAIL"),
    ],
)
def test_scope_one_sided_limit_preserves_negative_sign(
    measured, spec, expected
):
    result = verify_oscilloscope_one_sided(measured, spec)

    assert result["status"] == expected
