"""Conservative PDF text-layer validation for MinerU table HTML.

MinerU remains responsible for locating tables and recovering their structure.
This module only compares the generated HTML cells with words that already
exist in the PDF text layer.  It automatically repairs two high-confidence
failure modes:

* one explicit empty HTML cell with one unambiguous PDF value; and
* one missing/extra physical cell that shifted a complete data row.

Conflicting non-empty values are reported but deliberately not overwritten.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
import html
import math
import re
import statistics
import unicodedata
from typing import Any, Iterable, Optional

from bs4 import BeautifulSoup, Tag


TABLE_CELL_REPAIR_VERSION = 1
_ROW_MATCH_THRESHOLD = 0.70
_MIN_SAME_COLUMN_ANCHORS = 4
_MAX_COLUMN_DISTANCE = 34.0


def table_cell_repair_config() -> dict[str, Any]:
    return {
        "version": TABLE_CELL_REPAIR_VERSION,
        "enabled": True,
        "repair_empty_cells": True,
        "repair_single_cell_row_shift": True,
        "overwrite_non_empty_conflicts": False,
        "min_same_column_anchors": _MIN_SAME_COLUMN_ANCHORS,
    }


@dataclass
class _PdfWord:
    text: str
    bbox: tuple[float, float, float, float]

    @property
    def x_center(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2.0

    @property
    def y_center(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2.0


@dataclass
class _HtmlCell:
    tag: Tag
    start_column: int
    colspan: int
    rowspan: int
    text: str


@dataclass
class _HtmlRow:
    index: int
    tag: Tag
    cells: list[_HtmlCell]
    inherited_columns: set[int]
    effective_width: int

    @property
    def physical_texts(self) -> list[str]:
        return [cell.text for cell in self.cells]


@dataclass
class _MatchedRow:
    html_row: _HtmlRow
    pdf_words: list[_PdfWord]
    score: float


def _normalize_text(value: object) -> str:
    text = html.unescape(str(value or ""))
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("−", "-").replace("–", "-").replace("—", "-")
    text = text.replace("Ω", "Ω").replace("μ", "µ")
    return re.sub(r"\s+", "", text).strip().casefold()


def _cell_text(tag: Tag) -> str:
    return re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()


def _safe_span(tag: Tag, attribute: str) -> int:
    try:
        return max(1, int(tag.get(attribute, 1)))
    except (TypeError, ValueError):
        return 1


def _expand_html_rows(table: Tag) -> list[_HtmlRow]:
    rows: list[_HtmlRow] = []
    active: dict[int, int] = {}
    for row_index, row_tag in enumerate(table.find_all("tr")):
        inherited = set(active)
        column = 0
        cells: list[_HtmlCell] = []
        new_spans: dict[int, int] = {}
        for cell_tag in row_tag.find_all(["td", "th"], recursive=False):
            while column in active or column in new_spans:
                column += 1
            colspan = _safe_span(cell_tag, "colspan")
            rowspan = _safe_span(cell_tag, "rowspan")
            cells.append(
                _HtmlCell(
                    tag=cell_tag,
                    start_column=column,
                    colspan=colspan,
                    rowspan=rowspan,
                    text=_cell_text(cell_tag),
                )
            )
            if rowspan > 1:
                for occupied_column in range(column, column + colspan):
                    new_spans[occupied_column] = rowspan - 1
            column += colspan

        occupied_columns = inherited | set(new_spans)
        for cell in cells:
            occupied_columns.update(range(cell.start_column, cell.start_column + cell.colspan))
        effective_width = max(occupied_columns, default=-1) + 1
        rows.append(
            _HtmlRow(
                index=row_index,
                tag=row_tag,
                cells=cells,
                inherited_columns=inherited,
                effective_width=effective_width,
            )
        )

        next_active = {
            occupied_column: remaining - 1
            for occupied_column, remaining in active.items()
            if remaining > 1
        }
        next_active.update(new_spans)
        active = next_active
    return rows


def _expected_column_count(rows: list[_HtmlRow]) -> int:
    widths = [row.effective_width for row in rows if row.effective_width > 0]
    if not widths:
        return 0
    counts = Counter(widths)
    highest_frequency = max(counts.values())
    candidates = [width for width, count in counts.items() if count == highest_frequency]
    return min(candidates)


def _looks_like_measurement_table(table: Tag) -> bool:
    header_text = _normalize_text(" ".join(
        cell.get_text(" ", strip=True)
        for row in table.find_all("tr")[:4]
        for cell in row.find_all(["td", "th"], recursive=False)
    ))
    semantic_groups = (
        ("标称", "nominal"),
        ("标准值", "reference"),
        ("指示值", "indicated"),
        ("误差", "error"),
        ("允许", "limit"),
        ("结论", "pass/fail"),
        ("不确定度", "u(k=2)", "k=2"),
    )
    matched_groups = sum(
        any(_normalize_text(alias) in header_text for alias in aliases)
        for aliases in semantic_groups
    )
    return matched_groups >= 2


def _is_data_like_row(row: _HtmlRow) -> bool:
    texts = [text for text in row.physical_texts if _normalize_text(text)]
    if len(texts) < 3:
        return False
    numeric_like = sum(bool(re.search(r"\d", text)) for text in texts)
    return numeric_like >= 2


def _row_compact_text(texts: Iterable[str]) -> str:
    return "".join(_normalize_text(text) for text in texts if _normalize_text(text))


def _cluster_pdf_words(words: list[_PdfWord]) -> list[list[_PdfWord]]:
    lines: list[list[_PdfWord]] = []
    for word in sorted(words, key=lambda item: (item.y_center, item.bbox[0])):
        best_index: Optional[int] = None
        best_distance = math.inf
        for index, line in enumerate(lines[-5:]):
            real_index = len(lines) - len(lines[-5:]) + index
            line_center = statistics.median(item.y_center for item in line)
            distance = abs(word.y_center - line_center)
            tolerance = max(2.2, min(4.0, (word.bbox[3] - word.bbox[1]) * 0.35))
            if distance <= tolerance and distance < best_distance:
                best_index = real_index
                best_distance = distance
        if best_index is None:
            lines.append([word])
        else:
            lines[best_index].append(word)
    return [sorted(line, key=lambda item: item.bbox[0]) for line in lines]


def _match_rows(rows: list[_HtmlRow], pdf_lines: list[list[_PdfWord]]) -> list[_MatchedRow]:
    matches: list[_MatchedRow] = []
    next_line_index = 0
    for row in rows:
        if not _is_data_like_row(row):
            continue
        html_text = _row_compact_text(row.physical_texts)
        if not html_text:
            continue
        best: tuple[float, int] | None = None
        for line_index in range(next_line_index, len(pdf_lines)):
            pdf_text = _row_compact_text(word.text for word in pdf_lines[line_index])
            if not pdf_text or sum(character.isdigit() for character in pdf_text) < 2:
                continue
            score = SequenceMatcher(None, html_text, pdf_text).ratio()
            if best is None or score > best[0]:
                best = (score, line_index)
            if score >= 0.985:
                break
        if best is None or best[0] < _ROW_MATCH_THRESHOLD:
            continue
        matches.append(_MatchedRow(row, pdf_lines[best[1]], best[0]))
        next_line_index = best[1] + 1
    return matches


def _matching_word_windows(cell_text: str, words: list[_PdfWord]) -> list[list[_PdfWord]]:
    target = _normalize_text(cell_text)
    if not target:
        return []
    matches: list[list[_PdfWord]] = []
    for start in range(len(words)):
        for length in range(1, min(4, len(words) - start) + 1):
            window = words[start : start + length]
            candidate = _normalize_text("".join(word.text for word in window))
            if candidate == target:
                matches.append(window)
                break
            if len(candidate) > len(target) + 2:
                break
    return matches


def _window_center(words: list[_PdfWord]) -> float:
    return (min(word.bbox[0] for word in words) + max(word.bbox[2] for word in words)) / 2.0


def _learn_column_centers(matches: list[_MatchedRow], expected_columns: int) -> dict[int, float]:
    samples: dict[int, list[float]] = defaultdict(list)
    ambiguous: list[tuple[_HtmlCell, list[list[_PdfWord]]]] = []
    for match in matches:
        for cell in match.html_row.cells:
            if cell.colspan != 1 or cell.start_column >= expected_columns or not _normalize_text(cell.text):
                continue
            windows = _matching_word_windows(cell.text, match.pdf_words)
            if len(windows) == 1:
                samples[cell.start_column].append(_window_center(windows[0]))
            elif windows:
                ambiguous.append((cell, windows))

    centers = {
        column: statistics.median(column_samples)
        for column, column_samples in samples.items()
        if column_samples
    }
    for cell, windows in ambiguous:
        expected_center = centers.get(cell.start_column)
        if expected_center is None:
            continue
        chosen = min(windows, key=lambda window: abs(_window_center(window) - expected_center))
        samples[cell.start_column].append(_window_center(chosen))
    return {
        column: statistics.median(column_samples)
        for column, column_samples in samples.items()
        if column_samples
    }


def _join_column_words(words: list[_PdfWord]) -> str:
    if not words:
        return ""
    parts: list[str] = []
    previous: Optional[_PdfWord] = None
    for word in sorted(words, key=lambda item: item.bbox[0]):
        text = str(word.text or "").strip()
        if not text:
            continue
        if previous is not None:
            gap = word.bbox[0] - previous.bbox[2]
            if gap > 1.2 and parts and parts[-1] not in {"±", "+", "-", "<", ">", "≤", "≥"}:
                parts.append(" ")
        parts.append(text)
        previous = word
    return "".join(parts).strip()


def _word_bbox_union(words: list[_PdfWord]) -> Optional[list[float]]:
    if not words:
        return None
    return [
        min(word.bbox[0] for word in words),
        min(word.bbox[1] for word in words),
        max(word.bbox[2] for word in words),
        max(word.bbox[3] for word in words),
    ]


def _pdf_cells_by_column(
    words: list[_PdfWord],
    centers: dict[int, float],
    expected_columns: int,
) -> tuple[list[str], list[Optional[list[float]]]]:
    values: list[list[_PdfWord]] = [[] for _ in range(expected_columns)]
    if len(centers) < max(3, expected_columns - 2):
        return (
            ["" for _ in range(expected_columns)],
            [None for _ in range(expected_columns)],
        )
    available = sorted(centers)
    for word in words:
        column = min(available, key=lambda index: abs(word.x_center - centers[index]))
        if abs(word.x_center - centers[column]) <= _MAX_COLUMN_DISTANCE:
            values[column].append(word)
    return (
        [_join_column_words(column_words) for column_words in values],
        [_word_bbox_union(column_words) for column_words in values],
    )


def _same_column_match_count(row: _HtmlRow, pdf_values: list[str], expected_columns: int) -> int:
    count = 0
    for cell in row.cells:
        if cell.colspan != 1 or cell.start_column >= expected_columns:
            continue
        if _normalize_text(cell.text) and _normalize_text(cell.text) == _normalize_text(pdf_values[cell.start_column]):
            count += 1
    return count


def _replace_cell_text(cell: _HtmlCell, value: str) -> None:
    cell.tag.clear()
    cell.tag.append(value)
    cell.text = value


def _repair_explicit_empty_cell(
    match: _MatchedRow,
    pdf_values: list[str],
    pdf_bboxes: list[Optional[list[float]]],
    expected_columns: int,
) -> Optional[dict[str, Any]]:
    row = match.html_row
    if row.effective_width != expected_columns:
        return None
    blanks = [
        cell
        for cell in row.cells
        if cell.colspan == 1
        and cell.start_column < expected_columns
        and not _normalize_text(cell.text)
        and _normalize_text(pdf_values[cell.start_column])
    ]
    conflicts = [
        cell
        for cell in row.cells
        if cell.colspan == 1
        and cell.start_column < expected_columns
        and _normalize_text(cell.text)
        and _normalize_text(pdf_values[cell.start_column])
        and _normalize_text(cell.text) != _normalize_text(pdf_values[cell.start_column])
    ]
    if len(blanks) != 1 or conflicts:
        return None
    anchor_count = _same_column_match_count(row, pdf_values, expected_columns)
    if anchor_count < _MIN_SAME_COLUMN_ANCHORS:
        return None
    target = blanks[0]
    new_value = pdf_values[target.start_column]
    _replace_cell_text(target, new_value)
    return {
        "repair_type": "missing_cell_from_pdf_text",
        "row": row.index,
        "column": target.start_column,
        "old_value": "",
        "new_value": new_value,
        "source_bbox": pdf_bboxes[target.start_column],
        "row_match_score": round(match.score, 4),
        "same_column_anchors": anchor_count,
        "confidence": 0.99,
    }


def _single_delete_alignment(
    current_values: list[str],
    source_values: list[str],
) -> Optional[tuple[int, int]]:
    """Find one missing source value plus one spurious MinerU value.

    A plain substitution has both delete indices at the same position and is
    intentionally rejected.  Different indices prove that the row contains a
    shifted run rather than one conflicting non-empty value.
    """
    current = [_normalize_text(value) for value in current_values]
    source = [_normalize_text(value) for value in source_values]
    if len(current) != len(source) or len(current) < 5 or current == source:
        return None
    candidates: list[tuple[int, int]] = []
    for source_missing_index in range(len(source)):
        reduced_source = source[:source_missing_index] + source[source_missing_index + 1 :]
        for current_spurious_index in range(len(current)):
            if source_missing_index == current_spurious_index:
                continue
            reduced_current = current[:current_spurious_index] + current[current_spurious_index + 1 :]
            if reduced_current == reduced_source:
                candidates.append((source_missing_index, current_spurious_index))
    return candidates[0] if len(candidates) == 1 else None


def _repair_single_cell_row_shift(
    soup: BeautifulSoup,
    match: _MatchedRow,
    pdf_values: list[str],
    pdf_bboxes: list[Optional[list[float]]],
    expected_columns: int,
) -> Optional[dict[str, Any]]:
    row = match.html_row
    if expected_columns < 5:
        return None
    if any(cell.colspan != 1 for cell in row.cells):
        return None
    expected_slots = [column for column in range(expected_columns) if column not in row.inherited_columns]
    source_values = [pdf_values[column] for column in expected_slots]
    if not source_values or any(not _normalize_text(value) for value in source_values):
        return None
    current_values = [cell.text for cell in row.cells]
    source_counter = Counter(_normalize_text(value) for value in source_values)
    overlap = sum((Counter(_normalize_text(value) for value in current_values) & source_counter).values())
    if overlap < _MIN_SAME_COLUMN_ANCHORS:
        return None

    alignment: Optional[tuple[int, int]] = None
    if len(row.cells) == len(expected_slots):
        alignment = _single_delete_alignment(current_values, source_values)
        if alignment is None:
            return None
    elif abs(len(row.cells) - len(expected_slots)) != 1:
        return None

    old_values = list(current_values)
    while len(row.cells) < len(expected_slots):
        new_tag = soup.new_tag("td")
        row.tag.append(new_tag)
        row.cells.append(
            _HtmlCell(new_tag, expected_slots[len(row.cells)], 1, 1, "")
        )
    while len(row.cells) > len(expected_slots):
        removed = row.cells.pop()
        removed.tag.decompose()
    for cell, column, value in zip(row.cells, expected_slots, source_values):
        cell.start_column = column
        _replace_cell_text(cell, value)

    return {
        "repair_type": "single_cell_row_shift_from_pdf_text",
        "row": row.index,
        "old_values": old_values,
        "new_values": source_values,
        "source_bboxes": [pdf_bboxes[column] for column in expected_slots],
        "row_match_score": round(match.score, 4),
        "multiset_anchors": overlap,
        "missing_source_index": alignment[0] if alignment else None,
        "spurious_mineru_index": alignment[1] if alignment else None,
        "confidence": 0.97,
    }


def _non_empty_conflict_warning(
    match: _MatchedRow,
    pdf_values: list[str],
    expected_columns: int,
) -> Optional[dict[str, Any]]:
    row = match.html_row
    if row.effective_width != expected_columns:
        return None
    anchor_count = _same_column_match_count(row, pdf_values, expected_columns)
    if anchor_count < _MIN_SAME_COLUMN_ANCHORS:
        return None
    conflicts = []
    for cell in row.cells:
        if cell.colspan != 1 or cell.start_column >= expected_columns:
            continue
        pdf_value = pdf_values[cell.start_column]
        if (
            _normalize_text(cell.text)
            and _normalize_text(pdf_value)
            and _normalize_text(cell.text) != _normalize_text(pdf_value)
        ):
            conflicts.append(
                {
                    "column": cell.start_column,
                    "mineru_value": cell.text,
                    "pdf_text_value": pdf_value,
                }
            )
    if not conflicts:
        return None
    return {
        "warning_code": "TABLE_CELL_SOURCE_CONFLICT",
        "row": row.index,
        "conflicts": conflicts,
        "row_match_score": round(match.score, 4),
        "same_column_anchors": anchor_count,
    }


def _valid_bbox(value: object, page_width: float, page_height: float) -> Optional[tuple[float, float, float, float]]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        x0, y0, x1, y1 = map(float, value)
    except (TypeError, ValueError):
        return None
    if max(x0, y0, x1, y1) <= 1.5:
        x0, x1 = x0 * page_width, x1 * page_width
        y0, y1 = y0 * page_height, y1 * page_height
    x0, x1 = sorted((max(0.0, x0), min(page_width, x1)))
    y0, y1 = sorted((max(0.0, y0), min(page_height, y1)))
    if x1 - x0 < 20 or y1 - y0 < 10:
        return None
    return x0, y0, x1, y1


def _iter_table_spans(block: dict[str, Any], inherited_bbox: object = None):
    current_bbox = block.get("bbox", inherited_bbox)
    for line in block.get("lines", []) or []:
        for span in line.get("spans", []) or []:
            if span.get("type") == "table" and span.get("html"):
                yield span, span.get("bbox", current_bbox)
    for child in block.get("blocks", []) or []:
        yield from _iter_table_spans(child, current_bbox)


def _extract_words(page, bbox: tuple[float, float, float, float]) -> list[_PdfWord]:
    x0, y0, x1, y1 = bbox
    words: list[_PdfWord] = []
    for raw_word in page.get_text("words") or []:
        if len(raw_word) < 5:
            continue
        wx0, wy0, wx1, wy1 = map(float, raw_word[:4])
        text = str(raw_word[4] or "").strip()
        center_x = (wx0 + wx1) / 2.0
        center_y = (wy0 + wy1) / 2.0
        if text and x0 - 2 <= center_x <= x1 + 2 and y0 - 2 <= center_y <= y1 + 2:
            words.append(_PdfWord(text, (wx0, wy0, wx1, wy1)))
    return words


def _repair_table_html(html_text: str, pdf_words: list[_PdfWord]) -> tuple[str, list[dict], list[dict]]:
    soup = BeautifulSoup(html_text, "html.parser")
    table = soup.find("table")
    if table is None:
        return html_text, [], []
    if not _looks_like_measurement_table(table):
        return html_text, [], []
    rows = _expand_html_rows(table)
    expected_columns = _expected_column_count(rows)
    if expected_columns < 3:
        return html_text, [], []
    pdf_lines = _cluster_pdf_words(pdf_words)
    matches = _match_rows(rows, pdf_lines)
    centers = _learn_column_centers(matches, expected_columns)
    if len(centers) < max(3, expected_columns - 2):
        return html_text, [], [
            {
                "warning_code": "TABLE_CELL_ALIGNMENT_AMBIGUOUS",
                "reason": "insufficient_column_anchors",
                "expected_columns": expected_columns,
                "learned_columns": sorted(centers),
            }
        ]

    repairs: list[dict] = []
    warnings: list[dict] = []
    for match in matches:
        pdf_values, pdf_bboxes = _pdf_cells_by_column(
            match.pdf_words,
            centers,
            expected_columns,
        )
        repair = _repair_explicit_empty_cell(
            match,
            pdf_values,
            pdf_bboxes,
            expected_columns,
        )
        if repair is None:
            repair = _repair_single_cell_row_shift(
                soup,
                match,
                pdf_values,
                pdf_bboxes,
                expected_columns,
            )
        if repair is not None:
            repairs.append(repair)
            continue
        warning = _non_empty_conflict_warning(match, pdf_values, expected_columns)
        if warning is not None:
            warnings.append(warning)

    return str(table), repairs, warnings


def repair_mineru_table_cells_from_pdf_text(
    pdf_bytes: bytes,
    middle_json: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Repair high-confidence table-cell omissions in ``middle_json`` in place."""
    repairs: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    try:
        import fitz

        document = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        warning = {
            "warning_code": "TABLE_TEXT_LAYER_UNAVAILABLE",
            "reason": f"pdf_open_failed: {exc}",
        }
        middle_json["_table_cell_repairs"] = repairs
        middle_json["_table_cell_warnings"] = [warning]
        return repairs, [warning]

    try:
        for page_position, page_info in enumerate(middle_json.get("pdf_info", []) or []):
            raw_page_index = page_info.get("page_idx")
            page_index = int(raw_page_index if raw_page_index is not None else page_position)
            if not (0 <= page_index < document.page_count):
                continue
            page = document.load_page(page_index)
            page_rect = page.rect
            for table_index, (span, bbox_value) in enumerate(
                table_span
                for block in page_info.get("para_blocks", []) or []
                for table_span in _iter_table_spans(block)
            ):
                bbox = _valid_bbox(bbox_value, float(page_rect.width), float(page_rect.height))
                if bbox is None:
                    continue
                pdf_words = _extract_words(page, bbox)
                if not pdf_words:
                    warnings.append(
                        {
                            "warning_code": "TABLE_TEXT_LAYER_UNAVAILABLE",
                            "page": page_index + 1,
                            "table": table_index,
                            "table_bbox": list(bbox),
                        }
                    )
                    continue
                repaired_html, table_repairs, table_warnings = _repair_table_html(
                    str(span.get("html") or ""),
                    pdf_words,
                )
                if table_repairs:
                    span["html"] = repaired_html
                for record in table_repairs:
                    repairs.append(
                        {
                            "page": page_index + 1,
                            "table": table_index,
                            "table_bbox": list(bbox),
                            **record,
                        }
                    )
                for record in table_warnings:
                    warnings.append(
                        {
                            "page": page_index + 1,
                            "table": table_index,
                            "table_bbox": list(bbox),
                            **record,
                        }
                    )
    finally:
        document.close()

    middle_json["_table_cell_repairs"] = repairs
    middle_json["_table_cell_warnings"] = warnings
    return repairs, warnings
