#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""语义目标可执行规则的派发层。

主编排函数 `_evaluate_selected_kb_results` 不再内联点名 reference_oscillator /
input_sensitivity，而是构造 `RangeEvalContext` 调用 `evaluate_range`，由本包按注册的
语义 handler 决定探针歧义、范围策略与范围 override。新增仪器/语义规则只需注册 handler。
"""

from .base import RangeEvalContext, NO_AMBIGUITY, SemanticRangeHandlerBase
from .registry import evaluate_range, SEMANTIC_RANGE_HANDLERS

__all__ = [
    "RangeEvalContext",
    "NO_AMBIGUITY",
    "SemanticRangeHandlerBase",
    "evaluate_range",
    "SEMANTIC_RANGE_HANDLERS",
]
