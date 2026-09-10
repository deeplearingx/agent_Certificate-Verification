#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""参数核验批处理编排（L7）。

从 parameter.py 抽出（Phase 15）：证书参数收集、单证书 agentic 批处理
（run_agentic_batch）、错误/复核行构建与行合并。行为等价的 verbatim 迁移；
依赖底层解析/语义/选择/评估/LLM 辅助能力，绝不反向 import parameter.py。
"""

import hashlib
import re
import time
from typing import Any, Dict, List, Optional

from langchain_app.core import LLMClient, VerificationReport

from ..foundation.text_utils import coerce_text as _coerce_text
from ..parsing.parser_core import extract_basis_code
from ..knowledge.semantic import (
    KbCapability,
    select_basis_with_audit,
    _extract_frequency_hz_from_text,
)
from ..knowledge.rules import SEMANTIC_TARGET_WHITELIST
from ..rule_sets import ParameterRuleContext
from ..rule_sets.adapters import (
    resolve_instrument_parameter_adapter,
    uses_specialized_parameter_path,
)
from ..foundation.param_access import _get_parameter_contract, _get_parser_meta
from ..parsing.param_fields import (
    _extract_param_condition_text,
    _extract_param_measure_value,
    _extract_param_reference_value,
    _extract_param_error_value,
    _extract_param_point_value,
    _extract_param_limit_value,
    _extract_param_cert_u,
)
from ..rule_sets.reference_oscillator_rules import (
    _is_structured_flat_reference_oscillator_param,
    _is_reference_frequency_param,
)
from ..rule_sets.input_sensitivity_rules import (
    _resolve_input_sensitivity_business_override,
)
from ..rule_sets.cnas_scope_rules import (
    CNAS_SCOPE_EXCLUSION_MARKS,
    contains_cnas_scope_marker,
)
from ..rule_sets.adapters import (
    DEFAULT_PARAMETER_ADAPTER,
    resolve_instrument_parameter_adapter,
)
from ..knowledge.kb_adapter import (
    _candidate_matches_frequency_point,
    _fallback_select_kb_entry,
    _format_normalized_axis_value,
)
from .report_render import (
    _format_explanation_block,
    _format_reason_summary,
    _simplify_review_reason_text,
    _summarize_check_result,
    _summarize_source_anomaly,
    _summarize_semantic_ambiguity,
    _resolve_match_display_value,
    _build_table_row_dict,
    _classify_review_reason,
    PARAM_RESULT_TABLE_HEADER,
    _row_evaluation_record,
    _row_review_reason_type,
    _row_anomaly_flags,
    _row_to_markdown_line,
)
from ..foundation.param_types import (
    ParamCheckRow,
    BatchExecutionResult,
    LLMAuditorBudget,
)
from ..judgment.evaluation import (
    _evaluate_selected_kb_results,
    _resolve_selected_kb_status,
    _build_point_key,
    _build_evaluation_record,
    _record_to_param_check_row,
)
from ..llm_assist.runtime import (
    _normalized_fields_for_llm,
    _run_parameter_planner,
    _run_parameter_semantic_auditor,
)


STANDARD_PARAMETER_PARSE_SOURCES = frozenset(
    {
        "html_table",
        "html_table_inline",
        "pdf_text_geometry_table",
    }
)


def _contains_cnas_scope_marker(value: Any) -> bool:
    """Return whether a cached row still contains a CNAS scope mark.

    The parser writes ``__cnas_scope`` for new JSON files.  Older cached JSON
    files may not have that field, but the raw uncertainty/details text still
    contains ``▽``.  Checking nested row fields here keeps the business rule
    stable across cache versions and prevents an old cache from turning an
    out-of-scope point into a false FAIL.
    """
    if isinstance(value, str):
        return contains_cnas_scope_marker(value)
    if isinstance(value, dict):
        return any(_contains_cnas_scope_marker(item) for item in value.values())
    if isinstance(value, (list, tuple, set)):
        return any(_contains_cnas_scope_marker(item) for item in value)
    return False


def _is_cnas_out_of_scope_row(param: Dict[str, Any]) -> bool:
    """Resolve the per-row CNAS scope mark, including legacy cached JSON."""
    if not isinstance(param, dict):
        return False
    if _coerce_text(param.get("__cnas_scope")).lower() == "out_of_scope":
        return True
    parser_meta = _get_parser_meta(param)
    if _coerce_text(parser_meta.get("cnas_scope_mark")) in CNAS_SCOPE_EXCLUSION_MARKS:
        return True
    # Only inspect row-local fields; the document-level parser metadata may
    # contain unrelated notes and must not mark every row as out of scope.
    for key in (
        "测量值",
        "项目名称",
        "点位",
        "数据明细",
        "详细数据",
        "__normalized_fields",
        "__parameter_contract",
    ):
        if _contains_cnas_scope_marker(param.get(key)):
            return True
    return False


def _get_document_parser_meta(cert_root: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(cert_root, dict):
        return {}
    value = cert_root.get("__document_parser_meta")
    return value if isinstance(value, dict) else {}


def _is_nonstandard_parameter_parse_source(parse_source: Any) -> bool:
    source = _coerce_text(parse_source, "")
    return bool(source and source not in STANDARD_PARAMETER_PARSE_SOURCES)


def _row_uses_standard_parameter_layout(param: Dict[str, Any]) -> bool:
    parse_source = _coerce_text(_get_parser_meta(param).get("parse_source"), "")
    if parse_source in STANDARD_PARAMETER_PARSE_SOURCES:
        return True
    return _is_structured_flat_reference_oscillator_param(param)


def _resolve_document_parameter_review_reason(
    cert_root: Dict[str, Any],
    params: List[Dict[str, Any]],
) -> str:
    document_meta = _get_document_parser_meta(cert_root)
    nonstandard_sources: List[str] = []

    if params and all(_row_uses_standard_parameter_layout(param) for param in params):
        return ""

    if document_meta.get("has_nonstandard_parameter_layout"):
        raw_sources = document_meta.get("nonstandard_parameter_parse_sources") or document_meta.get(
            "parameter_parse_sources"
        ) or []
        if isinstance(raw_sources, list):
            nonstandard_sources.extend(
                sorted(
                    {
                        _coerce_text(source, "")
                        for source in raw_sources
                        if _is_nonstandard_parameter_parse_source(source)
                    }
                )
            )
        review_reason = _coerce_text(document_meta.get("parameter_review_reason"))
        if review_reason:
            return review_reason

    if not nonstandard_sources:
        nonstandard_sources = sorted(
            {
                _coerce_text(_get_parser_meta(param).get("parse_source"), "")
                for param in params
                if not _row_uses_standard_parameter_layout(param)
                and _is_nonstandard_parameter_parse_source(_get_parser_meta(param).get("parse_source"))
            }
        )

    if not nonstandard_sources:
        return ""

    source_text = ", ".join(nonstandard_sources)
    return (
        "参数区未按标准表格形态解析"
        f"（parse_source={source_text}），为避免自动误判，当前跳过参数自动核验，建议人工核验"
    )


def _build_error_rows_for_params(
    params: List[Dict[str, Any]],
    *,
    basis_code: str,
    reason: str,
    batch_label: str = "Batch 0",
    batch_index: int = 0,
) -> List[ParamCheckRow]:
    rows: List[ParamCheckRow] = []
    for row_index, param in enumerate(params, 1):
        param_name = _coerce_text(param.get("param_name"), "unknown") or "unknown"
        point_value = _extract_param_point_value(param) or _coerce_text(param.get("点位"), "N/A") or "N/A"
        condition_text = _extract_param_condition_text(param) or "N/A"
        match_value = _extract_param_measure_value(param)
        cert_u = _extract_param_cert_u(param) or "N/A"
        cert_error = _extract_param_error_value(param) or "N/A"
        limit_text = _extract_param_limit_value(param) or "N/A"
        row_reason = _format_explanation_block([f"`待人工核验` {reason}"])
        row_dict = _build_table_row_dict(
            point_value=point_value,
            param_name=param_name,
            condition_text=condition_text,
            kb_code="无",
            kb_item="N/A",
            match_value=_coerce_text(match_value, "N/A") or "N/A",
            range_text="N/A",
            cert_error=cert_error,
            limit_text=limit_text,
            cert_u=cert_u,
            kb_u="N/A",
            status="ERROR",
            reason=row_reason,
        )
        point_key = _build_point_key(
            param=param,
            param_name=param_name,
            match_value=row_dict["证书匹配项"],
            point_value=point_value,
            measure_value=match_value,
        )
        record = _build_evaluation_record(
            basis_code=basis_code,
            batch_label=batch_label,
            batch_index=batch_index,
            row_index=row_index,
            cert_index=int(param.get("__cert_index", row_index) or row_index),
            param_name=param_name,
            point_key=point_key,
            match_value=row_dict["证书匹配项"],
            point_value=point_value,
            status="ERROR",
            reason=row_reason,
            display_fields=row_dict,
        )
        rows.append(_record_to_param_check_row(record))
    return rows


def _build_review_rows_for_params(
    params: List[Dict[str, Any]],
    *,
    basis_code: str,
    reason: str,
    batch_label: str = "Batch 0",
    batch_index: int = 0,
) -> List[ParamCheckRow]:
    rows: List[ParamCheckRow] = []
    for row_index, param in enumerate(params, 1):
        param_name = _coerce_text(param.get("param_name"), "unknown") or "unknown"
        point_value = _extract_param_point_value(param) or _coerce_text(param.get("点位"), "N/A") or "N/A"
        condition_text = _extract_param_condition_text(param) or "N/A"
        match_value = _extract_param_measure_value(param)
        cert_u = _extract_param_cert_u(param) or "N/A"
        cert_error = _extract_param_error_value(param) or "N/A"
        limit_text = _extract_param_limit_value(param) or "N/A"
        row_reason = _format_explanation_block([f"`待人工核验` {reason}"])
        row_dict = _build_table_row_dict(
            point_value=point_value,
            param_name=param_name,
            condition_text=condition_text,
            kb_code="无",
            kb_item="N/A",
            match_value=_coerce_text(match_value, "N/A") or "N/A",
            range_text="N/A",
            cert_error=cert_error,
            limit_text=limit_text,
            cert_u=cert_u,
            kb_u="N/A",
            status="REVIEW",
            reason=row_reason,
        )
        point_key = _build_point_key(
            param=param,
            param_name=param_name,
            match_value=row_dict["证书匹配项"],
            point_value=point_value,
            measure_value=match_value,
        )
        record = _build_evaluation_record(
            basis_code=basis_code,
            batch_label=batch_label,
            batch_index=batch_index,
            row_index=row_index,
            cert_index=int(param.get("__cert_index", row_index) or row_index),
            param_name=param_name,
            point_key=point_key,
            match_value=row_dict["证书匹配项"],
            point_value=point_value,
            status="REVIEW",
            reason=row_reason,
            anomaly_flags=("kb_missing",),
            display_fields=row_dict,
        )
        rows.append(_record_to_param_check_row(record))
    return rows


def _build_profile_direct_decision_row(
    param: Dict[str, Any],
    decision: Dict[str, Any],
    *,
    basis_code: str,
    batch_label: str,
    batch_index: int,
    row_index: int,
) -> ParamCheckRow:
    """Build a result owned by an exact-profile specialized rule.

    These decisions intentionally bypass KB and the shared three-comparator
    path (for example, counter input-sensitivity data-quality checks).
    """

    param_name = _coerce_text(param.get("param_name"), "unknown") or "unknown"
    point_value = _extract_param_point_value(param) or _coerce_text(param.get("点位"), "N/A") or "N/A"
    condition_text = _extract_param_condition_text(param) or "N/A"
    measure_val = _extract_param_measure_value(param)
    match_value = _coerce_text(measure_val, "N/A") or "N/A"
    status = _coerce_text(decision.get("status"), "REVIEW").upper() or "REVIEW"
    reason = _coerce_text(decision.get("reason"), "专属规则未给出说明")
    contract = _get_parameter_contract(param)

    row_dict = _build_table_row_dict(
        point_value=point_value,
        param_name=param_name,
        condition_text=condition_text,
        kb_code="不适用",
        kb_item="输入灵敏度数据质量检查",
        match_value=match_value,
        range_text="不适用",
        cert_error="不适用",
        limit_text="不适用",
        cert_u="不适用",
        kb_u="不适用",
        status=status,
        reason=reason,
    )
    row_dict.update(
        {
            "specialized_parameter_path": True,
            "special_rule_id": _coerce_text(decision.get("rule_id")),
            "comparison_skipped": list(
                decision.get("comparison_skipped")
                or ["range", "error", "uncertainty"]
            ),
            "data_quality_checked_fields": dict(decision.get("checked_fields") or {}),
        }
    )
    point_key = _build_point_key(
        param=param,
        param_name=param_name,
        match_value=match_value,
        point_value=point_value,
        measure_value=measure_val,
    )
    evaluation_record = _build_evaluation_record(
        basis_code=basis_code,
        batch_label=batch_label,
        batch_index=batch_index,
        row_index=row_index,
        cert_index=int(param.get("__cert_index", row_index) or row_index),
        param_name=param_name,
        point_key=point_key,
        match_value=match_value,
        point_value=point_value,
        status=status,
        reason=reason,
        semantic_target=_coerce_text(contract.get("semantic_target")),
        semantic_subtype=_coerce_text(contract.get("semantic_subtype")),
        anomaly_flags=tuple(decision.get("anomaly_flags") or ()),
        display_fields=row_dict,
    )
    return _record_to_param_check_row(evaluation_record)


REVIEW_REASON_LABELS = {
    "kb_coverage_gap": "KB覆盖缺口",
    "source_field_gap": "源字段缺口",
    "semantic_ambiguity": "语义/选择歧义",
    "other_review": "其他待核验",
}


def _build_merged_reason(rows: List[ParamCheckRow], final_status: str, final_rationale: str) -> str:
    basis_states = ", ".join(f"{row.basis_code}:{row.status}" for row in rows)
    specialized_path = any(
        bool(row.raw_row.get("specialized_parameter_path")) for row in rows
    )
    if specialized_path and len(rows) == 1:
        row = rows[0]
        lines = [f"`最终结论` {row.basis_code}:{final_status}"]
        detail = _coerce_text(row.reason)
        if detail:
            lines.append(f"`三项比较` {detail}")
        return _format_explanation_block(lines)

    lines = [f"`归并结论` {final_rationale}", f"`依据状态` {basis_states}"]

    if specialized_path and final_status == "PASS":
        pass_notes = [
            f"{row.basis_code}:{_coerce_text(row.reason)}"
            for row in rows
            if _coerce_text(row.status).upper() == "PASS" and _coerce_text(row.reason)
        ]
        if pass_notes:
            lines.append("`PASS比较明细` " + "；".join(pass_notes))

    if final_status == "REVIEW":
        review_notes: List[str] = []
        review_types: Dict[str, int] = {}

        for row in rows:
            if _coerce_text(row.status).upper() != "REVIEW":
                continue
            reason_text = _simplify_review_reason_text(row.reason)
            if not reason_text:
                continue
            reason_type = _row_review_reason_type(row)
            review_types[reason_type] = review_types.get(reason_type, 0) + 1
            review_notes.append(f"{row.basis_code}:{reason_text}")

        if review_types:
            type_summary = "；".join(
                f"{REVIEW_REASON_LABELS.get(reason_type, reason_type)}:{count}"
                for reason_type, count in sorted(review_types.items(), key=lambda item: item[0])
            )
            lines.append(f"`REVIEW分类` {type_summary}")

        if review_notes:
            # 只在 REVIEW 场景展开原始原因，便于人工复核时直接定位根因。
            lines.append("`REVIEW原因` " + "；".join(review_notes))

    return _format_explanation_block(lines)


def _select_representative_row(rows: List[ParamCheckRow], final_status: str) -> ParamCheckRow:
    preferred = [row for row in rows if row.status == final_status]
    return preferred[0] if preferred else rows[0]


def _merge_param_rows(rows: List[ParamCheckRow]) -> List[ParamCheckRow]:
    grouped: Dict[str, List[ParamCheckRow]] = {}
    for row in rows:
        grouped.setdefault(row.point_key, []).append(row)

    merged_rows: List[ParamCheckRow] = []
    for point_key, point_rows in grouped.items():
        ordered_rows = sorted(point_rows, key=lambda item: (item.cert_index, item.basis_code, item.batch_index, item.row_index))
        statuses = {row.status for row in ordered_rows}

        if "PASS" in statuses:
            final_status = "PASS"
            final_rationale = "至少一个依据判定为 PASS，因此最终按 PASS 归并"
        elif "FAIL" in statuses and all(
            row.status == "FAIL"
            or (
                row.status == "REVIEW"
                and (
                    "kb_missing" in _row_anomaly_flags(row)
                    or _row_review_reason_type(row) == "kb_coverage_gap"
                )
            )
            for row in ordered_rows
        ):
            # A KB coverage gap in another listed basis is not contrary
            # evidence once a same-point, same-basis candidate has completed
            # a deterministic comparison. Source-field and semantic REVIEWs
            # still block FAIL because they can undermine comparability.
            final_status = "FAIL"
            final_rationale = "至少一个可比依据判定为 FAIL，其余依据仅为KB覆盖缺口，因此最终按 FAIL 归并"
        elif "REVIEW" in statuses:
            final_status = "REVIEW"
            final_rationale = "没有 PASS，但存在 REVIEW，因此最终按 REVIEW 归并"
        elif statuses == {"FAIL"}:
            final_status = "FAIL"
            final_rationale = "所有命中的依据均为 FAIL，因此最终按 FAIL 归并"
        elif statuses == {"ERROR"}:
            final_status = "ERROR"
            final_rationale = "所有命中的依据均为 ERROR，因此最终按 ERROR 归并"
        else:
            final_status = "REVIEW"
            final_rationale = "依据结果存在混合异常，无法证明全 FAIL 或明确 PASS，按 REVIEW 兜底"

        representative = _select_representative_row(ordered_rows, final_status)
        merged_reason = _build_merged_reason(ordered_rows, final_status, final_rationale)
        merged_row_dict = dict(representative.raw_row)
        merged_row_dict["判定"] = final_status
        merged_row_dict["说明"] = merged_reason
        merged_review_reason_type = ""
        if final_status == "REVIEW":
            review_types = {
                _row_review_reason_type(row)
                for row in ordered_rows
                if _coerce_text(row.status).upper() == "REVIEW"
            }
            review_types.discard("")
            if len(review_types) == 1:
                merged_review_reason_type = next(iter(review_types))
            elif len(review_types) > 1:
                merged_review_reason_type = "other_review"
        representative_record = _row_evaluation_record(representative)
        anomaly_flags = sorted(
            {
                flag
                for row in ordered_rows
                for flag in _row_anomaly_flags(row)
            }
        )
        merged_record = _build_evaluation_record(
            basis_code="MERGED",
            batch_label=representative.param_name,
            batch_index=representative.batch_index,
            row_index=representative.row_index,
            cert_index=representative.cert_index,
            param_name=representative.param_name,
            point_key=point_key,
            match_value=representative.match_value,
            point_value=representative.point_value,
            status=final_status,
            reason=merged_reason,
            semantic_target=getattr(representative_record, "semantic_target", ""),
            semantic_subtype=getattr(representative_record, "semantic_subtype", ""),
            axis_family=getattr(representative_record, "axis_family", ""),
            axis_value=getattr(representative_record, "axis_value", ""),
            selected_candidate_id=getattr(representative_record, "selected_candidate_id", ""),
            candidate_target=getattr(representative_record, "candidate_target", ""),
            candidate_primary_quantity=getattr(representative_record, "candidate_primary_quantity", ""),
            selected_target_relation=getattr(representative_record, "selected_target_relation", ""),
            anomaly_flags=anomaly_flags,
            planner_summary=getattr(representative_record, "planner_summary", {}),
            semantic_auditor_summary=getattr(representative_record, "semantic_auditor_summary", {}),
            display_fields=merged_row_dict,
            review_reason_type=merged_review_reason_type,
        )
        merged_rows.append(_record_to_param_check_row(merged_record))

    return sorted(merged_rows, key=lambda item: (item.cert_index, item.param_name, item.point_key))


def collect_certificate_params(cert_root: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    兼容两种证书参数结构：
    1) 新版（行式）：依据参数_中间数据 = [{项目名称, 数据明细{...}}, ...]
    2) 旧版（列式）：参数名作为键，值是列表/对象
    """
    all_params = []
    try:
        row_based = cert_root.get("依据参数_中间数据")
        if row_based is None:
            row_based = cert_root.get("properties", {}).get("依据参数_中间数据")
        if isinstance(row_based, list):
            for row in row_based:
                if not isinstance(row, dict):
                    continue
                project_name = _coerce_text(row.get("项目名称") or row.get("测量值") or row.get("param_name"))
                param_name = project_name.strip()
                detail = row.get("数据明细", {}) or {}
                if not param_name or not isinstance(detail, dict) or not detail:
                    continue
                point = {
                    "param_name": param_name,
                    "项目名称": project_name,
                    "schema_version": row.get("schema_version"),
                    "__normalized_fields": row.get("__normalized_fields", {}) if isinstance(row.get("__normalized_fields"), dict) else {},
                    "__parameter_contract": row.get("__parameter_contract", {}) if isinstance(row.get("__parameter_contract"), dict) else {},
                    "__parser_meta": row.get("__parser_meta", {}) if isinstance(row.get("__parser_meta"), dict) else {},
                }
                point.update(detail)
                all_params.append(point)
            if all_params:
                return all_params
    except Exception:
        pass
    try:
        props = cert_root["properties"]["证书列表"]["items"]["properties"]
    except KeyError:
        props = cert_root
    param_names = []
    for k in props.keys():
        if k.startswith("依据参数_") and "点位" not in k and "数据明细" not in k:
            param_names.append(k)
    if not param_names:
        for k in props.keys():
            if k.startswith("依据参数_") and "点位" in k:
                base = k.replace("点位", "").rstrip("_")
                if base not in param_names:
                    param_names.append(base)
    if not param_names:
        return []
    max_len = 0
    for base in param_names:
        key = f"{base}_点位"
        if key in props:
            val = props.get(key, [])
            if isinstance(val, list):
                max_len = max(max_len, len(val))
    if max_len == 0:
        max_len = 1
    for i in range(max_len):
        point = {}
        for base in param_names:
            short_name = base.replace("依据参数_", "")
            val = None
            for suffix in ["", "_点位", "_值", "_误差", "_不确定度"]:
                key = f"{base}{suffix}"
                if key in props:
                    arr = props.get(key, [])
                    if isinstance(arr, list) and i < len(arr):
                        val = arr[i]
                        break
                    elif arr:
                        val = arr
                        break
            if val is not None:
                point[short_name] = val
            point["param_name"] = short_name
        if point:
            all_params.append(point)
    return all_params


