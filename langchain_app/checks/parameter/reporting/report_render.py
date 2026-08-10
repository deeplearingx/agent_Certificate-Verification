#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""参数核验报告渲染 / 摘要层（纯字符串格式化）。

从 parameter.py 抽出不依赖 ParamCheckRow 的渲染与摘要函数：范围/误差/不确定度/源异常/
语义歧义的检查结果摘要、复核原因归一与分类、说明块与统计行渲染、表格行字典构造等。

依赖均来自低层模块（text_utils / parser_core / semantic），不反向 import parameter.py，
避免循环依赖。依赖 ParamCheckRow 的行级表格渲染仍留在 parameter.py，待数据类抽出后再迁。
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..foundation.text_utils import coerce_text as _coerce_text
from ..parsing.parser_core import parse_value_with_unit, _normalize_unit_text
from ..knowledge.semantic import KbCapability
from ..foundation.param_types import ParamCheckRow, EvaluationRecord


def _escape_markdown_table_cell(value: Any) -> str:
    text = _coerce_text(value, "")
    if not text:
        return ""
    text = text.replace("\\", "\\\\")
    text = text.replace("\r\n", "<br>").replace("\n", "<br>").replace("\r", "<br>")
    text = text.replace("|", "\\|")
    return text
    if isinstance(value, list):
        parts = [_coerce_text(item) for item in value]
        joined = "; ".join(part for part in parts if part)
        return joined or default
    if isinstance(value, dict):
        for key in ("value", "text", "raw", "content", "data"):
            text = _coerce_text(value.get(key))
            if text:
                return text
        parts = []
        for key in ("type", "value"):
            item = value.get(key)
            if item not in (None, ""):
                parts.append(f"{key}={item}")
        return ", ".join(parts) if parts else default
    text = str(value).strip()
    return text or default


def _format_explanation_block(lines: List[str], max_len: int = 1200) -> str:
    cleaned = [_coerce_text(line) for line in lines if _coerce_text(line)]
    if not cleaned:
        return ""
    text = "<br>".join(cleaned)
    if len(text) <= max_len:
        return text
    truncated = text[:max_len].rstrip()
    if not truncated.endswith("..."):
        truncated += "..."
    return truncated


def _format_reason_summary(lines: List[str], max_len: int = 320) -> str:
    cleaned = [_coerce_text(line) for line in lines if _coerce_text(line)]
    if not cleaned:
        return ""
    text = "；".join(cleaned)
    if len(text) <= max_len:
        return text
    truncated = text[:max_len].rstrip()
    if not truncated.endswith("..."):
        truncated += "..."
    return truncated


def _simplify_review_reason_text(reason: str) -> str:
    text = _normalize_review_reason_text(reason)
    lowered = text.lower()
    if not text:
        return ""
    if any(
        token in lowered
        for token in (
            "same basis but no compatible candidate",
            "same basis missing kb subtype",
            "no candidate directly matches",
            "no compatible candidate",
            "kb无对应参数",
        )
    ):
        return "同规程下没有可直接匹配的KB条目，需人工核验"
    if "missing required fields" in lowered:
        return "证书缺少关键字段，需人工核验"
    if "unknown semantic" in lowered:
        return "参数语义不明确，需人工核验"
    if "unit family mismatch" in lowered:
        return "参数单位类型不匹配，需人工核验"
    if "fallback_cross_target" in lowered or "candidate uncertainty not directly comparable" in lowered:
        return "候选能力项可回退，但不确定度暂时无法直接比较，需人工核验"
    if "parser/source anomaly" in lowered or "source anomaly" in lowered:
        return "证书源数据前后不一致，需人工核验"
    return text


def _extract_comparison_from_reason(reason: str) -> Tuple[str, str]:
    text = _coerce_text(reason)
    if not text:
        return "", ""
    body_match = re.search(r":[A-Z]+\((.*)\)$", text)
    body = body_match.group(1) if body_match else text
    body = body.split("；", 1)[0].strip()

    discrete_pairs = (
        " 命中 KB 离散点 ",
        " 未命中 KB 离散点 ",
        " 在 ",
        " 不在 ",
        " <= ",
        " >= ",
        " < ",
        " > ",
        " 不满足 ",
    )
    for token in discrete_pairs:
        if token in body:
            left, right = body.split(token, 1)
            return left.strip(), right.strip()
    return "", ""


