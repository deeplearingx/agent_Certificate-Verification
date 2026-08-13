"""Recover CNAS out-of-scope marks from the native PDF character layer.

MinerU may omit a small trailing down-triangle, normalize it to another glyph,
or append it to the final measurement cell.  This service only uses marks that
actually exist in the PDF text layer and aligns them to a MinerU caption or
table row by geometry.  It never invents a mark.
"""

from __future__ import annotations

from dataclasses import dataclass
import io
import re
from typing import Any, Iterable, Optional

from bs4 import BeautifulSoup, Tag


SCOPE_MARK_REPAIR_VERSION = 1
CANONICAL_SCOPE_MARK = "▽"
SCOPE_MARK_FIELD = "CNAS范围标记"
SCOPE_MARK_VARIANTS = frozenset({"▽", "▼", "∇", "▿"})
_ROW_Y_TOLERANCE = 8.0
_CAPTION_Y_TOLERANCE = 8.0
_CAPTION_MAX_HORIZONTAL_GAP = 110.0


def scope_mark_repair_config() -> dict[str, Any]:
    return {
        "version": SCOPE_MARK_REPAIR_VERSION,
        "enabled": True,
        "canonical_mark": CANONICAL_SCOPE_MARK,
        "source_marks": sorted(SCOPE_MARK_VARIANTS),
        "row_y_tolerance": _ROW_Y_TOLERANCE,
        "caption_y_tolerance": _CAPTION_Y_TOLERANCE,
        "caption_max_horizontal_gap": _CAPTION_MAX_HORIZONTAL_GAP,
    }


