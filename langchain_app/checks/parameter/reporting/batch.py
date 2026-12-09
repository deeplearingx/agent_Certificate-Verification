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


def _source_semantic_family(value: Any) -> str:
    text = _coerce_text(value, "").lower()
    compact = re.sub(r"[\s()（）_\-]+", "", text)
    if any(token in compact for token in ("功率线性度", "powerlinearity", "linearityofpower")):
        return "power_linearity"
    if any(token in compact for token in ("功率电平", "回放功率", "powerlevel", "playbackpower")):
        return "power_level"
    families = (
        ("frequency", ("频率", "frequency", "freq")),
        ("amplitude", ("幅度", "amplitude")),
        ("period", ("周期", "时间间隔", "period", "time interval")),
        ("phase_noise", ("相位噪声", "phase noise")),
        ("voltage", ("电压", "voltage")),
        ("current", ("电流", "current")),
        ("impedance", ("阻抗", "impedance")),
        ("sensitivity", ("灵敏度", "sensitivity")),
    )
    matches = [name for name, tokens in families if any(token in compact for token in tokens)]
    return matches[0] if len(matches) == 1 else ""


def _warning_scope(warning: Dict[str, Any]) -> str:
    page = warning.get("page")
    table = warning.get("table")
    if isinstance(page, int) and isinstance(table, int):
        return "table"
    if isinstance(page, int):
        return "page"
    section = warning.get("section")
    return "section" if _source_semantic_family(section) else ""


def _warning_param_relation(warning: Dict[str, Any], param: Dict[str, Any]) -> Optional[bool]:
    """Return True/False when scoped evidence resolves a row, else None."""
    parser_meta = _get_parser_meta(param)
    row_page = parser_meta.get("source_page")
    row_table = parser_meta.get("source_table")
    warn_page = warning.get("page")
    warn_table = warning.get("table")

    if isinstance(warn_page, int) and isinstance(warn_table, int):
        if isinstance(row_page, int) and isinstance(row_table, int):
            if row_page != warn_page or row_table != warn_table:
                return False
            if warning.get("__verified_raw_row_scope"):
                raw_row = parser_meta.get("source_table_raw_row")
                return raw_row == warning.get("row") if isinstance(raw_row, int) else None
            return True
        if isinstance(row_page, int) and row_page != warn_page:
            return False
    elif isinstance(warn_page, int) and isinstance(row_page, int):
        if row_page != warn_page:
            return False
        if warn_table is None:
            return True

    warning_family = _source_semantic_family(warning.get("section"))
    if warning_family:
        row_text = " ".join(
            _coerce_text(param.get(key), "")
            for key in ("param_name", "项目名称", "测量值")
        )
        row_family = _source_semantic_family(row_text)
        if row_family:
            return warning_family == row_family
    return None


def _format_table_warning(warning: Dict[str, Any], *, scope: Optional[str] = None) -> str:
    page = warning.get("page")
    table = warning.get("table")
    section = _coerce_text(warning.get("section"), "")
    code = _coerce_text(warning.get("warning_code"), "TABLE_SOURCE_UNCONFIRMED")
    reason = _coerce_text(warning.get("reason"), "")
    parts = []
    if isinstance(page, int):
        parts.append(f"第{page}页")
    if isinstance(table, int):
        parts.append(f"表{table + 1}")
    if scope == "row" and isinstance(warning.get("row"), int):
        parts.append(f"原表第{warning['row'] + 1}行")
    if section:
        parts.append(section)
    parts.append(f"原因码 {code}")
    if scope:
        parts.append(f"影响范围 {scope}")
    if reason:
        parts.append(f"解析说明 {reason}")
    location = " / ".join(
        part for part in (f"PDF 第{page}页" if isinstance(page, int) else "", f"表{table + 1}" if isinstance(table, int) else "", f"原表第{warning['row'] + 1}行" if scope == "row" and isinstance(warning.get("row"), int) else "", section)
        if part
    )
    if location:
        parts.append(f"原文位置 {location}")
    return "；".join(parts)


def _uncertainty_review_reason_code(result: Dict[str, Any]) -> str:
    """Give uncertainty-only REVIEW rows a stable, traceable cause code."""
    explicit = _coerce_text(result.get("reason_code"))
    if explicit:
        return explicit
    mode = _coerce_text(result.get("comparison_mode")).lower()
    return {
        "rounding_ambiguity": "UNCERTAINTY_ROUNDING_AMBIGUITY",
        "sampling_time_kb_gap": "CMC_SAMPLING_TIME_MAPPING_MISSING",
        "relative_to_absolute_missing_reference": "UNCERTAINTY_REFERENCE_MISSING",
        "review_skip": "UNCERTAINTY_COMPARISON_UNRESOLVED",
    }.get(mode, "UNCERTAINTY_REVIEW_REQUIRED")