def _format_scalar_or_interval(value: Any) -> str:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return f"[{value[0]}, {value[1]}]"
    text = _coerce_text(value)
    return text


def _summarize_range_check(result: Dict[str, Any]) -> str:
    payload = dict(result or {})
    status = _coerce_text(payload.get("status")).upper()
    reason = _coerce_text(payload.get("reason"))
    lowered = reason.lower()
    if not status:
        return ""
    if _coerce_text(payload.get("calc_type")) == "capability_coverage":
        return "KB能力范围已覆盖（未将能力范围当作证书允差）"
    if _coerce_text(payload.get("calc_type")) == "capability_coverage_gap":
        return "KB能力范围未覆盖（证书测量点超出已选同规程 KB 能力范围）"
    if "skip" in lowered:
        return "范围信息不足，已跳过"

    compared_value, compared_target = _extract_comparison_from_reason(reason)
    if "对称范围核验" in reason or "对称限值核验" in reason:
        prefix = {
            "PASS": "范围比较PASS",
            "FAIL": "范围比较FAIL",
            "REVIEW": "范围比较REVIEW",
            "ERROR": "范围比较ERROR",
        }.get(status, "")
        if compared_value and compared_target:
            return f"{prefix}（证书测量点: {compared_value}；KB范围: {compared_target}）"
        return prefix

    if "离散点" in reason:
        prefix = {
            "PASS": "范围比较PASS",
            "FAIL": "范围比较FAIL",
            "REVIEW": "范围比较REVIEW",
            "ERROR": "范围比较ERROR",
        }.get(status, "")
        if compared_value and compared_target:
            return f"{prefix}（证书测量点: {compared_value}；KB离散点集: {compared_target}）"
        return prefix

    prefix = {
        "PASS": "范围比较PASS",
        "FAIL": "范围比较FAIL",
        "REVIEW": "范围比较REVIEW",
        "ERROR": "范围比较ERROR",
    }.get(status, "")
    if compared_value and compared_target:
        return f"{prefix}（证书测量点: {compared_value}；KB范围: {compared_target}）"
    return prefix


def _summarize_error_check(result: Dict[str, Any]) -> str:
    payload = dict(result or {})
    status = _coerce_text(payload.get("status")).upper()
    reason = _coerce_text(payload.get("reason")).lower()
    if not status:
        return ""
    target_source = _coerce_text(payload.get("comparison_target_source"))
    comparison_mode = _coerce_text(payload.get("comparison_mode"))
    if comparison_mode == "certificate_limit_not_applicable":
        return "误差比较不适用（该仪器子项未规定证书允许误差）"
    if comparison_mode == "not_applicable_missing_error":
        return "误差比较不适用（证书未提供error_value，本项跳过）"
    if comparison_mode == "not_applicable_zero_error":
        error_display = (
            _coerce_text(payload.get("certificate_error_value"))
            or _format_scalar_or_interval(payload.get("error_value"))
            or "0"
        )
        return (
            "误差比较不适用（"
            f"证书error_value: {error_display}，数值为0，本项跳过）"
        )
    if "skip" in reason:
        if target_source == "missing_certificate_error_limit":
            return "误差比较REVIEW（证书允许误差缺失，无法完成证书内部误差比较）"
        return "误差比较已跳过（比较字段或限值缺失）"

    err_display = (
        _coerce_text(payload.get("certificate_error_value"))
        or _format_scalar_or_interval(payload.get("error_value"))
    )
    limit_display = _format_scalar_or_interval(payload.get("limit_value"))
    if target_source == "missing_certificate_error_limit":
        return (
            "误差比较REVIEW（"
            f"证书error_value: {err_display or 'N/A'}；证书允许误差: 缺失）"
        )
    if payload.get("comparison_mode") == "certificate_one_sided_acceptance":
        one_sided_value = _format_scalar_or_interval(payload.get("error_value"))
        prefix = {
            "PASS": "证书单边验收比较PASS",
            "FAIL": "证书单边验收比较FAIL",
            "REVIEW": "证书单边验收比较REVIEW",
            "ERROR": "证书单边验收比较ERROR",
        }.get(status, "")
        if one_sided_value and limit_display:
            return f"{prefix}（证书测量值: {one_sided_value}；证书验收限: {limit_display}）"
        return prefix

    prefix = {
        "PASS": "误差比较PASS",
        "FAIL": "误差比较FAIL",
        "REVIEW": "误差比较REVIEW",
        "ERROR": "误差比较ERROR",
    }.get(status, "")
    if err_display and limit_display:
        if target_source == "certificate_error_limit":
            limit_display = _coerce_text(payload.get("certificate_limit")) or limit_display
            return (
                f"{prefix}（证书error_value: {err_display}；"
                f"证书允许误差: {limit_display}）"
            )
        return f"{prefix}（证书error_value: {err_display}；比较限值: {limit_display}）"
    return prefix