def _unique_param_names(params: List[Dict]) -> List[str]:
    """获取唯一参数名列表"""
    seen = set()
    names = []
    for p in params:
        n = p.get("param_name", "unknown")
        if n not in seen:
            seen.add(n)
            names.append(n)
    return names


def _collect_param_tables(batch_contents: List[str], batch_expected_params: Dict[int, List[str]]) -> Dict[str, List[str]]:
    """收集参数表格"""
    param_to_table = {}
    for content in batch_contents:
        if not content or "|" not in content:
            continue
        lines = content.splitlines()
        current_param = None
        current_table = []
        in_table = False
        for line in lines:
            if line.startswith("### 参数："):
                if current_param and current_table:
                    if current_param not in param_to_table:
                        param_to_table[current_param] = []
                    param_to_table[current_param].extend(current_table)
                current_param = line.replace("### 参数：", "").strip()
                current_table = []
                continue
            if line.startswith("|"):
                if not in_table:
                    in_table = True
                current_table.append(line)
            elif in_table:
                in_table = False
        if current_param and current_table:
            if current_param not in param_to_table:
                param_to_table[current_param] = []
                param_to_table[current_param].extend(current_table)
    return param_to_table


def _extract_detail_table_lines(batch_md: str) -> List[str]:
    """从单个批次报告中提取参数明细表格行。

    当前 batch 报告的结构是:
    - 章节标题: ``## 参数核验详情``
    - 紧接着一张 Markdown 表
    - 后面可能还有空行或其他内容

    这个 helper 只提取该详情表，避免把其他汇总表或说明段落算进统计。
    """
    if not batch_md:
        return []

    lines = batch_md.splitlines()
    start_idx = None
    for idx, line in enumerate(lines):
        if "## 参数核验详情" in line:
            start_idx = idx + 1
            break

    if start_idx is None:
        return []

    table_lines: List[str] = []
    in_table = False
    for line in lines[start_idx:]:
        stripped = line.strip()
        if stripped.startswith("|"):
            in_table = True
            table_lines.append(line)
            continue
        if in_table:
            break

    return table_lines


