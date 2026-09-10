"""Regression tests for opt-in instrument table adapters.

The adapters are intentionally profile-gated: they may repair a known grouped
table, but must not be selected merely because a historical aggregate PDF
folder is named ``通用计数器``.
"""

from types import SimpleNamespace

from langchain_app.checks.parameter.rule_sets.adapters import (
    DEFAULT_PARAMETER_ADAPTER,
    resolve_instrument_parameter_adapter,
)
from langchain_app.checks.parameter.rule_sets.counter_matching import (
    counter_candidate_is_compatible,
)
from langchain_app.checks.parameter.rule_sets.router import (
    resolve_parameter_rule_context,
)
from langchain_app.checks.parameter.knowledge.semantic import infer_kb_capability


def _context(*, instrument: str, criterion: str, category: str):
    return resolve_parameter_rule_context(
        instrument_name=instrument,
        criterion=criterion,
        pdf_category=category,
    )


def test_counter_adapter_is_enabled_only_for_counter_certificate(monkeypatch):
    monkeypatch.setenv("PARAMETER_ENABLE_BRANCH_ADAPTERS", "1")

    context = _context(
        instrument="通用计数器",
        criterion="JJF 2196",
        category="通用计数器",
    )

    adapter = resolve_instrument_parameter_adapter(
        context,
        "JJF 2196",
        instrument="通用计数器",
    )

    assert adapter.profile_id == "time_frequency.counter"


def test_oscilloscope_adapter_is_enabled_for_gjb_7691_table(monkeypatch):
    monkeypatch.setenv("PARAMETER_ENABLE_BRANCH_ADAPTERS", "1")

    context = _context(
        instrument="数字存储示波器",
        criterion="GJB 7691",
        category="示波器",
    )

    adapter = resolve_instrument_parameter_adapter(
        context,
        "GJB 7691",
        instrument="数字存储示波器",
    )

    assert adapter.profile_id == "scope_function.oscilloscope"


def test_function_generator_is_sent_to_its_own_adapter_not_counter(monkeypatch):
    monkeypatch.setenv("PARAMETER_ENABLE_BRANCH_ADAPTERS", "1")

    # This is one of the historical files copied under pdf/通用计数器.  The
    # directory name alone must not activate counter field repairs.
    context = _context(
        instrument="函数信号发生器",
        criterion="JJG 840",
        category="通用计数器",
    )

    adapter = resolve_instrument_parameter_adapter(
        context,
        "JJG 840",
        instrument="函数信号发生器",
    )

    assert adapter.profile_id == "scope_function.function_generator"


def test_oscilloscope_copy_is_not_sent_to_counter_adapter(monkeypatch):
    monkeypatch.setenv("PARAMETER_ENABLE_BRANCH_ADAPTERS", "1")

    context = _context(
        instrument="数字示波器",
        criterion="GJB 7691",
        category="通用计数器",
    )

    adapter = resolve_instrument_parameter_adapter(
        context,
        "GJB 7691",
        instrument="数字示波器",
    )

    assert adapter.profile_id == "scope_function.oscilloscope"


def test_mixed_counter_category_prefers_explicit_criterion_for_scope():
    # The aggregate folder contains GJB 7691 scope copies.  The family router
    # must not let the directory label narrow the semantic whitelist to counter
    # quantities before the oscilloscope adapter is resolved.
    context = _context(
        instrument="N/A",
        criterion="GJB 7691",
        category="通用计数器",
    )

    assert context.profile_ids == ("scope_function.oscilloscope",)


def test_mixed_counter_category_prefers_explicit_criterion_for_function_generator():
    context = _context(
        instrument="函数信号发生器",
        criterion="JJG 840",
        category="通用计数器",
    )

    assert context.profile_ids == ("scope_function.function_generator",)


def test_specialized_adapter_registry_is_active_without_environment_switch(monkeypatch):
    monkeypatch.delenv("PARAMETER_ENABLE_BRANCH_ADAPTERS", raising=False)

    context = _context(
        instrument="数字存储示波器",
        criterion="GJB 7691",
        category="示波器",
    )

    assert resolve_instrument_parameter_adapter(
        context,
        "GJB 7691",
        instrument="数字存储示波器",
    ).profile_id == "scope_function.oscilloscope"


def test_oscilloscope_kb_override_is_consumed_by_shared_selector_semantics(monkeypatch):
    monkeypatch.setenv("PARAMETER_ENABLE_BRANCH_ADAPTERS", "1")

    context = _context(
        instrument="数字存储示波器",
        criterion="GJB 7691",
        category="示波器",
    )
    adapter = resolve_instrument_parameter_adapter(
        context,
        "GJB 7691",
        instrument="数字存储示波器",
    )

    adapted = adapter.adapt_kb_entries(
        [
            {
                "measured": "电压",
                "measure_range_text": "1mV/div～10mV/div",
                "u_text": "U=0.1%",
                "file_code": "GJB7691",
            }
        ]
    )
    capability = infer_kb_capability(adapted[0])

    assert capability.capability_target == "power_accuracy"
    assert capability.semantic_subtype == "oscilloscope_vertical_scale"
    assert capability.condition_axis == "vertical_scale"


def test_counter_adapter_keeps_structured_relative_frequency_candidate():
    """Crystal KB rows may carry quantity semantics instead of a subtype label.

    The shared selector already routes the row to ``reference_oscillator``;
    the counter adapter must not discard it merely because the source text
    does not repeat ``relative_frequency_deviation``.
    """
    param = {
        "__parameter_contract": {
            "semantic_target": "reference_oscillator",
            "semantic_subtype": "relative_frequency_deviation",
        }
    }
    candidate = SimpleNamespace(
        capability_target="reference_oscillator",
        primary_quantity="relative_frequency",
        result_quantity="relative_frequency",
        semantic_subtype="",
        measured="晶振",
        source={"measure_range_text": "1MHz,2MHz,5MHz,10MHz"},
    )

    assert counter_candidate_is_compatible(param, candidate) is True