def _summarize_uncertainty_check(result: Dict[str, Any]) -> str:
    payload = dict(result or {})
    status = _coerce_text(payload.get("status")).upper()
    reason_raw = _coerce_text(payload.get("reason"))
    reason = reason_raw.lower()
    if not status:
        return ""
    if _coerce_text(payload.get("comparison_mode")) == "sampling_time_kb_gap":
        return "KB未给出与当前取样时间对应的CMC，需人工确认"
    if "skip compare" in reason or "skipped" in reason:
        return "不确定度按规则跳过比较"
    if "占空比证书 u(%)" in reason and "kb urel(%)" in reason:
        return (
            "不确定度需人工确认（证书 U(%) 为绝对百分点，"
            "KB Urel(%) 为相对不确定度，口径不同，未直接比较）"
        )
    if "not directly comparable" in reason or "需人工核验" in reason:
        return "不确定度暂时无法直接比较，需人工确认"

    cert_display = _coerce_text(payload.get("cert_u_display")) or _coerce_text(payload.get("cert_u"))
    kb_display = _coerce_text(payload.get("kb_u_display")) or _coerce_text(payload.get("kb_u"))
    prefix = {
        "PASS": "不确定度比较PASS",
        "FAIL": "不确定度比较FAIL",
        "REVIEW": "不确定度比较REVIEW",
        "ERROR": "不确定度比较ERROR",
    }.get(status, "")
    if cert_display and kb_display:
        return f"{prefix}（证书cert_u: {cert_display}；KB_U: {kb_display}）"
    return prefix


def _summarize_check_result(label: str, result: Optional[Dict[str, Any]]) -> str:
    payload = dict(result or {})
    status = _coerce_text(payload.get("status")).upper()
    reason = _coerce_text(payload.get("reason")).lower()
    if not status:
        return ""

    if label == "范围":
        return _summarize_range_check(payload)

    if label == "误差":
        return _summarize_error_check(payload)

    if label == "不确定度":
        return _summarize_uncertainty_check(payload)

    return ""


def _summarize_source_anomaly(source_anomaly: Dict[str, Any]) -> str:
    if not dict(source_anomaly or {}).get("detected"):
        return ""
    if _coerce_text(dict(source_anomaly or {}).get("severity")).upper() == "REVIEW":
        return _coerce_text(dict(source_anomaly or {}).get("reason")) or "证书源字段存在歧义，需人工确认"
    return "证书源数据前后不一致，需人工确认"


def _summarize_semantic_ambiguity(semantic_ambiguity: Dict[str, Any]) -> str:
    if not dict(semantic_ambiguity or {}).get("detected"):
        return ""
    return "证书条件不够明确，需人工确认"


def _resolve_match_display_value(
    selected_kb: Optional[KbCapability],
    measure_value: str,
    range_probe_value: str,
) -> str:
    probe_text = _coerce_text(range_probe_value)
    measure_text = _coerce_text(measure_value)
    if selected_kb and selected_kb.capability_target == "period_range" and probe_text:
        return probe_text
    return measure_text or probe_text