def _summarize_table_statuses(table_lines: List[str]) -> Dict[str, int]:
    """统计表格状态"""
    result = {
        "pass": 0,
        "fail": 0,
        "total": 0,
        "kb_missing_fail": 0,
        "kb_missing_review": 0,
        "field_gap_review": 0,
        "semantic_review": 0,
        "other_review": 0,
        "real_fail": 0,
        "review": 0,
    }
    if not table_lines:
        return result
    in_table = False
    idx_judge = None
    idx_note = None
    header_cols = []

    def split_row(line: str) -> List[str]:
        raw = line.strip()
        if raw.startswith("|"):
            raw = raw[1:]
        if raw.endswith("|"):
            raw = raw[:-1]
        return [c.strip() for c in raw.split("|")]

    for line in table_lines:
        if line.strip().startswith("|") and "判定" in line:
            in_table = True
            header_cols = split_row(line)

            def find_idx(name: str):
                try:
                    return header_cols.index(name)
                except ValueError:
                    return None

            idx_judge = find_idx("判定")
            idx_note = find_idx("说明")
            continue
        if in_table and re.match(r"^\s*\|\s*-{2,}", line):
            continue
        if in_table and line.strip().startswith("|") and idx_judge is not None:
            cols = split_row(line)
            if len(cols) <= idx_judge:
                continue
            judge = cols[idx_judge].strip().upper()
            note = cols[idx_note].strip() if (idx_note is not None and idx_note < len(cols)) else ""
            result["total"] += 1
            if "PASS" in judge:
                result["pass"] += 1
            elif "FAIL" in judge:
                reason_type = _classify_review_reason(note)
                if reason_type == "kb_coverage_gap":
                    result["review"] += 1
                    result["kb_missing_fail"] += 1
                    result["kb_missing_review"] += 1
                else:
                    result["fail"] += 1
                    result["real_fail"] += 1
            elif "REVIEW" in judge:
                result["review"] += 1
                reason_type = _classify_review_reason(note)
                if reason_type == "kb_coverage_gap":
                    result["kb_missing_review"] += 1
                elif reason_type == "source_field_gap":
                    result["field_gap_review"] += 1
                elif reason_type == "semantic_ambiguity":
                    result["semantic_review"] += 1
                else:
                    result["other_review"] += 1
            continue
        if in_table and not line.strip().startswith("|"):
            in_table = False
    return result


