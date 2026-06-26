#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""语义范围 handler 的基类与上下文。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional


# 探针无歧义的默认返回（与 _evaluate_reference_oscillator_probe_ambiguity 的未命中返回一致）
NO_AMBIGUITY: Dict[str, Any] = {"detected": False, "reason": ""}


@dataclass
class RangeEvalContext:
    """范围评估所需的一行上下文，供各语义 handler 读取。"""

    param: Dict[str, Any]
    selected_kb: Any
    selected_candidate: Any
    range_probe_value: str
    reference_val: str
    measure_val: str
    error_val: str
    kb_measured: str
    kb_range: str
    rule_context: Any = None  # ParameterRuleContext，可读 field_probes / comparison_modes / kb_gap_policy


class SemanticRangeHandlerBase:
    """语义范围 handler 基类，三个 hook 默认走通用路径（no-op）。

    - range_ambiguity: 返回探针歧义诊断；默认无歧义。
    - range_strategy:  返回自定义范围结论 dict；返回 None 表示走通用 verify_range_logic。
    - range_override:  对已得范围结论做改写；默认原样返回。
    """

    name: str = "base"

    def range_ambiguity(self, ctx: RangeEvalContext) -> Dict[str, Any]:
        return dict(NO_AMBIGUITY)

    def range_strategy(self, ctx: RangeEvalContext) -> Optional[Dict[str, Any]]:
        return None

    def range_override(
        self,
        range_result: Dict[str, Any],
        ctx: RangeEvalContext,
        ambiguity: Dict[str, Any],
    ) -> Dict[str, Any]:
        return range_result