def _build_table_row_dict(
    *,
    point_value: str,
    param_name: str,
    condition_text: str = "",
    kb_code: str,
    kb_item: str,
    match_value: str,
    range_text: str,
    cert_error: str,
    limit_text: str,
    cert_u: str,
    kb_u: str,
    status: str,
    reason: str,
) -> Dict[str, str]:
    return {
        "点位": _coerce_text(point_value, "N/A") or "N/A",
        "测量点": _coerce_text(param_name, "unknown") or "unknown",
        "测试条件": _coerce_text(condition_text, "N/A") or "N/A",
        "KB编号": _coerce_text(kb_code, "无") or "无",
        "KB条目": _coerce_text(kb_item, "N/A") or "N/A",
        "证书匹配项": _coerce_text(match_value, "N/A") or "N/A",
        "范围": _coerce_text(range_text, "N/A") or "N/A",
        "证书误差": _coerce_text(cert_error, "N/A") or "N/A",
        "允许误差": _coerce_text(limit_text, "N/A") or "N/A",
        "证书U": _coerce_text(cert_u, "N/A") or "N/A",
        "KB_U": _coerce_text(kb_u, "N/A") or "N/A",
        "判定": _coerce_text(status, "REVIEW") or "REVIEW",
        "说明": _coerce_text(reason),
    }


def _normalize_review_reason_text(reason: str) -> str:
    text = _coerce_text(reason)
    if not text:
        return ""
    text = text.replace("<br>", " | ")
    return re.sub(r"^`[^`]+`\s*", "", text).strip()


def _classify_review_reason(reason: str) -> str:
    text = _normalize_review_reason_text(reason).lower()
    if not text:
        return "other_review"
    if any(
        token in text
        for token in (
            "kb无对应参数",
            "kb未覆盖",
            "kb能力范围未覆盖",
            "超出已选同规程 kb 能力范围",
            "未找到可覆盖能力项",
            "kb未给出与当前取样时间对应的cmc",
            "kb不确定度仅给出总区间",
            "知识库中找不到",
            "same basis missing kb subtype",
            "no candidates for basis code",
        )
    ):
        return "kb_coverage_gap"
    if "missing required fields" in text:
        return "source_field_gap"
    if "source anomaly" in text or "parser/source anomaly" in text:
        return "source_field_gap"
    if any(
        token in text
        for token in (
            "unknown semantic",
            "axis extraction ambiguous",
            "unit family mismatch",
            "same basis but no compatible candidate",
            "fallback period_range candidate for period_accuracy",
            "candidate uncertainty not directly comparable",
            "fallback cross target uncertainty comparison blocked",
            "period_accuracy fallback to period_range candidate",
        )
    ):
        return "semantic_ambiguity"
    return "other_review"


def _render_summary_lines(
    summary: Dict[str, int],
    total_expected: int,
    *,
    title: str = "## 📊 最终核验统计",
) -> List[str]:
    lines = [
        title,
        f"- **通过(PASS)**: {summary['pass']} 个测量点",
        f"- **失败(FAIL)**: {summary['fail']} 个测量点",
    ]
    policy_pass = int(summary.get("policy_pass", 0) or 0)
    if policy_pass > 0:
        lines.append(
            f"- **策略放行(PASS)**: {policy_pass} 个测量点（未执行 KB 数值比对）"
        )
    if summary["review"] > 0:
        lines.append(f"- **需人工复核(REVIEW)**: {summary['review']} 个测量点")
    if summary["error"] > 0:
        lines.append(f"- **错误(ERROR)**: {summary['error']} 个测量点")
    lines.append(f"- **总数**: {summary['total']} 个测量点")
    lines.append(f"- **KB未覆盖型待人工核验**: {summary['kb_missing_review']} 个测量点")
    lines.append(f"- **源字段缺口型待人工核验**: {summary['field_gap_review']} 个测量点")
    lines.append(f"- **语义/选择歧义型待人工核验**: {summary['semantic_review']} 个测量点")
    lines.append(f"- **其他待人工核验**: {summary['other_review']} 个测量点")
    lines.append(f"- **真实核验失败**: {summary['real_fail']} 个测量点")
    excluded_pass = int(summary.get("cnas_scope_excluded_pass", 0) or 0)
    if excluded_pass:
        lines.append(
            f"- **CNAS范围外专属规则PASS（▽）**: {excluded_pass} 个测量点"
        )
    pending = max(total_expected - summary["total"], 0)
    if pending > 0:
        lines.append("")
        lines.append(f"- **未完成**: {pending} 个测量点")
    if summary["total"] > 0:
        lines.append("")
        lines.append(f"- **通过率**: {(summary['pass'] / summary['total']) * 100:.1f}%")
    return lines


