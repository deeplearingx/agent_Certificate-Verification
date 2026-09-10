from types import SimpleNamespace

from langchain_app.checks.parameter.judgment.evaluation import (
    _resolve_uncertainty_reference_value,
    _evaluate_selected_kb_results,
    _resolve_selected_kb_status,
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


def test_vswr_absolute_certificate_u_uses_dimensionless_reference_value():
    """VSWR is dimensionless, but KB Urel still needs the measured/reference base."""
    source = {
        "file_code": "JJF电子0029",
        "measured": "输入端电压驻波比",
        "measure_range_text": "1.0～2.0",
        "uncertainty": {"value_display": "Urel=4.0%"},
    }
    selected_kb = _kb(target="vswr_accuracy", subtype="", axis="range")
    selected_kb = SimpleNamespace(**vars(selected_kb), source=source)
    selection_result = SimpleNamespace(
        cert_point=SimpleNamespace(semantic_target="vswr_accuracy", semantic_subtype=""),
        audit=SimpleNamespace(
            selected_target_relation="exact",
            used_fallback_candidate_target=False,
        ),
    )
    param = {
        "param_name": "6 输入端电压驻波比(Input Voltage Standing Wave Ratio)",
        "__parameter_contract": {
            "semantic_target": "vswr_accuracy",
            "semantic_subtype": "",
            "measure_value": "1.18",
            "reference_value": "1.18",
            "error_value": "",
            "limit_value": "",
            "unit_family": "unknown",
        },
    }

    evaluation = _evaluate_selected_kb_results(
        selection_result=selection_result,
        selected_candidate=SimpleNamespace(source=source),
        selected_kb=selected_kb,
        param=param,
        measure_val="1.18",
        reference_val="1.18",
        error_val="",
        cert_u="0.05",
    )

    assert evaluation["uncertainty_reference_value"] == "1.18"
    assert evaluation["u_result"]["status"] == "PASS"
    assert _resolve_selected_kb_status(
        evaluation["range_result"],
        evaluation["error_result"],
        evaluation["u_result"],
        evaluation["source_anomaly"],
        evaluation["semantic_ambiguity"],
    ) == "PASS"


def test_vswr_does_not_treat_frequency_point_label_as_numeric_reference():
    """A condition such as ``GALILEO-L5`` must not become the ratio base 5."""
    param = {
        "__parameter_contract": {
            "semantic_target": "vswr_accuracy",
            "measure_value": "1.13",
            "reference_value": "",
            "condition_value": "GALILEO-L5",
        }
    }

    base, label = _resolve_uncertainty_reference_value(
        param=param,
        selected_kb=_kb(target="vswr_accuracy", subtype="", axis="carrier_frequency"),
        cert_u="0.05",
        kb_u="4.0%",
        default_probe="1.13",
        reference_val="GALILEO-L5",
        measure_val="1.13",
    )

    assert base == "1.13"
    assert label == "测量值"