def run_agentic_batch(
    llm_client: Optional[LLMClient],
    llm_client_error: Optional[Dict[str, str]],
    batch_params: List[Dict],
    kb_items: List[Dict],
    instrument: str,
    criterion: str,
    cfg: Any,
    batch_index: int,
    semantic_auditor_budget: Optional[LLMAuditorBudget] = None,
    rule_context: Optional[ParameterRuleContext] = None,
) -> BatchExecutionResult:
    """
    运行单个批次的 Agentic 核验
    """
    client = llm_client
    report = VerificationReport()
    report.set_header(
        source_name=criterion,
        model=getattr(cfg, "model", ""),
        temperature=getattr(cfg, "temperature", 0.0),
        topk=getattr(cfg, "topk", 3),
    )

    report.add_section("## 参数核验详情")
    report.add_section("")
    if rule_context is not None:
        trace_context = rule_context.to_trace()
        report.add_section(
            f"> Rule set: {trace_context.get('rule_set_id', 'N/A')} | "
            f"Profiles: {', '.join(rule_context.profile_ids) or 'generic.default'}"
        )
        report.add_section("")
    report.add_section("| " + " | ".join(PARAM_RESULT_TABLE_HEADER) + " |")
    report.add_section("| " + " | ".join(["---"] * len(PARAM_RESULT_TABLE_HEADER)) + " |")

    rows: List[ParamCheckRow] = []
    planner_traces: List[Dict[str, Any]] = []
    semantic_whitelist = (
        tuple(rule_context.semantic_whitelist)
        if rule_context is not None
        else SEMANTIC_TARGET_WHITELIST
    )
    specialized_path = uses_specialized_parameter_path(rule_context)
    instrument_adapter = (
        resolve_instrument_parameter_adapter(
            rule_context,
            criterion,
            instrument=instrument,
        )
        if specialized_path
        else DEFAULT_PARAMETER_ADAPTER
    )
    effective_kb_items = (
        instrument_adapter.adapt_kb_entries(kb_items)
        if specialized_path
        else kb_items
    )
    effective_batch_params = (
        instrument_adapter.prepare_parameters(batch_params)
        if specialized_path
        else batch_params
    )

    if specialized_path and instrument_adapter is not DEFAULT_PARAMETER_ADAPTER:
        report.add_section(
            f"> Parameter adapter: {instrument_adapter.profile_id} "
            "(field/layout adaptation enabled; shared judgment retained)"
        )
        report.add_section("")

    for idx, source_param in enumerate(effective_batch_params, 1):
        param = (
            instrument_adapter.adapt_parameter(source_param, rule_context)
            if specialized_path
            else source_param
        )
        param_name = param.get("param_name", "unknown")
        point_text = str(param)
        point_value = _extract_param_point_value(param) or _coerce_text(param.get("点位"), "N/A") or "N/A"
        condition_text = _extract_param_condition_text(param) or "N/A"
        if specialized_path:
            condition_text = (
                instrument_adapter.resolve_report_condition_text(param, condition_text)
                or "N/A"
            )
        measure_val = _extract_param_measure_value(param)
        reference_val = _extract_param_reference_value(param)
        error_val = _extract_param_error_value(param)
        if specialized_path:
            error_val = instrument_adapter.resolve_error_probe(param, error_val)
        cert_u = _extract_param_cert_u(param)

        if specialized_path:
            direct_decision = instrument_adapter.resolve_direct_decision(param)
            if direct_decision is not None:
                row = _build_profile_direct_decision_row(
                    param,
                    direct_decision,
                    basis_code=criterion,
                    batch_label=f"Batch {batch_index}",
                    batch_index=batch_index,
                    row_index=idx,
                )
                rows.append(row)
                report.add_section(_row_to_markdown_line(idx, row))
                continue
        # 语义层不再依赖自由文本抢 token，结构化数值优先。
        selection_context = " ".join(
            part
            for part in [
                f"点位:{point_value}" if point_value and point_value != "N/A" else "",
                f"测量值:{measure_val}" if measure_val else "",
                f"标准值:{reference_val}" if reference_val else "",
                f"误差:{error_val}" if error_val else "",
                point_text,
            ]
            if part
        ).strip()
        reference_point_hz = _extract_frequency_hz_from_text(selection_context) if _is_reference_frequency_param(param_name, selection_context, cert_u) else None
        range_result: Dict[str, Any] = {}
        error_result: Dict[str, Any] = {}
        u_result: Dict[str, Any] = {}
        anomaly_flags: List[str] = []

        # 选择依据
        selection_result = None
        try:
            selection_result = select_basis_with_audit(
                param_name=param_name,
                point_text=selection_context,
                cert_u=cert_u,
                kb_entries=effective_kb_items,
                basis_code=criterion,
                section_label=param_name,
                measure_value=measure_val,
                reference_value=reference_val,
                error_value=error_val,
                point_value=point_value if point_value != "N/A" else "",
                parameter_contract=_get_parameter_contract(param),
                parser_meta=_get_parser_meta(param),
                semantic_whitelist=semantic_whitelist,
            )
            selected_candidate = selection_result.selected_candidate
            selected_kb = selection_result.selected[0] if selection_result.selected else None
        except Exception:
            selected_candidate = None
            selected_kb = None
            selection_result = None

        normalized_fields = _normalized_fields_for_llm(param)
        parser_meta = _get_parser_meta(param)
        planner_execution = _run_parameter_planner(
            llm_client=client,
            llm_client_error=llm_client_error,
            cfg=cfg,
            criterion=criterion,
            batch_index=batch_index,
            param=param,
            param_name=param_name,
            selection_result=selection_result,
            kb_items=effective_kb_items,
            point_blob=point_text,
            selection_context=selection_context,
            normalized_fields=normalized_fields,
            parser_meta=parser_meta,
            measure_val=measure_val,
            reference_val=reference_val,
            error_val=error_val,
            point_value=point_value,
            semantic_whitelist=semantic_whitelist,
        )
        selection_result = planner_execution.selection_result
        selected_candidate = planner_execution.selected_candidate
        selected_kb = planner_execution.selected_kb
        adapter_rejected_candidate = False
        if specialized_path and selected_kb is not None:
            candidate_target = _coerce_text(
                getattr(selected_kb, "capability_target", "")
            )
            # Fallback candidates are intentionally untyped and are handled by
            # the local fallback policy; do not let an optional adapter erase
            # them.  Typed candidates, however, must obey the instrument
            # adapter's physical-quantity guard.
            if (
                candidate_target != "fallback"
                and not instrument_adapter.candidate_is_compatible(param, selected_kb)
            ):
                selected_candidate = None
                selected_kb = None
                adapter_rejected_candidate = True
        active_selection_context = planner_execution.selection_context or selection_context
        planner_note = planner_execution.note
        if planner_execution.trace:
            planner_traces.append(planner_execution.trace)

        if selected_candidate and reference_point_hz is not None:
            if not _candidate_matches_frequency_point(active_selection_context, selected_candidate.source or {}):
                selected_candidate = None
                selected_kb = None
        elif selected_kb and reference_point_hz is not None:
            if not _candidate_matches_frequency_point(active_selection_context, selected_kb.source or {}):
                selected_kb = None

        allow_fallback = not extract_basis_code(criterion)
        if selected_kb is None and allow_fallback:
            fallback_entry = _fallback_select_kb_entry(
                param_name=param_name,
                measure_val=measure_val,
                error_val=error_val,
                cert_u=cert_u,
                kb_items=effective_kb_items,
            )
            if fallback_entry and (reference_point_hz is None or _candidate_matches_frequency_point(selection_context, fallback_entry)):
                selected_kb = KbCapability(
                    measured=str(fallback_entry.get("measured", "") or ""),
                    capability_target="fallback",
                    primary_quantity="unknown",
                    result_quantity="unknown",
                    condition_axis=None,
                    uncertainty_kind="UNKNOWN",
                    source=fallback_entry,
                )
                selected_candidate = None

        input_sensitivity_override = (
            _resolve_input_sensitivity_business_override(
                param_name=param_name,
                selection_result=selection_result,
                measure_val=measure_val or condition_text or point_text,
                cert_u=cert_u,
                error_val=error_val,
                limit_val=_extract_param_limit_value(param),
            )
            if not _is_cnas_out_of_scope_row(param)
            and not specialized_path
            else None
        )

        if input_sensitivity_override is not None:
            override_status, override_reason = input_sensitivity_override
            notes = []
            cert_point = getattr(selection_result, "cert_point", None) if selection_result is not None else None
            if cert_point is not None:
                notes.append(f"`semantic_target` {getattr(cert_point, 'semantic_target', 'unknown') or 'unknown'}")
                notes.append(f"`axis_family` {getattr(cert_point, 'axis_family', 'N/A') or 'N/A'}")
                notes.append(
                    "`axis_value` "
                    + _format_normalized_axis_value(
                        getattr(cert_point, "axis_value", None),
                        getattr(cert_point, "axis_family", None),
                    )
                )
            notes.append(f"`业务规则` {override_reason}")
            if planner_note:
                notes.append(planner_note)
            row_dict = _build_table_row_dict(
                point_value=point_value,
                param_name=param_name,
                condition_text=condition_text,
                kb_code="无",
                kb_item="N/A",
                match_value=_coerce_text(measure_val or condition_text, "N/A") or "N/A",
                range_text="N/A",
                cert_error=_coerce_text(error_val, "N/A") or "N/A",
                limit_text=_extract_param_limit_value(param) or "N/A",
                cert_u=cert_u or "N/A",
                kb_u="N/A",
                status=override_status,
                reason=_format_explanation_block(notes),
            )
        elif selected_kb:
            evaluation = _evaluate_selected_kb_results(
                selection_result=selection_result,
                selected_candidate=selected_candidate,
                selected_kb=selected_kb,
                param=param,
                measure_val=measure_val,
                reference_val=reference_val,
                error_val=error_val,
                cert_u=cert_u,
                rule_context=rule_context,
            )
            kb_source = evaluation["kb_source"]
            kb_range = evaluation["kb_range"]
            kb_u = evaluation["kb_u"]
            kb_code = evaluation["kb_code"]
            kb_measured = evaluation["kb_measured"]
            display_limit = evaluation["display_limit"]
            range_probe_value = evaluation["range_probe_value"]
            uncertainty_probe_value = evaluation["uncertainty_probe_value"]
            uncertainty_gate = evaluation["uncertainty_gate"]
            source_anomaly = evaluation["source_anomaly"]
            semantic_ambiguity = evaluation["semantic_ambiguity"]
            range_result = evaluation["range_result"]
            error_result = evaluation["error_result"]
            u_result = evaluation["u_result"]

            semantic_auditor_execution = _run_parameter_semantic_auditor(
                llm_client=client,
                llm_client_error=llm_client_error,
                cfg=cfg,
                criterion=criterion,
                batch_index=batch_index,
                param=param,
                param_name=param_name,
                selection_result=selection_result,
                parser_meta=parser_meta,
                normalized_fields=normalized_fields,
                point_blob=point_text,
                selection_context=active_selection_context,
                selected_kb=selected_kb,
                kb_items=effective_kb_items,
                measure_val=measure_val,
                reference_val=reference_val,
                error_val=error_val,
                point_value=point_value,
                range_result=range_result,
                error_result=error_result,
                u_result=u_result,
                source_anomaly=source_anomaly,
                semantic_ambiguity=semantic_ambiguity,
                budget=semantic_auditor_budget,
                semantic_whitelist=semantic_whitelist,
            )
            selection_result = semantic_auditor_execution.selection_result
            if semantic_auditor_execution.applied:
                selected_candidate = semantic_auditor_execution.selected_candidate
                selected_kb = semantic_auditor_execution.selected_kb
                evaluation = _evaluate_selected_kb_results(
                    selection_result=selection_result,
                    selected_candidate=selected_candidate,
                    selected_kb=selected_kb,
                    param=param,
                    measure_val=measure_val,
                    reference_val=reference_val,
                    error_val=error_val,
                    cert_u=cert_u,
                    rule_context=rule_context,
                )
                kb_source = evaluation["kb_source"]
                kb_range = evaluation["kb_range"]
                kb_u = evaluation["kb_u"]
                kb_code = evaluation["kb_code"]
                kb_measured = evaluation["kb_measured"]
                display_limit = evaluation["display_limit"]
                range_probe_value = evaluation["range_probe_value"]
                uncertainty_probe_value = evaluation["uncertainty_probe_value"]
                uncertainty_gate = evaluation["uncertainty_gate"]
                source_anomaly = evaluation["source_anomaly"]
                semantic_ambiguity = evaluation["semantic_ambiguity"]
                range_result = evaluation["range_result"]
                error_result = evaluation["error_result"]
                u_result = evaluation["u_result"]
            semantic_auditor_note = semantic_auditor_execution.note
            if semantic_auditor_execution.trace:
                planner_traces.append(semantic_auditor_execution.trace)

            # 综合判定
            status = _resolve_selected_kb_status(
                range_result,
                error_result,
                u_result,
                source_anomaly,
                semantic_ambiguity,
            )
            # A per-item ▽ mark is an explicit user-approved exception: the
            # result is outside CNAS scope, so a KB/U comparison must not
            # turn that item into FAIL.  Keep the raw evidence but report the
            # business outcome as PASS.
            if _is_cnas_out_of_scope_row(param):
                status = "PASS"
                source_anomaly = {"detected": False, "reason": ""}
                semantic_ambiguity = {"detected": False, "reason": ""}
                range_result = {"status": "PASS", "reason": "非CNAS认可范围，按业务规则跳过KB范围判定"}
                error_result = {"status": "PASS", "reason": "非CNAS认可范围，按业务规则跳过KB误差判定"}
                u_result = {"status": "PASS", "reason": "非CNAS认可范围，按业务规则跳过KB不确定度判定"}
            selected_target_relation = _coerce_text(
                getattr(getattr(selection_result, "audit", None), "selected_target_relation", "")
            )
            if source_anomaly.get("detected"):
                anomaly_flags.append("source_anomaly")
            if semantic_ambiguity.get("detected"):
                anomaly_flags.append("reference_probe_ambiguity")
            if not _coerce_text(_extract_param_limit_value(param)):
                anomaly_flags.append("missing_limit")
            if selected_target_relation == "fallback_cross_target":
                anomaly_flags.append("fallback_cross_target")

            notes = [
                _summarize_source_anomaly(source_anomaly),
                _summarize_semantic_ambiguity(semantic_ambiguity),
                _summarize_check_result("范围", range_result),
                _summarize_check_result("误差", error_result),
                _summarize_check_result("不确定度", u_result),
            ]

            match_value = _resolve_match_display_value(selected_kb, measure_val, range_probe_value) or "N/A"
            cert_error_display = _coerce_text(error_val, "N/A") or "N/A"
            if specialized_path:
                match_value = (
                    instrument_adapter.resolve_report_match_value(param, match_value)
                    or "N/A"
                )
                cert_error_display = (
                    instrument_adapter.resolve_report_cert_error(
                        param,
                        error_result,
                        cert_error_display,
                    )
                    or "N/A"
                )
            explanation = _format_reason_summary(notes)
            row_dict = _build_table_row_dict(
                point_value=point_value,
                param_name=param_name,
                condition_text=condition_text,
                kb_code=kb_code,
                kb_item=kb_measured,
                match_value=match_value,
                range_text=kb_range,
                cert_error=cert_error_display,
                limit_text=display_limit,
                cert_u=cert_u or "N/A",
                kb_u=kb_u,
                status=status,
                reason=explanation,
            )
        elif _is_cnas_out_of_scope_row(param):
            # The triangle is a certificate-level scope marker, not a KB
            # selection result.  Apply the approved PASS override even when
            # no compatible KB item was selected (for example, an old cache
            # whose row was not routed to a capability candidate).
            row_dict = _build_table_row_dict(
                point_value=point_value,
                param_name=param_name,
                condition_text=condition_text,
                kb_code="无",
                kb_item="N/A",
                match_value=_coerce_text(measure_val or reference_val, "N/A") or "N/A",
                range_text="N/A",
                cert_error=_coerce_text(error_val, "N/A") or "N/A",
                limit_text=_extract_param_limit_value(param) or "N/A",
                cert_u=cert_u or "N/A",
                kb_u="N/A",
                status="PASS",
                reason=_format_explanation_block(
                    ["`业务规则` 证书测量点带 ▽，按非CNAS认可范围规则跳过KB判定并判定PASS"]
                ),
            )
        else:
            review_reason = (
                instrument_adapter.resolve_uncovered_reason(param)
                or "KB无对应参数，需人工核验"
            )
            if adapter_rejected_candidate:
                review_reason = (
                    "适配器拒绝了跨物理量 KB 候选；"
                    "未找到同目标、同条件的能力项，需人工核验"
                )
            semantic_auditor_execution = _run_parameter_semantic_auditor(
                llm_client=client,
                llm_client_error=llm_client_error,
                cfg=cfg,
                criterion=criterion,
                batch_index=batch_index,
                param=param,
                param_name=param_name,
                selection_result=selection_result,
                parser_meta=parser_meta,
                normalized_fields=normalized_fields,
                point_blob=point_text,
                selection_context=active_selection_context,
                selected_kb=selected_kb,
                kb_items=effective_kb_items,
                measure_val=measure_val,
                reference_val=reference_val,
                error_val=error_val,
                point_value=point_value,
                range_result=None,
                error_result=None,
                u_result=None,
                source_anomaly=None,
                semantic_ambiguity=None,
                budget=semantic_auditor_budget,
                semantic_whitelist=semantic_whitelist,
            )
            selection_result = semantic_auditor_execution.selection_result
            semantic_auditor_note = semantic_auditor_execution.note
            if semantic_auditor_execution.trace:
                planner_traces.append(semantic_auditor_execution.trace)
            try:
                audit = selection_result.audit
                cert_point = selection_result.cert_point if selection_result is not None else None
                reason_parts = []
                if audit.rationale:
                    reason_parts.append(_simplify_review_reason_text(audit.rationale))
                elif cert_point is not None and getattr(cert_point, "normalization_notes", None):
                    reason_parts.append("参数归一化后仍无法稳定匹配，需人工核验")
                if reason_parts:
                    review_reason = _format_reason_summary(reason_parts)
            except Exception:
                pass
            if specialized_path:
                review_reason = (
                    instrument_adapter.resolve_uncovered_reason(param)
                    or review_reason
                )
            anomaly_flags.append("kb_missing")
            match_value = _coerce_text(measure_val, "N/A") or "N/A"
            cert_error_display = _coerce_text(error_val, "N/A") or "N/A"
            if specialized_path:
                # No-KB rows must still use instrument-specific field roles.
                # For example, oscilloscope overshoot is a measured result,
                # not a certificate error, even when no CNAS row is selected.
                match_value = (
                    instrument_adapter.resolve_report_match_value(param, match_value)
                    or "N/A"
                )
                cert_error_display = (
                    instrument_adapter.resolve_report_cert_error(
                        param,
                        {},
                        cert_error_display,
                    )
                    or "N/A"
                )
            row_dict = _build_table_row_dict(
                point_value=point_value,
                param_name=param_name,
                condition_text=condition_text,
                kb_code="无",
                kb_item="N/A",
                match_value=match_value,
                range_text="N/A",
                cert_error=cert_error_display,
                limit_text=_extract_param_limit_value(param) or "N/A",
                cert_u=cert_u or "N/A",
                kb_u="N/A",
                status="REVIEW",
                reason=_format_reason_summary([review_reason]),
            )

        if specialized_path:
            row_dict["specialized_parameter_path"] = True

        planner_summary = dict(getattr(getattr(selection_result, "audit", None), "planner_summary", {}) or {})
        if planner_summary:
            row_dict.update(
                {
                    "planner_mode": _coerce_text(planner_summary.get("planner_mode"), "shadow") or "shadow",
                    "planner_action": _coerce_text(planner_summary.get("planner_action"), "abstain") or "abstain",
                    "planner_semantic_target": _coerce_text(planner_summary.get("planner_semantic_target"), ""),
                    "planner_candidate_ids": list(planner_summary.get("planner_candidate_ids") or []),
                    "planner_confidence": planner_summary.get("planner_confidence"),
                    "planner_reason": _coerce_text(planner_summary.get("planner_reason"), ""),
                    "planner_takeover_score": planner_summary.get("planner_takeover_score"),
                    "planner_takeover_threshold": planner_summary.get("planner_takeover_threshold"),
                    "planner_parser_risk": _coerce_text(planner_summary.get("planner_parser_risk"), ""),
                    "planner_takeover_basis": _coerce_text(
                        planner_summary.get("planner_takeover_basis"),
                        "deterministic_retained",
                    ),
                }
            )

        semantic_auditor_summary = dict(getattr(getattr(selection_result, "audit", None), "semantic_auditor_summary", {}) or {})
        if semantic_auditor_summary:
            row_dict.update(
                {
                    "semantic_auditor_mode": _coerce_text(semantic_auditor_summary.get("semantic_auditor_mode"), "shadow") or "shadow",
                    "semantic_auditor_triggered": True,
                    "semantic_auditor_reason": _coerce_text(semantic_auditor_summary.get("semantic_auditor_reason"), ""),
                    "semantic_auditor_confidence": semantic_auditor_summary.get("semantic_auditor_confidence"),
                    "semantic_auditor_suggested_target": _coerce_text(semantic_auditor_summary.get("semantic_auditor_suggested_target"), ""),
                    "semantic_auditor_issue_type": _coerce_text(semantic_auditor_summary.get("semantic_auditor_issue_type"), ""),
                    "semantic_auditor_takeover_basis": _coerce_text(semantic_auditor_summary.get("semantic_auditor_takeover_basis"), "shadow_retained") or "shadow_retained",
                    "semantic_auditor_replay_selected_candidate_id": _coerce_text(semantic_auditor_summary.get("semantic_auditor_replay_selected_candidate_id"), ""),
                    "semantic_auditor_replay_rationale": _coerce_text(semantic_auditor_summary.get("semantic_auditor_replay_rationale"), ""),
                }
            )

        cert_point = getattr(selection_result, "cert_point", None) if selection_result is not None else None
        point_key = _build_point_key(
            param=param,
            param_name=param_name,
            match_value=row_dict["证书匹配项"],
            point_value=point_value,
            measure_value=measure_val,
        )
        evaluation_record = _build_evaluation_record(
            basis_code=criterion,
            batch_label=f"Batch {batch_index}",
            batch_index=batch_index,
            row_index=idx,
            cert_index=int(param.get("__cert_index", idx) or idx),
            param_name=param_name,
            point_key=point_key,
            match_value=row_dict["证书匹配项"],
            point_value=point_value,
            status=row_dict["判定"],
            reason=row_dict["说明"],
            semantic_target=_coerce_text(getattr(cert_point, "semantic_target", "")),
            semantic_subtype=_coerce_text(getattr(cert_point, "semantic_subtype", "")),
            axis_family=_coerce_text(getattr(cert_point, "axis_family", "")),
            axis_value=(
                _format_normalized_axis_value(
                    getattr(cert_point, "axis_value", None),
                    getattr(cert_point, "axis_family", None),
                )
                if cert_point is not None
                else ""
            ),
            selected_candidate_id=_coerce_text(getattr(selected_candidate, "candidate_id", "")),
            candidate_target=_coerce_text(
                getattr(selected_candidate, "capability_target", "")
                or getattr(selected_kb, "capability_target", "")
            ),
            candidate_primary_quantity=_coerce_text(
                getattr(selected_candidate, "primary_quantity", "")
                or getattr(selected_kb, "primary_quantity", "")
            ),
            selected_target_relation=_coerce_text(
                getattr(getattr(selection_result, "audit", None), "selected_target_relation", "")
            ),
            range_result=range_result,
            error_result=error_result,
            u_result=u_result,
            anomaly_flags=anomaly_flags,
            planner_summary=planner_summary,
            semantic_auditor_summary=semantic_auditor_summary,
            display_fields=row_dict,
        )
        rows.append(_record_to_param_check_row(evaluation_record))
        report.add_section(_row_to_markdown_line(idx, rows[-1]))

    return BatchExecutionResult(markdown=report.render(), rows=rows, planner_traces=planner_traces)
