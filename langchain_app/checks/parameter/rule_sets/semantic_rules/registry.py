#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""语义范围 handler 注册表与统一派发入口。

evaluate_range 复刻原 parameter.py 内联范围评估的精确顺序：
  1) 探针歧义：取首个 detected 的 handler 结果，否则无歧义；
  2) 范围策略：取首个返回非 None 的 handler 结果，否则走通用 verify_range_logic；
  3) 范围 override：依次应用各 handler 的 override（底层函数自守卫，对不相关语义无副作用）。
"""

from __future__ import annotations

import json
from typing import Any, Dict, Tuple

from ...judgment.validator import verify_range_logic
from .base import RangeEvalContext, NO_AMBIGUITY
from .reference_oscillator import ReferenceOscillatorRangeHandler
from .input_sensitivity import InputSensitivityRangeHandler
from .capability_scope import (
    CnrConsistencyCapabilityScopeHandler,
    DynamicRangeCapabilityScopeHandler,
    JitterCapabilityScopeHandler,
    ModulationQualityCapabilityScopeHandler,
    PositionConsistencyCapabilityScopeHandler,
    PowerAccuracyCapabilityScopeHandler,
    TransmissionDelayCapabilityScopeHandler,
    TransmissionDelayConsistencyCapabilityScopeHandler,
)
from .scope_function import (
    FrequencyBandwidthRangeHandler,
    RiseTimeRangeHandler,
    OvershootRangeHandler,
)


# 顺序与原内联逻辑一致：reference_oscillator 负责歧义/override，input_sensitivity 负责复合范围策略。
# scope_function 族单边限 handler 门控在 frequency_bandwidth/rise_time/overshoot 目标上，
# 示波器与函数发生器共用，对其它目标零副作用。
SEMANTIC_RANGE_HANDLERS: Tuple[Any, ...] = (
    ReferenceOscillatorRangeHandler(),
    InputSensitivityRangeHandler(),
    DynamicRangeCapabilityScopeHandler(),
    ModulationQualityCapabilityScopeHandler(),
    CnrConsistencyCapabilityScopeHandler(),
    PositionConsistencyCapabilityScopeHandler(),
    PowerAccuracyCapabilityScopeHandler(),
    TransmissionDelayCapabilityScopeHandler(),
    TransmissionDelayConsistencyCapabilityScopeHandler(),
    JitterCapabilityScopeHandler(),
    FrequencyBandwidthRangeHandler(),
    RiseTimeRangeHandler(),
    OvershootRangeHandler(),
)


def evaluate_range(ctx: RangeEvalContext) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """返回 (semantic_ambiguity, range_result)，语义与原内联块等价。"""
    ambiguity: Dict[str, Any] = dict(NO_AMBIGUITY)
    for handler in SEMANTIC_RANGE_HANDLERS:
        result = handler.range_ambiguity(ctx)
        if result and result.get("detected"):
            ambiguity = result
            break

    range_result = None
    for handler in SEMANTIC_RANGE_HANDLERS:
        strategy = handler.range_strategy(ctx)
        if strategy is not None:
            range_result = strategy
            break
    if range_result is None:
        range_result = json.loads(
            verify_range_logic(ctx.range_probe_value, ctx.kb_range, selected_candidate=ctx.selected_candidate)
        )

    for handler in SEMANTIC_RANGE_HANDLERS:
        range_result = handler.range_override(range_result, ctx, ambiguity)

    return ambiguity, range_result