def _render_basis_preview_section(criterion: str, batch_markdowns: Dict[int, str]) -> List[str]:
    lines = [f"## 依据: {criterion}", "", "### Batch 详细报告"]
    for idx in sorted(batch_markdowns):
        lines.append(f"#### [批次] Batch {idx}")
        lines.append(batch_markdowns[idx])
        lines.append("\n---\n")
    return lines


# ---- 行级渲染（依赖 ParamCheckRow，Phase 12 从 parameter.py 归位）----
PARAM_RESULT_TABLE_HEADER = [
    "序号",
    "点位",
    "测量点",
    "测试条件",
    "KB编号",
    "KB条目",
    "证书匹配项",
    "范围",
    "证书误差",
    "允许误差",
    "证书U",
    "KB_U",
    "判定",
    "说明",
]


def _row_evaluation_record(row: ParamCheckRow) -> Optional[EvaluationRecord]:
    return getattr(row, "evaluation_record", None)


def _row_review_reason_type(row: ParamCheckRow) -> str:
    record = _row_evaluation_record(row)
    if record is not None and record.review_reason_type:
        return record.review_reason_type
    return row.review_reason_type or _classify_review_reason(row.reason)


def _row_anomaly_flags(row: ParamCheckRow) -> Tuple[str, ...]:
    record = _row_evaluation_record(row)
    if record is not None:
        return record.anomaly_flags
    return ()


def _row_to_markdown_line(display_index: int, row: ParamCheckRow) -> str:
    values = [
        str(display_index),
        row.raw_row.get("点位", "N/A"),
        row.raw_row.get("测量点", "unknown"),
        row.raw_row.get("测试条件", "N/A"),
        row.raw_row.get("KB编号", "无"),
        row.raw_row.get("KB条目", "N/A"),
        row.raw_row.get("证书匹配项", "N/A"),
        row.raw_row.get("范围", "N/A"),
        row.raw_row.get("证书误差", "N/A"),
        row.raw_row.get("允许误差", "N/A"),
        row.raw_row.get("证书U", "N/A"),
        row.raw_row.get("KB_U", "N/A"),
        row.raw_row.get("判定", row.status),
        row.raw_row.get("说明", row.reason),
    ]
    escaped = [_escape_markdown_table_cell(value) for value in values]
    return "| " + " | ".join(escaped) + " |"


def _render_param_rows_table(rows: List[ParamCheckRow]) -> List[str]:
    lines = [
        "| " + " | ".join(PARAM_RESULT_TABLE_HEADER) + " |",
        "| " + " | ".join(["---"] * len(PARAM_RESULT_TABLE_HEADER)) + " |",
    ]
    for idx, row in enumerate(rows, 1):
        lines.append(_row_to_markdown_line(idx, row))
    return lines


def _contains_rise_time_term(value: Any) -> bool:
    text = _coerce_text(value).lower()
    return "上升时间" in text or re.search(r"\b(?:rise|rising)[\s-]*time\b", text) is not None


def _contains_overshoot_term(value: Any) -> bool:
    text = _coerce_text(value).lower()
    return "过冲" in text or "overshoot" in text


def _row_semantic_target(row: ParamCheckRow) -> str:
    record = _row_evaluation_record(row)
    target = _coerce_text(getattr(record, "semantic_target", "")).lower()
    if target in {"rise_time", "overshoot"}:
        return target

    param_name = _coerce_text(row.param_name)
    param_name_lower = param_name.lower()
    if re.search(r"/\s*(?:过冲|overshoot)\s*$", param_name_lower):
        return "overshoot"
    if re.search(r"/\s*上升时间\s*$", param_name) or re.search(
        r"/\s*(?:(?:rise|rising)[\s-]*time)\s*$", param_name_lower
    ):
        return "rise_time"
    kb_item = _coerce_text(row.raw_row.get("KB条目")).lower()
    if _contains_rise_time_term(kb_item):
        return "rise_time"
    if "%" in _coerce_text(row.raw_row.get("证书匹配项")):
        return "overshoot"
    if _contains_rise_time_term(param_name) and _contains_overshoot_term(param_name):
        # Legacy reports kept the parent title only for Rise-Time rows.
        return "rise_time"
    return ""


