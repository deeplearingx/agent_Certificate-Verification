import json

import pytest

from langchain_app.checks.parameter.judgment.validator import (
    verify_error_logic,
    verify_range_logic,
    verify_uncertainty_logic,
)
from langchain_app.checks.parameter.parsing.parser_core import (
    parse_range_limit,
    parse_value_with_unit,
)


def _payload(raw: str) -> dict:
    return json.loads(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1 mm", 1e-3),
        ("1000 um", 1e-3),
        ("1 nm", 1e-9),
        ("1 kΩ", 1e3),
        ("1 mW", 1e-3),
        ("1 nF", 1e-9),
        ("0.03 mHz", 3e-5),
    ],
)
def test_linear_engineering_units_are_normalized_to_base_units(raw, expected):
    value, kind = parse_value_with_unit(raw, keep_sign=True)
    assert value == pytest.approx(expected)
    assert kind == "abs"


def test_decimal_comma_with_unit_is_parsed_as_decimal_fraction():
    value, kind = parse_value_with_unit("2,4 ns", keep_sign=True)
    assert value == pytest.approx(2.4e-9)
    assert kind == "abs"


def test_range_parser_compares_mixed_frequency_units_in_base_units():
    assert parse_range_limit("500 kHz～2 MHz") == pytest.approx((500_000.0, 2_000_000.0))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("10 MHz", 10_000_000.0),
        ("10 mHz", 0.01),
        ("0.1 mHz", 0.0001),
        ("1 uHz", 1e-6),
    ],
)
def test_frequency_prefix_case_is_preserved(raw, expected):
    value, kind = parse_value_with_unit(raw, keep_sign=True)
    assert value == pytest.approx(expected)
    assert kind == "abs"


def test_millihertz_error_and_uncertainty_are_not_treated_as_megahertz():
    error_payload = _payload(verify_error_logic("2 mHz", "±10 mHz", "100 Hz"))
    uncertainty_payload = _payload(
        verify_uncertainty_logic("100 Hz", "0.1 mHz", "Urel=9.2×10⁻⁸")
    )

    assert error_payload["status"] == "PASS"
    assert error_payload["error_value"] == pytest.approx(0.002)
    assert error_payload["limit_value"] == pytest.approx(0.01)
    assert uncertainty_payload["status"] == "PASS"
    assert uncertainty_payload["cert_u"] == pytest.approx(0.0001)


def test_unknown_explicit_unit_is_not_silently_treated_as_multiplier_one():
    value, kind = parse_value_with_unit("12.5 mysteryUnit", keep_sign=True)
    assert value is None
    assert kind == "unknown_unit:mysteryUnit"


def test_range_check_converts_dbm_to_linear_milliwatt_range():
    payload = _payload(verify_range_logic("0 dBm", "0.5 mW～2 mW"))
    assert payload["status"] == "PASS"
    assert payload["normalized_value"] == pytest.approx(1e-3)
    assert payload["normalized_range"] == pytest.approx([0.5e-3, 2e-3])


def test_range_check_converts_dbmv_to_linear_voltage_range():
    payload = _payload(verify_range_logic("0 dBmV", "0.5 mV～2 mV"))
    assert payload["status"] == "PASS"
    assert payload["normalized_value"] == pytest.approx(1e-3)


def test_incompatible_dimensions_are_review_not_pass():
    payload = _payload(verify_range_logic("-20 dBm", "1 mV～1 V"))
    assert payload["status"] == "REVIEW"
    assert payload["reason_type"] == "unit_family_mismatch"


def test_error_with_incompatible_units_is_review():
    payload = _payload(verify_error_logic("1 Hz", "±2 mV", "10 MHz"))
    assert payload["status"] == "REVIEW"
    assert payload["reason_type"] == "unit_family_mismatch"


def test_voltage_amplitude_error_and_relative_cmc_uncertainty_pass():
    range_payload = _payload(
        verify_range_logic("10.076 Vp-p", "100mV～100V")
    )
    error_payload = _payload(
        verify_error_logic("-0.076 Vp-p", "±0.202 Vp-p", "10.076 Vp-p")
    )
    uncertainty_payload = _payload(
        verify_uncertainty_logic("10.076 Vp-p", "0.008 Vp-p", "Urel=0.05%")
    )

    assert range_payload["status"] == "PASS"
    assert error_payload["status"] == "PASS"
    assert uncertainty_payload["status"] == "PASS"
    assert uncertainty_payload["kb_u"] == pytest.approx(0.0005)


def test_unparseable_error_is_review_instead_of_default_pass():
    payload = _payload(verify_error_logic("无法识别", "±2 Hz", "10 MHz"))
    assert payload["status"] == "REVIEW"


def test_unparseable_numeric_range_is_review_instead_of_text_pass():
    payload = _payload(verify_range_logic("1 Hz", "要求约为 10 foo"))
    assert payload["status"] == "REVIEW"


def test_missing_range_value_is_review_but_optional_checks_remain_skipped():
    assert _payload(verify_range_logic("", "1 Hz～10 Hz"))["status"] == "REVIEW"
    assert _payload(verify_error_logic("", "±1 Hz", "10 MHz"))["status"] == "PASS"
    assert _payload(verify_uncertainty_logic("10 MHz", "", "1 Hz"))["status"] == "PASS"


def test_uncertainty_with_incompatible_absolute_units_is_review():
    payload = _payload(verify_uncertainty_logic("10 MHz", "1 Hz", "1 mV"))
    assert payload["status"] == "REVIEW"
    assert payload["reason_type"] == "unit_family_mismatch"


def test_millihertz_certificate_u_is_not_promoted_to_megahertz():
    payload = _payload(verify_uncertainty_logic("10 MHz", "0.03 mHz", "Urel=3×10⁻⁹"))
    assert payload["status"] == "FAIL"
    assert payload["cert_kind"] == "absolute"
