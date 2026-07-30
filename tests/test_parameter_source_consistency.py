from types import SimpleNamespace

from langchain_app.checks.parameter.judgment.evaluation import (
    _classify_error_comparison_applicability,
    _evaluate_reference_measure_error_consistency,
)
from langchain_app.checks.parameter.judgment.probe_resolution import (
    _resolve_uncertainty_comparability,
)


def test_amplitude_error_consistency_uses_nominal_and_reference_values():
    result = _evaluate_reference_measure_error_consistency(
        reference_value="10.076 Vp-p",
        measure_value="10.076 Vp-p",
        error_value="-0.076 Vp-p",
        nominal_value="10.00 Vp-p",
    )

    assert result["detected"] is False


def test_amplitude_error_consistency_accepts_opposite_documented_sign_convention():
    result = _evaluate_reference_measure_error_consistency(
        reference_value="10.076 Vp-p",
        measure_value="10.076 Vp-p",
        error_value="0.076 Vp-p",
        nominal_value="10.00 Vp-p",
    )

    assert result["detected"] is False


def test_amplitude_error_consistency_still_detects_wrong_magnitude():
    result = _evaluate_reference_measure_error_consistency(
        reference_value="10.076 Vp-p",
        measure_value="10.076 Vp-p",
        error_value="-0.700 Vp-p",
        nominal_value="10.00 Vp-p",
    )

    assert result["detected"] is True


def test_duty_cycle_absolute_percent_u_uses_measurement_for_urel_conversion():
    selection_result = SimpleNamespace(
        cert_point=SimpleNamespace(
            semantic_target="duty_cycle",
            semantic_subtype="",
        ),
        audit=SimpleNamespace(
            selected_target_relation="exact",
            used_fallback_candidate_target=False,
        ),
    )
    selected_kb = SimpleNamespace(
        capability_target="duty_cycle",
        semantic_subtype="",
    )

    result = _resolve_uncertainty_comparability(
        selection_result,
        selected_kb,
        cert_u="0.12 %",
        kb_u="Urel=0.1 %",
        probe_value="50.00 %",
    )

    assert result["decision"] == "compare"
    assert result["comparable"] is True
    assert "绝对百分点" in result["reason"]
    assert "换算" in result["reason"]


def test_error_applicability_is_data_driven_not_instrument_driven():
    assert _classify_error_comparison_applicability("")["required"] is False
    assert _classify_error_comparison_applicability("0.00 V")["required"] is False
    assert _classify_error_comparison_applicability("-0.01 V")["required"] is True
