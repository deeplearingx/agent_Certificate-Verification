#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Profile-gated parameter adapters.

This registry keeps instrument dispatch out of the shared reporting pipeline.
Adapters may repair parser evidence, assign field roles, constrain KB candidates,
and format audit fields.  They never perform the shared range/error/uncertainty
comparisons or combine their final statuses.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from .common import ParameterRuleContext
from .counter_matching import (
    adapt_counter_parameter,
    counter_candidate_is_compatible,
    repair_counter_parameter_sequence,
    resolve_counter_direct_decision,
    resolve_counter_report_match_value,
    resolve_counter_uncovered_review_reason,
)
from .function_generator_matching import (
    adapt_function_generator_parameter,
    prepare_function_generator_parameters,
    resolve_function_generator_report_condition_text,
    resolve_function_generator_uncovered_review_reason,
)
from .oscilloscope_matching import (
    adapt_oscilloscope_kb_entries,
    adapt_oscilloscope_parameter,
    prepare_oscilloscope_parameters,
    resolve_oscilloscope_error_probe,
    resolve_oscilloscope_formula_uncertainty,
    resolve_oscilloscope_report_condition_text,
    resolve_oscilloscope_report_cert_error,
    resolve_oscilloscope_report_match_value,
    resolve_oscilloscope_uncovered_review_reason,
)
from ..foundation.param_access import _get_parameter_contract


