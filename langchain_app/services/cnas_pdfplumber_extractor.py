#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic CNAS capability-table extraction with pdfplumber.

This module only recovers table rows and their provenance.  It deliberately
does not build embedding text, business keys, or Chroma metadata; those remain
the responsibility of :mod:`langchain_app.services.cnas_parser`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple


CANONICAL_COLUMNS = (
    "序号",
    "测量仪器名称",
    "被测量",
    "校准规范",
    "测量范围",
    "扩展不确定度 (k=2)",
    "说明",
    "生效日期",
)

HEADER_ALIASES: Mapping[str, Tuple[str, ...]] = {
    "序号": ("序号", "编号", "no", "no."),
    "测量仪器名称": (
        "测量仪器名称",
        "仪器名称",
        "校准对象",
        "测量设备名称",
        "测量仪器",
    ),
    "被测量": ("被测量", "校准参数", "测量参数", "项目名称", "项目"),
    "校准规范": (
        "校准规范",
        "校准依据",
        "依据文件",
        "规范名称及代号",
        "规范",
    ),
    "测量范围": ("测量范围", "校准范围", "能力范围", "范围"),
    "扩展不确定度 (k=2)": (
        "扩展不确定度(k=2)",
        "扩展不确定度",
        "校准和测量能力",
        "校准测量能力",
        "cmc",
        "不确定度",
    ),
    "说明": ("说明", "备注", "限制说明", "附注"),
    "生效日期": ("生效日期", "有效日期", "发布日期", "日期"),
}

TABLE_SETTINGS_CANDIDATES: Tuple[Dict[str, Any], ...] = (
    {
        "vertical_strategy": "lines",
        "horizontal_strategy": "lines",
        "snap_tolerance": 3,
        "join_tolerance": 3,
        "intersection_tolerance": 5,
    },
    {
        "vertical_strategy": "text",
        "horizontal_strategy": "text",
        "text_x_tolerance": 2,
        "text_y_tolerance": 2,
    },
    {
        "vertical_strategy": "lines",
        "horizontal_strategy": "text",
        "snap_tolerance": 3,
        "join_tolerance": 3,
        "text_y_tolerance": 2,
    },
)

_SECTION_RE = re.compile(r"^[一二三四五六七八九十百]+[、.．]\s*.+")
_DATE_RE = re.compile(r"20\d{2}-\d{2}-\d{2}")
_SPEC_RE = re.compile(r"\b(?:JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*[-—]?\s*\d+", re.I)
_MARKERS = ("*", "＊", "△", "▽", "▼")


@dataclass
class PdfPlumberExtractionResult:
    """Rows and diagnostics produced by the deterministic extractor."""

    rows: List[Dict[str, Any]] = field(default_factory=list)
    quality: Dict[str, Any] = field(default_factory=dict)


def _emit(hooks: Any, method: str, message: str) -> None:
    callback = getattr(hooks, method, None) if hooks is not None else None
    if callable(callback):
        callback(message)


