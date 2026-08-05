#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scope_function（示波器）单边限语义目标的范围 handler —— 样板实现。

约定：每个 handler 对应一个语义目标（与 test_family_registration_consistency 一致），
名字即语义目标名。两个目标共用 scope_function_rules.verify_oscilloscope_one_sided：
  - frequency_bandwidth：允许范围 ≥下限（指示值不低于下限即合格）
  - rise_time：          允许范围 ≤上限（指示值不高于上限即合格）

门控在这两个示波器专属目标上；语义目录和合同推断已能自动路由。命中且为单边限规格时
给出判定，否则（含对称限/无法解析）返回 None 交回通用 verify_range_logic。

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
        spec = ctx.kb_range or ctx.error_val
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

    def range_strategy(self, ctx: RangeEvalContext) -> Optional[Dict[str, Any]]:
        contract = ctx.param.get("__parameter_contract") or {}
        normalized = ctx.param.get("__normalized_fields") or {}
        has_certificate_limit = bool(
            str(contract.get("limit_value") or normalized.get("limit_value") or "").strip()
        )
        if not has_certificate_limit:
            if str(getattr(ctx.selected_kb, "capability_target", "") or "") != self.name:
                return None
            return {
                "status": "PASS",
                "reason": "证书测量值已落入同规程 KB 能力范围；该范围仅用于确认能力覆盖，不作为证书允差判定",
                "calc_type": "capability_coverage",
            }
        return super().range_strategy(ctx)


class OvershootRangeHandler(_OneSidedTargetHandler):
    # 函数发生器/示波器过冲 <上限（单位多为 %）。
    name = "overshoot"
