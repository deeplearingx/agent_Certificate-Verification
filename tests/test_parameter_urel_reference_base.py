from types import SimpleNamespace

from langchain_app.checks.parameter.judgment.evaluation import (
    _resolve_uncertainty_reference_value,
)
from langchain_app.checks.parameter.judgment.validator import verify_uncertainty_logic
from langchain_app.checks.parameter.parsing.parser_core import parse_value_with_unit
import json


def _kb(*, target="frequency_accuracy", subtype="timebase_accuracy", axis="frequency_band"):
    return SimpleNamespace(
        capability_target=target,
        semantic_subtype=subtype,
        condition_axis=axis,
    )


def test_frequency_urel_uses_reference_value_not_error_value():
    param = {
        "__parameter_contract": {
            "semantic_target": "frequency_accuracy",
            "semantic_subtype": "timebase_accuracy",
            "reference_value": "10.000000226 MHz",
            "nominal_value": "10 MHz",
            "error_value": "-0.226 Hz",
        }
    }
    base, label = _resolve_uncertainty_reference_value(
        param=param,
        selected_kb=_kb(),
        cert_u="0.03 mHz",
        kb_u="Urel=1×10⁻⁹",
        default_probe="-0.226 Hz",
        reference_val="10.000000226 MHz",
        measure_val="",
    )

    assert base == "10.000000226 MHz"
    assert label == "标准值/参考值"
    base_value, _ = parse_value_with_unit(base)
    assert base_value == 10_000_000.226

    result = json.loads(
        verify_uncertainty_logic(
            base,
            "0.03 mHz",
            "Urel=1×10⁻⁹",
            relative_reference_label=label,
        )
    )
    assert result["status"] == "FAIL"
    assert "KB=0.01" in result["conversion_summary"]


def test_urel_without_physical_reference_does_not_fallback_to_error():
    param = {
        "__parameter_contract": {
            "semantic_target": "frequency_accuracy",
            "semantic_subtype": "timebase_accuracy",
            "error_value": "-0.226 Hz",
        }
    }
    base, label = _resolve_uncertainty_reference_value(
        param=param,
        selected_kb=_kb(),
        cert_u="0.03 mHz",
        kb_u="Urel=1×10⁻⁹",
        default_probe="-0.226 Hz",
        reference_val="",
        measure_val="",
    )
    assert base == ""
    assert label == "标准值/参考值"


def test_jjf2197_urel_keeps_dimensionless_set_value_as_reference():
    param = {
        "__parameter_contract": {
            "semantic_target": "frequency_accuracy",
            "semantic_subtype": "relative_frequency_deviation",
            "condition_value": "1.0×10^-8",
        }
    }
    base, label = _resolve_uncertainty_reference_value(
        param=param,
        selected_kb=_kb(axis="relative_frequency_offset"),
        cert_u="3.0×10^-8",
        kb_u="Urel=3×10^-8",
        default_probe="3.0×10^-8",
        reference_val="",
        measure_val="",
    )
    assert base == "1.0×10^-8"
    assert label == "设定值"


def test_same_basis_relative_frequency_urel_compares_dimensionless_coefficients():
    """Urel must not be multiplied by the certificate error value."""
    result = json.loads(
        verify_uncertainty_logic(
            "10 MHz",
            "Urel=3×10^-10",
            "Urel=3×10^-12",
        )
    )

    assert result["status"] == "PASS"
    assert result["comparison_mode"] == "relative_coef"
    assert "9.6e-21" not in result.get("conversion_summary", "")
