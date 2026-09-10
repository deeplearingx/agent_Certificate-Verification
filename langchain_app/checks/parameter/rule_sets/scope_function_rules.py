#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scope_function（示波器/函数发生器）专属判定规则 —— 样板实现。

示波器证书里大量参数用**单边限**给出验收判据，通用对称 ±limit 引擎无法直接表达：
  - 频带宽度 frequency_bandwidth：允许范围形如 "≥100"（指示值不低于下限即合格）
  - 上升时间 rise_time：          允许范围形如 "≤3.5"（指示值不高于上限即合格）

（真实样例：GJB 7691-2012 数字示波器，频带宽度 指示值 150 MHz / 允许范围 ≥100 → P；
  上升时间 指示值 2.33 ns / 允许范围 ≤3.5 → P。）

本模块只放**纯判定函数**（仅依赖 L1 解析），语义派发见 semantic_rules/scope_function.py。
后续 scope owner 可在此继续补：幅度准确度、直流偏置、输入阻抗、触发灵敏度等。
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from ..parsing.parser_core import parse_value_with_unit


_LOWER_BOUND_RE = re.compile(r"[≥⩾]|>=|>|不小于|不低于")
_UPPER_BOUND_RE = re.compile(r"[≤⩽]|<=|<|不大于|不高于")
_UNIT_TOKEN_RE = re.compile(r"[A-Za-zΩμ%]")


def one_sided_mode(spec_text: str) -> str:
    """识别单边限方向：'lower'（≥，下限）/ 'upper'（≤，上限）/ ''（非单边限）。"""
    text = str(spec_text or "")
    if _LOWER_BOUND_RE.search(text):
        return "lower"
    if _UPPER_BOUND_RE.search(text):
        return "upper"
    return ""


def one_sided_operator(spec_text: str) -> str:
    """Return the explicit strict/inclusive operator from a one-sided limit."""
    text = str(spec_text or "")
    if re.search(r"[≥⩾]|>=|不小于|不低于", text):
        return ">="
    if re.search(r"[≤⩽]|<=|不大于|不高于", text):
        return "<="
    if re.search(r">|大于", text):
        return ">"
    if re.search(r"<|小于", text):
        return "<"
    return ""


def _strip_bound_operator(spec_text: str) -> str:
    text = _LOWER_BOUND_RE.sub(" ", str(spec_text or ""))
    text = _UPPER_BOUND_RE.sub(" ", text)
    return text.strip()


def _has_unit_token(text: str) -> bool:
    return bool(_UNIT_TOKEN_RE.search(str(text or "")))


def _parse_bound_with_measure_unit(bound_text: str, measure_text: str) -> Optional[float]:
    """解析下/上限数值；若限值无单位而指示值带单位，则借指示值单位避免量纲错配。"""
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


def verify_oscilloscope_one_sided(measure_text: str, spec_text: str) -> Dict[str, Any]:
    """单边限判定：返回与 verify_range_logic 同结构的结果 dict。

    频带宽度 ≥下限：measured ≥ bound → PASS；上升时间 ≤上限：measured ≤ bound → PASS。
    非单边限规格或无法解析 → REVIEW（由 handler 决定是否交回通用引擎）。
    """
    mode = one_sided_mode(spec_text)
    if not mode:
        return {"status": "REVIEW", "reason": "非单边限规格，交回通用判定", "calc_type": "range"}

    measured, _ = parse_value_with_unit(
        str(measure_text or ""),
        keep_sign=True,
    )
    bound = _parse_bound_with_measure_unit(_strip_bound_operator(spec_text), str(measure_text or ""))
    if measured is None or bound is None:
        return {"status": "REVIEW", "reason": "单边限或指示值无法解析，需人工复核", "calc_type": "range"}

    operator = one_sided_operator(spec_text)
    pass_flag = {
        ">": measured > bound,
        ">=": measured >= bound,
        "<": measured < bound,
        "<=": measured <= bound,
    }.get(operator, measured >= bound if mode == "lower" else measured <= bound)
    op = {">": ">", ">=": "≥", "<": "<", "<=": "≤"}.get(
        operator,
        "≥" if mode == "lower" else "≤",
    )
    return {
        "status": "PASS" if pass_flag else "FAIL",
        "reason": f"指示值({measure_text}) 对单边限({op}{_strip_bound_operator(spec_text)}) 判定{'通过' if pass_flag else '不通过'}",
        "calc_type": "range",
    }