def _resolve_document_parameter_review_reason(
    cert_root: Dict[str, Any],
    params: List[Dict[str, Any]],
) -> str:
    document_meta = _get_document_parser_meta(cert_root)
    if document_meta.get("pdf_text_fallback"):
        return "PDF 使用 PyMuPDF 文本降级解析，表格内容可能缺失，参数需人工核验"
    warnings = document_meta.get("table_cell_warnings")
    if isinstance(warnings, list) and warnings:
        global_warnings: List[str] = []
        for raw_warning in warnings:
            if not isinstance(raw_warning, dict):
                global_warnings.append("表格警告元数据格式异常")
                continue
            scoped_warning = dict(raw_warning)
            scope = _warning_scope(scoped_warning)
            if not scope:
                global_warnings.append(_format_table_warning(raw_warning))
                continue
            if (scope == "table" and scoped_warning.get("warning_code") == "TABLE_CELL_SOURCE_CONFLICT"
                    and isinstance(scoped_warning.get("row"), int)):
                table_params = [param for param in params if _warning_param_relation(scoped_warning, param) is True]
                raw_rows = [_get_parser_meta(param).get("source_table_raw_row") for param in table_params]
                if raw_rows and all(isinstance(row, int) for row in raw_rows) and raw_rows.count(scoped_warning["row"]) == 1:
                    scoped_warning["__verified_raw_row_scope"] = True
                    scope = "row"
            unresolved = False
            for param in params:
                relation = _warning_param_relation(scoped_warning, param)
                if relation is True:
                    scoped = list(param.get("__table_cell_warnings") or [])
                    warning_copy = dict(scoped_warning)
                    warning_copy["scope"] = scope
                    if warning_copy not in scoped:
                        scoped.append(warning_copy)
                    param["__table_cell_warnings"] = scoped
                elif relation is None:
                    unresolved = True
            if unresolved:
                global_warnings.append(_format_table_warning(raw_warning, scope=scope))
        if global_warnings:
            return "PDF 表格来源警告无法可靠映射到参数行，参数需人工核验（" + "；".join(global_warnings[:3]) + "）"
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
        table_warnings = [
            warning for warning in (param.get("__table_cell_warnings") or [])
            if isinstance(warning, dict)
        ]
        effective_reason = reason
        reason_code = ""
        review_scope = ""
        evidence_location = ""
        if table_warnings:
            warning_notes = [_format_table_warning(w, scope=_coerce_text(w.get("scope"))) for w in table_warnings]
            effective_reason = "局部表格来源无法确认，受影响参数暂不自动判定；" + "；".join(warning_notes)
            reason_code = ";".join(
                dict.fromkeys(_coerce_text(w.get("warning_code"), "TABLE_SOURCE_UNCONFIRMED") for w in table_warnings)
            )
            review_scope = ";".join(dict.fromkeys(_coerce_text(w.get("scope"), "") for w in table_warnings if w.get("scope")))
            evidence_location = "; ".join(
                dict.fromkeys(
                    " / ".join(
                        part for part in (
                            f"PDF 第{w['page']}页" if isinstance(w.get("page"), int) else "",
                            f"表{w['table'] + 1}" if isinstance(w.get("table"), int) else "",
                            f"原表第{w['row'] + 1}行" if w.get("scope") == "row" and isinstance(w.get("row"), int) else "",
                            _coerce_text(w.get("section"), ""),
                        ) if part
                    )
                    for w in table_warnings
                )
            )
        review_reason_type = _classify_review_reason(effective_reason)
        row_reason = _format_explanation_block([f"`待人工核验` {effective_reason}"])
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
        if reason_code:
            row_dict.update({
                "review_reason_code": reason_code,
                "review_scope": review_scope,
                "evidence_location": evidence_location,
            })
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
            anomaly_flags=("kb_missing",) if review_reason_type == "kb_coverage_gap" else (),
            display_fields=row_dict,
            review_reason_type=review_reason_type,
            review_reason_code=reason_code,
            review_scope=review_scope,
            evidence_location=evidence_location,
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

        source_conflict = any(
            row.status == "REVIEW" and (
                "source_anomaly" in _row_anomaly_flags(row)
                or _coerce_text(row.review_reason_code).startswith("TABLE_")
            )
            for row in ordered_rows
        )
        if source_conflict:
            final_status = "REVIEW"
            final_rationale = "该测量点的原始数据存在冲突，所有依据均需人工复核"
        elif "PASS" in statuses:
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
        if final_status == "PASS":
            passing_rows = [row for row in ordered_rows if row.status == "PASS"]
            merged_row_dict["policy_pass"] = all(
                any(marker in (row.reason or _coerce_text(row.raw_row.get("说明"))) for marker in (
                    "按非CNAS认可范围规则跳过KB判定",
                    "非CNAS认可范围，按业务规则跳过KB范围判定",
                    "按输入灵敏度特殊规则",
                    "输入灵敏度类参数仅检查文本是否存在乱码",
                ))
                for row in passing_rows
            )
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
            review_reason_code=representative.review_reason_code,
            review_scope=representative.review_scope,
            evidence_location=representative.evidence_location,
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
        if source_param.get("__table_cell_warnings"):
            warning_row = _build_review_rows_for_params(
                [source_param],
                basis_code=criterion,
                reason="",
                batch_label=f"Batch {batch_index}",
                batch_index=batch_index,
            )[0]
            warning_row.row_index = idx
            if warning_row.evaluation_record is not None:
                warning_row.evaluation_record.row_index = idx
            rows.append(warning_row)
            report.add_section(_row_to_markdown_line(idx, warning_row))
            continue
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
        applied_field_bindings = dict(planner_execution.applied_field_bindings or {})
        if planner_execution.effective_param is not None:
            # Live planner takeovers carry an isolated parameter copy whose
            # canonical fields are bound to verified source cells. Re-read all
            # values from that copy so every later comparator and report uses
            # the exact values used by formal replay; the raw source row stays
            # untouched for audit.
            param = planner_execution.effective_param
            point_value = _extract_param_point_value(param) or "N/A"
            condition_text = _extract_param_condition_text(param) or "N/A"
            measure_val = _extract_param_measure_value(param)
            reference_val = _extract_param_reference_value(param)
            error_val = _extract_param_error_value(param)
            if specialized_path:
                error_val = instrument_adapter.resolve_error_probe(param, error_val)
            cert_u = _extract_param_cert_u(param)
            normalized_fields = _normalized_fields_for_llm(param)
            parser_meta = _get_parser_meta(param)
            reference_point_hz = (
                _extract_frequency_hz_from_text(active_selection_context)
                if _is_reference_frequency_param(param_name, active_selection_context, cert_u)
                else None
            )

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
            date_policy = getattr(cfg, "cnas_effective_date_policy", "strict")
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
                cnas_effective_date_policy=date_policy,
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
            capability_date_result = evaluation.get("capability_date_result") or {}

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
                    cnas_effective_date_policy=date_policy,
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
                capability_date_result = evaluation.get("capability_date_result") or {}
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
                capability_date_result=capability_date_result,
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
                _coerce_text(capability_date_result.get("reason")),
            ]
            date_evidence = kb_source.get("__date_evidence") or {}
            if date_evidence.get("生效日期") and date_evidence.get("source_page"):
                notes.append(
                    f"能力附件 PDF 第 {date_evidence['source_page']} 页，"
                    f"条目生效日期 {date_evidence['生效日期']}"
                )

            review_code = ""
            if status == "REVIEW":
                if capability_date_result.get("status") == "REVIEW":
                    review_code = _coerce_text(capability_date_result.get("reason_code"))
                if not review_code:
                    review_code = _coerce_text(range_result.get("reason_code"))
                if not review_code and u_result.get("status") == "REVIEW":
                    review_code = _uncertainty_review_reason_code(u_result)
            parser_meta = _get_parser_meta(param)
            location_parts = []
            if isinstance(parser_meta.get("source_page"), int):
                location_parts.append(f"证书 PDF 第{parser_meta['source_page']}页")
            if isinstance(parser_meta.get("source_table"), int):
                location_parts.append(f"表{parser_meta['source_table'] + 1}")
            if isinstance(parser_meta.get("source_table_row"), int):
                location_parts.append(f"解析行{parser_meta['source_table_row']}")
            evidence_location = " / ".join(location_parts)
            if review_code:
                notes.append(f"原因码 {review_code}")
                if evidence_location:
                    notes.append(f"原文位置 {evidence_location}")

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
            if review_code:
                row_dict.update({
                    "review_reason_code": review_code,
                    "review_scope": "point",
                    "evidence_location": evidence_location,
                })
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
        if applied_field_bindings:
            planner_summary["applied_field_bindings"] = applied_field_bindings
            row_dict["planner_field_bindings"] = applied_field_bindings
            binding_note = "字段绑定复算：" + "; ".join(
                f"{target} ← {item.get('source_header', '')} = {item.get('source_value', '')}"
                for target, item in applied_field_bindings.items()
            )
            row_dict["说明"] = _format_explanation_block(
                [_coerce_text(row_dict.get("说明")), binding_note]
            )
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
            review_reason_code=_coerce_text(row_dict.get("review_reason_code")),
            review_scope=_coerce_text(row_dict.get("review_scope")),
            evidence_location=_coerce_text(row_dict.get("evidence_location")),
        )
        rows.append(_record_to_param_check_row(evaluation_record))
        report.add_section(_row_to_markdown_line(idx, rows[-1]))

    return BatchExecutionResult(markdown=report.render(), rows=rows, planner_traces=planner_traces)
