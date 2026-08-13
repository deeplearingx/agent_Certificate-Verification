#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Instrument profile registry for parameter verification."""

from __future__ import annotations

from typing import Iterable, List, Optional

from .base import InstrumentProfile, ProfileMatch, match_reason, normalize_text
from .general import GENERIC_PROFILES
from .oscilloscope_function import OSCILLOSCOPE_FUNCTION_PROFILES
from .rf_microwave import RF_MICROWAVE_PROFILES
from .time_frequency import TIME_FREQUENCY_PROFILES


_MATCH_REASON_PRIORITY = {
    "instrument_alias": 0,
    "pdf_category_alias": 1,
    "criterion_alias": 2,
}


def _matched_alias_specificity(
    match: ProfileMatch,
    *,
    instrument_name: str,
    criterion: str,
    pdf_category: str,
) -> int:
    """Rank overlapping aliases by the longest concrete match.

    Profiles deliberately contain broad family aliases such as ``信号发生器``.
    When a more specific profile also matches ``函数信号发生器``, registration
    priority must not let the broad RF family steal the certificate.  The
    match source is still selected first; this only resolves ties within that
    same source and therefore leaves criterion/category precedence unchanged.
    """

    profile = match.profile
    source_and_aliases = {
        "instrument_alias": (instrument_name, profile.instrument_aliases),
        "criterion_alias": (criterion, profile.criterion_aliases),
        "pdf_category_alias": (pdf_category, profile.pdf_category_aliases),
    }
    source, aliases = source_and_aliases.get(match.reason, ("", ()))
    normalized_source = normalize_text(source)
    return max(
        (
            len(normalize_text(alias))
            for alias in aliases
            if normalize_text(alias) and normalize_text(alias) in normalized_source
        ),
        default=0,
    )


PROFILE_REGISTRY: tuple[InstrumentProfile, ...] = tuple(
    sorted(
        (
            *TIME_FREQUENCY_PROFILES,
            *RF_MICROWAVE_PROFILES,
            *OSCILLOSCOPE_FUNCTION_PROFILES,
            *GENERIC_PROFILES,
        ),
        key=lambda profile: profile.priority,
    )
)


def get_profile(profile_id: str) -> InstrumentProfile:
    for profile in PROFILE_REGISTRY:
        if profile.profile_id == profile_id:
            return profile
    raise KeyError(f"Unknown parameter instrument profile: {profile_id}")


def match_profiles(
    *,
    instrument_name: str = "",
    criterion: str = "",
    pdf_category: str = "",
    include_generic: bool = True,
) -> List[ProfileMatch]:
    matches: List[ProfileMatch] = []
    for profile in PROFILE_REGISTRY:
        if profile.profile_id == "generic.default":
            continue
        if profile.matches(
            instrument_name=instrument_name,
            criterion=criterion,
            pdf_category=pdf_category,
        ):
            matches.append(
                ProfileMatch(
                    profile=profile,
                    reason=match_reason(
                        profile,
                        instrument_name=instrument_name,
                        criterion=criterion,
                        pdf_category=pdf_category,
                    ),
                )
            )
    if matches:
        # Criterion numbers are fallback evidence. A stale or wrongly parsed
        # criterion must not override an explicit instrument or PDF category.
        strongest_rank = min(
            _MATCH_REASON_PRIORITY.get(match.reason, 99) for match in matches
        )
        matches = [
            match
            for match in matches
            if _MATCH_REASON_PRIORITY.get(match.reason, 99) == strongest_rank
        ]
        strongest_specificity = max(
            _matched_alias_specificity(
                match,
                instrument_name=instrument_name,
                criterion=criterion,
                pdf_category=pdf_category,
            )
            for match in matches
        )
        matches = [
            match
            for match in matches
            if _matched_alias_specificity(
                match,
                instrument_name=instrument_name,
                criterion=criterion,
                pdf_category=pdf_category,
            )
            == strongest_specificity
        ]
    elif include_generic:
        matches.append(ProfileMatch(profile=get_profile("generic.default"), reason="fallback"))
    return matches


def enabled_semantic_targets(profiles: Iterable[InstrumentProfile]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for profile in profiles:
        for target in profile.semantic_targets:
            if target in seen:
                continue
            seen.add(target)
            ordered.append(target)
    return tuple(ordered)


def best_profile(
    *,
    instrument_name: str = "",
    criterion: str = "",
    pdf_category: str = "",
) -> Optional[InstrumentProfile]:
    matches = match_profiles(
        instrument_name=instrument_name,
        criterion=criterion,
        pdf_category=pdf_category,
        include_generic=True,
    )
    return matches[0].profile if matches else None

