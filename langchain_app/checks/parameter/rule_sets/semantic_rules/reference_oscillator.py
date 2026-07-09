#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""reference_oscillator 语义目标的范围 handler。

包装 reference_oscillator_rules 中的探针歧义检测与范围 override；两个底层函数本身已按
selected_kb.capability_target 自守卫，非 reference_oscillator 时返回中性结果，因此对其它
语义目标无副作用。
"""

from __future__ import annotations

from typing import Any, Dict

from .base import RangeEvalContext, SemanticRangeHandlerBase
from ..reference_oscillator_rules import (
    _evaluate_reference_oscillator_probe_ambiguity,
    _maybe_override_reference_oscillator_range_result,
)


class ReferenceOscillatorRangeHandler(SemanticRangeHandlerBase):
    name = "reference_oscillator"

    def range_ambiguity(self, ctx: RangeEvalContext) -> Dict[str, Any]:
        return _evaluate_reference_oscillator_probe_ambiguity(
            param=ctx.param,
            selected_kb=ctx.selected_kb,
            selected_candidate=ctx.selected_candidate,
            range_probe_value=ctx.range_probe_value,
            reference_val=ctx.reference_val,
            measure_val=ctx.measure_val,
        )

    def range_override(
        self,
        range_result: Dict[str, Any],
        ctx: RangeEvalContext,
        ambiguity: Dict[str, Any],
    ) -> Dict[str, Any]:
        return _maybe_override_reference_oscillator_range_result(
            param=ctx.param,
            selected_kb=ctx.selected_kb,
            selected_candidate=ctx.selected_candidate,
            range_probe_value=ctx.range_probe_value,
            range_result=range_result,
            semantic_ambiguity=ambiguity,
            reference_val=ctx.reference_val,
            measure_val=ctx.measure_val,
        )