def _clean_cell(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r", "\n")
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n+", "\n", text)
    return text.strip()


def _header_token(value: Any) -> str:
    text = _clean_cell(value).lower()
    text = text.replace("（", "(").replace("）", ")")
    text = re.sub(r"\s+", "", text)
    text = text.replace("：", ":")
    return text


_NORMALIZED_ALIASES: Dict[str, Tuple[str, ...]] = {
    canonical: tuple(_header_token(alias) for alias in aliases)
    for canonical, aliases in HEADER_ALIASES.items()
}


def _pad_rows(rows: Sequence[Sequence[Any]]) -> List[List[str]]:
    width = max((len(row) for row in rows), default=0)
    return [
        [_clean_cell(cell) for cell in row] + [""] * (width - len(row))
        for row in rows
    ]


def _match_header_field(text: str) -> Tuple[Optional[str], int]:
    token = _header_token(text)
    if not token:
        return None, 0

    best_field: Optional[str] = None
    best_score = 0
    for canonical, aliases in _NORMALIZED_ALIASES.items():
        for alias in aliases:
            if token == alias:
                score = 100 + len(alias)
            elif alias and alias in token:
                score = 50 + len(alias)
            else:
                continue
            if score > best_score:
                best_field = canonical
                best_score = score
    return best_field, best_score


def detect_header_mapping(
    rows: Sequence[Sequence[Any]],
    *,
    max_header_rows: int = 3,
) -> Tuple[Dict[int, str], int, Dict[int, str]]:
    """Return ``(column_mapping, header_row_count, raw_headers)``.

    The mapping is driven by header semantics, not a fixed number or order of
    columns.  One to three physical header rows are combined so split headers
    such as ``扩展不确定度`` / ``(k=2)`` remain recognisable.
    """
    if not rows:
        return {}, 0, {}

    padded = _pad_rows(rows[: max_header_rows + 1])
    width = max((len(row) for row in padded), default=0)
    best: Tuple[int, int, Dict[int, str], Dict[int, str]] = (0, 0, {}, {})

    for header_count in range(1, min(max_header_rows, len(padded)) + 1):
        mapping: Dict[int, str] = {}
        raw_headers: Dict[int, str] = {}
        used_fields: set[str] = set()
        total_score = 0

        for column in range(width):
            parts: List[str] = []
            for row_index in range(header_count):
                value = padded[row_index][column]
                if value and value not in parts:
                    parts.append(value)
            combined = " ".join(parts).strip()
            raw_headers[column] = combined or f"未命名列{column + 1}"
            field, score = _match_header_field(combined)
            if field is not None and field not in used_fields:
                mapping[column] = field
                used_fields.add(field)
                total_score += score

        core_hits = len(
            set(mapping.values())
            & {"测量仪器名称", "被测量", "校准规范", "测量范围", "扩展不确定度 (k=2)"}
        )
        rank = core_hits * 1000 + len(mapping) * 100 + total_score
        if rank > best[0]:
            best = (rank, header_count, mapping, raw_headers)

    _, header_count, mapping, raw_headers = best
    core = set(mapping.values()) & {
        "测量仪器名称",
        "被测量",
        "校准规范",
        "测量范围",
        "扩展不确定度 (k=2)",
    }
    # Three core semantic columns provide enough evidence that this is a CNAS
    # capability table.  Optional columns may be absent in historical layouts.
    if len(core) < 3:
        return {}, 0, {}
    return mapping, header_count, raw_headers


def _is_section_row(values: Sequence[str]) -> bool:
    nonempty = [value.strip() for value in values if value and value.strip()]
    if len(nonempty) != 1:
        return False
    text = nonempty[0]
    return bool(_SECTION_RE.match(text)) or (
        len(text) <= 40 and text.endswith("测量仪器") and not _SPEC_RE.search(text)
    )


def _table_width_compatible(current: int, previous: int) -> bool:
    if current <= 0 or previous <= 0:
        return False
    return abs(current - previous) <= 1


def _extract_table_candidates(
    page: Any,
    *,
    previous_mapping: Mapping[int, str],
    previous_width: int,
) -> List[Tuple[List[List[Any]], Any, int]]:
    """Return the first settings profile with a header or compatible continuation."""
    for settings_index, settings in enumerate(TABLE_SETTINGS_CANDIDATES):
        try:
            found = page.find_tables(table_settings=settings) or []
        except Exception:
            found = []
        candidates: List[Tuple[List[List[Any]], Any, int]] = []
        for table in found:
            try:
                rows = table.extract() or []
            except Exception:
                continue
            if rows:
                candidates.append((rows, getattr(table, "bbox", None), settings_index))
        for rows, _, _ in candidates:
            padded = _pad_rows(rows)
            width = max((len(row) for row in padded), default=0)
            mapping, _, _ = detect_header_mapping(padded)
            if mapping or (
                previous_mapping
                and _table_width_compatible(width, previous_width)
            ):
                return candidates

    try:
        fallback = page.extract_tables() or []
    except Exception:
        fallback = []
    fallback_candidates = [(rows, None, -1) for rows in fallback if rows]
    for rows, _, _ in fallback_candidates:
        padded = _pad_rows(rows)
        width = max((len(row) for row in padded), default=0)
        mapping, _, _ = detect_header_mapping(padded)
        if mapping or (
            previous_mapping and _table_width_compatible(width, previous_width)
        ):
            return fallback_candidates
    return []


def _row_to_record(
    row: Sequence[str],
    mapping: Mapping[int, str],
    raw_headers: Mapping[int, str],
    *,
    page_number: int,
    table_number: int,
    row_number: int,
    bbox: Any,
) -> Dict[str, Any]:
    record: Dict[str, Any] = {column: "" for column in CANONICAL_COLUMNS}
    extra_fields: Dict[str, str] = {}

    for column_index, value in enumerate(row):
        field = mapping.get(column_index)
        if field:
            record[field] = value
        elif value:
            extra_fields[raw_headers.get(column_index, f"未命名列{column_index + 1}")] = value

    record["__source_page"] = page_number
    record["__source_table"] = table_number
    record["__source_row"] = row_number
    record["__source_bbox"] = list(bbox) if bbox is not None else None
    record["__raw_cells"] = list(row)
    record["__header_map"] = {
        str(index): {
            "raw": raw_headers.get(index, f"未命名列{index + 1}"),
            "canonical": mapping.get(index),
        }
        for index in range(len(row))
    }
    record["__extra_fields"] = extra_fields
    record["__parser_warnings"] = []
    return record


def extract_cnas_rows(
    pdf_path: Path,
    *,
    hooks: Any = None,
    stop_event: Any = None,
) -> PdfPlumberExtractionResult:
    """Extract CNAS table rows directly from a text-layer PDF."""
    try:
        import pdfplumber
    except ImportError as exc:  # pragma: no cover - depends on runtime setup
        raise RuntimeError(
            "CNAS pdfplumber 解析器不可用，请安装 requirements.txt 中的 pdfplumber"
        ) from exc

    pdf_path = Path(pdf_path)
    quality: Dict[str, Any] = {
        "parser_backend": "pdfplumber",
        "parser_backend_version": getattr(pdfplumber, "__version__", "unknown"),
        "pdf_pages": 0,
        "pages_with_tables": 0,
        "accepted_tables": 0,
        "rejected_tables": 0,
        "raw_rows": 0,
        "candidate_records": 0,
        "section_rows_filtered": 0,
        "cross_page_inherited": 0,
        "warnings": [],
        "errors": [],
    }
    output: List[Dict[str, Any]] = []

    previous_mapping: Dict[int, str] = {}
    previous_headers: Dict[int, str] = {}
    previous_width = 0
    current_values = {
        "序号": "",
        "测量仪器名称": "",
        "校准规范": "",
        "被测量": "",
    }
    current_sources: Dict[str, Dict[str, int]] = {}

    _emit(hooks, "emit_status", "CNAS PDF → 表格（pdfplumber）")
    with pdfplumber.open(str(pdf_path)) as pdf:
        quality["pdf_pages"] = len(pdf.pages)
        for page_index, page in enumerate(pdf.pages, start=1):
            if stop_event is not None and stop_event.is_set():
                raise RuntimeError("CNAS PDF 解析已取消")

            progress = int(page_index * 100 / max(1, len(pdf.pages)))
            callback = getattr(hooks, "emit_progress", None) if hooks is not None else None
            if callable(callback):
                callback(progress)
            if page_index == 1 or page_index % 10 == 0 or page_index == len(pdf.pages):
                _emit(hooks, "emit_info", f"pdfplumber 正在处理第 {page_index}/{len(pdf.pages)} 页")

            candidates = _extract_table_candidates(
                page,
                previous_mapping=previous_mapping,
                previous_width=previous_width,
            )
            accepted_on_page = 0
            for table_index, (raw_rows, bbox, settings_index) in enumerate(candidates, start=1):
                rows = _pad_rows(raw_rows)
                if not rows:
                    continue
                width = max(len(row) for row in rows)
                mapping, header_count, raw_headers = detect_header_mapping(rows)
                is_continuation = False

                if not mapping and previous_mapping and _table_width_compatible(width, previous_width):
                    mapping = dict(previous_mapping)
                    raw_headers = dict(previous_headers)
                    header_count = 0
                    is_continuation = True

                if not mapping:
                    quality["rejected_tables"] += 1
                    continue

                accepted_on_page += 1
                quality["accepted_tables"] += 1
                previous_mapping = dict(mapping)
                previous_headers = dict(raw_headers)
                previous_width = width

                for physical_row_index, row in enumerate(rows[header_count:], start=header_count + 1):
                    quality["raw_rows"] += 1
                    if _is_section_row(row):
                        quality["section_rows_filtered"] += 1
                        current_values = {key: "" for key in current_values}
                        current_sources = {}
                        continue

                    record = _row_to_record(
                        row,
                        mapping,
                        raw_headers,
                        page_number=page_index,
                        table_number=table_index,
                        row_number=physical_row_index,
                        bbox=bbox,
                    )
                    if settings_index >= 0:
                        record["__table_settings_index"] = settings_index

                    inherited_across_page = False
                    for field_name in current_values:
                        value = str(record.get(field_name, "") or "").strip()
                        if value:
                            current_values[field_name] = value
                            current_sources[field_name] = {
                                "page": page_index,
                                "table": table_index,
                                "row": physical_row_index,
                            }
                        elif current_values[field_name]:
                            record[field_name] = current_values[field_name]
                            record[f"__{field_name}_inherited"] = True
                            record[f"__{field_name}_inherited_from"] = current_sources.get(field_name)
                            if is_continuation or page_index > current_sources.get(field_name, {}).get("page", page_index):
                                inherited_across_page = True
                    if inherited_across_page:
                        quality["cross_page_inherited"] += 1

                    meas = str(record.get("被测量", "") or "").strip()
                    rng = str(record.get("测量范围", "") or "").strip()
                    uncertainty = str(record.get("扩展不确定度 (k=2)", "") or "").strip()
                    date = str(record.get("生效日期", "") or "").strip()
                    spec = str(record.get("校准规范", "") or "").strip()

                    # A capability row must contain actual business evidence.
                    if not any((meas, rng, uncertainty, date, spec)):
                        continue
                    output.append(record)

            if accepted_on_page:
                quality["pages_with_tables"] += 1

    quality["candidate_records"] = len(output)
    quality["markers"] = {
        marker: sum(
            str(row.get("测量仪器名称", "")).count(marker)
            for row in output
            if not row.get("__测量仪器名称_inherited")
        )
        for marker in _MARKERS
    }
    if not output:
        quality["errors"].append("pdfplumber 未提取到可用的 CNAS 能力记录")
    elif quality["pages_with_tables"] < quality["pdf_pages"]:
        missing = quality["pdf_pages"] - quality["pages_with_tables"]
        quality["warnings"].append(f"有 {missing} 页未识别到可接受的 CNAS 表格")

    return PdfPlumberExtractionResult(rows=output, quality=quality)


__all__ = [
    "CANONICAL_COLUMNS",
    "HEADER_ALIASES",
    "PdfPlumberExtractionResult",
    "detect_header_mapping",
    "extract_cnas_rows",
]
