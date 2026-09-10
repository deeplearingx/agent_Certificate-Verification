"""Instrument-neutral comparison for explicit one-sided certificate limits."""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from ..parsing.parser_core import parse_value_with_unit


_LOWER_BOUND_RE = re.compile(r"[≥⩾]|>=|>|不小于|不低于")
_UPPER_BOUND_RE = re.compile(r"[≤⩽]|<=|<|不大于|不高于")
_UNIT_TOKEN_RE = re.compile(r"[A-Za-zΩμ%]")


def _normalize_bound_text(spec_text: str) -> str:
    return (
        str(spec_text or "")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("＜", "<")
        .replace("＞", ">")
    )


def one_sided_operator(spec_text: str) -> str:
    """Return the exact operator so strict and inclusive limits stay distinct."""
    text = _normalize_bound_text(spec_text)
    if re.search(r"[≥⩾]|>=|不小于|不低于", text):
        return ">="
    if re.search(r"[≤⩽]|<=|不大于|不高于", text):
        return "<="
    if ">" in text or "大于" in text:
        return ">"
    if "<" in text or "小于" in text:
        return "<"
    return ""


def one_sided_mode(spec_text: str) -> str:
    """Return ``lower``, ``upper`` or an empty string for a non-one-sided limit."""
    operator = one_sided_operator(spec_text)
    if operator in {">", ">="}:
        return "lower"
    if operator in {"<", "<="}:
        return "upper"
    return ""


def _strip_bound_operator(spec_text: str) -> str:
    text = _LOWER_BOUND_RE.sub(" ", _normalize_bound_text(spec_text))
    text = _UPPER_BOUND_RE.sub(" ", text)
    text = re.sub(r"大于|小于", " ", text)
    return text.strip()


def _has_unit_token(text: str) -> bool:
    return bool(_UNIT_TOKEN_RE.search(str(text or "")))


def _parse_bound_with_measure_unit(
    bound_text: str,
    measure_text: str,
) -> Optional[float]:
    value, _ = parse_value_with_unit(bound_text, keep_sign=True)
    if value is None:
        return None
    if not _has_unit_token(bound_text) and _has_unit_token(measure_text):
        unit_match = re.search(r"[A-Za-zΩμ%]+", measure_text)
        if unit_match:
            requalified, _ = parse_value_with_unit(
                f"{bound_text} {unit_match.group(0)}",
                keep_sign=True,
            )
            if requalified is not None:
                return requalified
    return value


def verify_one_sided_limit(
    measure_text: str,
    spec_text: str,
) -> Dict[str, Any]:
    """Compare a measured value with an explicit upper or lower limit."""
    operator = one_sided_operator(spec_text)
    if not operator:
        return {
            "status": "REVIEW",
            "reason": "非单边限规格，无法执行单边限比较",
            "calc_type": "range",
        }

    measured, _ = parse_value_with_unit(
        str(measure_text or ""),
        keep_sign=True,
    )
    bound = _parse_bound_with_measure_unit(
        _strip_bound_operator(spec_text),
        str(measure_text or ""),
    )
    if measured is None or bound is None:
        return {
            "status": "REVIEW",
            "reason": "单边限或测量值无法解析，需人工复核",
            "calc_type": "range",
        }

    passed = {
        ">": measured > bound,
        ">=": measured >= bound,
        "<": measured < bound,
        "<=": measured <= bound,
    }[operator]
    display_operator = {">": ">", ">=": "≥", "<": "<", "<=": "≤"}[operator]
    return {
        "status": "PASS" if passed else "FAIL",
        "reason": (
            f"测量值({measure_text}) 对单边限"
            f"({display_operator}{_strip_bound_operator(spec_text)}) "
            f"判定{'通过' if passed else '不通过'}"
        ),
        "calc_type": "range",
    }
