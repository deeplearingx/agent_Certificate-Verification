#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""input_sensitivity 语义目标的范围 handler。

当 KB 命中项/范围文本表征为输入灵敏度时，改用复合范围核验（同时核验频率轴与电平幅度），
否则返回 None 交回通用 verify_range_logic。判定条件与原 parameter.py 内联逻辑一致。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from .base import RangeEvalContext, SemanticRangeHandlerBase
from ..input_sensitivity_rules import (
    _is_input_sensitivity_match_item,
    _verify_input_sensitivity_composite_range,
)


class InputSensitivityRangeHandler(SemanticRangeHandlerBase):
    name = "input_sensitivity"

    def range_strategy(self, ctx: RangeEvalContext) -> Optional[Dict[str, Any]]:
        if _is_input_sensitivity_match_item(ctx.kb_measured, ctx.kb_range):
            return _verify_input_sensitivity_composite_range(
                ctx.measure_val,
                ctx.error_val,
                ctx.kb_range,
            )
        return None
