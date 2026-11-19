"""Recover certificate tables flattened by MinerU.

This deterministic fallback runs only for non-HTML Markdown sections that can
be matched to a numbered source-PDF heading. Values are grouped into visible
PDF columns by geometry; no missing value or marker is inferred.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Iterable
import unicodedata

from langchain_app.services.cnas_scope_mark_repair import (
    CANONICAL_SCOPE_MARK,
    SCOPE_MARK_VARIANTS,
)


FLAT_TABLE_PDF_REPAIR_VERSION = 2
_LINE_Y_TOLERANCE = 3.0
_COLUMN_X_TOLERANCE = 26.0
_TITLE_RE = re.compile(r"^\s*(\d+(?:\.\d+)*)\s+\S")
_HEADER_ROLES = {
    "端口": "port", "port": "port", "测量值": "measurement", "value of measurement": "measurement",
    "项目": "item", "item": "item", "频点/信号": "signal", "signal": "signal",
    "标称值": "nominal", "nominal": "nominal", "标准值": "reference", "reference": "reference",
    "误差": "error", "error": "error", "允许误差": "limit", "limit": "limit",
    "结论": "result", "pass/fail": "result", "u": "uncertainty", "u(k=2)": "uncertainty",
}
_PORT_MEASUREMENT = ("port", "measurement", "uncertainty")
_REFERENCE_COMPARISON = ("nominal", "reference", "error", "uncertainty")
_SIGNAL_EXTREMA = ("signal", "reference", "uncertainty")
_VERIFIED_LAYOUTS = {
    _PORT_MEASUREMENT, _REFERENCE_COMPARISON, ("item", *_REFERENCE_COMPARISON),
    ("signal", *_REFERENCE_COMPARISON), ("reference", "limit", "result", "uncertainty"),
    _SIGNAL_EXTREMA,
}
_NUMBER_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")
_LIMIT_RE = re.compile(rf"(?:[≤≥±<>]|[<>]=)?{_NUMBER_RE.pattern}")
_UNIT_RE = re.compile(r"\((?:/|[A-Za-zµμΩ%°][A-Za-zµμΩ%°0-9/·^²³]*)\)")
_BRACKETED_HEADER_RE = re.compile(r"(?:\([^()]+\)\s*)+")


@dataclass(frozen=True)
class RecoveredPdfTextTable:
    project_title: str
    table_data: list[list[str]]
    page: int
    source_bbox: tuple[float, float, float, float]
    raw_mark: str = ""
    source_block_index: int = -1
    layout_verified: bool = False


def _line_center(line: list[dict[str, Any]]) -> float:
    return sum((float(word["top"]) + float(word["bottom"])) / 2 for word in line) / len(line)


def _cluster_lines(words: Iterable[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    lines: list[list[dict[str, Any]]] = []
    ordered = sorted(
        words,
        key=lambda word: (
            (float(word["top"]) + float(word["bottom"])) / 2,
            float(word["x0"]),
        ),
    )
    for word in ordered:
        center = (float(word["top"]) + float(word["bottom"])) / 2
        target = next(
            (
                line
                for line in reversed(lines[-8:])
                if abs(center - _line_center(line)) <= _LINE_Y_TOLERANCE
            ),
            None,
        )
        if target is None:
            lines.append([word])
        else:
            target.append(word)
    return [sorted(line, key=lambda word: float(word["x0"])) for line in lines]


def _line_text(line: list[dict[str, Any]]) -> str:
    return " ".join(
        str(word.get("text") or "").strip()
        for word in line
        if str(word.get("text") or "").strip()
    ).strip()


def _section_number(text: str) -> str:
    match = _TITLE_RE.match(str(text or ""))
    return match.group(1) if match else ""


def _clean_title(title: str, *, has_scope_mark: bool) -> str:
    cleaned = re.sub(r"[▽▼∇▿]", "", str(title or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if has_scope_mark:
        return f"{cleaned} {CANONICAL_SCOPE_MARK}" if cleaned else CANONICAL_SCOPE_MARK
    return cleaned


def _title_similarity(pdf_title: str, md_title: str) -> float:
    pdf_text = re.sub(r"[▽▼∇▿\s]", "", str(pdf_title or "")).lower()
    md_text = re.sub(r"[▽▼∇▿\s]", "", str(md_title or "")).lower()
    pdf_body = re.sub(r"^\d+(?:\.\d+)*", "", pdf_text)
    md_body = re.sub(r"^\d+(?:\.\d+)*", "", md_text)
    if not pdf_body or not md_body:
        return 0.0
    if pdf_body in md_body or md_body in pdf_body:
        return min(len(pdf_body), len(md_body)) / max(len(pdf_body), len(md_body))
    common = len(set(pdf_body) & set(md_body))
    return common / max(len(set(pdf_body) | set(md_body)), 1)


def _title_key(title: str) -> str:
    return re.sub(r"[▽▼∇▿\s]", "", unicodedata.normalize("NFKC", title)).casefold()


def _is_unit_or_translation_line(text: str) -> bool:
    tokens = str(text or "").strip().split()
    return bool(tokens) and all(token.startswith("(") and token.endswith(")") for token in tokens)


def _data_token(text: str) -> bool:
    stripped = str(text or "").strip()
    return bool(
        re.search(r"\d", stripped)
        or stripped.upper() in {"P", "F", "PASS", "FAIL", "N/A"}
        or stripped.startswith(("≤", "≥", "±", "<", ">"))
    )


def _assign_line_to_columns(line: list[dict[str, Any]], centers: list[float]) -> list[str]:
    cells: list[list[str]] = [[] for _ in centers]
    for word in line:
        text = str(word.get("text") or "").strip()
        if not text or text in SCOPE_MARK_VARIANTS:
            continue
        word_center = (float(word["x0"]) + float(word["x1"])) / 2
        column = min(range(len(centers)), key=lambda index: abs(word_center - centers[index]))
        cells[column].append(text)
    return [" ".join(parts).strip() for parts in cells]


def _append_header_parts(headers: list[str], cells: list[str]) -> None:
    for index, part in enumerate(cells):
        part = str(part or "").strip()
        if part and part not in headers[index]:
            headers[index] = f"{headers[index]} {part}".strip()


def _match_flat_title(
    pdf_title: str,
    flat_blocks: list[tuple[str, str]],
    *,
    minimum_source_index: int = 0,
) -> tuple[int, tuple[str, str]] | None:
    number = _section_number(pdf_title)
    if not number:
        return None
    candidates = [
        (index, block)
        for index, block in enumerate(flat_blocks)
        if index >= minimum_source_index
        and _section_number(block[0]) == number
        and _looks_like_flat_table_content(block[1])
    ]
    if len(candidates) == 1:
        return candidates[0] if _title_similarity(pdf_title, candidates[0][1][0]) >= 0.45 else None
    scored = [
        (_title_similarity(pdf_title, block[0]), (index, block))
        for index, block in candidates
    ]
    best = max(scored, default=(0.0, None), key=lambda item: item[0])
    return best[1] if best[0] >= 0.45 else None


def _looks_like_flat_table_content(content: str) -> bool:
    text = str(content or "")
    if "<table" in text.lower():
        return False
    header_hits = sum(
        token.lower() in text.lower()
        for token in (
            "Nominal",
            "Reference",
            "Error",
            "Limit",
            "Pass/Fail",
            "k=2",
            "标称值",
            "标准值",
            "误差",
            "允许范围",
            "结论",
        )
    )
    return header_hits >= 2 and sum(char.isdigit() for char in text) >= 2


def _has_flat_port_header(content: str) -> bool:
    if "<table" in content.lower():
        return False
    return bool(re.search(
        r"^\s*(?:端口|port)\s+(?:测量值|value of measurement)\s+U(?:\s*\(k=2\))?\s*$",
        content, re.MULTILINE | re.IGNORECASE,
    ))


def _normalize_visible_text(text: str) -> str:
    return unicodedata.normalize("NFKC", text).replace("−", "-")


def _verified_units(text: str) -> list[str]:
    normalized = _normalize_visible_text(text)
    units = _UNIT_RE.findall(normalized)
    return units if not _UNIT_RE.sub("", normalized).strip() else []


def _word_center(word: dict[str, Any]) -> float:
    return (float(word["x0"]) + float(word["x1"])) / 2


def _words_bbox(words: list[dict[str, Any]]) -> tuple[float, float, float, float]:
    return (
        min(float(word["x0"]) for word in words), min(float(word["top"]) for word in words),
        max(float(word["x1"]) for word in words), max(float(word["bottom"]) for word in words),
    )


def _verified_cells(line: list[dict[str, Any]], centers: list[float]) -> list[str]:
    cells = [""] * len(centers)
    for word in line:
        center = _word_center(word)
        column = min(range(len(centers)), key=lambda index: abs(center - centers[index]))
        if cells[column] or abs(center - centers[column]) > _COLUMN_X_TOLERANCE:
            return []
        cells[column] = str(word["text"]).strip()
    return cells


def _extremum_center(lines: list[list[dict[str, Any]]], centers: list[float]) -> float | None:
    """Locate an unlabeled max/min column between Signal and Reference."""
    if len(lines) != 2:
        return None
    labels = [word for line in lines for word in line if word["text"].lower() in {"max.", "min."}]
    if len(labels) != 2 or len({word["text"].lower() for word in labels}) != 2:
        return None
    first, second = map(_word_center, labels)
    center = (first + second) / 2
    if abs(first - second) <= 3 and centers[0] + 20 < center < centers[1] - 20:
        return center
    return None


def _valid_verified_value(role: str, value: str) -> bool:
    value = _normalize_visible_text(value)
    if role == "port":
        return bool(re.fullmatch(r"[1-9][0-9]*", value))
    if role == "result":
        return value.upper() in {"P", "F", "PASS", "FAIL"}
    if role in {"item", "signal"}:
        return bool(value)
    if role == "extremum":
        return value.lower() in {"max.", "min."}
    if role == "limit":
        return bool(_LIMIT_RE.fullmatch(value))
    return bool(_NUMBER_RE.fullmatch(value))


def _agrees_with_flat_rows(source_rows: list[list[str]], content: str, units: list[str]) -> bool:
    """Match the visible Markdown data in order, allowing omissions within a row."""
    lines = content.splitlines()
    first_unit_row = next((index for index, line in enumerate(lines) if _verified_units(line) == units), None)
    if first_unit_row is None:
        return False
    remaining_rows = iter(source_rows)
    seen_data = False
    for line in lines[first_unit_row + 1:]:
        tokens = _normalize_visible_text(line).lower().split()
        if not any(_LIMIT_RE.fullmatch(token) for token in tokens):
            continue
        seen_data = True
        for source_row in remaining_rows:
            source_tokens = iter(_normalize_visible_text(cell).lower() for cell in source_row if cell)
            if all(token in source_tokens for token in tokens):
                break
        else:
            return False
    return seen_data


def _without_trailing_text(lines: list[list[dict[str, Any]]]) -> list[list[dict[str, Any]]]:
    end = len(lines)
    while end and not any(_data_token(str(word["text"])) for word in lines[end - 1]):
        end -= 1
    return lines[:end]


def _recover_verified_table(body_lines: list[list[dict[str, Any]]], flat_content: str) -> list[list[str]]:
    if not body_lines:
        return []
    headers = [str(word["text"]).strip() for word in body_lines[0]]
    roles = tuple(_HEADER_ROLES.get(_normalize_visible_text(header).lower(), "") for header in headers)
    if roles not in _VERIFIED_LAYOUTS:
        return []
    unit_index = next((index for index, line in enumerate(body_lines[1:], 1) if _verified_units(_line_text(line))), None)
    if unit_index is None or any(
        not _BRACKETED_HEADER_RE.fullmatch(_normalize_visible_text(_line_text(line)))
        for line in body_lines[1:unit_index]
    ):
        return []
    data_lines = _without_trailing_text(body_lines[unit_index + 1:])
    centers = list(map(_word_center, body_lines[0]))
    if roles == _SIGNAL_EXTREMA:
        center = _extremum_center(data_lines, centers)
        if center is None:
            return []
        centers.insert(1, center)
        headers.insert(1, "")
        roles = ("signal", "extremum", "reference", "uncertainty")
    unit_line = _verified_cells(body_lines[unit_index], centers)
    if not unit_line or any(
        not _verified_units(unit) for role, unit in zip(roles, unit_line)
        if role not in {"port", "item", "signal", "result", "extremum"}
    ):
        return []
    rows = [_verified_cells(line, centers) for line in data_lines]
    if not rows or any(not row for row in rows):
        return []
    if roles[0:2] == ("signal", "extremum"):
        if not rows[0][0] or rows[1][0] not in {"", rows[0][0]}:
            return []
        rows[1][0] = rows[0][0]
    if any(not _valid_verified_value(role, cell) for row in rows for role, cell in zip(roles, row)):
        return []
    if roles == _PORT_MEASUREMENT and len({row[0] for row in rows}) != len(rows):
        return []
    if not _agrees_with_flat_rows(rows, flat_content, _verified_units(_line_text(body_lines[unit_index]))):
        return []
    for line in body_lines[1:unit_index]:
        _append_header_parts(headers, _assign_line_to_columns(line, centers))
    _append_header_parts(headers, unit_line)
    if roles[0] == "signal":
        headers[0] = f"点位 ({headers[0]})"
    return [headers, *rows]


def _recover_table_from_region(body_lines: list[list[dict[str, Any]]]) -> list[list[str]]:
    if not body_lines:
        return []
    header_words = [
        word
        for word in body_lines[0]
        if str(word.get("text") or "").strip() not in SCOPE_MARK_VARIANTS
    ]
    if len(header_words) < 3:
        return []
    centers = [(float(word["x0"]) + float(word["x1"])) / 2 for word in header_words]
    headers = [str(word.get("text") or "").strip() for word in header_words]
    rows: list[list[str]] = []
    data_started = False
    for line in body_lines[1:]:
        text = _line_text(line)
        cells = _assign_line_to_columns(line, centers)
        effective = [cell for cell in cells if cell]
        data_score = sum(_data_token(cell) for cell in effective)
        is_data = (
            len(effective) >= 2
            and data_score >= 2
            and not _is_unit_or_translation_line(text)
        )
        if is_data:
            # A header that visually spans multiple data columns needs more
            # detailed colspan reconstruction. Refuse the fallback when two
            # adjacent PDF words were merged into the same output cell (for
            # example σ(1s) + its measured value).
            assigned_columns = []
            for word in line:
                word_text = str(word.get("text") or "").strip()
                if not word_text or word_text in SCOPE_MARK_VARIANTS:
                    continue
                word_center = (float(word["x0"]) + float(word["x1"])) / 2
                assigned_columns.append(
                    min(range(len(centers)), key=lambda index: abs(word_center - centers[index]))
                )
            if len(set(assigned_columns)) < len(assigned_columns):
                return []
            data_started = True
            rows.append(cells)
        elif not data_started:
            _append_header_parts(headers, cells)
    return [headers, *rows] if rows else []


def recover_flat_tables_from_pdf(
    pdf_path: Path,
    flat_blocks: list[tuple[str, str]],
) -> list[RecoveredPdfTextTable]:
    """Recover complete flat tables that can be aligned unambiguously."""
    if not pdf_path.is_file() or not flat_blocks:
        return []
    eligible_by_title: dict[str, list[tuple[int, str, str]]] = defaultdict(list)
    for index, (title, content) in enumerate(flat_blocks):
        if _looks_like_flat_table_content(content) or _has_flat_port_header(content):
            eligible_by_title[_title_key(title)].append((index, title, content))
    if not eligible_by_title:
        return []

    import pdfplumber

    recovered: list[RecoveredPdfTextTable] = []
    verified: list[RecoveredPdfTextTable] = []
    next_source_index = 0
    with pdfplumber.open(pdf_path) as document:
        for page_number, page in enumerate(document.pages, start=1):
            lines = _cluster_lines(
                page.extract_words(
                    x_tolerance=2,
                    y_tolerance=2,
                    keep_blank_chars=False,
                )
            )
            for line_index, line in enumerate(lines):
                text = _line_text(line)
                if not _section_number(text):
                    continue
                matched = _match_flat_title(
                    text,
                    flat_blocks,
                    minimum_source_index=next_source_index,
                )
                exact_candidates = eligible_by_title.get(_title_key(text), [])
                if matched is None and not exact_candidates:
                    continue
                if matched is not None:
                    # Preserve document order for the existing marked/warm-up recovery.
                    next_source_index = matched[0] + 1
                title_x0 = min(float(word["x0"]) for word in line)
                if title_x0 > 85:
                    continue
                next_heading = len(lines)
                for candidate_index in range(line_index + 1, len(lines)):
                    candidate = lines[candidate_index]
                    if (
                        min(float(word["x0"]) for word in candidate) <= 80
                        and _section_number(_line_text(candidate))
                    ):
                        next_heading = candidate_index
                        break
                body_lines = []
                for body_line in lines[line_index + 1:next_heading]:
                    body_text = _line_text(body_line)
                    if (
                        min(float(word["top"]) for word in body_line) >= float(page.height) - 100
                        or "数据页" in body_text
                        or "Data sheet" in body_text
                        or re.fullmatch(r"Page\s+\d*\s+of\s*", body_text, re.IGNORECASE)
                    ):
                        break
                    body_lines.append(body_line)
                raw_mark = next((mark for mark in SCOPE_MARK_VARIANTS if mark in text), "")
                if exact_candidates and not raw_mark and not any(
                    mark in str(word["text"]) for body_line in body_lines for word in body_line
                    for mark in SCOPE_MARK_VARIANTS
                ):
                    for index, title, content in exact_candidates:
                        if any(mark in title for mark in SCOPE_MARK_VARIANTS):
                            continue
                        table_data = _recover_verified_table(body_lines, content)
                        if table_data:
                            table_words = [word for row in _without_trailing_text(body_lines) for word in row]
                            verified.append(RecoveredPdfTextTable(
                                project_title=title, table_data=table_data, page=page_number,
                                source_bbox=_words_bbox(table_words), source_block_index=index,
                                layout_verified=True,
                            ))
                if matched is None:
                    continue
                source_block_index, matched_block = matched
                table_data = _recover_table_from_region(body_lines)
                if table_data:
                    recovered.append(RecoveredPdfTextTable(
                        project_title=_clean_title(matched_block[0], has_scope_mark=bool(raw_mark)),
                        table_data=table_data,
                        page=page_number,
                        source_bbox=_words_bbox(line),
                        raw_mark=raw_mark,
                        source_block_index=source_block_index,
                    ))

    # Section titles can repeat across systems. Only a one-to-one match of the
    # source table and the flat block can enable ordinary geometry recovery.
    by_block = Counter(result.source_block_index for result in verified)
    by_region = Counter((result.page, result.source_bbox) for result in verified)
    selected = [
        result for result in verified
        if by_block[result.source_block_index] == 1 and by_region[(result.page, result.source_bbox)] == 1
    ]
    selected_blocks = {result.source_block_index for result in selected}
    selected.extend(result for result in recovered if result.source_block_index not in selected_blocks)
    return sorted(selected, key=lambda result: (result.page, result.source_bbox[1], result.source_block_index))
