#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scope_function（示波器）单边限语义目标的范围 handler —— 样板实现。

约定：每个 handler 对应一个语义目标（与 test_family_registration_consistency 一致），
名字即语义目标名。两个目标共用 scope_function_rules.verify_oscilloscope_one_sided：
  - frequency_bandwidth：允许范围 ≥下限（指示值不低于下限即合格）
  - rise_time：          允许范围 ≤上限（指示值不高于上限即合格）

本 handler 只处理 KB 认可范围本身为单边限的情形。证书行里的单边验收限由 evaluation
层独立检查，不能用它替代 KB 范围检查。KB 范围不是单边限时返回 None，交回通用
verify_range_logic。

scope owner 扩展指引：新增单边/复合判据 → 往 scope_function_rules.py 加纯函数，
按本文件范式再加一个 handler（name=语义目标），并在 registry.py 登记。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from .base import RangeEvalContext, SemanticRangeHandlerBase
from ..scope_function_rules import verify_oscilloscope_one_sided


class _OneSidedTargetHandler(SemanticRangeHandlerBase):
    """门控在单个语义目标上的单边限 handler 基类。"""

    name = ""  # 子类覆盖为具体语义目标名

    def range_strategy(self, ctx: RangeEvalContext) -> Optional[Dict[str, Any]]:
        if str(getattr(ctx.selected_kb, "capability_target", "") or "") != self.name:
            return None
        # 这里只判断 CNAS/KB 认可范围。证书 error/limit 属于独立验收层，
        # 不得作为 KB 范围的后备规格，否则会混淆两种比较。
        spec = ctx.kb_range
        result = verify_oscilloscope_one_sided(ctx.measure_val, spec)
        # 对称限/无法识别为单边限 → 交回通用引擎（与 InputSensitivity handler 一致的回落约定）
        if result.get("status") == "REVIEW" and "非单边限" in result.get("reason", ""):
            return None
        return result


class FrequencyBandwidthRangeHandler(_OneSidedTargetHandler):
    name = "frequency_bandwidth"


class RiseTimeRangeHandler(_OneSidedTargetHandler):
    # 示波器 + 函数发生器共用：方波上升时间 ≤上限。
    name = "rise_time"


class OvershootRangeHandler(_OneSidedTargetHandler):
    # 函数发生器/示波器过冲 <上限（单位多为 %）。
    name = "overshoot"
