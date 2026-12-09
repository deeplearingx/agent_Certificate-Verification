#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""参数核验共享数据类（types）。

从 parameter.py 抽出，集中承载评估记录、参数表行、批处理结果、planner/auditor 执行结果、
LLM 调用预算等数据容器。属最低层共享类型，被评估/编排/报告各层引用；不含业务逻辑
（仅 LLMAuditorBudget 带一个线程安全的配额扣减方法）。

依赖仅 dataclasses / typing / threading / semantic.KbCapability，不反向 import parameter.py。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Dict, List, Optional, Tuple

from ..knowledge.semantic import KbCapability


@dataclass
class EvaluationRecord:
    basis_code: str
    batch_label: str
    batch_index: int
    row_index: int
    cert_index: int
    param_name: str
    point_key: str
    match_value: str
    point_value: str
    status: str
    reason: str
    semantic_target: str = ""
    semantic_subtype: str = ""
    axis_family: str = ""
    axis_value: str = ""
    selected_candidate_id: str = ""
    candidate_target: str = ""
    candidate_primary_quantity: str = ""
    selected_target_relation: str = ""
    range_result: Dict[str, Any] = field(default_factory=dict)
    error_result: Dict[str, Any] = field(default_factory=dict)
    u_result: Dict[str, Any] = field(default_factory=dict)
    anomaly_flags: Tuple[str, ...] = field(default_factory=tuple)
    review_reason_type: str = ""
    planner_summary: Dict[str, Any] = field(default_factory=dict)
    semantic_auditor_summary: Dict[str, Any] = field(default_factory=dict)
    display_fields: Dict[str, str] = field(default_factory=dict)
    review_reason_code: str = ""
    review_scope: str = ""
    evidence_location: str = ""


@dataclass
class ParamCheckRow:
    basis_code: str
    batch_label: str
    batch_index: int
    row_index: int
    cert_index: int
    param_name: str
    point_key: str
    match_value: str
    point_value: str
    status: str
    reason: str
    kb_code: str
    kb_item: str
    range_text: str
    cert_error: str
    limit_text: str
    cert_u: str
    kb_u: str
    raw_row: Dict[str, str]
    review_reason_type: str = ""
    evaluation_record: Optional[EvaluationRecord] = None
    review_reason_code: str = ""
    review_scope: str = ""
    evidence_location: str = ""


@dataclass
class BatchExecutionResult:
    markdown: str
    rows: List[ParamCheckRow] = field(default_factory=list)
    planner_traces: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class PlannerExecutionResult:
    selection_result: Any
    selected_candidate: Optional[Any]
    selected_kb: Optional[KbCapability]
    selection_context: str
    note: str = ""
    trace: Optional[Dict[str, Any]] = None
    effective_param: Optional[Dict[str, Any]] = None
    applied_field_bindings: Dict[str, Dict[str, str]] = field(default_factory=dict)


@dataclass
class SemanticAuditorExecutionResult:
    selection_result: Any
    selected_candidate: Optional[Any] = None
    selected_kb: Optional[KbCapability] = None
    applied: bool = False
    note: str = ""
    trace: Optional[Dict[str, Any]] = None


@dataclass
class LLMAuditorBudget:
    max_calls: int
    used_calls: int = 0
    lock: Lock = field(default_factory=Lock)

    def try_consume(self) -> bool:
        with self.lock:
            if self.used_calls >= self.max_calls:
                return False
            self.used_calls += 1
            return True
