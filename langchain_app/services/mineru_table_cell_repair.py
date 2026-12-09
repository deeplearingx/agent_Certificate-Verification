"""Conservative PDF text-layer validation for MinerU table HTML.

MinerU remains responsible for locating tables and recovering their structure.
For a verified frequency measurement error table, the PDF text layer supplies
the indicated value and limit. For a verified input impedance table, the text
layer can also supply multiple empty result cells and a missing deflection unit.
Verified pulse tables can recover damaged unit labels and reference values.
Verified amplitude flatness tables can restore shifted uncertainty values.
The general validator repairs two cases:

* one explicit empty HTML cell with one unambiguous PDF value; and
* one missing/extra physical cell that shifted a complete data row.

The general validator reports conflicting non-empty values.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher
import html
import math
from pathlib import Path
import re
import statistics
import unicodedata
from typing import Any, Iterable, Optional

from bs4 import BeautifulSoup, Tag


TABLE_CELL_REPAIR_VERSION = 9
FREQUENCY_SOURCE_UNCONFIRMED = "TABLE_FREQUENCY_SOURCE_UNCONFIRMED"
IMPEDANCE_SOURCE_UNCONFIRMED = "TABLE_INPUT_IMPEDANCE_SOURCE_UNCONFIRMED"
PULSE_SOURCE_UNCONFIRMED = "TABLE_PULSE_SOURCE_UNCONFIRMED"
FLATNESS_SOURCE_UNCONFIRMED = "TABLE_FLATNESS_SOURCE_UNCONFIRMED"
WAVE_AMPLITUDE_SOURCE_UNCONFIRMED = "TABLE_WAVE_AMPLITUDE_SOURCE_UNCONFIRMED"
BANDWIDTH_SOURCE_UNCONFIRMED = "TABLE_BANDWIDTH_SOURCE_UNCONFIRMED"
PULSE_TIME_SOURCE_UNCONFIRMED = "TABLE_PULSE_TIME_SOURCE_UNCONFIRMED"
_ROW_MATCH_THRESHOLD = 0.70
_MIN_SAME_COLUMN_ANCHORS = 4
_MAX_COLUMN_DISTANCE = 34.0
_FREQUENCY_HEADER_ZH = ("通道", "标准值", "指示值", "误差", "允许误差", "结论", "u")
_FREQUENCY_HEADER_EN = (
    "(channel)", "(reference)", "(indicated)", "(error)", "(limit)", "(pass/fail)", "(k=2)",
)
_FREQUENCY_HEADER_BILINGUAL = tuple(zh + en for zh, en in zip(_FREQUENCY_HEADER_ZH, _FREQUENCY_HEADER_EN))
_FREQUENCY_TITLE = re.compile(
    r"(?:[0-9]+(?:\.[0-9]+)*[.、]?)?(?:频率测量误差(?:\(frequencymeasurementerror\))?|frequencymeasurementerror)"
)
_FREQUENCY_MD_HEADING = re.compile(r"^.*(?:频率测量误差|Frequency Measurement Error).*$", re.MULTILINE | re.IGNORECASE)
_HTML_TABLE = re.compile(r"\s*(<table\b[^>]*>.*?</table>)", re.IGNORECASE | re.DOTALL)
_NUMBERED_PDF_HEADING = re.compile(r"[0-9]+(?:\.[0-9]+)*[.、]?")
_FREQUENCY_UNIT = re.compile(r"\([kmg]?hz\)")
_DECIMAL_TEXT = r"[0-9]+(?:\.[0-9]+)?"
_TABLE_NUMBER = re.compile(rf"[+-]?{_DECIMAL_TEXT}")
_SYMMETRIC_LIMIT = re.compile(rf"±{_DECIMAL_TEXT}")
_FREQUENCY_TARGETS = {2: "indicated", 4: "limit"}
_FREQUENCY_CHECK_COLUMNS = (3, 5, 6)  # Error, pass/fail, and uncertainty.
_FrequencyRowKey = tuple[str, tuple[str, ...], Decimal]
_IMPEDANCE_HEADER_ZH = ("通道", "偏转因数", "标称值", "标准值", "误差", "允许误差", "结论", "u")
_IMPEDANCE_HEADER_EN = (
    "(channel)", "(defection)", "(nominal)", "(reference)", "(error)", "(limit)", "(pass/fail)", "(k=2)",
)
_IMPEDANCE_HEADER_BILINGUAL = tuple(zh + en for zh, en in zip(_IMPEDANCE_HEADER_ZH, _IMPEDANCE_HEADER_EN))
_IMPEDANCE_TITLE = re.compile(
    r"(?:[0-9]+(?:\.[0-9]+)*[.、]?)?(?:输入阻抗(?:\(inputimpedance\))?|inputimpedance)(?:\((?:dc|ac)coupled\))?"
)
_IMPEDANCE_MD_HEADING = re.compile(r"^.*(?:输入阻抗|Input Impedance).*$", re.MULTILINE | re.IGNORECASE)
_PDF_DATA_FOOTER = re.compile(r"(?:第[0-9]+页.*)?(?:数据页|\(?datasheet).*|pageof", re.IGNORECASE)
_IMPEDANCE_UNIT = re.compile(r"\([kM]?Ω\)")
_DEFLECTION_UNIT = re.compile(r"\([µum]?V/div\)")
_IMPEDANCE_RESULT_FIELDS = ("reference", "error", "limit", "result", "uncertainty")
_ImpedanceRowKey = tuple[str, str, str, tuple[str, ...]]
_PULSE_PERIOD_ZH = ("标称值", "标准值", "误差", "允许误差", "结论", "u")
_PULSE_PERIOD_EN = ("(nominal)", "(reference)", "(error)", "(limit)", "(pass/fail)", "(k=2)")
_VERIFIED_TABLE_HEADERS = {
    "wave_amplitude": (
        ("通道", "输出电阻", "标称值", "标准值", "误差", "允许误差", "结论", "u"),
        ("(channel)", "(impedance)", "(nominal)", "(reference)", "(error)", "(limit)", "(pass/fail)", "(k=2)"),
    ),
    "amplitude": (("通道", *_PULSE_PERIOD_ZH), ("(channel)", *_PULSE_PERIOD_EN)),
    "period": (_PULSE_PERIOD_ZH, _PULSE_PERIOD_EN),
    "duty_cycle": (
        ("通道", "频率", "标称值", "标准值", "误差", "u"),
        ("(channel)", "(frequency)", "(nominal)", "(reference)", "(error)", "(k=2)"),
    ),
    "bandwidth": (
        ("通道", "偏转因数", "频带宽度", "允许误差", "结论", "u"),
        ("(channel)", "(deflection)", "(bandwidth)", "(limit)", "(pass/fail)", "(k=2)"),
    ),
    "pulse_time": (
        ("幅度", "标称值", "测量值", "误差", "u"),
        ("(amplitude)", "(nominal)", "(measurementvalue)", "(error)", "(k=2)"),
    ),
    "flatness": (
        ("通道", "频率", "输出幅度", "平坦度", "", "", "u"),
        ("(channel)", "(frequency)", "(amplitude)", "(flatness)", "", "", "(k=2)"),
    ),
}
_PULSE_TITLE = re.compile(
    r"(?:[0-9]+(?:\.[0-9]+)*[.、]?)?"
    r"(?:(?P<amplitude>脉冲输出幅度(?:\(pulseoutputamplitude\))?|pulseoutputamplitude)(?:\([^()]+\))?"
    r"|(?:连续脉冲周期(?:\(pulseperiod\))?|pulseperiod)(?:\((?:cont'd|continued|续表)\)|续表)?)"
)
_PULSE_MD_HEADING = re.compile(
    r"^.*(?:脉冲输出幅度|连续脉冲周期|脉冲(?:波)?占空比|"
    r"Pulse Output Amplitude|Pulse Period|Pulse (?:Wave )?Duty Cycle|"
    r"连续脉冲宽度|单脉冲宽度|延迟时间|两个单脉冲间的时间间隔|"
    r"(?:Continuous|Single) Pulse Width|Delay Time|Time Interval Between Two Single Pulses).*$",
    re.MULTILINE | re.IGNORECASE,
)
_PULSE_UNITS = {"amplitude": re.compile(r"\([µum]?V\)"), "period": re.compile(r"\([µumnp]?s\)")}
_DUTY_CYCLE_TITLE = re.compile(
    r"(?:[0-9]+(?:\.[0-9]+)*[.、]?)?"
    r"(?:脉冲(?:波)?占空比(?:\(pulse(?:wave)?dutycycle\))?|pulse(?:wave)?dutycycle)"
    r"(?:\([^()]+\))*"
)
_DUTY_CYCLE_FREQUENCY_UNIT = re.compile(r"\([kMG]?Hz\)")
_DUTY_CYCLE_END = re.compile(r"以下空白(?:/nodatahereafter)?|nodatahereafter")
_BANDWIDTH_TITLE = re.compile(
    r"(?:[0-9]+(?:\.[0-9]+)*[.、]?)?"
    r"(?:频带宽度(?:\(freque(?:n)?cybandwidth\))?|freque(?:n)?cybandwidth)"
)
_BANDWIDTH_MD_HEADING = re.compile(r"^.*(?:频带宽度|Freque(?:n)?cy Bandwidth).*$", re.MULTILINE | re.IGNORECASE)
_BANDWIDTH_LOWER_LIMIT = re.compile(rf"(?:≥|>=|>){_DECIMAL_TEXT}")
_BANDWIDTH_UNIT = re.compile(r"\([kMG]?Hz\)")
_PULSE_TIME_TITLE = re.compile(
    r"(?:[0-9]+(?:\.[0-9]+)*[.、]?)?"
    r"(?:连续脉冲宽度(?:\(continuouspulsewidth\))?|continuouspulsewidth"
    r"|单脉冲宽度(?:\(singlepulsewidth\))?|singlepulsewidth"
    r"|延迟时间(?:\(delaytime\))?|delaytime"
    r"|两个单脉冲间的时间间隔(?:\((?:the)?timeintervalbetweentwosinglepulses\))?"
    r"|(?:the)?timeintervalbetweentwosinglepulses)"
)
_PULSE_TIME_DECIMAL_COMMA = re.compile(r"\d+,\d{1,2}")
_FLATNESS_TITLE = re.compile(
    r"(?:[0-9]+(?:\.[0-9]+)*[.、]?)?"
    r"(?:幅度平坦度(?:\(amplitudeflatness\))?|amplitudeflatness)(?:\([^()]+\))*"
)
_FLATNESS_MD_HEADING = re.compile(r"^.*(?:幅度平坦度|Amplitude Flatness).*$", re.MULTILINE | re.IGNORECASE)
_FLATNESS_FREQUENCY_UNIT = re.compile(r"\([kMG]?Hz\)")
_FLATNESS_AMPLITUDE_UNIT = re.compile(r"\(m?Vp-p\)")
_FLATNESS_REFERENCE_MARK = "(ref.)"
_WAVE_AMPLITUDE_TITLE = re.compile(
    r"[0-9]+(?:\.[0-9]+)*[.、]?(?:正弦波|方波|三角波|斜波)输出幅度"
    r"\((?:sine|square|triangle|ramp)waveamplitude\)(?:\([^()]*\))*"
)
_WAVE_AMPLITUDE_MD_HEADING = re.compile(
    r"^.*(?:正弦波|方波|三角波|斜波)输出幅度.*$", re.MULTILINE | re.IGNORECASE
)


def table_cell_repair_config() -> dict[str, Any]:
    return {
        "version": TABLE_CELL_REPAIR_VERSION,
        "enabled": True,
        "repair_empty_cells": True,
        "repair_single_cell_row_shift": True,
        "overwrite_non_empty_conflicts": False,
        "read_verified_frequency_table_values": True,
        "repair_verified_input_impedance_rows": True,
        "repair_verified_pulse_table_values": True,
        "repair_verified_pulse_duty_cycle_reference": True,
        "repair_verified_bandwidth_channel_groups": True,
        "repair_verified_pulse_time_uncertainty_decimal": True,
        "repair_verified_flatness_uncertainty": True,
        "repair_verified_wave_amplitude_uncertainty": True,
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


@dataclass
class _VerifiedTableSection:
    title: str
    key: str
    kind: str
    page: int
    header: list[_PdfWord]
    body: list[list[_PdfWord]]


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


def _frequency_data_rows(values_by_row: list[list[str]]) -> Optional[dict[_FrequencyRowKey, int]]:
    """Read the numbered channel groups and explicit units of this table layout."""
    rows: dict[_FrequencyRowKey, int] = {}
    units: tuple[str, ...] = ()
    channel = ""
    for index, values in enumerate(values_by_row):
        channel_cell, reference, indicated, error, limit, result, uncertainty = map(_normalize_text, values)
        measured_fields = (reference, indicated, error, limit, uncertainty)
        if not channel_cell and not result and all(map(_FREQUENCY_UNIT.fullmatch, measured_fields)):
            if reference != indicated or error != limit or error != uncertainty:
                return None
            units = measured_fields
            continue
        if channel_cell:
            if not re.fullmatch(r"[1-9][0-9]*", channel_cell):
                return None
            channel = channel_cell
        if not (
            channel and units and result in {"p", "f"}
            and _SYMMETRIC_LIMIT.fullmatch(limit)
            and all(_TABLE_NUMBER.fullmatch(value) for value in (reference, indicated, error, uncertainty))
        ):
            return None
        key = (channel, units, Decimal(reference))
        if key in rows:
            return None
        rows[key] = index
    return rows or None


def _split_pdf_line_at_boundaries(
    words: list[_PdfWord],
    boundaries: list[float],
    *,
    lower_limit_column: int | None = None,
    allow_impedance_group: bool = False,
) -> Optional[list[list[_PdfWord]]]:
    columns: list[list[_PdfWord]] = [[] for _ in range(len(boundaries) + 1)]
    for word in words:
        column = bisect_right(boundaries, word.bbox[0])
        if bisect_right(boundaries, word.bbox[2]) != column:
            return None
        columns[column].append(word)
    for column, group in enumerate(columns):
        if len(group) > 1 and not (
            allow_impedance_group and column == 1 and len(group) == 2
            and (_normalize_text(group[0].text + group[1].text) == "highz"
                 or (_TABLE_NUMBER.fullmatch(_normalize_text(group[0].text))
                     and _normalize_text(group[1].text) == "ω"))
        ) and not (
            len(group) == 2 and (
                group[0].text in {"±", "+", "-", "−"}
                or (column == lower_limit_column and group[0].text in {"≥", ">=", ">"})
            )
            and group[0].bbox[2] <= group[1].bbox[0]
        ):
            return None
    return columns


def _read_frequency_table_values(
    rows: list[_HtmlRow],
    pdf_lines: list[list[_PdfWord]],
    page,
    bbox: tuple[float, float, float, float],
) -> Optional[tuple[list[dict], list[dict]]]:
    """Use PDF column geometry only after identifying the same rows in both sources."""
    if not rows or tuple(map(_normalize_text, rows[0].physical_texts)) != _FREQUENCY_HEADER_BILINGUAL:
        return None
    headers = [tuple(_normalize_text(word.text) for word in line) for line in pdf_lines]
    if headers.count(_FREQUENCY_HEADER_EN) != 1:
        return None
    header_index = headers.index(_FREQUENCY_HEADER_EN)
    header_words = pdf_lines[header_index]
    header_top = min(word.y_center for word in header_words)
    if header_index and headers[header_index - 1] == _FREQUENCY_HEADER_ZH:
        header_top = min(word.y_center for word in pdf_lines[header_index - 1])
    x0, _, x1, _ = bbox
    preceding_lines = _cluster_pdf_words(_extract_words(
        page, (max(0, x0 - 32), max(0, header_top - 50), x1, header_top - 5),
    ))
    if not preceding_lines or not _FREQUENCY_TITLE.fullmatch(
        _row_compact_text(word.text for word in preceding_lines[-1])
    ):
        return None

    # From here the title and both sets of column labels identify the target table.
    unconfirmed = ([], [{
        "warning_code": FREQUENCY_SOURCE_UNCONFIRMED,
        "reason": "Check the indicated values and limits against the original PDF",
    }])
    width = len(header_words)
    html_values = []
    for row in rows[1:]:
        if row.effective_width != width or any(
            cell.colspan != 1
            or (cell.rowspan != 1 and cell.start_column != 0)
            or (cell.start_column in _FREQUENCY_TARGETS and cell.tag.find(True) is not None)
            for cell in row.cells
        ):
            return unconfirmed
        values = [""] * width
        for cell in row.cells:
            values[cell.start_column] = cell.text
        html_values.append(values)

    boundaries = [(left.x_center + right.x_center) / 2 for left, right in zip(header_words, header_words[1:])]
    pdf_columns = []
    for line in pdf_lines[header_index + 1:]:
        columns = _split_pdf_line_at_boundaries(line, boundaries)
        if columns is None:
            return unconfirmed
        pdf_columns.append(columns)
    pdf_values = [[_join_column_words(column) for column in line] for line in pdf_columns]
    source_rows = _frequency_data_rows(pdf_values)
    html_rows = _frequency_data_rows(html_values)
    if not source_rows or not html_rows or list(source_rows) != list(html_rows):
        return unconfirmed
    for key, html_index in html_rows.items():
        html_row = html_values[html_index]
        source_row = pdf_values[source_rows[key]]
        if any(_normalize_text(html_row[i]) != _normalize_text(source_row[i]) for i in _FREQUENCY_CHECK_COLUMNS):
            return unconfirmed

    repairs = []
    for key, html_index in html_rows.items():
        row = rows[html_index + 1]
        source_index = source_rows[key]
        for cell in row.cells:
            column = cell.start_column
            if column not in _FREQUENCY_TARGETS:
                continue
            source_value = pdf_values[source_index][column]
            if _normalize_text(cell.text) == _normalize_text(source_value):
                continue
            repairs.append({
                "repair_type": "frequency_value_from_pdf_text",
                "row": row.index,
                "column": column,
                "field": _FREQUENCY_TARGETS[column],
                "channel": key[0],
                "old_value": cell.text,
                "new_value": source_value,
                "source_bbox": _word_bbox_union(pdf_columns[source_index][column]),
            })
            _replace_cell_text(cell, source_value)
    return repairs, []


def repair_cached_frequency_table(pdf_path: Path, markdown: str) -> tuple[str, int, bool]:
    """Refresh a source-matched cache using a uniquely titled table on one PDF page.

    Return the Markdown, number of corrected cells and whether manual checking
    is needed. The caller owns cache identity and publication.
    """
    headings = [
        match for match in _FREQUENCY_MD_HEADING.finditer(markdown)
        if _FREQUENCY_TITLE.fullmatch(_normalize_text(match[0].lstrip(" \t#")))
    ]
    if not headings:
        return markdown, 0, False
    if len(headings) != 1:
        return markdown, 0, True
    match = _HTML_TABLE.match(markdown, headings[0].end())
    if match is None:
        return markdown, 0, True
    table = BeautifulSoup(match[1], "html.parser").find("table")
    if table is None:
        return markdown, 0, True

    import fitz

    with fitz.open(pdf_path) as document:
        sections = []
        for page in document:
            page_bbox = tuple(page.rect)
            lines = _cluster_pdf_words(_extract_words(page, page_bbox))
            for index, line in enumerate(lines):
                title = _row_compact_text(word.text for word in line)
                if _FREQUENCY_TITLE.fullmatch(title):
                    sections.append((page.number, lines, index))
        if len(sections) != 1:
            return markdown, 0, True
        page_index, lines, index = sections[0]
        heading = lines[index]
        left = heading[0].bbox[0]
        # A numbered heading at the same left margin ends this section.
        # Without a clear end, the cache supplies no trustworthy table bounds.
        end = next((
            line_index for line_index in range(index + 1, len(lines))
            if len(lines[line_index]) > 1
            and abs(lines[line_index][0].bbox[0] - left) <= 5
            and _NUMBERED_PDF_HEADING.fullmatch(_normalize_text(lines[line_index][0].text))
            and re.match(r"[A-Za-z\u4e00-\u9fff]", lines[line_index][1].text)
        ), None)
        if end is None:
            return markdown, 0, True
        page = document[page_index]
        bbox = (max(0, left - 5), heading[0].bbox[1], page.rect.x1, lines[end][0].bbox[1])
        result = _read_frequency_table_values(_expand_html_rows(table), lines[index + 1:end], page, bbox)
    if result is None or result[1]:
        return markdown, 0, True
    cell_count = len(result[0])
    if not cell_count:
        return markdown, 0, False
    return markdown[:match.start(1)] + str(table) + markdown[match.end(1):], cell_count, False


def _unit_text(value: str) -> str:
    # Preserve SI prefix case: MΩ and mΩ denote different quantities.
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).replace("μ", "µ")


def _pdf_section_body(lines: list[list[_PdfWord]], title_index: int, header_index: int) -> list[list[_PdfWord]]:
    left = lines[title_index][0].bbox[0]
    for index in range(header_index + 1, len(lines)):
        line = lines[index]
        if _PDF_DATA_FOOTER.fullmatch(_row_compact_text(word.text for word in line)) or (
            len(line) > 1
            and abs(line[0].bbox[0] - left) <= 5
            and _NUMBERED_PDF_HEADING.fullmatch(_normalize_text(line[0].text))
            and re.match(r"[A-Za-z\u4e00-\u9fff]", line[1].text)
        ):
            return lines[header_index + 1:index]
    return lines[header_index + 1:]


def _impedance_header_matches(header: _HtmlRow) -> bool:
    if len(header.cells) != len(_IMPEDANCE_HEADER_BILINGUAL) or any(cell.colspan != 1 for cell in header.cells):
        return False
    labels = list(map(_normalize_text, header.physical_texts))
    deflection_label = _DEFLECTION_UNIT.sub("", _unit_text(header.cells[1].text))
    labels[1] = _normalize_text(deflection_label).replace("deflection", "defection")
    return tuple(labels) == _IMPEDANCE_HEADER_BILINGUAL


def _impedance_pdf_sections(
    page, bbox: tuple[float, float, float, float],
) -> list[tuple[list[_PdfWord], list[list[_PdfWord]]]]:
    lines = _cluster_pdf_words(_extract_words(page, tuple(page.rect)))
    sections = []
    for index, title in enumerate(lines):
        if not _IMPEDANCE_TITLE.fullmatch(_row_compact_text(word.text for word in title)):
            continue
        header_index = index + 1
        if header_index < len(lines) and tuple(_normalize_text(word.text) for word in lines[header_index]) == _IMPEDANCE_HEADER_ZH:
            header_index += 1
        if header_index == len(lines):
            continue
        header = lines[header_index]
        labels = tuple(_normalize_text(word.text).replace("(deflection)", "(defection)") for word in header)
        if labels != _IMPEDANCE_HEADER_EN:
            continue
        x0, y0, x1, y1 = bbox
        if not all(x0 - 2 <= word.x_center <= x1 + 2 and y0 - 2 <= word.y_center <= y1 + 2 for word in header):
            continue
        sections.append((header, _pdf_section_body(lines, index, header_index)))
    return sections


def _impedance_rows(
    values_by_row: list[list[str]], *, allow_missing_results: bool,
) -> Optional[tuple[dict[_ImpedanceRowKey, int], str]]:
    rows: dict[_ImpedanceRowKey, int] = {}
    units: tuple[str, ...] = ()
    channel = deflection = deflection_unit = ""
    for index, values in enumerate(values_by_row):
        channel_cell, scale, nominal, reference, error, limit, result, uncertainty = map(_normalize_text, values)
        if channel_cell:
            if not re.fullmatch(r"ch[1-9][0-9]*", channel_cell):
                return None
            channel, deflection = channel_cell, ""
        if scale:
            if _TABLE_NUMBER.fullmatch(scale):
                deflection = scale
            elif _DEFLECTION_UNIT.fullmatch(_unit_text(values[1])) and not deflection_unit and not rows:
                deflection_unit = _unit_text(values[1])
            else:
                return None

        row_units = tuple(_unit_text(values[i]) for i in (2, 3, 4, 5, 7))
        if not result and all(map(_IMPEDANCE_UNIT.fullmatch, row_units)):
            units = row_units
            continue
        valid_results = (
            bool(_TABLE_NUMBER.fullmatch(reference)),
            bool(_TABLE_NUMBER.fullmatch(error)),
            bool(_SYMMETRIC_LIMIT.fullmatch(limit)),
            result in {"p", "f"},
            bool(_TABLE_NUMBER.fullmatch(uncertainty)),
        )
        if not (channel and deflection and units and _TABLE_NUMBER.fullmatch(nominal)):
            return None
        if not all(valid or (allow_missing_results and not value) for valid, value in zip(
            valid_results, (reference, error, limit, result, uncertainty),
        )):
            return None
        key = (channel.upper(), deflection, nominal, units)
        if key in rows:
            return None
        rows[key] = index
    return (rows, deflection_unit) if rows else None


def _read_input_impedance_table(
    rows: list[_HtmlRow], sections: list[tuple[list[_PdfWord], list[list[_PdfWord]]]],
) -> tuple[list[dict], list[dict]]:
    header, *body = rows
    width = len(_IMPEDANCE_HEADER_EN)
    html_values = []
    suspect_rows = []
    for row in body:
        values = [""] * width
        for cell in row.cells:
            if cell.start_column < width:
                values[cell.start_column] = cell.text
        html_values.append(values)
        if _TABLE_NUMBER.fullmatch(_normalize_text(values[2])) and any(not value for value in values[3:]):
            suspect_rows.append(row.index)

    header_unit = _DEFLECTION_UNIT.search(_unit_text(header.cells[1].text))
    has_deflection_unit = bool(header_unit) or any(
        _DEFLECTION_UNIT.fullmatch(_unit_text(values[1])) for values in html_values
    )
    if not suspect_rows and has_deflection_unit:
        return [], []

    def unconfirmed(reason: str, points: list[str] | None = None) -> tuple[list[dict], list[dict]]:
        return [], [{
            "warning_code": IMPEDANCE_SOURCE_UNCONFIRMED,
            "reason": reason,
            "rows": suspect_rows,
            "points": points or [],
        }]

    if any(
        row.effective_width != width or row.inherited_columns - {0, 1}
        or any(cell.colspan != 1 or (cell.rowspan != 1 and cell.start_column not in (0, 1)) for cell in row.cells)
        for row in rows
    ):
        return unconfirmed("unsupported_html_spans")

    html_result = _impedance_rows(html_values, allow_missing_results=True)
    if html_result is None:
        return unconfirmed("invalid_or_duplicate_html_rows")
    html_rows, body_unit = html_result
    points = [
        f"{channel} / {scale} / {nominal} {units[0][1:-1]}"
        for (channel, scale, nominal, units), row_index in html_rows.items()
        if body[row_index].index in suspect_rows
    ]
    if len(sections) != 1:
        return unconfirmed("input_impedance_section_not_unique", points)
    pdf_header, pdf_lines = sections[0]
    boundaries = [(left.x_center + right.x_center) / 2 for left, right in zip(pdf_header, pdf_header[1:])]
    pdf_columns = [_split_pdf_line_at_boundaries(line, boundaries) for line in pdf_lines]
    if any(columns is None for columns in pdf_columns):
        return unconfirmed("ambiguous_pdf_columns", points)
    pdf_values = [[_join_column_words(column) for column in columns] for columns in pdf_columns]
    pdf_result = _impedance_rows(pdf_values, allow_missing_results=False)
    if pdf_result is None:
        return unconfirmed("invalid_or_duplicate_pdf_rows", points)
    source_rows, pdf_unit = pdf_result
    if not pdf_unit or any(unit and unit != pdf_unit for unit in (body_unit, header_unit[0] if header_unit else "")):
        return unconfirmed("deflection_unit_mismatch", points)
    if list(html_rows) != list(source_rows):
        return unconfirmed("measurement_rows_do_not_align", points)
    if suspect_rows and len(html_rows) - len(suspect_rows) < 2:
        return unconfirmed("insufficient_complete_rows", points)

    edits = []
    for key, html_index in html_rows.items():
        channel, scale, nominal, units = key
        html_row = body[html_index]
        source_index = source_rows[key]
        existing_cells = {cell.start_column: cell for cell in html_row.cells}
        if any(not html_values[html_index][i] and i not in html_row.inherited_columns for i in (0, 1)):
            return unconfirmed("missing_html_group_cells", points)
        for column, field in enumerate(_IMPEDANCE_RESULT_FIELDS, start=3):
            cell = existing_cells[column]
            source_value = pdf_values[source_index][column]
            if _normalize_text(cell.text) == _normalize_text(source_value):
                continue
            if cell.text or cell.tag.find(True) is not None:
                return unconfirmed("non_empty_or_structured_html_cell", points)
            edits.append((cell, {
                "repair_type": "input_impedance_value_from_pdf_text",
                "row": html_row.index,
                "column": column,
                "field": field,
                "channel": channel,
                "deflection": f"{scale} {pdf_unit[1:-1]}",
                "nominal": f"{nominal} {units[0][1:-1]}",
                "old_value": cell.text,
                "new_value": source_value,
                "source_bbox": _word_bbox_union(pdf_columns[source_index][column]),
            }))

    for cell, record in edits:
        _replace_cell_text(cell, record["new_value"])
    repairs = [record for _, record in edits]
    if not has_deflection_unit:
        unit_index = next(i for i, values in enumerate(pdf_values) if _unit_text(values[1]) == pdf_unit)
        cell = header.cells[1]
        unit_value = pdf_values[unit_index][1]
        cell.tag.append(" " + unit_value)
        repairs.append({
            "repair_type": "input_impedance_unit_from_pdf_text",
            "row": header.index,
            "column": 1,
            "field": "deflection_unit",
            "old_value": cell.text,
            "new_value": cell.text + " " + unit_value,
            "source_bbox": _word_bbox_union(pdf_columns[unit_index][1]),
        })
    return repairs, []


def repair_cached_input_impedance_table(pdf_path: Path, markdown: str) -> tuple[str, int, list[dict]]:
    """Refresh a source-matched input impedance table before reusing Markdown."""
    headings = [
        match for match in _IMPEDANCE_MD_HEADING.finditer(markdown)
        if _IMPEDANCE_TITLE.fullmatch(_normalize_text(match[0].lstrip(" \t#")))
    ]
    if not headings:
        return markdown, 0, []
    if len(headings) != 1:
        return markdown, 0, [{"warning_code": IMPEDANCE_SOURCE_UNCONFIRMED, "reason": "markdown_heading_not_unique"}]
    match = _HTML_TABLE.match(markdown, headings[0].end())
    if match is None:
        return markdown, 0, [{"warning_code": IMPEDANCE_SOURCE_UNCONFIRMED, "reason": "missing_html_table"}]
    table = BeautifulSoup(match[1], "html.parser").find("table")
    rows = _expand_html_rows(table) if table is not None else []
    if not rows or not _impedance_header_matches(rows[0]):
        return markdown, 0, []

    import fitz

    with fitz.open(pdf_path) as document:
        sections = [
            (page.number + 1, section)
            for page in document
            for section in _impedance_pdf_sections(page, tuple(page.rect))
        ]
        repairs, warnings = _read_input_impedance_table(rows, [section for _, section in sections])
    if len(sections) == 1:
        for warning in warnings:
            warning["page"] = sections[0][0]
    if not repairs:
        return markdown, 0, warnings
    return markdown[:match.start(1)] + str(table) + markdown[match.end(1):], len(repairs), warnings


def _table_title_key(text: str) -> str:
    return _normalize_text(text).replace("’", "'")


def _verified_table_kind(key: str) -> str | None:
    if _WAVE_AMPLITUDE_TITLE.fullmatch(key):
        return "wave_amplitude"
    if _FLATNESS_TITLE.fullmatch(key):
        return "flatness"
    if _DUTY_CYCLE_TITLE.fullmatch(key):
        return "duty_cycle"
    if _BANDWIDTH_TITLE.fullmatch(key):
        return "bandwidth"
    if _PULSE_TIME_TITLE.fullmatch(key):
        return "pulse_time"
    match = _PULSE_TITLE.fullmatch(key)
    if match:
        return "amplitude" if match["amplitude"] else "period"
    return None


def _verified_pdf_sections(page) -> list[_VerifiedTableSection]:
    lines = _cluster_pdf_words(_extract_words(page, tuple(page.rect)))
    labels = [tuple(_normalize_text(word.text) for word in line) for line in lines]
    sections = []
    for index, line in enumerate(lines):
        title = " ".join(word.text for word in line)
        key = _table_title_key(title)
        kind = _verified_table_kind(key)
        if kind is None:
            continue
        chinese, english = _VERIFIED_TABLE_HEADERS[kind]
        # PDF extraction has no word boxes for unlabeled columns.
        chinese, english = tuple(filter(None, chinese)), tuple(filter(None, english))
        header_index = index + 1
        if labels[header_index:header_index + 1] == [chinese]:
            header_index += 1
        if header_index >= len(lines):
            continue
        header = lines[header_index]
        if labels[header_index] != english:
            if kind != "pulse_time" or labels[header_index] != (*english[:2], "(measurement", "value)", *english[3:]):
                continue
            # PyMuPDF emits the two words of "(Measurement Value)" separately.
            measurement_header = _PdfWord("(Measurement Value)", tuple(_word_bbox_union(header[2:4])))
            header = [*header[:2], measurement_header, *header[4:]]
        sections.append(_VerifiedTableSection(
            title, key, kind, page.number + 1, header, _pdf_section_body(lines, index, header_index),
        ))
    return sections


def _verified_html_header(rows: list[_HtmlRow]) -> tuple[str, int] | None:
    labels = [tuple(map(_normalize_text, row.physical_texts)) for row in rows[:2]]
    for kind, (chinese, english) in _VERIFIED_TABLE_HEADERS.items():
        combined = tuple(zh + en for zh, en in zip(chinese, english))
        if labels and labels[0] in (combined, english):
            return kind, 1
        if labels == [chinese, english]:
            return kind, 2
    return None


def _verified_pdf_columns(
    header: list[_PdfWord], body: list[list[_PdfWord]], *, lower_limit_column: int | None = None,
    allow_impedance_group: bool = False,
) -> list[list[list[_PdfWord]]] | None:
    midpoints = [(left.x_center + right.x_center) / 2 for left, right in zip(header, header[1:])]
    columns: list[list[_PdfWord]] = [[] for _ in header]
    for line in body:
        for word in line:
            columns[bisect_right(midpoints, word.x_center)].append(word)
    if not all(columns):
        return None

    # A long value may straddle a header midpoint. Require an actual gutter
    # between complete word boxes before assigning any value to a column.
    boundaries = []
    for left, right in zip(columns, columns[1:]):
        right_edge = max(word.bbox[2] for word in left)
        left_edge = min(word.bbox[0] for word in right)
        if right_edge >= left_edge:
            return None
        boundaries.append((right_edge + left_edge) / 2)
    rows = []
    for line in body:
        cells = _split_pdf_line_at_boundaries(
            line, boundaries, lower_limit_column=lower_limit_column,
            allow_impedance_group=allow_impedance_group,
        )
        if cells is None:
            return None
        rows.append(cells)
    return rows


def _pulse_data_values(values: list[str]) -> tuple[Decimal, Decimal, Decimal, Decimal, str, Decimal] | None:
    nominal, reference, error, limit, result, uncertainty = map(_normalize_text, values)
    if not (
        all(_TABLE_NUMBER.fullmatch(value) for value in (nominal, reference, error, uncertainty))
        and _SYMMETRIC_LIMIT.fullmatch(limit) and result in {"p", "f"}
    ):
        return None
    return Decimal(nominal), Decimal(reference), Decimal(error), Decimal(limit[1:]), result, Decimal(uncertainty)


def _pulse_warning(title: str, reason: str, **details: Any) -> dict:
    return {"warning_code": PULSE_SOURCE_UNCONFIRMED, "section": title, "reason": reason, **details}


def _read_verified_pulse_table(
    rows: list[_HtmlRow], header_count: int, section: _VerifiedTableSection,
) -> tuple[list[dict], list[dict]]:
    offset = int(section.kind == "amplitude")
    width = offset + 6
    group_columns = {0} if offset else set()
    if any(
        row.effective_width != width or row.inherited_columns - group_columns
        or any(cell.colspan != 1 or (cell.rowspan != 1 and cell.start_column not in group_columns) for cell in row.cells)
        for row in rows
    ) or any(row.inherited_columns or any(cell.rowspan != 1 for cell in row.cells) for row in rows[:header_count]):
        return [], [_pulse_warning(section.title, "unsupported_html_spans")]

    source_columns = _verified_pdf_columns(section.header, section.body)
    body = rows[header_count:]
    if source_columns is None or len(source_columns) != len(body):
        return [], [_pulse_warning(section.title, "pdf_columns_or_row_count_unconfirmed")]

    unit_columns = (*range(offset, offset + 4), width - 1)
    units: tuple[str, ...] = ()
    unit_pattern = _PULSE_UNITS[section.kind]
    html_channel = pdf_channel = ""
    seen = set()
    edits: list[tuple[_HtmlCell, dict]] = []
    for row, pdf_cells in zip(body, source_columns):
        pdf_values = [_join_column_words(words) for words in pdf_cells]
        cells = {cell.start_column: cell for cell in row.cells}
        values = [cells[i].text if i in cells else "" for i in range(width)]
        if offset:
            html_channel = _normalize_text(values[0]) or html_channel
            pdf_channel = _normalize_text(pdf_values[0]) or pdf_channel
            if any(channel and not re.fullmatch(r"ch[1-9][0-9]*", channel) for channel in (html_channel, pdf_channel)):
                return [], [_pulse_warning(section.title, "invalid_channel", row=row.index)]

        source_units = tuple(_unit_text(pdf_values[i]) for i in unit_columns)
        if all(map(unit_pattern.fullmatch, source_units)):
            if pdf_values[-2] or values[-2]:
                return [], [_pulse_warning(section.title, "unit_row_has_result", row=row.index)]
            html_units = tuple(_unit_text(values[i]) for i in unit_columns)
            mismatches = [i for i, actual, source in zip(unit_columns, html_units, source_units) if actual != source]
            if len(mismatches) > 1:
                return [], [_pulse_warning(section.title, "multiple_unit_conflicts", row=row.index)]
            if mismatches:
                column = mismatches[0]
                source_unit = _unit_text(pdf_values[column])
                if _unit_text(values[column]) not in {source_unit[1:], source_unit[:-1]}:
                    return [], [_pulse_warning(section.title, "unit_conflict", row=row.index, column=column)]
                field = "unit"
            else:
                column = None
            units = source_units
        else:
            actual = _pulse_data_values(values[offset:])
            source = _pulse_data_values(pdf_values[offset:])
            if not (
                units and (not offset or (html_channel and html_channel == pdf_channel))
                and actual and source and actual[0] == source[0] and actual[2:] == source[2:]
            ):
                return [], [_pulse_warning(section.title, "measurement_anchors_disagree", row=row.index)]
            key = (pdf_channel, units, source[0])
            if key in seen:
                return [], [_pulse_warning(section.title, "duplicate_measurement_key", row=row.index)]
            seen.add(key)
            column = offset + 1 if actual[1] != source[1] else None
            field = "reference"

        if column is None:
            continue
        cell = cells[column]
        if cell.tag.find(True) is not None:
            return [], [_pulse_warning(section.title, "structured_target_cell", row=row.index, column=column)]
        edits.append((cell, {
            "repair_type": f"pulse_{field}_from_pdf_text",
            "section": section.title,
            "row": row.index,
            "column": column,
            "field": field,
            "old_value": cell.text,
            "new_value": pdf_values[column],
            "source_bbox": _word_bbox_union(pdf_cells[column]),
        }))

    if len(seen) < 2:
        return [], [_pulse_warning(section.title, "insufficient_measurement_rows")]
    for cell, repair in edits:
        _replace_cell_text(cell, repair["new_value"])
    return [repair for _, repair in edits], []


def _read_verified_duty_cycle_table(
    rows: list[_HtmlRow], header_count: int, section: _VerifiedTableSection,
) -> tuple[list[dict], list[dict]]:
    def unconfirmed(reason: str, **details: Any) -> tuple[list[dict], list[dict]]:
        return [], [_pulse_warning(section.title, reason, **details)]

    group_columns = {0, 1}
    if any(
        row.effective_width != 6 or row.inherited_columns - group_columns
        or any(
            cell.colspan != 1 or (cell.rowspan != 1 and (
                row.index < header_count or cell.start_column not in group_columns
                or row.index + cell.rowspan > len(rows)
            ))
            for cell in row.cells
        )
        for row in rows
    ):
        return unconfirmed("unsupported_html_spans")

    body = section.body
    for index, line in enumerate(body):
        if _DUTY_CYCLE_END.fullmatch(_row_compact_text(word.text for word in line)):
            end = index
            if index and re.fullmatch(r"-{3,}", _row_compact_text(word.text for word in body[index - 1])):
                end -= 1
            body = body[:end]
            break
    source_columns = _verified_pdf_columns(section.header, body)
    if source_columns is None or len(source_columns) != len(rows) - header_count:
        return unconfirmed("pdf_columns_or_row_count_unconfirmed")

    html_channel = pdf_channel = ""
    html_frequency = pdf_frequency = ""
    frequency_unit = ""
    seen: set[tuple[str, str, Decimal, Decimal]] = set()
    edits: list[tuple[_HtmlCell, dict]] = []
    for row, pdf_cells in zip(rows[header_count:], source_columns):
        pdf_values = [_join_column_words(words) for words in pdf_cells]
        cells = {cell.start_column: cell for cell in row.cells}
        values = [cells[column].text if column in cells else "" for column in range(6)]
        actual = list(map(_normalize_text, values))
        source = list(map(_normalize_text, pdf_values))
        if any(channel and not re.fullmatch(r"ch[1-9][0-9]*", channel) for channel in (actual[0], source[0])):
            return unconfirmed("invalid_channel", row=row.index)

        source_units = tuple(map(_unit_text, pdf_values[1:]))
        if _DUTY_CYCLE_FREQUENCY_UNIT.fullmatch(source_units[0]) and source_units[1:] == ("(%)",) * 4:
            if row.inherited_columns or tuple(map(_unit_text, values[1:])) != source_units:
                return unconfirmed("unit_conflict", row=row.index)
            html_channel, pdf_channel = actual[0], source[0]
            html_frequency = pdf_frequency = ""
            frequency_unit = source_units[0]
            continue

        if actual[0] and actual[0] != html_channel:
            html_channel, html_frequency = actual[0], ""
        if source[0] and source[0] != pdf_channel:
            pdf_channel, pdf_frequency = source[0], ""
        html_frequency = actual[1] or html_frequency
        pdf_frequency = source[1] or pdf_frequency
        if not (
            frequency_unit and html_channel and html_channel == pdf_channel
            and all(len(value.split()) <= 1 for value in values[1:])
            and all(map(_TABLE_NUMBER.fullmatch, (html_frequency, pdf_frequency, *actual[2:], *source[2:])))
        ):
            return unconfirmed("measurement_anchors_disagree", row=row.index)
        nominal, reference, error, uncertainty = map(Decimal, source[2:])
        actual_nominal, actual_reference, actual_error, actual_uncertainty = map(Decimal, actual[2:])
        if Decimal(html_frequency) != Decimal(pdf_frequency) or (
            actual_nominal, actual_error, actual_uncertainty
        ) != (nominal, error, uncertainty):
            return unconfirmed("measurement_anchors_disagree", row=row.index)
        key = (pdf_channel, frequency_unit, Decimal(pdf_frequency), nominal)
        if key in seen:
            return unconfirmed("duplicate_measurement_key", row=row.index)
        seen.add(key)

        if actual_reference == reference:
            continue
        cell = cells[3]
        if cell.tag.find(True) is not None:
            return unconfirmed("structured_target_cell", row=row.index, column=3)
        edits.append((cell, {
            "repair_type": "pulse_duty_cycle_reference_from_pdf_text",
            "section": section.title,
            "row": row.index,
            "column": 3,
            "field": "reference",
            "old_value": cell.text,
            "new_value": pdf_values[3],
            "source_bbox": _word_bbox_union(pdf_cells[3]),
        }))

    if len(seen) < 2:
        return unconfirmed("insufficient_measurement_rows")
    for cell, repair in edits:
        _replace_cell_text(cell, repair["new_value"])
    return [repair for _, repair in edits], []


@dataclass
class _FlatnessRow:
    cell: _HtmlCell
    index: int
    group: tuple[str, str, Decimal, str]
    is_reference: bool
    source_u: str
    source_bbox: list[float] | None
    source_row_bbox: list[float] | None


def _flatness_pdf_columns(section: _VerifiedTableSection) -> list[list[list[_PdfWord]]] | None:
    # The PDF has two unlabeled columns. Locate them from the reference line
    # that also carries the result placeholder, then verify gaps across the body.
    flatness_header, u_header = section.header[-2:]
    for line in section.body:
        markers = [word for word in line if flatness_header.bbox[2] < word.x_center < u_header.bbox[0]]
        if [_normalize_text(word.text) for word in markers] == [_FLATNESS_REFERENCE_MARK, "---"]:
            return _verified_pdf_columns([*section.header[:-1], *markers, u_header], section.body)
    return None


def _read_verified_flatness_table(
    rows: list[_HtmlRow], header_count: int, section: _VerifiedTableSection,
) -> tuple[list[dict], list[dict]]:
    def unconfirmed(reason: str, **details: Any) -> tuple[list[dict], list[dict]]:
        return [], [_verified_table_warning(section.kind, section.title, reason, **details)]

    if any(
        row.effective_width != 7 or row.inherited_columns - {0}
        or any(cell.colspan != 1 or (cell.rowspan != 1 and (row.index < header_count or cell.start_column != 0))
               for cell in row.cells)
        for row in rows
    ):
        return unconfirmed("unsupported_html_spans")
    body = rows[header_count:]
    columns = _flatness_pdf_columns(section)
    if columns is None or len(columns) != len(body):
        return unconfirmed("pdf_columns_or_row_count_unconfirmed")

    html_channel = pdf_channel = frequency_unit = amplitude_unit = u_unit = ""
    measurements: list[_FlatnessRow] = []
    keys = set()
    for row, source_cells, source_line in zip(body, columns, section.body):
        pdf_values = [_join_column_words(words) for words in source_cells]
        cells = {cell.start_column: cell for cell in row.cells}
        values = [cells[i].text if i in cells else "" for i in range(7)]
        html_channel = _normalize_text(values[0]) or html_channel
        pdf_channel = _normalize_text(pdf_values[0]) or pdf_channel
        source_frequency_unit = _unit_text(pdf_values[1])
        if _FLATNESS_FREQUENCY_UNIT.fullmatch(source_frequency_unit):
            unit_in_row = _unit_text(pdf_values[6])
            if (list(map(_unit_text, values[1:])) != list(map(_unit_text, pdf_values[1:]))
                or not _FLATNESS_AMPLITUDE_UNIT.fullmatch(_unit_text(pdf_values[2]))
                or _unit_text(pdf_values[3]) != "(dB)" or unit_in_row not in {"", "(dB)"}):
                return unconfirmed("unit_row_disagrees", row=row.index)
            frequency_unit, amplitude_unit = source_frequency_unit, _unit_text(pdf_values[2])
            u_unit = unit_in_row or u_unit
            continue

        if not (
            frequency_unit and amplitude_unit and u_unit and re.fullmatch(r"ch[1-9][0-9]*", pdf_channel)
            and html_channel == pdf_channel
            and all(_TABLE_NUMBER.fullmatch(_normalize_text(value)) for value in pdf_values[1:4])
            and list(map(_normalize_text, values[1:6])) == list(map(_normalize_text, pdf_values[1:6]))
            and all(not value or _TABLE_NUMBER.fullmatch(_normalize_text(value)) for value in (values[6], pdf_values[6]))
        ):
            return unconfirmed("measurement_anchors_disagree", row=row.index)
        group = (pdf_channel, amplitude_unit, Decimal(_normalize_text(pdf_values[2])), frequency_unit)
        key = (group, Decimal(_normalize_text(pdf_values[1])))
        if key in keys:
            return unconfirmed("duplicate_measurement_key", row=row.index)
        keys.add(key)
        measurements.append(_FlatnessRow(
            cells[6], row.index, group, _normalize_text(pdf_values[4]) == _FLATNESS_REFERENCE_MARK, pdf_values[6],
            _word_bbox_union(source_cells[6]), _word_bbox_union(source_line),
        ))

    pending = {item.index for item in measurements if _normalize_text(item.cell.text) != _normalize_text(item.source_u)}
    verified: list[_FlatnessRow] = []
    for first, second, third in zip(measurements, measurements[1:], measurements[2:]):
        if (
            first.is_reference and not second.is_reference and not third.is_reference
            and first.group == second.group == third.group
            and first.index + 1 == second.index and second.index + 1 == third.index
            and not first.source_u and second.source_u and third.source_u
            and _normalize_text(first.cell.text) == _normalize_text(second.source_u)
            and _normalize_text(second.cell.text) == _normalize_text(third.source_u)
            and not third.cell.text
        ):
            verified.extend((first, second, third))
    if pending != {item.index for item in verified} or any(item.cell.tag.find(True) is not None for item in verified):
        return unconfirmed("uncertainty_shift_not_verified", rows=sorted(pending))

    repairs = []
    for item in verified:
        repairs.append({
            "repair_type": "flatness_uncertainty_shift_from_pdf_text",
            "section": section.title,
            "row": item.index,
            "column": 6,
            "field": "uncertainty",
            "old_value": item.cell.text,
            "new_value": item.source_u,
            "source_bbox": item.source_bbox,
            "source_row_bbox": item.source_row_bbox,
        })
        _replace_cell_text(item.cell, item.source_u)
    return repairs, []


def _verified_table_warning(kind: str, title: str, reason: str, **details: Any) -> dict:
    code = {
        "flatness": FLATNESS_SOURCE_UNCONFIRMED,
        "bandwidth": BANDWIDTH_SOURCE_UNCONFIRMED,
        "pulse_time": PULSE_TIME_SOURCE_UNCONFIRMED,
        "wave_amplitude": WAVE_AMPLITUDE_SOURCE_UNCONFIRMED,
    }.get(kind, PULSE_SOURCE_UNCONFIRMED)
    return {"warning_code": code, "section": title, "reason": reason, **details}


def _grouped_body_has_supported_spans(rows: list[_HtmlRow], header_count: int, width: int) -> bool:
    return all(
        row.effective_width == width and row.inherited_columns <= {0}
        and all(
            cell.colspan == 1
            and (cell.rowspan == 1 or (cell.start_column == 0 and row.index + cell.rowspan <= len(rows)))
            for cell in row.cells
        )
        for row in rows[header_count:]
    )


def _read_verified_bandwidth_table(
    rows: list[_HtmlRow], header_count: int, section: _VerifiedTableSection,
) -> tuple[list[dict], list[dict]]:
    def unconfirmed(reason: str, **details: Any) -> tuple[list[dict], list[dict]]:
        return [], [_verified_table_warning(section.kind, section.title, reason, **details)]

    if not _grouped_body_has_supported_spans(rows, header_count, 6):
        return unconfirmed("unsupported_html_spans")
    body = rows[header_count:]
    source = _verified_pdf_columns(section.header, section.body, lower_limit_column=3)
    if source is None or len(source) != len(body) or len(body) < 3:
        return unconfirmed("pdf_columns_or_row_count_unconfirmed")

    unit_cells = {cell.start_column: cell.text for cell in body[0].cells}
    units = tuple(_unit_text(_join_column_words(words)) for words in source[0])
    if not (
        units == tuple(_unit_text(unit_cells.get(i, "")) for i in range(6))
        and not units[0] and not units[4] and _DEFLECTION_UNIT.fullmatch(units[1])
        and all(_BANDWIDTH_UNIT.fullmatch(units[i]) for i in (2, 3, 5))
    ):
        return unconfirmed("unit_conflict", row=body[0].index)

    html_groups: dict[str, tuple[int, _HtmlCell]] = {}
    pdf_groups: dict[str, int] = {}
    html_channel = pdf_channel = ""
    channel_words: list[_PdfWord] = []
    seen: set[tuple[str, Decimal]] = set()
    repairs: list[dict] = []
    for index, (row, pdf_cells) in enumerate(zip(body[1:], source[1:])):
        cells = {cell.start_column: cell for cell in row.cells}
        values = [_join_column_words(words) for words in pdf_cells]
        channel, deflection, bandwidth, limit, result, uncertainty = map(_normalize_text, values)
        if channel:
            if not re.fullmatch(r"ch[1-9][0-9]*", channel) or channel in pdf_groups:
                return unconfirmed("invalid_source_channel_group", row=row.index)
            pdf_channel, channel_words = channel, pdf_cells[0]
            pdf_groups[channel] = index
        if cell := cells.get(0):
            html_channel = _normalize_text(cell.text)
            if not html_channel or html_channel in html_groups:
                return unconfirmed("invalid_html_channel_group", row=row.index)
            html_groups[html_channel] = (index, cell)
        if not (
            pdf_channel and html_channel
            and all(_TABLE_NUMBER.fullmatch(field) for field in (deflection, bandwidth, uncertainty))
            and _BANDWIDTH_LOWER_LIMIT.fullmatch(limit) and result in {"p", "f"}
            and all(_normalize_text(cells[i].text) == _normalize_text(values[i]) for i in range(1, 6))
        ):
            return unconfirmed("measurement_anchors_disagree", row=row.index)
        key = (pdf_channel, Decimal(deflection))
        if key in seen:
            return unconfirmed("duplicate_deflection_in_source_group", row=row.index)
        seen.add(key)
        if html_channel != pdf_channel:
            repairs.append({
                "repair_type": "bandwidth_channel_group_from_pdf_text",
                "section": section.title,
                "row": row.index,
                "column": 0,
                "field": "channel",
                "old_value": html_groups[html_channel][1].text,
                "new_value": channel_words[0].text,
                "source_bbox": _word_bbox_union(channel_words),
                "source_row_bbox": _word_bbox_union([word for group in pdf_cells for word in group]),
            })

    if len(pdf_groups) < 2 or list(pdf_groups) != list(html_groups):
        return unconfirmed("channel_group_order_unconfirmed")
    if repairs:
        data_rows = body[1:]
        starts = [*pdf_groups.values(), len(data_rows)]
        for (channel, start), end in zip(pdf_groups.items(), starts[1:]):
            old_start, cell = html_groups[channel]
            if old_start != start:
                data_rows[start].tag.insert(0, cell.tag.extract())
            length = end - start
            if length != cell.rowspan:
                if length > 1:
                    cell.tag["rowspan"] = str(length)
                else:
                    cell.tag.attrs.pop("rowspan", None)
    return repairs, []


def _has_pulse_time_uncertainty_comma(rows: list[_HtmlRow]) -> bool:
    return any(cell.start_column == 4 and _PULSE_TIME_DECIMAL_COMMA.fullmatch(cell.text.strip())
               for row in rows for cell in row.cells)


def _read_verified_pulse_time_table(
    rows: list[_HtmlRow], header_count: int, section: _VerifiedTableSection,
) -> tuple[list[dict], list[dict]]:
    def unconfirmed(reason: str, **details: Any) -> tuple[list[dict], list[dict]]:
        return [], [_verified_table_warning(section.kind, section.title, reason, **details)]

    if not _grouped_body_has_supported_spans(rows, header_count, 5):
        return unconfirmed("unsupported_html_spans")
    body = rows[header_count:]
    source = _verified_pdf_columns(section.header, section.body)
    if source is None or len(source) != len(body):
        return unconfirmed("pdf_columns_or_row_count_unconfirmed")

    amplitude_unit = ""
    time_units: tuple[str, ...] = ()
    html_amplitude = pdf_amplitude = ""
    seen: set[tuple[str, Decimal, str, Decimal]] = set()
    edits: list[tuple[_HtmlCell, dict]] = []
    for row, pdf_cells in zip(body, source):
        source_values = [_join_column_words(words) for words in pdf_cells]
        cells = {cell.start_column: cell for cell in row.cells}
        html_values = [cells[i].text if i in cells else "" for i in range(5)]
        pdf_units = tuple(map(_unit_text, source_values))
        if all(_PULSE_UNITS["period"].fullmatch(unit) for unit in pdf_units[1:]):
            if tuple(map(_unit_text, html_values)) != pdf_units:
                return unconfirmed("unit_conflict", row=row.index)
            if pdf_units[0]:
                if row.inherited_columns or not _PULSE_UNITS["amplitude"].fullmatch(pdf_units[0]):
                    return unconfirmed("amplitude_group_unconfirmed", row=row.index)
                amplitude_unit = pdf_units[0]
                html_amplitude = pdf_amplitude = ""
            time_units = pdf_units[1:]
            continue

        actual, expected = list(map(_normalize_text, html_values)), list(map(_normalize_text, source_values))
        html_amplitude = actual[0] or html_amplitude
        pdf_amplitude = expected[0] or pdf_amplitude
        if not (
            amplitude_unit and time_units and _TABLE_NUMBER.fullmatch(pdf_amplitude)
            and _TABLE_NUMBER.fullmatch(html_amplitude) and Decimal(pdf_amplitude) == Decimal(html_amplitude)
            and all(_TABLE_NUMBER.fullmatch(value) for value in expected[1:4])
            and actual[1:4] == expected[1:4]
        ):
            return unconfirmed("measurement_anchors_disagree", row=row.index)
        key = (amplitude_unit, Decimal(pdf_amplitude), time_units[0], Decimal(expected[1]))
        if key in seen:
            return unconfirmed("duplicate_measurement_key", row=row.index)
        seen.add(key)
        if actual[4] == expected[4] and (
            _TABLE_NUMBER.fullmatch(expected[4]) or _PULSE_TIME_DECIMAL_COMMA.fullmatch(expected[4])
        ):
            continue
        if not (
            _PULSE_TIME_DECIMAL_COMMA.fullmatch(html_values[4].strip())
            and actual[4].replace(",", ".") == expected[4]
            and cells[4].tag.find(True) is None
        ):
            return unconfirmed("uncertainty_decimal_unconfirmed", row=row.index, column=4)
        cell = cells[4]
        edits.append((cell, {
            "repair_type": "pulse_time_uncertainty_decimal_from_pdf_text",
            "section": section.title,
            "row": row.index,
            "column": 4,
            "field": "uncertainty",
            "old_value": cell.text,
            "new_value": source_values[4],
            "source_bbox": _word_bbox_union(pdf_cells[4]),
        }))

    if len(seen) < 2:
        return unconfirmed("insufficient_measurement_rows")
    for cell, repair in edits:
        _replace_cell_text(cell, repair["new_value"])
    return [repair for _, repair in edits], []


def _read_verified_table(
    rows: list[_HtmlRow], header_count: int, section: _VerifiedTableSection,
) -> tuple[list[dict], list[dict]]:
    if section.kind == "wave_amplitude":
        return _read_verified_wave_amplitude_table(rows, header_count, section)
    if section.kind == "flatness":
        return _read_verified_flatness_table(rows, header_count, section)
    if section.kind == "duty_cycle":
        return _read_verified_duty_cycle_table(rows, header_count, section)
    if section.kind == "bandwidth":
        return _read_verified_bandwidth_table(rows, header_count, section)
    if section.kind == "pulse_time":
        return _read_verified_pulse_time_table(rows, header_count, section)
    return _read_verified_pulse_table(rows, header_count, section)


def _read_verified_wave_amplitude_table(
    rows: list[_HtmlRow], header_count: int, section: _VerifiedTableSection,
) -> tuple[list[dict], list[dict]]:
    def unconfirmed(reason: str, **details: Any) -> tuple[list[dict], list[dict]]:
        return [], [_verified_table_warning(section.kind, section.title, reason, **details)]

    body = rows[header_count:]
    unsupported_spans = any(
        row.effective_width != 8 or row.inherited_columns - {0, 1}
        or any(cell.colspan != 1 or (cell.rowspan != 1 and cell.start_column not in {0, 1})
               for cell in row.cells)
        for row in body
    )
    source = _verified_pdf_columns(section.header, section.body, allow_impedance_group=True)
    if source is None or len(source) != len(body):
        return unconfirmed("pdf_columns_or_row_count_unconfirmed")

    if unsupported_spans:
        # MinerU may merge an impedance group across the empty channel cell.
        # Stage the correction and publish it only if the entire table then
        # agrees with the PDF's column geometry and all measurement anchors.
        original_table = rows[0].tag.find_parent("table") if rows else None
        if original_table is None:
            return unconfirmed("unsupported_html_spans")
        staged_soup = BeautifulSoup(str(original_table), "html.parser")
        staged_table = staged_soup.find("table")
        staged_rows = _expand_html_rows(staged_table)
        group_repairs = []
        channel = ""
        channel_words: list[_PdfWord] = []
        for index, (row, pdf_cells) in enumerate(zip(staged_rows[header_count:], source)):
            pdf_channel = _join_column_words(pdf_cells[0])
            if pdf_channel:
                channel, channel_words = pdf_channel, pdf_cells[0]
            for cell in row.cells:
                if cell.colspan == 1:
                    continue
                impedance = _join_column_words(pdf_cells[1])
                covered_source = source[index + 1:index + cell.rowspan]
                if not (
                    cell.start_column == 0 and cell.colspan == 2 and cell.rowspan > 1
                    and not row.inherited_columns and not pdf_channel
                    and re.fullmatch(r"ch[1-9][0-9]*", _normalize_text(channel))
                    and _normalize_text(cell.text) == _normalize_text(impedance)
                    and re.fullmatch(r"(?:highz|\d+(?:\.\d+)?ω)", _normalize_text(impedance))
                    and len(covered_source) == cell.rowspan - 1
                    and all(not next_row[0] and not next_row[1] for next_row in covered_source)
                    and cell.tag.find(True) is None
                ):
                    return unconfirmed("unsupported_html_spans", row=row.index)
                channel_tag = staged_soup.new_tag("td")
                channel_tag["rowspan"] = str(cell.rowspan)
                channel_tag.string = channel
                cell.tag.insert_before(channel_tag)
                del cell.tag["colspan"]
                group_repairs.append({
                    "repair_type": "wave_amplitude_group_span_from_pdf_text",
                    "section": section.title,
                    "row": row.index,
                    "column": 0,
                    "old_value": cell.text,
                    "new_value": f"{channel} / {impedance}",
                    "source_bbox": _word_bbox_union(pdf_cells[1]),
                    "source_channel_bbox": _word_bbox_union(channel_words),
                })
        if not group_repairs:
            return unconfirmed("unsupported_html_spans")
        staged_rows = _expand_html_rows(staged_table)
        repairs, warnings = _read_verified_wave_amplitude_table(staged_rows, header_count, section)
        if warnings:
            return [], warnings
        original_table.clear()
        for child in list(staged_table.contents):
            original_table.append(child.extract())
        return group_repairs + repairs, []

    html_channel = html_impedance = pdf_channel = pdf_impedance = ""
    seen = set()
    edits: list[tuple[_HtmlCell, dict]] = []
    units_seen = False
    for row, pdf_cells in zip(body, source):
        cells = {cell.start_column: cell for cell in row.cells}
        actual = [_normalize_text(cells[i].text) if i in cells else "" for i in range(8)]
        pdf_values = [_join_column_words(words) for words in pdf_cells]
        expected = list(map(_normalize_text, pdf_values))
        if actual[2:7] != expected[2:7] and expected[2:7] != ["(vp-p)"] * 4 + [""]:
            columns = [i for i in range(8) if i not in row.inherited_columns]
            source_values = [expected[i] for i in columns]
            current_values = [actual[i] for i in columns]
            alignment = _single_delete_alignment(current_values, source_values)
            if (alignment is not None and all(source_values)
                    and len(columns) >= 6 and all(i in cells for i in columns)
                    and all(cells[i].tag.find(True) is None for i in columns)):
                for i in columns:
                    if actual[i] == expected[i]:
                        continue
                    edits.append((cells[i], {
                        "repair_type": "wave_amplitude_row_shift_from_pdf_text",
                        "section": section.title, "row": row.index, "column": i,
                        "old_value": cells[i].text, "new_value": pdf_values[i],
                        "source_bbox": _word_bbox_union(pdf_cells[i]),
                    }))
                    actual[i] = expected[i]
        html_channel = actual[0] or html_channel
        html_impedance = actual[1] or html_impedance
        pdf_channel = expected[0] or pdf_channel
        pdf_impedance = expected[1] or pdf_impedance
        if expected[2:6] == ["(vp-p)"] * 4 and expected[7] == "(vp-p)":
            if actual[2:6] != expected[2:6] or actual[7] != expected[7]:
                return unconfirmed("unit_conflict", row=row.index)
            units_seen = True
            continue
        if not (units_seen and html_channel == pdf_channel and html_impedance == pdf_impedance
                and re.fullmatch(r"ch[1-9][0-9]*", pdf_channel)
                and all(_TABLE_NUMBER.fullmatch(value) for value in expected[2:5])
                and _SYMMETRIC_LIMIT.fullmatch(expected[5]) and expected[6] in {"p", "f"}
                and _TABLE_NUMBER.fullmatch(expected[7]) and actual[2:7] == expected[2:7]):
            return unconfirmed("measurement_anchors_disagree", row=row.index)
        key = (pdf_channel, pdf_impedance, expected[2], expected[3], expected[4])
        if key in seen:
            return unconfirmed("duplicate_measurement_key", row=row.index)
        seen.add(key)
        if actual[7] == expected[7]:
            continue
        cell = cells.get(7)
        if cell is None or cell.tag.find(True) is not None or not _TABLE_NUMBER.fullmatch(actual[7]):
            return unconfirmed("uncertainty_unconfirmed", row=row.index)
        edits.append((cell, {
            "repair_type": "wave_amplitude_uncertainty_from_pdf_text",
            "section": section.title, "row": row.index, "column": 7,
            "field": "uncertainty", "old_value": cell.text, "new_value": pdf_values[7],
            "source_bbox": _word_bbox_union(pdf_cells[7]),
        }))
    if len(seen) < 2:
        return unconfirmed("insufficient_measurement_rows")
    for cell, repair in edits:
        _replace_cell_text(cell, repair["new_value"])
    return [repair for _, repair in edits], []


def repair_cached_wave_amplitude_tables(pdf_path: Path, markdown: str) -> tuple[str, list[dict], list[dict]]:
    """Verify waveform amplitude uncertainty values against the PDF text layer."""
    return _repair_cached_verified_tables(pdf_path, markdown, _WAVE_AMPLITUDE_MD_HEADING)


def repair_cached_pulse_tables(pdf_path: Path, markdown: str) -> tuple[str, list[dict], list[dict]]:
    """Apply the same pulse table verification to a source-matched Markdown cache."""
    return _repair_cached_verified_tables(pdf_path, markdown, _PULSE_MD_HEADING)


def repair_cached_flatness_tables(pdf_path: Path, markdown: str) -> tuple[str, list[dict], list[dict]]:
    """Verify amplitude flatness tables in a source-matched Markdown cache."""
    return _repair_cached_verified_tables(pdf_path, markdown, _FLATNESS_MD_HEADING)


def repair_cached_bandwidth_tables(pdf_path: Path, markdown: str) -> tuple[str, list[dict], list[dict]]:
    """Verify frequency bandwidth channel groups in a source-matched Markdown cache."""
    return _repair_cached_verified_tables(pdf_path, markdown, _BANDWIDTH_MD_HEADING)


def _repair_cached_verified_tables(
    pdf_path: Path, markdown: str, heading_pattern: re.Pattern[str],
) -> tuple[str, list[dict], list[dict]]:
    headings = [
        (heading, key, kind) for heading in heading_pattern.finditer(markdown)
        if (kind := _verified_table_kind(key := _table_title_key(heading[0].lstrip(" \t#")))) is not None
    ]
    if not headings:
        return markdown, [], []

    import fitz

    with fitz.open(pdf_path) as document:
        sections = [section for page in document for section in _verified_pdf_sections(page)]
    heading_counts = Counter(key for _, key, _ in headings)
    edits = []
    applied_repairs: list[dict] = []
    warnings: list[dict] = []
    for heading, key, kind in headings:
        title = heading[0].strip(" \t#\r")
        match = _HTML_TABLE.match(markdown, heading.end())
        table = BeautifulSoup(match[1], "html.parser").find("table") if match else None
        rows = _expand_html_rows(table) if table is not None else []
        header = _verified_html_header(rows)
        if kind == "pulse_time" and (not header or header[0] != kind or not _has_pulse_time_uncertainty_comma(rows)):
            continue
        candidates = [section for section in sections if section.key == key]
        if heading_counts[key] != 1 or len(candidates) != 1:
            warnings.append(_verified_table_warning(kind, title, "section_not_unique"))
            continue
        section = candidates[0]
        if match is None:
            warnings.append(_verified_table_warning(kind, title, "missing_html_table", page=section.page))
            continue
        if header is None or header[0] != section.kind:
            warnings.append(_verified_table_warning(kind, title, "html_header_unconfirmed", page=section.page))
            continue
        repairs, table_warnings = _read_verified_table(rows, header[1], section)
        warnings.extend({"page": section.page, **warning} for warning in table_warnings)
        if repairs:
            location: dict[str, Any] = {"page": section.page}
            try:
                source_page = int(table.get("data-docverify-source-page"))
                source_table = int(table.get("data-docverify-source-table"))
            except (TypeError, ValueError):
                pass
            else:
                if source_page == section.page and source_table >= 0:
                    location["table"] = source_table
            applied_repairs.extend({**location, **repair} for repair in repairs)
            edits.append((match.start(1), match.end(1), str(table)))

    for start, end, html in reversed(edits):
        markdown = markdown[:start] + html + markdown[end:]
    return markdown, applied_repairs, warnings


def _repair_table_html(
    html_text: str,
    pdf_words: list[_PdfWord],
    page,
    bbox: tuple[float, float, float, float],
) -> tuple[str, list[dict], list[dict]]:
    soup = BeautifulSoup(html_text, "html.parser")
    table = soup.find("table")
    if table is None:
        return html_text, [], []
    rows = _expand_html_rows(table)
    header = _verified_html_header(rows)
    if header and header[0] == "pulse_time" and not _has_pulse_time_uncertainty_comma(rows):
        header = None
    if header is not None:
        kind, header_count = header
        x0, y0, x1, y1 = bbox
        sections = [
            section for section in _verified_pdf_sections(page)
            if section.kind == kind and all(
                x0 - 2 <= word.x_center <= x1 + 2 and y0 - 2 <= word.y_center <= y1 + 2 for word in section.header
            )
        ]
        if len(sections) == 1:
            repairs, warnings = _read_verified_table(rows, header_count, sections[0])
            return str(table) if repairs else html_text, repairs, warnings
        if sections:
            return html_text, [], [_verified_table_warning(kind, sections[0].title, "section_not_unique")]
        if kind == "flatness":
            return html_text, [], [_verified_table_warning(kind, "幅度平坦度", "section_not_found")]
        if kind in {"bandwidth", "pulse_time"}:
            title = "频带宽度" if kind == "bandwidth" else "脉冲时间"
            return html_text, [], [_verified_table_warning(kind, title, "section_not_found")]
    if not _looks_like_measurement_table(table):
        return html_text, [], []
    if rows and _impedance_header_matches(rows[0]):
        repairs, warnings = _read_input_impedance_table(rows, _impedance_pdf_sections(page, bbox))
        if repairs or warnings:
            return str(table) if repairs else html_text, repairs, warnings
    expected_columns = _expected_column_count(rows)
    if expected_columns < 3:
        return html_text, [], []
    pdf_lines = _cluster_pdf_words(pdf_words)
    frequency_result = _read_frequency_table_values(rows, pdf_lines, page, bbox)
    if frequency_result is not None:
        repairs, warnings = frequency_result
        if not warnings:
            return str(table) if repairs else html_text, repairs, warnings
    else:
        warnings = []
    matches = _match_rows(rows, pdf_lines)
    centers = _learn_column_centers(matches, expected_columns)
    if len(centers) < max(3, expected_columns - 2):
        return html_text, [], warnings + [
            {
                "warning_code": "TABLE_CELL_ALIGNMENT_AMBIGUOUS",
                "reason": "insufficient_column_anchors",
                "expected_columns": expected_columns,
                "learned_columns": sorted(centers),
            }
        ]

    repairs: list[dict] = []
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
    """Verify table values against the PDF text layer and repair supported cells in place."""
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
                    page,
                    bbox,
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


def _attach_table_source_attributes(table_html: str, attributes: str) -> str:
    """Add stable PDF coordinates to the table's opening HTML tag."""
    text = str(table_html or "")
    match = re.search(r"<table\b[^>]*>", text, flags=re.IGNORECASE)
    if not match:
        return text
    opening_tag = match.group(0)
    # Replace only our own attributes so repeated repair passes stay idempotent.
    opening_tag = re.sub(
        r'\sdata-docverify-source-(?:page|table|bbox)="[^"]*"',
        "",
        opening_tag,
        flags=re.IGNORECASE,
    )
    opening_tag = opening_tag[:-1] + attributes + ">"
    return text[:match.start()] + opening_tag + text[match.end():]