@dataclass(frozen=True)
class _PdfMark:
    raw: str
    bbox: tuple[float, float, float, float]

    @property
    def x_center(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2.0

    @property
    def y_center(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2.0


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
    if x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1, y1


def _iter_blocks(blocks: Iterable[dict[str, Any]]):
    for block in blocks or []:
        if not isinstance(block, dict):
            continue
        yield block
        yield from _iter_blocks(block.get("blocks", []))


def _block_text(block: dict[str, Any]) -> str:
    parts: list[str] = []
    for line in block.get("lines", []) or []:
        for span in line.get("spans", []) or []:
            content = span.get("content")
            if content is not None:
                parts.append(str(content))
    return "".join(parts).strip()


def _append_caption_mark(block: dict[str, Any]) -> bool:
    if any(mark in _block_text(block) for mark in SCOPE_MARK_VARIANTS):
        return False
    lines = block.get("lines", []) or []
    for line in reversed(lines):
        spans = line.get("spans", []) or []
        for span in reversed(spans):
            if span.get("content") is None:
                continue
            span["content"] = f"{str(span.get('content') or '').rstrip()} {CANONICAL_SCOPE_MARK}"
            return True
    return False


def _iter_table_spans(block: dict[str, Any], inherited_bbox: object = None):
    current_bbox = block.get("bbox", inherited_bbox)
    for line in block.get("lines", []) or []:
        for span in line.get("spans", []) or []:
            if span.get("type") == "table" and span.get("html"):
                yield span, span.get("bbox", current_bbox)
    for child in block.get("blocks", []) or []:
        yield from _iter_table_spans(child, current_bbox)


def _extract_pdf_marks(page) -> list[_PdfMark]:
    """Read marks with pdfplumber; PyMuPDF maps some embedded glyphs to U+FFFD."""
    marks: list[_PdfMark] = []
    for char in page.chars or []:
        glyph = str(char.get("text") or "")
        if glyph not in SCOPE_MARK_VARIANTS:
            continue
        try:
            bbox = (
                float(char["x0"]),
                float(char["top"]),
                float(char["x1"]),
                float(char["bottom"]),
            )
        except (KeyError, TypeError, ValueError):
            continue
        marks.append(_PdfMark(glyph, bbox))
    return marks


def _extract_fitz_marks(page) -> list[_PdfMark]:
    """Read marks from PyMuPDF when the optional pdfplumber is unavailable."""

    marks: list[_PdfMark] = []
    for block in (page.get_text("rawdict") or {}).get("blocks", []) or []:
        for line in block.get("lines", []) or []:
            for span in line.get("spans", []) or []:
                for char in span.get("chars", []) or []:
                    glyph = str(char.get("c") or "")
                    bbox = char.get("bbox")
                    if glyph not in SCOPE_MARK_VARIANTS or not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                        continue
                    try:
                        marks.append(_PdfMark(glyph, tuple(map(float, bbox))))
                    except (TypeError, ValueError):
                        continue
    return marks


def _row_bounds(page, table_bbox: tuple[float, float, float, float]) -> list[tuple[float, float, str]]:
    x0, y0, x1, y1 = table_bbox
    words = [
        word
        for word in page.get_text("words") or []
        if len(word) >= 5
        and x0 - 2 <= (float(word[0]) + float(word[2])) / 2 <= x1 + 12
        and y0 - 2 <= (float(word[1]) + float(word[3])) / 2 <= y1 + 2
    ]
    lines: list[list[tuple]] = []
    for word in sorted(words, key=lambda item: ((float(item[1]) + float(item[3])) / 2, float(item[0]))):
        center = (float(word[1]) + float(word[3])) / 2
        target = next((line for line in reversed(lines[-5:]) if abs(center - sum((float(item[1]) + float(item[3])) / 2 for item in line) / len(line)) <= 3.5), None)
        if target is None:
            lines.append([word])
        else:
            target.append(word)
    result = []
    for line in lines:
        text = "".join(str(word[4] or "") for word in sorted(line, key=lambda item: float(item[0])))
        result.append((min(float(word[1]) for word in line), max(float(word[3]) for word in line), text))
    return result


def _html_data_rows(table: Tag) -> list[Tag]:
    rows = table.find_all("tr", recursive=False)
    if not rows:
        rows = table.find_all("tr")
    return [
        row
        for row in rows
        if sum(bool(re.search(r"\d", cell.get_text(" ", strip=True))) for cell in row.find_all(["td", "th"], recursive=False)) >= 2
    ]


def _line_matches_html_row(line_text: str, row: Tag) -> bool:
    row_text = re.sub(r"\s+", "", row.get_text(" ", strip=True))
    source_text = re.sub(r"\s+", "", line_text)
    if not row_text or not source_text:
        return False
    row_tokens = [
        re.sub(r"\s+", "", cell.get_text(" ", strip=True))
        for cell in row.find_all(["td", "th"], recursive=False)
        if cell.get_text(" ", strip=True)
    ]
    matches = sum(token in source_text for token in row_tokens if token)
    return matches >= min(2, len(row_tokens))


def _append_html_mark_column(html_text: str, line_text: str) -> tuple[str, bool, int]:
    soup = BeautifulSoup(html_text, "html.parser")
    table = soup.find("table")
    if table is None:
        return html_text, False, -1
    data_rows = _html_data_rows(table)
    matching = [index for index, row in enumerate(data_rows) if _line_matches_html_row(line_text, row)]
    if len(matching) != 1:
        return html_text, False, -1
    data_row_index = matching[0]
    target = data_rows[data_row_index]
    cells = target.find_all(["td", "th"], recursive=False)
    if any(any(mark in cell.get_text(" ", strip=True) for mark in SCOPE_MARK_VARIANTS) for cell in cells):
        return str(table), False, data_row_index
    new_cell = soup.new_tag("td")
    new_cell.string = CANONICAL_SCOPE_MARK
    target.append(new_cell)
    return str(table), True, data_row_index


def repair_cnas_scope_marks_from_pdf_text(pdf_bytes: bytes, middle_json: dict[str, Any]) -> tuple[list[dict], list[dict]]:
    """Repair caption/table-row marks in ``middle_json`` using PDF geometry."""
    repairs: list[dict] = []
    warnings: list[dict] = []
    document = None
    plumber_document = None
    try:
        import fitz
        document = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        warning = {"warning_code": "SCOPE_MARK_TEXT_LAYER_UNAVAILABLE", "reason": f"pdf_open_failed: {exc}"}
        middle_json["_scope_mark_repairs"] = repairs
        middle_json["_scope_mark_warnings"] = [warning]
        return repairs, [warning]

    try:
        import pdfplumber

        plumber_document = pdfplumber.open(io.BytesIO(pdf_bytes))
    except Exception:
        plumber_document = None

    try:
        for page_position, page_info in enumerate(middle_json.get("pdf_info", []) or []):
            page_index = int(page_info.get("page_idx", page_position))
            if not (0 <= page_index < document.page_count):
                continue
            page = document.load_page(page_index)
            page_width, page_height = float(page.rect.width), float(page.rect.height)
            marks = (
                _extract_pdf_marks(plumber_document.pages[page_index])
                if plumber_document is not None and page_index < len(plumber_document.pages)
                else _extract_fitz_marks(page)
            )
            if not marks:
                continue

            blocks = [*page_info.get("para_blocks", []), *page_info.get("discarded_blocks", [])]
            captions: list[tuple[dict[str, Any], tuple[float, float, float, float]]] = []
            for block in _iter_blocks(blocks):
                if block.get("type") not in {"table_caption", "title"}:
                    continue
                bbox = _valid_bbox(block.get("bbox"), page_width, page_height)
                if bbox and _block_text(block):
                    captions.append((block, bbox))

            table_entries = []
            for block in page_info.get("para_blocks", []) or []:
                for span, bbox_value in _iter_table_spans(block):
                    bbox = _valid_bbox(bbox_value, page_width, page_height)
                    if bbox:
                        table_entries.append((span, bbox))

            used_marks: set[int] = set()
            for mark_index, mark in enumerate(marks):
                caption_candidates = []
                for block, bbox in captions:
                    vertical_distance = abs(mark.y_center - (bbox[1] + bbox[3]) / 2)
                    horizontal_gap = mark.bbox[0] - bbox[2]
                    if (
                        vertical_distance <= _CAPTION_Y_TOLERANCE
                        and -2 <= horizontal_gap <= _CAPTION_MAX_HORIZONTAL_GAP
                    ):
                        caption_candidates.append((vertical_distance, abs(horizontal_gap), block, bbox))
                if caption_candidates:
                    _, _, block, _ = min(caption_candidates, key=lambda item: (item[0], item[1]))
                    if _append_caption_mark(block):
                        repairs.append({"repair_type": "scope_mark_caption_from_pdf_text", "page": page_index + 1, "raw_mark": mark.raw, "canonical_mark": CANONICAL_SCOPE_MARK, "source_bbox": list(mark.bbox), "caption": _block_text(block), "confidence": 0.99})
                    used_marks.add(mark_index)

            for table_index, (span, bbox) in enumerate(table_entries):
                table_marks = [
                    (index, mark)
                    for index, mark in enumerate(marks)
                    if index not in used_marks
                    and bbox[1] - 3 <= mark.y_center <= bbox[3] + 3
                    and bbox[0] - 3 <= mark.x_center <= max(bbox[2] + 30, page_width)
                ]
                if not table_marks:
                    continue
                line_bounds = _row_bounds(page, bbox)
                data_lines = [(top, bottom, text) for top, bottom, text in line_bounds if sum(char.isdigit() for char in text) >= 2]
                for mark_index, mark in table_marks:
                    candidates = [
                        (abs(mark.y_center - (top + bottom) / 2), row_index)
                        for row_index, (top, bottom, _) in enumerate(data_lines)
                        if top - _ROW_Y_TOLERANCE <= mark.y_center <= bottom + _ROW_Y_TOLERANCE
                    ]
                    if not candidates:
                        warnings.append({"warning_code": "SCOPE_MARK_ROW_ALIGNMENT_AMBIGUOUS", "page": page_index + 1, "table": table_index, "raw_mark": mark.raw, "source_bbox": list(mark.bbox)})
                        continue
                    distance, row_index = min(candidates)
                    line_text = data_lines[row_index][2]
                    repaired_html, applied, html_row_index = _append_html_mark_column(str(span.get("html") or ""), line_text)
                    if applied:
                        span["html"] = repaired_html
                        repairs.append({"repair_type": "scope_mark_table_row_from_pdf_text", "page": page_index + 1, "table": table_index, "row": html_row_index, "raw_mark": mark.raw, "canonical_mark": CANONICAL_SCOPE_MARK, "source_bbox": list(mark.bbox), "row_y_distance": round(distance, 3), "confidence": 0.99})
                    elif html_row_index < 0:
                        warnings.append({"warning_code": "SCOPE_MARK_HTML_ROW_AMBIGUOUS", "page": page_index + 1, "table": table_index, "raw_mark": mark.raw, "source_bbox": list(mark.bbox), "pdf_row_text": line_text})
                    used_marks.add(mark_index)
    finally:
        if document is not None:
            document.close()
        if plumber_document is not None:
            plumber_document.close()

    middle_json["_scope_mark_repairs"] = repairs
    middle_json["_scope_mark_warnings"] = warnings
    return repairs, warnings
