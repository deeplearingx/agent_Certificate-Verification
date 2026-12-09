#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CNAS 能力范围与证书验收限分离。

KB 的 ``measure_range_text`` 描述实验室获认可的能力覆盖范围。selector 已用它
筛掉范围外候选；在没有证书 ``limit_value`` 时，不能再把它当成证书允差重复比较。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import json

from .base import RangeEvalContext, SemanticRangeHandlerBase
from ...judgment.validator import verify_range_logic


def _has_certificate_limit(param: Dict[str, Any]) -> bool:
    contract = param.get("__parameter_contract") or {}
    normalized = param.get("__normalized_fields") or {}
    value = str(contract.get("limit_value") or normalized.get("limit_value") or "").strip()
    # 表头虽为“允许误差”，但单元格写 N/A 表示证书没有给出允差；
    # 不可把占位文本当作真实验收限，从而跳过 KB 能力覆盖核验。
    return bool(value and value.lower() not in {"n/a", "na", "none", "null", "-", "--"})


class _CapabilityScopeRangeHandler(SemanticRangeHandlerBase):
    """把已选中的同规程 CMC 能力项标记为已覆盖，而非验收限。"""

    name = ""

    def range_strategy(self, ctx: RangeEvalContext) -> Optional[Dict[str, Any]]:
        target = str(getattr(ctx.selected_kb, "capability_target", "") or "")
        if target != self.name or _has_certificate_limit(ctx.param):
            return None
        return {
            "status": "PASS",
            "reason": "证书测量值已落入同规程 KB 能力范围；该范围仅用于确认能力覆盖，不作为证书允差判定",
            "calc_type": "capability_coverage",
        }


class PowerAccuracyCapabilityScopeHandler(_CapabilityScopeRangeHandler):
    name = "power_accuracy"


class DynamicRangeCapabilityScopeHandler(SemanticRangeHandlerBase):
    name = "dynamic_range"

    def range_strategy(self, ctx: RangeEvalContext) -> Optional[Dict[str, Any]]:
        target = str(getattr(ctx.selected_kb, "capability_target", "") or "")
        if target != self.name or _has_certificate_limit(ctx.param):
            return None
        coverage = json.loads(verify_range_logic(ctx.range_probe_value, ctx.kb_range))
        if coverage.get("status") == "PASS":
            return {
                "status": "PASS",
                "reason": "证书测量值已落入同规程 KB 能力范围；该范围仅用于确认能力覆盖，不作为证书允差判定",
                "calc_type": "capability_coverage",
            }
        return {
            "status": "REVIEW",
            "reason": "证书测量点超出已选同规程 KB 的能力范围，未找到可覆盖能力项，不自动判定 FAIL",
            "calc_type": "capability_coverage_gap",
        }


class ModulationQualityCapabilityScopeHandler(DynamicRangeCapabilityScopeHandler):
    """EVM 等调制质量项目同样以 KB 范围确认 CMC 覆盖。"""

    name = "modulation_quality"


class CnrConsistencyCapabilityScopeHandler(DynamicRangeCapabilityScopeHandler):
    """载噪比一致性以 KB 范围确认 CMC 覆盖，不将能力下界当作证书允差 FAIL。"""

    name = "cnr_consistency"


class PositionConsistencyCapabilityScopeHandler(DynamicRangeCapabilityScopeHandler):
    """定位一致性以 KB 范围确认 CMC 覆盖，不将能力下界当作证书允差 FAIL。"""

    name = "position_consistency"


class TransmissionDelayCapabilityScopeHandler(_CapabilityScopeRangeHandler):
    name = "transmission_delay"


class TransmissionDelayConsistencyCapabilityScopeHandler(_CapabilityScopeRangeHandler):
    name = "transmission_delay_consistency"


class JitterCapabilityScopeHandler(_CapabilityScopeRangeHandler):
    name = "jitter"
