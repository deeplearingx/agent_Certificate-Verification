from langchain_app.checks.parameter.judgment.evaluation import (
    _requires_sampling_time_specific_uncertainty_kb,
)
from langchain_app.checks.parameter.knowledge.semantic import KbCapability


def _comparison_kb() -> KbCapability:
    return KbCapability(
        measured="频率",
        capability_target="reference_oscillator",
        primary_quantity="frequency",
        result_quantity="relative_uncertainty",
        condition_axis="frequency_band",
        uncertainty_kind="UREL",
        semantic_subtype="comparison_uncertainty",
    )


def _cert_param() -> dict:
    return {
        "__parameter_contract": {
            "semantic_subtype": "comparison_uncertainty",
            "item_label": "100 s",
            "source_headers": {"item_label": "取样时间τ (Sampling Time) (s)"},
        }
    }


def test_comparison_uncertainty_without_sampling_time_capability_is_review_only():
    assert _requires_sampling_time_specific_uncertainty_kb(
        param=_cert_param(),
        selected_kb=_comparison_kb(),
        kb_source={"measure_range_text": "比对不确定度：1 MHz、5 MHz、10 MHz"},
        kb_u="Urel=1.4×10⁻¹²～2×10⁻¹⁵",
    )


def test_comparison_uncertainty_with_sampling_time_capability_can_be_compared():
    assert not _requires_sampling_time_specific_uncertainty_kb(
        param=_cert_param(),
        selected_kb=_comparison_kb(),
        kb_source={"measure_range_text": "10 MHz，取样时间 100 s"},
        kb_u="Urel=1.4×10⁻¹²～2×10⁻¹⁵",
    )


def test_frequency_stability_without_sampling_time_cmc_mapping_is_review_only():
    param = {
        "__parameter_contract": {
            "semantic_subtype": "frequency_stability",
            "item_label": "1 s",
            "source_headers": {"item_label": "取样时间 (Gate Time)"},
        }
    }
    kb = KbCapability(
        measured="频率",
        capability_target="reference_oscillator",
        primary_quantity="frequency",
        result_quantity="relative_uncertainty",
        condition_axis="frequency_band",
        uncertainty_kind="UREL",
        semantic_subtype="frequency_stability",
    )

    assert _requires_sampling_time_specific_uncertainty_kb(
        param=param,
        selected_kb=kb,
        kb_source={"measure_range_text": "频率稳定度：5×10⁻¹¹～8×10⁻¹⁴"},
        kb_u="Urel=7×10⁻¹²～2×10⁻¹⁴",
    )
