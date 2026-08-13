#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Route certificates to instrument-specific parameter rule sets."""

from __future__ import annotations

from typing import Callable

from ..profiles.base import InstrumentProfile
from ..profiles.registry import get_profile, match_profiles
from .common import ParameterRuleContext
from .generic import build_generic_rule_set
from .oscilloscope_function import build_oscilloscope_function_rule_set
from .rf_microwave import build_rf_microwave_rule_set
from .time_frequency import build_time_frequency_rule_set


RuleSetBuilder = Callable[[InstrumentProfile], object]


_FAMILY_BUILDERS: dict[str, RuleSetBuilder] = {
    "time_frequency": build_time_frequency_rule_set,
    "rf_microwave": build_rf_microwave_rule_set,
    "scope_function": build_oscilloscope_function_rule_set,
    "generic": build_generic_rule_set,
}


def resolve_parameter_rule_context(
    *,
    instrument_name: str = "",
    criterion: str = "",
    pdf_category: str = "",
) -> ParameterRuleContext:
    # Batch verification provides the PDF leaf directory as an explicit,
    # user-maintained classification contract.  Prefer it over instrument text
    # extracted from a damaged header or guessed by metadata fallback (for
    # example, a quartz oscillator misread as ``Counter/Timer``).
    category_matches = tuple(
        match_profiles(
            pdf_category=pdf_category,
            include_generic=False,
        )
    ) if pdf_category else ()
    if category_matches:
        # ``pdf/通用计数器`` is a historical aggregate directory: it contains
        # copied function-generator, frequency-meter, and oscilloscope PDFs in
        # addition to genuine counter certificates.  In that one ambiguous
        # category, an explicit instrument alias or criterion must win over the
        # directory name; otherwise the counter semantic whitelist can route a
        # GJB 7691 oscilloscope row into the wrong family before the optional
        # table adapter even gets a chance to guard it.
        normalized_category = str(pdf_category or "").replace(" ", "").lower()
        if normalized_category == "通用计数器":
            explicit_matches = tuple(
                match_profiles(
                    instrument_name=instrument_name,
                    criterion=criterion,
                    pdf_category="",
                    include_generic=False,
                )
            )
            criterion_matches = tuple(
                match_profiles(
                    instrument_name="",
                    criterion=criterion,
                    pdf_category="",
                    include_generic=False,
                )
            )
            # A known criterion is a stronger discriminator than a broad
            # instrument alias such as “信号发生器”, which can match both the
            # RF-signal-source and function-generator profiles.
            matches = criterion_matches or explicit_matches or category_matches
        else:
            matches = category_matches
    else:
        matches = tuple(
            match_profiles(
                instrument_name=instrument_name,
                criterion=criterion,
                pdf_category=pdf_category,
                include_generic=True,
            )
        )
    profile = matches[0].profile if matches else get_profile("generic.default")
    builder = _FAMILY_BUILDERS.get(profile.family, build_generic_rule_set)
    rule_set = builder(profile)  # type: ignore[arg-type]

    # 防御：非 generic family 的 rule_set 必须显式列 semantic_targets。
    # 否则 selector 的空白名单分支会静默放行所有 target，新仪器族会误用其他仪器规则。
    if rule_set.family != "generic" and not rule_set.semantic_whitelist():
        raise ValueError(
            f"Rule set {rule_set.rule_set_id} (family={rule_set.family}) "
            "has empty semantic_targets; non-generic families must declare targets."
        )

    return ParameterRuleContext(
        rule_set=rule_set,
        profile_matches=matches,
    )
