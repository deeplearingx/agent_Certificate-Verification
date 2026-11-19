"""Recover CNAS out-of-scope marks from the native PDF character layer.

MinerU may omit a small trailing down-triangle, normalize it to another glyph,
or append it to the final measurement cell.  This service only uses marks that
actually exist in the PDF text layer and aligns them to a MinerU caption or
table row by geometry.  It never invents a mark.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import io
from pathlib import Path
import re
from typing import Any, Iterable, Optional
import unicodedata

from bs4 import BeautifulSoup, Tag

from langchain_app.services.mineru_table_cell_repair import (
    _PdfWord,
    _cluster_pdf_words,
    _expand_html_rows,
    _extract_words,
    _normalize_text,
)


SCOPE_MARK_REPAIR_VERSION = 2
CANONICAL_SCOPE_MARK = "▽"
SCOPE_MARK_FIELD = "CNAS范围标记"
SCOPE_MARK_VARIANTS = frozenset({"▽", "▼", "∇", "▿"})
_ROW_Y_TOLERANCE = 8.0
_ROW_MAX_HORIZONTAL_GAP = 45.0
_CAPTION_Y_TOLERANCE = 8.0
_CAPTION_MAX_HORIZONTAL_GAP = 110.0
_SCOPE_MARK_PATTERN = re.compile(r"[▽▼∇▿]")
_CHANNEL_HEADERS = {"通道", "channel", "(channel)", "通道(channel)"}
_CHANNEL_ID = re.compile(r"(?:ch)?(?:[a-z][0-9]*|[0-9]+)")
_NUMBER_CELL = re.compile(r"([±+\-]?)([0-9]+)(?:\.([0-9]+))?")
_UNIT_CELL = re.compile(r"\([a-zµω°%][a-zµω°%0-9/·^.-]*\)", re.IGNORECASE)
_CACHED_SECTION_TABLE = re.compile(
    r"^[ \t]*(?:\#{1,6}[ \t]+)?(?P<title>[0-9]+(?:\.[0-9]+)*[.、]?[ \t]+[^\r\n]+)"
    r"\r?\n\s*(?P<table><table\b[^>]*>.*?</table>)",
    re.MULTILINE | re.DOTALL | re.IGNORECASE,
)
_SECTION_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)*[.、]?")
_RowKey = tuple[str, tuple[str, ...], tuple[str, ...]]


def scope_mark_repair_config() -> dict[str, Any]:
    return {
        "version": SCOPE_MARK_REPAIR_VERSION,
        "enabled": True,
        "canonical_mark": CANONICAL_SCOPE_MARK,
        "source_marks": sorted(SCOPE_MARK_VARIANTS),
        "row_y_tolerance": _ROW_Y_TOLERANCE,
        "row_max_horizontal_gap": _ROW_MAX_HORIZONTAL_GAP,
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


def _clean_cell(value: str) -> str:
    text = _SCOPE_MARK_PATTERN.sub("", value)
    unit = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).replace("μ", "µ")
    if _UNIT_CELL.fullmatch(unit) and unit.casefold() not in _CHANNEL_HEADERS:
        return unit
    return _normalize_text(text)


def _cell_key(value: str) -> str:
    number = _NUMBER_CELL.fullmatch(value)
    if not number:
        return value
    sign, integer, fraction = number.groups()
    integer = integer.lstrip("0") or "0"
    fraction = (fraction or "").rstrip("0")
    return f"{sign}{integer}.{fraction}" if fraction else f"{sign}{integer}"


def _unit_row(values: list[str]) -> tuple[str, ...]:
    units = tuple(value for value in values if value)
    return units if units and all(map(_UNIT_CELL.fullmatch, units)) else ()


def _row_key(channel: str, units: tuple[str, ...], values: list[str]) -> Optional[_RowKey]:
    if not all(values) or sum(bool(_NUMBER_CELL.fullmatch(value)) for value in values) < 2:
        return None
    return channel, units, tuple(map(_cell_key, values))


def _html_scope_rows(table: Tag, width: int, has_channel: bool) -> list[tuple[_RowKey, Tag]]:
    rows: list[tuple[_RowKey, Tag]] = []
    channel = ""
    units: tuple[str, ...] = ()
    for row in _expand_html_rows(table)[1:]:
        cells = [cell for cell in row.cells if cell.start_column < width]
        if any(cell.colspan != 1 or (cell.rowspan != 1 and cell.start_column != 0) for cell in cells):
            continue
        if row.effective_width < width or any(_clean_cell(cell.text) for cell in row.cells if cell.start_column >= width):
            continue
        slots = [""] * width
        for cell in cells:
            slots[cell.start_column] = _clean_cell(cell.text)
        if has_channel and slots[0]:
            channel = slots[0] if _CHANNEL_ID.fullmatch(slots[0]) else ""
        values = slots[int(has_channel):]
        row_units = _unit_row(values)
        if row_units:
            units = row_units
            continue
        key = _row_key(channel, units, values)
        if key and (channel or not has_channel):
            rows.append((key, row.tag))
    return rows


def _pdf_cells(words: list[_PdfWord]) -> list[_PdfWord]:
    cells: list[_PdfWord] = []
    for word in words:
        value = _clean_cell(word.text)
        if not value:
            continue
        if (cells and _clean_cell(cells[-1].text) in {"±", "+", "-"}
            and _NUMBER_CELL.fullmatch(value) and word.bbox[0] - cells[-1].bbox[2] <= 12):
            sign = cells.pop()
            bbox = (sign.bbox[0], min(sign.bbox[1], word.bbox[1]), word.bbox[2], max(sign.bbox[3], word.bbox[3]))
            word = _PdfWord(sign.text + word.text, bbox)
        cells.append(word)
    return cells


def _channel_column_boundary(lines: list[list[_PdfWord]], width: int) -> Optional[float]:
    for line in lines:
        if len(line) > 1 and _clean_cell(line[0].text) in _CHANNEL_HEADERS:
            return (line[0].x_center + line[1].x_center) / 2
    for line in lines:
        if (len(line) == width and _CHANNEL_ID.fullmatch(_clean_cell(line[0].text))
            and _row_key("", (), [_clean_cell(word.text) for word in line[1:]])):
            return (line[0].x_center + line[1].x_center) / 2
    return None


def _pdf_scope_rows(page, bbox: tuple[float, float, float, float], width: int, has_channel: bool) -> list[tuple[_RowKey, list[_PdfWord]]]:
    lines = [_pdf_cells(line) for line in _cluster_pdf_words(_extract_words(page, bbox))]
    boundary = _channel_column_boundary(lines, width) if has_channel else None
    if has_channel and boundary is None:
        return []
    rows: list[tuple[_RowKey, list[_PdfWord]]] = []
    channel = ""
    units: tuple[str, ...] = ()
    for line in lines:
        if not line:
            continue
        values = [_clean_cell(word.text) for word in line]
        has_channel_word = boundary is not None and line[0].x_center < boundary
        fields = values[int(has_channel_word):]
        row_units = _unit_row(fields)
        key = _row_key(channel, units, fields) if len(fields) == width - int(has_channel) else None
        if has_channel_word and (row_units or key):
            channel = values[0] if _CHANNEL_ID.fullmatch(values[0]) else ""
        if row_units:
            units = row_units
        elif key and (channel or not has_channel):
            rows.append(((channel, units, key[2]), line))
    return rows


def _matching_html_row(pdf_keys: list[_RowKey], html_keys: list[_RowKey], pdf_index: int) -> Optional[int]:
    key = pdf_keys[pdf_index]
    matches = [index for index, candidate in enumerate(html_keys) if candidate == key]
    if len(matches) == 1 and pdf_keys.count(key) == 1:
        return matches[0]
    # Identical rows need an independently identifiable neighbor and the same row sequence.
    if pdf_keys == html_keys and any(
        0 <= neighbor < len(pdf_keys) and pdf_keys.count(pdf_keys[neighbor]) == 1
        for neighbor in (pdf_index - 1, pdf_index + 1)
    ):
        return pdf_index
    return None


def _repair_table_marks(page, span: dict, bbox: tuple[float, float, float, float], marks: list[_PdfMark]) -> tuple[list[dict], list[dict]]:
    soup = BeautifulSoup(str(span["html"]), "html.parser")
    table = soup.find("table")
    header = table.find("tr") if table is not None else None
    if header is None:
        return [], []
    headers = header.find_all(["td", "th"], recursive=False)
    if len(headers) < 2 or any(cell.get("colspan", "1") != "1" for cell in headers):
        return [], []
    has_channel = _clean_cell(headers[0].get_text(" ")) in _CHANNEL_HEADERS
    pdf_rows = _pdf_scope_rows(page, bbox, len(headers), has_channel)
    html_rows = _html_scope_rows(table, len(headers), has_channel)
    pdf_keys = [key for key, _ in pdf_rows]
    html_keys = [key for key, _ in html_rows]
    repairs: list[dict] = []
    warnings: list[dict] = []
    for mark in marks:
        evidence = {"raw_mark": mark.raw, "source_bbox": list(mark.bbox)}
        candidates = []
        for index, (_, words) in enumerate(pdf_rows):
            top = min(word.bbox[1] for word in words)
            bottom = max(word.bbox[3] for word in words)
            right = words[-1].bbox[2]
            if words[-1].text[-1:] in SCOPE_MARK_VARIANTS and mark.x_center >= words[-1].x_center:
                right = min(right, mark.bbox[0])
            if (top <= mark.y_center <= bottom
                and abs(mark.y_center - (top + bottom) / 2) <= _ROW_Y_TOLERANCE
                and -2 <= mark.bbox[0] - right <= _ROW_MAX_HORIZONTAL_GAP):
                candidates.append((index, abs(mark.y_center - (top + bottom) / 2)))
        if len(candidates) != 1:
            warnings.append({"warning_code": "SCOPE_MARK_ROW_ALIGNMENT_AMBIGUOUS", **evidence})
            continue
        pdf_index, distance = candidates[0]
        html_index = _matching_html_row(pdf_keys, html_keys, pdf_index)
        if html_index is None:
            warnings.append({"warning_code": "SCOPE_MARK_HTML_ROW_AMBIGUOUS", "pdf_row_values": pdf_keys[pdf_index][2], **evidence})
            continue
        target = html_rows[html_index][1]
        if _SCOPE_MARK_PATTERN.search(target.get_text()):
            continue
        cell = soup.new_tag("td")
        cell.string = CANONICAL_SCOPE_MARK
        target.append(cell)
        repairs.append({
            "repair_type": "scope_mark_table_row_from_pdf_text", "row": html_index,
            "canonical_mark": CANONICAL_SCOPE_MARK, "channel": pdf_keys[pdf_index][0],
            "row_y_distance": round(distance, 3), "confidence": 0.99, **evidence,
        })
    if repairs:
        span["html"] = str(table)
    return repairs, warnings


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

            table_marks: dict[int, list[_PdfMark]] = defaultdict(list)
            for mark_index, mark in enumerate(marks):
                if mark_index in used_marks:
                    continue
                candidates = [
                    index for index, (_, bbox) in enumerate(table_entries)
                    if bbox[1] - 3 <= mark.y_center <= bbox[3] + 3
                    and bbox[0] - 3 <= mark.x_center <= bbox[2] + _ROW_MAX_HORIZONTAL_GAP
                ]
                if len(candidates) == 1:
                    table_marks[candidates[0]].append(mark)
                elif candidates:
                    warnings.append({
                        "warning_code": "SCOPE_MARK_TABLE_ALIGNMENT_AMBIGUOUS", "page": page_index + 1,
                        "raw_mark": mark.raw, "source_bbox": list(mark.bbox), "candidate_tables": candidates,
                    })

            for table_index, assigned_marks in table_marks.items():
                span, bbox = table_entries[table_index]
                table_repairs, table_warnings = _repair_table_marks(page, span, bbox, assigned_marks)
                location = {"page": page_index + 1, "table": table_index}
                repairs.extend({**location, **record} for record in table_repairs)
                warnings.extend({**location, **record} for record in table_warnings)
    finally:
        if document is not None:
            document.close()
        if plumber_document is not None:
            plumber_document.close()

    middle_json["_scope_mark_repairs"] = repairs
    middle_json["_scope_mark_warnings"] = warnings
    return repairs, warnings


def repair_cached_scope_marks(pdf_path: Path, markdown: str) -> tuple[str, int, list[dict]]:
    """Run row recovery on source-matched HTML tables under unique PDF section headings."""
    tables: dict[str, list[re.Match[str]]] = defaultdict(list)
    for match in _CACHED_SECTION_TABLE.finditer(markdown):
        tables[_clean_cell(match["title"])].append(match)
    if not tables:
        return markdown, 0, []

    import fitz

    pdf_bytes = pdf_path.read_bytes()
    section_locations: dict[str, list[tuple[int, list[float]]]] = defaultdict(list)
    with fitz.open(stream=pdf_bytes, filetype="pdf") as document:
        for page in document:
            lines = _cluster_pdf_words(_extract_words(page, tuple(page.rect)))
            headings = [
                (line, _clean_cell("".join(word.text for word in line)))
                for line in lines
                if len(line) > 1 and _SECTION_NUMBER.fullmatch(_clean_cell(line[0].text))
                and re.match(r"[A-Za-z\u4e00-\u9fff]", line[1].text)
            ]
            for index, (line, title) in enumerate(headings):
                if title not in tables:
                    continue
                left = line[0].bbox[0]
                next_top = next((
                    next_line[0].bbox[1] for next_line, _ in headings[index + 1:]
                    if abs(next_line[0].bbox[0] - left) <= 5
                ), page.rect.y1)
                bbox = [max(0, left - 8), max(word.bbox[3] for word in line), page.rect.x1, next_top]
                section_locations[title].append((page.number, bbox))

    spans_by_page: dict[int, list[dict]] = defaultdict(list)
    replacements: list[tuple[re.Match[str], dict]] = []
    for title, matches in tables.items():
        locations = section_locations[title]
        if len(matches) != 1 or len(locations) != 1:
            continue
        (page_index, bbox), = locations
        match = matches[0]
        span = {"type": "table", "bbox": bbox, "html": match["table"]}
        spans_by_page[page_index].append(span)
        replacements.append((match, span))
    if not replacements:
        return markdown, 0, []
    middle_json = {"pdf_info": [
        {"page_idx": page_index, "para_blocks": [{"lines": [{"spans": spans}]}]}
        for page_index, spans in spans_by_page.items()
    ]}
    repairs, warnings = repair_cnas_scope_marks_from_pdf_text(pdf_bytes, middle_json)
    for match, span in reversed(replacements):
        if span["html"] != match["table"]:
            markdown = markdown[:match.start("table")] + span["html"] + markdown[match.end("table"):]
    return markdown, len(repairs), warnings
