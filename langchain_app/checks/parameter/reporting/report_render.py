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
    if payload.get("comparison_mode") == "capability_date":
        return reason
    if _coerce_text(payload.get("calc_type")) == "capability_coverage":
        return "KB能力范围已覆盖（未将能力范围当作证书允差）"
    if _coerce_text(payload.get("calc_type")) == "capability_coverage_gap":
        return "KB能力范围未覆盖（证书测量点超出已选同规程 KB 能力范围）"
    if "skip" in lowered:
        return "范围信息不足，已跳过"

    compared_value, compared_target = _extract_comparison_from_reason(reason)
    if "对称范围核验" in reason or "对称限值核验" in reason:
        prefix = {
            "PASS": "指标值在允许区间内",
            "FAIL": "指标值超出允许区间",
            "REVIEW": "指标值需人工确认",
            "ERROR": "指标值解析失败",
        }.get(status, "")
        if compared_value and compared_target:
            return f"{prefix}（指标值: {compared_value}；允许区间: {compared_target}）"
        return prefix

    if "离散点" in reason:
        prefix = {
            "PASS": "频点符合",
            "FAIL": "频点未命中KB点集",
            "REVIEW": "频点需人工确认",
            "ERROR": "频点解析失败",
        }.get(status, "")
        if compared_value and compared_target:
            return f"{prefix}（频点: {compared_value}；点集: {compared_target}）"
        return prefix

    prefix = {
        "PASS": "范围符合",
        "FAIL": "范围不符合",
        "REVIEW": "范围需人工确认",
        "ERROR": "范围解析失败",
    }.get(status, "")
    if compared_value and compared_target:
        target_label = "允许区间" if compared_target.startswith("[") else "要求"
        return f"{prefix}（对比值: {compared_value}；{target_label}: {compared_target}）"
    if status == "REVIEW" and reason and reason != prefix:
        short_reason = reason if len(reason) <= 120 else reason[:117] + "..."
        return f"{prefix}（{short_reason}）"
    return prefix


def _summarize_error_check(result: Dict[str, Any]) -> str:
    payload = dict(result or {})
    status = _coerce_text(payload.get("status")).upper()
    reason = _coerce_text(payload.get("reason")).lower()
    if not status:
        return ""
    comparison_mode = _coerce_text(payload.get("comparison_mode"))
    if comparison_mode == "certificate_one_sided_acceptance":
        measure_display = _coerce_text(payload.get("error_value")) or "N/A"
        limit_display = _coerce_text(payload.get("limit_value")) or "N/A"
        return (
            f"证书单边验收比较{status}"
            f"（证书测量值: {measure_display}；证书验收限: {limit_display}）"
        )
    if comparison_mode == "not_applicable_missing_error":
        return "误差比较不适用（证书未提供error_value，本项跳过）"
    if comparison_mode == "not_applicable_zero_error":
        return "误差比较不适用（证书error_value为0，本项跳过）"
    if "skip" in reason:
        return "误差项缺少证书允许误差，已跳过"

    err_display = _format_scalar_or_interval(payload.get("error_value"))
    limit_display = _format_scalar_or_interval(payload.get("limit_value"))
    prefix = {
        "PASS": "误差符合",
        "FAIL": "误差超出允许误差",
        "REVIEW": "误差需人工确认",
        "ERROR": "误差解析失败",
    }.get(status, "")
    if err_display and limit_display:
        label = "允许区间" if limit_display.startswith("[") else "允许误差"
        return f"{prefix}（对比值: {err_display}；{label}: {limit_display}）"
    return prefix


def _summarize_uncertainty_check(result: Dict[str, Any]) -> str:
    payload = dict(result or {})
    status = _coerce_text(payload.get("status")).upper()
    reason = _coerce_text(payload.get("reason")).lower()
    if not status:
        return ""
    if payload.get("comparison_mode") == "capability_date":
        # The identical date limitation is already displayed by the range check.
        return ""
    if "绝对百分点" in _coerce_text(payload.get("reason")) and "相对不确定度" in _coerce_text(payload.get("reason")):
        return "占空比 U 的绝对百分点与 KB 相对不确定度未直接比较，需确认换算策略"
    if _coerce_text(payload.get("comparison_mode")) == "sampling_time_kb_gap":
        return "KB未给出与当前取样时间对应的CMC，需人工确认"
    if "skip compare" in reason or "skipped" in reason:
        return "不确定度按规则跳过比较"
    if "not directly comparable" in reason or "需人工核验" in reason:
        return "不确定度暂时无法直接比较，需人工确认"

    cert_display = _coerce_text(payload.get("cert_u_display")) or _coerce_text(payload.get("cert_u"))
    kb_display = _coerce_text(payload.get("kb_u_display")) or _coerce_text(payload.get("kb_u"))
    prefix = {
        "PASS": "不确定度符合",
        "FAIL": "不确定度不满足要求",
        "REVIEW": "不确定度需人工确认",
        "ERROR": "不确定度解析失败",
    }.get(status, "")
    if cert_display and kb_display:
        return f"{prefix}（证书U: {cert_display}；要求: {kb_display}）"
    if status == "REVIEW" and payload.get("reason"):
        raw_reason = _coerce_text(payload.get("reason"))
        if raw_reason and raw_reason != prefix:
            short_reason = raw_reason if len(raw_reason) <= 120 else raw_reason[:117] + "..."
            return f"{prefix}（{short_reason}）"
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
    if any(
        token in text
        for token in (
            "table_source_unconfirmed",
            "table_cell_",
            "table_text_layer_unavailable",
            "表格来源",
            "表格警告",
            "解析警告",
            "局部表格来源",
            "pymupdf 文本降级解析",
        )
    ):
        return "source_field_gap"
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
                bool(row.raw_row.get("policy_pass"))
                or "按非CNAS认可范围规则跳过KB判定" in note
                or "非CNAS认可范围，按业务规则跳过KB范围判定" in note
                or "按输入灵敏度特殊规则" in note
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

    grouped: Dict[str, List[ParamCheckRow]] = {}
    for row in merged_rows:
        grouped.setdefault(row.param_name, []).append(row)

    for param_name, param_rows in grouped.items():
        lines.append(f"### 参数：{param_name}")
        lines.extend(_render_param_rows_table(param_rows))
        lines.append("")

    lines.append("---")
    lines.extend(_render_summary_lines(_summarize_structured_rows(merged_rows), total_measurement_points))
    return lines