def _identity_parameters(params: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return list(params)


def _identity_parameter(
    param: Dict[str, Any],
    _rule_context: Optional[ParameterRuleContext],
) -> Dict[str, Any]:
    return param


def _identity_kb_entries(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return entries


def _identity_text(_param: Mapping[str, Any], fallback: str = "") -> str:
    return fallback


def _identity_report_error(
    _param: Mapping[str, Any],
    _error_result: Mapping[str, Any],
    fallback: str = "",
) -> str:
    return fallback


def _empty_reason(_param: Mapping[str, Any]) -> str:
    return ""


def _candidate_allowed(_param: Mapping[str, Any], _selected_kb: Any) -> bool:
    return True


def _no_direct_decision(_param: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    return None


def _identity_uncertainty(
    _kb_source: Mapping[str, Any],
    _probe_value: str,
    fallback_text: str,
) -> str:
    return fallback_text


def _counter_parameter_with_declared_probes(
    param: Dict[str, Any],
    rule_context: Optional[ParameterRuleContext],
) -> Dict[str, Any]:
    """Apply counter field roles and consume declared rule-set probe policies."""

    adapted = adapt_counter_parameter(param)
    contract = _get_parameter_contract(adapted)
    target = str(contract.get("semantic_target") or "")
    subtype = str(contract.get("semantic_subtype") or "")
    if subtype.startswith("counter_") or subtype == "relative_frequency_deviation":
        # Counter-specific field roles and comparison plans are executable
        # configuration, not trace-only metadata.  Existing declarations map
        # to the same shared validators and therefore preserve all outcomes.
        probe_policy = (
            rule_context.probe_for(subtype) or rule_context.probe_for(target)
            if rule_context is not None
            else ""
        )
        comparison_policy = (
            rule_context.comparison_mode_for(subtype)
            or rule_context.comparison_mode_for(target)
            if rule_context is not None
            else ""
        )
        if not probe_policy or not comparison_policy:
            return param
    return adapted


@dataclass(frozen=True)
class InstrumentParameterAdapter:
    """All optional hooks owned by one exact instrument profile."""

    profile_id: str
    criterion_aliases: Tuple[str, ...] = ()
    prepare_parameters_fn: Callable[[Iterable[Dict[str, Any]]], List[Dict[str, Any]]] = _identity_parameters
    adapt_parameter_fn: Callable[
        [Dict[str, Any], Optional[ParameterRuleContext]], Dict[str, Any]
    ] = _identity_parameter
    adapt_kb_entries_fn: Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]] = _identity_kb_entries
    candidate_compatible_fn: Callable[[Mapping[str, Any], Any], bool] = _candidate_allowed
    error_probe_fn: Callable[[Mapping[str, Any], str], str] = _identity_text
    report_match_value_fn: Callable[[Mapping[str, Any], str], str] = _identity_text
    report_condition_text_fn: Callable[[Mapping[str, Any], str], str] = _identity_text
    report_cert_error_fn: Callable[
        [Mapping[str, Any], Mapping[str, Any], str], str
    ] = _identity_report_error
    direct_decision_fn: Callable[
        [Mapping[str, Any]], Optional[Dict[str, Any]]
    ] = _no_direct_decision
    uncovered_reason_fn: Callable[[Mapping[str, Any]], str] = _empty_reason
    uncertainty_fn: Callable[[Mapping[str, Any], str, str], str] = _identity_uncertainty

    def matches(
        self,
        rule_context: Optional[ParameterRuleContext],
        criterion: str = "",
    ) -> bool:
        if rule_context is None or self.profile_id not in rule_context.profile_ids:
            return False
        if not self.criterion_aliases or not str(criterion or "").strip():
            return True
        normalized = re.sub(r"[^a-z0-9]", "", str(criterion or "").lower())
        return any(
            re.sub(r"[^a-z0-9]", "", alias.lower()) in normalized
            for alias in self.criterion_aliases
        )

    def prepare_parameters(self, params: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return self.prepare_parameters_fn(params)

    def adapt_parameter(
        self,
        param: Dict[str, Any],
        rule_context: Optional[ParameterRuleContext],
    ) -> Dict[str, Any]:
        return self.adapt_parameter_fn(param, rule_context)

    def adapt_kb_entries(self, entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return self.adapt_kb_entries_fn(entries)

    def candidate_is_compatible(self, param: Mapping[str, Any], selected_kb: Any) -> bool:
        return self.candidate_compatible_fn(param, selected_kb)

    def resolve_error_probe(self, param: Mapping[str, Any], fallback: str) -> str:
        return self.error_probe_fn(param, fallback)

    def resolve_report_match_value(self, param: Mapping[str, Any], fallback: str) -> str:
        return self.report_match_value_fn(param, fallback)

    def resolve_report_condition_text(self, param: Mapping[str, Any], fallback: str) -> str:
        return self.report_condition_text_fn(param, fallback)

    def resolve_report_cert_error(
        self,
        param: Mapping[str, Any],
        error_result: Mapping[str, Any],
        fallback: str,
    ) -> str:
        return self.report_cert_error_fn(param, error_result, fallback)

    def resolve_direct_decision(
        self,
        param: Mapping[str, Any],
    ) -> Optional[Dict[str, Any]]:
        return self.direct_decision_fn(param)

    def resolve_uncovered_reason(self, param: Mapping[str, Any]) -> str:
        return self.uncovered_reason_fn(param)

    def resolve_uncertainty(
        self,
        kb_source: Mapping[str, Any],
        probe_value: str,
        fallback_text: str,
    ) -> str:
        return self.uncertainty_fn(kb_source, probe_value, fallback_text)


DEFAULT_PARAMETER_ADAPTER = InstrumentParameterAdapter(profile_id="")

INSTRUMENT_PARAMETER_ADAPTERS: Tuple[InstrumentParameterAdapter, ...] = (
    InstrumentParameterAdapter(
        profile_id="scope_function.function_generator",
        prepare_parameters_fn=prepare_function_generator_parameters,
        adapt_parameter_fn=lambda param, _ctx: adapt_function_generator_parameter(param),
        report_condition_text_fn=resolve_function_generator_report_condition_text,
        uncovered_reason_fn=resolve_function_generator_uncovered_review_reason,
    ),
    InstrumentParameterAdapter(
        profile_id="scope_function.oscilloscope",
        prepare_parameters_fn=prepare_oscilloscope_parameters,
        adapt_parameter_fn=lambda param, _ctx: adapt_oscilloscope_parameter(param),
        adapt_kb_entries_fn=adapt_oscilloscope_kb_entries,
        error_probe_fn=resolve_oscilloscope_error_probe,
        report_match_value_fn=resolve_oscilloscope_report_match_value,
        report_condition_text_fn=resolve_oscilloscope_report_condition_text,
        report_cert_error_fn=resolve_oscilloscope_report_cert_error,
        uncovered_reason_fn=resolve_oscilloscope_uncovered_review_reason,
        uncertainty_fn=resolve_oscilloscope_formula_uncertainty,
    ),
    InstrumentParameterAdapter(
        profile_id="time_frequency.counter",
        prepare_parameters_fn=repair_counter_parameter_sequence,
        adapt_parameter_fn=_counter_parameter_with_declared_probes,
        candidate_compatible_fn=counter_candidate_is_compatible,
        direct_decision_fn=resolve_counter_direct_decision,
        report_match_value_fn=resolve_counter_report_match_value,
        uncovered_reason_fn=resolve_counter_uncovered_review_reason,
    ),
)


SPECIALIZED_PARAMETER_PROFILE_IDS = frozenset(
    adapter.profile_id for adapter in INSTRUMENT_PARAMETER_ADAPTERS
)


def resolve_instrument_parameter_adapter(
    rule_context: Optional[ParameterRuleContext],
    criterion: str = "",
    instrument: str = "",
) -> InstrumentParameterAdapter:
    """Return the adapter for a resolved profile without misrouting mixed folders.

    ``pdf/通用计数器`` is a historical aggregate directory and contains copies of
    oscilloscope and function-generator certificates.  The rule router may still
    receive the aggregate ``time_frequency.counter`` profile from the directory
    name, so the adapter resolver also checks the certificate instrument text.
    This prevents a counter adapter from rewriting a function-generator row just
    because the copied file came from that aggregate folder.
    """

    instrument_text = str(instrument or "").strip().lower()
    criterion_text = str(criterion or "").strip().lower()
    for adapter in INSTRUMENT_PARAMETER_ADAPTERS:
        if not adapter.matches(rule_context, criterion):
            continue

        if adapter.profile_id == "scope_function.oscilloscope":
            # GJB 7691 is a strong positive signal even when the cover-page
            # instrument name was damaged by OCR.
            if instrument_text and not any(
                token in instrument_text
                for token in ("示波器", "oscilloscope")
            ) and "gjb7691" not in re.sub(r"[^a-z0-9]", "", criterion_text):
                continue

        if adapter.profile_id == "time_frequency.counter":
            # Do not apply counter repairs to copied function-generator or
            # oscilloscope certificates in the aggregate 通用计数器 folder.
            if instrument_text and any(
                token in instrument_text
                for token in ("函数", "function generator", "示波器", "oscilloscope")
            ) and not any(
                token in instrument_text
                for token in ("计数器", "频率计", "counter", "frequency meter")
            ):
                continue

        return adapter
    return DEFAULT_PARAMETER_ADAPTER


def uses_specialized_parameter_path(
    rule_context: Optional[ParameterRuleContext],
) -> bool:
    """Return whether this certificate owns the isolated specialized path.

    The check is deliberately profile-exact.  Other time/frequency,
    scope-adjacent, RF/microwave and generic profiles stay on the mainline
    ``batch.py`` behavior.
    """

    return bool(
        rule_context
        and any(
            profile_id in SPECIALIZED_PARAMETER_PROFILE_IDS
            for profile_id in rule_context.profile_ids
        )
    )


__all__ = [
    "DEFAULT_PARAMETER_ADAPTER",
    "INSTRUMENT_PARAMETER_ADAPTERS",
    "SPECIALIZED_PARAMETER_PROFILE_IDS",
    "InstrumentParameterAdapter",
    "resolve_instrument_parameter_adapter",
    "uses_specialized_parameter_path",
]