def _oscilloscope_rise_overshoot_parent_name(row: ParamCheckRow) -> str:
    target = _row_semantic_target(row)
    if target not in {"rise_time", "overshoot"}:
        return ""
    name = _coerce_text(row.param_name)
    parent_name = re.sub(
        r"\s*/\s*(?:上升时间|过冲|(?:rise|rising)[\s-]*time|overshoot)\s*$",
        "",
        name,
        flags=re.IGNORECASE,
    ).strip()
    if not _contains_rise_time_term(parent_name):
        return ""
    # A combined title explicitly names both subitems.  A suffixed title may
    # omit “Overshoot” from the parent but still represents the same grouped
    # measurement family; sibling rows naturally share this parent key.
    if _contains_overshoot_term(parent_name) or parent_name != name:
        return parent_name
    return ""


def _is_oscilloscope_instrument_name(instrument_name: str) -> bool:
    text = _coerce_text(instrument_name).lower()
    return "示波" in text or "oscilloscope" in text or "oscillograph" in text


def _oscilloscope_grouped_result_sort_key(row: ParamCheckRow) -> Tuple[int, int, int, int]:
    channel = _coerce_text(row.raw_row.get("点位") or row.point_value)
    channel_match = re.search(r"\bCH\s*(\d+)\b", channel, flags=re.IGNORECASE)
    channel_number = int(channel_match.group(1)) if channel_match else 10**6
    target_rank = 0 if _row_semantic_target(row) == "rise_time" else 1
    return channel_number, target_rank, row.cert_index, row.row_index


def _render_oscilloscope_rise_overshoot_table(rows: List[ParamCheckRow]) -> List[str]:
    # Rise-Time 与 Overshoot 仍按通道成对排列，但必须复用全系统统一的
    # 参数核验结果表。这样既保留示波器证书的专属分组语义，也不会丢失
    # 范围、证书误差、KB_U、判定和说明等核验结果字段。
    ordered_rows = sorted(rows, key=_oscilloscope_grouped_result_sort_key)
    return _render_param_rows_table(ordered_rows)


def _resolve_review_reason_type(status: str, reason: str) -> str:
    if _coerce_text(status).upper() != "REVIEW":
        return ""
    return _classify_review_reason(reason)


def _summarize_structured_rows(rows: List[ParamCheckRow]) -> Dict[str, int]:
    summary = {
        "pass": 0,
        "fail": 0,
        "review": 0,
        "error": 0,
        "total": len(rows),
        "kb_missing_review": 0,
        "field_gap_review": 0,
        "semantic_review": 0,
        "other_review": 0,
        "real_fail": 0,
        "policy_pass": 0,
    }
    for row in rows:
        status = _coerce_text(row.status).upper()
        # Some batch adapters keep the human-readable business-rule reason
        # only in ``raw_row['说明']`` while ``row.reason`` contains the
        # compact evaluation summary.  Use both so policy PASS counts are
        # visible in the final report instead of silently becoming zero.
        note = row.reason or _coerce_text(row.raw_row.get("说明"))
        if status == "PASS":
            summary["pass"] += 1
            record = _row_evaluation_record(row)
            semantic_target = _coerce_text(
                getattr(record, "semantic_target", "") if record is not None else ""
            ).lower()
            policy_target = semantic_target == "input_sensitivity" or (
                "输入灵敏度" in _coerce_text(row.param_name)
                or "trigger sensitivity" in _coerce_text(row.param_name).lower()
            )
            if (
                "按输入灵敏度特殊规则" in note
                or "输入灵敏度类参数仅检查文本是否存在乱码" in note
                or policy_target
            ):
                summary["policy_pass"] += 1
        elif status == "FAIL":
            summary["fail"] += 1
            summary["real_fail"] += 1
        elif status == "ERROR":
            summary["error"] += 1
            # ERROR 也可能是 KB 未覆盖等原因导致的，需分类计数
            reason_type = _classify_review_reason(row.reason)
            if reason_type == "kb_coverage_gap":
                summary["kb_missing_review"] += 1
            elif reason_type == "source_field_gap":
                summary["field_gap_review"] += 1
            elif reason_type == "semantic_ambiguity":
                summary["semantic_review"] += 1
            else:
                summary["other_review"] += 1
        else:
            summary["review"] += 1
            reason_type = _row_review_reason_type(row)
            if reason_type == "kb_coverage_gap":
                summary["kb_missing_review"] += 1
            elif reason_type == "source_field_gap":
                summary["field_gap_review"] += 1
            elif reason_type == "semantic_ambiguity":
                summary["semantic_review"] += 1
            else:
                summary["other_review"] += 1
    return summary


