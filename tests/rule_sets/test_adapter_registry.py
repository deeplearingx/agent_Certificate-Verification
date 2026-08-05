from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from langchain_app.checks.parameter.rule_sets.adapters import (
    DEFAULT_PARAMETER_ADAPTER,
    INSTRUMENT_PARAMETER_ADAPTERS,
    resolve_instrument_parameter_adapter,
)
from langchain_app.checks.parameter.rule_sets.common import ParameterRuleContext
from langchain_app.checks.parameter.profiles.registry import PROFILE_REGISTRY
from langchain_app.checks.parameter.rule_sets.router import resolve_parameter_rule_context
from langchain_app.checks.parameter.rule_sets.semantic_rules.base import RangeEvalContext
from langchain_app.checks.parameter.rule_sets.semantic_rules.scope_function import (
    RiseTimeRangeHandler,
)


def _context_without_policy(context, *, field_probes=None, comparison_modes=None):
    rule_set = replace(
        context.rule_set,
        field_probes=context.rule_set.field_probes if field_probes is None else field_probes,
        comparison_modes=(
            context.rule_set.comparison_modes
            if comparison_modes is None
            else comparison_modes
        ),
    )
    return ParameterRuleContext(rule_set=rule_set, profile_matches=context.profile_matches)


def test_adapter_registry_has_unique_profile_ids():
    ids = [adapter.profile_id for adapter in INSTRUMENT_PARAMETER_ADAPTERS]
    assert len(ids) == len(set(ids))
    registered_profiles = {profile.profile_id for profile in PROFILE_REGISTRY}
    assert set(ids) <= registered_profiles


def test_registry_routes_exact_profiles_and_keeps_function_generator_generic():
    oscilloscope = resolve_parameter_rule_context(
        instrument_name="数字存储示波器", criterion="GJB 7691"
    )
    counter = resolve_parameter_rule_context(
        instrument_name="频率计", criterion="JJF 2196"
    )
    function_generator = resolve_parameter_rule_context(
        instrument_name="函数信号发生器", criterion="JJG 840"
    )

    assert resolve_instrument_parameter_adapter(
        oscilloscope, "GJB 7691"
    ).profile_id == "scope_function.oscilloscope"
    assert resolve_instrument_parameter_adapter(
        oscilloscope, "JJG 840"
    ) is DEFAULT_PARAMETER_ADAPTER
    assert resolve_instrument_parameter_adapter(
        counter, "JJF 2196"
    ).profile_id == "time_frequency.counter"
    assert resolve_instrument_parameter_adapter(
        function_generator, "JJG 840"
    ) is DEFAULT_PARAMETER_ADAPTER


def test_counter_field_probe_declaration_controls_special_field_adapter():
    context = resolve_parameter_rule_context(
        instrument_name="频率计", criterion="JJF 2196"
    )
    adapter = resolve_instrument_parameter_adapter(context, "JJF 2196")
    assert context.probe_for("relative_frequency_deviation")
    assert context.comparison_mode_for("relative_frequency_deviation")
    param = {
        "测量值": "2.1 相对频率偏差(Relative Frequency Deviation)",
        "数据明细": {
            "输出频率 (Frequency)": "10 MHz",
            "相对频率偏差 (Relative Frequency Deviation)": "-3.0×10^-7",
            "Urel (k=2)": "3×10^-8",
        },
    }

    adapted = adapter.adapt_parameter(param, context)
    assert adapted["__parameter_contract"]["measure_value"] == "-3.0×10^-7"

    context_without_probe = _context_without_policy(context, field_probes={})
    not_adapted = adapter.adapt_parameter(param, context_without_probe)
    assert "__parameter_contract" not in not_adapted


def test_scope_comparison_mode_declaration_controls_one_sided_handler():
    context = resolve_parameter_rule_context(
        instrument_name="函数信号发生器", criterion="JJG 840"
    )
    selected_kb = SimpleNamespace(capability_target="rise_time")
    base = dict(
        param={},
        selected_kb=selected_kb,
        selected_candidate=None,
        range_probe_value="2.6 ns",
        reference_val="",
        measure_val="2.6 ns",
        error_val="",
        kb_measured="前后过渡时间",
        kb_range="≤4 ns",
    )

    result = RiseTimeRangeHandler().range_strategy(
        RangeEvalContext(**base, rule_context=context)
    )
    assert result is not None and result["status"] == "PASS"

    context_without_mode = _context_without_policy(context, comparison_modes={})
    assert RiseTimeRangeHandler().range_strategy(
        RangeEvalContext(**base, rule_context=context_without_mode)
    ) is None


def test_shared_batch_has_no_instrument_specific_dispatch_branch():
    batch_path = (
        Path(__file__).parents[2]
        / "langchain_app"
        / "checks"
        / "parameter"
        / "reporting"
        / "batch.py"
    )
    source = batch_path.read_text(encoding="utf-8")
    assert "oscilloscope_rules_enabled" not in source
    assert "counter_rules_enabled" not in source
    assert "rule_sets.oscilloscope_matching" not in source
    assert "rule_sets.counter_matching" not in source
