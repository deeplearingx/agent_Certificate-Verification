"""Recover marked certificate tables flattened by MinerU.

This deterministic fallback runs only for non-HTML Markdown sections that can
be matched to a numbered source-PDF heading. Values are grouped into visible
PDF columns by geometry; no missing value or marker is inferred.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Iterable

from langchain_app.services.cnas_scope_mark_repair import (
    CANONICAL_SCOPE_MARK,
    SCOPE_MARK_VARIANTS,
)


FLAT_TABLE_PDF_REPAIR_VERSION = 1
_LINE_Y_TOLERANCE = 3.0
_TITLE_RE = re.compile(r"^\s*(\d+(?:\.\d+)*)\s+\S")


@dataclass(frozen=True)
class RecoveredPdfTextTable:
    project_title: str
    table_data: list[list[str]]
    page: int
    source_bbox: tuple[float, float, float, float]
    raw_mark: str = ""
    source_block_index: int = -1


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
    import pdfplumber

    recovered: list[RecoveredPdfTextTable] = []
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
                if matched is None:
                    continue
                source_block_index, matched_block = matched
                # PDF pages and Markdown blocks are both document-ordered.
                # Consume the matched boundary even when its table body later
                # fails conservative reconstruction; otherwise an identical
                # title in a later system could be assigned to this old block.
                next_source_index = source_block_index + 1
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
                table_data = _recover_table_from_region(body_lines)
                if not table_data:
                    continue
                title_bbox = (
                    min(float(word["x0"]) for word in line),
                    min(float(word["top"]) for word in line),
                    max(float(word["x1"]) for word in line),
                    max(float(word["bottom"]) for word in line),
                )
                raw_mark = next((mark for mark in SCOPE_MARK_VARIANTS if mark in text), "")
                recovered.append(
                    RecoveredPdfTextTable(
                        project_title=_clean_title(matched_block[0], has_scope_mark=bool(raw_mark)),
                        table_data=table_data,
                        page=page_number,
                        source_bbox=title_bbox,
                        raw_mark=raw_mark,
                        source_block_index=source_block_index,
                    )
                )
    return recovered