def _render_basis_audit_section(
    *,
    criterion: str,
    instrument_name: str,
    total_params: int,
    total_measurement_points: int,
    rows: List[ParamCheckRow],
) -> List[str]:
    lines = [
        f"## 依据: {criterion}",
        "",
        "### 核验范围",
        f"- 仪器: {instrument_name}",
        f"- 依据: {criterion}",
        f"- 参数量: {total_params} 个",
        f"- 总测量点数: {total_measurement_points} 个",
        "",
    ]

    grouped: Dict[str, List[ParamCheckRow]] = {}
    for row in sorted(rows, key=lambda item: (item.batch_index, item.cert_index, item.row_index)):
        grouped.setdefault(row.batch_label, []).append(row)

    for batch_label, batch_rows in grouped.items():
        lines.append(f"### 参数：{batch_label}")
        lines.extend(_render_param_rows_table(batch_rows))
        lines.append("")

    lines.append("---")
    lines.extend(
        _render_summary_lines(
            _summarize_structured_rows(rows),
            total_measurement_points,
            title="## 📊 依据核验统计",
        )
    )
    return lines


def _render_merged_summary_section(
    *,
    criteria_list: List[str],
    instrument_name: str,
    total_params: int,
    total_measurement_points: int,
    merged_rows: List[ParamCheckRow],
    profile_ids: Sequence[str] = (),
) -> List[str]:
    lines = [
        "# 【主结果】多依据参数核验结果汇总",
        "> 这部分是跨依据归并后的最终参数结论；下方的审计与批次明细仅用于追溯和复核。",
        "## 核验范围",
        f"- 仪器: {instrument_name}",
        f"- 依据: {', '.join(criteria_list) if criteria_list else 'N/A'}",
        f"- 参数量: {total_params} 个",
        f"- 总测量点数: {total_measurement_points} 个",
        "",
    ]

    grouped: Dict[Tuple[str, str], List[ParamCheckRow]] = {}
    # Prefer the resolved parameter profile.  Certificate metadata may be N/A
    # while GJB 7691 still resolves unambiguously to the oscilloscope profile.
    # The name check remains as a compatibility fallback for direct callers.
    is_oscilloscope = (
        "scope_function.oscilloscope" in set(profile_ids)
        or _is_oscilloscope_instrument_name(instrument_name)
    )
    for row in merged_rows:
        scope_parent = (
            _oscilloscope_rise_overshoot_parent_name(row)
            if is_oscilloscope
            else ""
        )
        group_key = (
            ("oscilloscope_rise_overshoot", scope_parent)
            if scope_parent
            else ("default", row.param_name)
        )
        grouped.setdefault(group_key, []).append(row)

    for (group_type, param_name), param_rows in grouped.items():
        lines.append(f"### 参数：{param_name}")
        if group_type == "oscilloscope_rise_overshoot":
            lines.extend(_render_oscilloscope_rise_overshoot_table(param_rows))
        else:
            lines.extend(_render_param_rows_table(param_rows))
        lines.append("")

    lines.append("---")
    lines.extend(_render_summary_lines(_summarize_structured_rows(merged_rows), total_measurement_points))
    return lines
