from __future__ import annotations

import base64
from dataclasses import replace
import json
from pathlib import Path
import re

import fitz
import pytest

from langchain_app.services.cnas_scope_mark_repair import (
    _resolve_scope_mark_source_conflicts,
    repair_cnas_scope_marks_from_pdf_text,
)
from langchain_app.services.parsing import (
    _build_pdf_md_cache_metadata,
    _write_pdf_md_cache_metadata,
    pdf_to_md_first_step,
)
from langchain_app.utils.config import AppConfig
from md_parser_no_llm import parse_table_to_rows


def _pdf_with_scope_marks() -> bytes:
    document = fitz.open()
    page = document.new_page(width=600, height=800)
    page.insert_text((60, 80), "3 Dynamic Range", fontsize=10)
    page.insert_text((210, 80), "▽", fontsize=8, fontname="china-s")
    xs = [80, 180, 280, 380, 480]
    for x, text in zip(xs, ["A", "10", "10.01", "P", "0.001"]):
        page.insert_text((x, 160), text, fontsize=10)
    page.insert_text((540, 160), "▽", fontsize=8, fontname="china-s")
    payload = document.tobytes()
    document.close()
    return payload


def _middle() -> dict:
    return {
        "pdf_info": [
            {
                "page_idx": 0,
                "para_blocks": [
                    {
                        "type": "table",
                        "bbox": [50, 120, 550, 220],
                        "blocks": [
                            {
                                "type": "table_caption",
                                "bbox": [55, 65, 190, 85],
                                "lines": [{"spans": [{"type": "text", "content": "3 Dynamic Range"}]}],
                            },
                            {
                                "type": "table_body",
                                "bbox": [50, 120, 550, 220],
                                "lines": [
                                    {
                                        "spans": [
                                            {
                                                "type": "table",
                                                "bbox": [50, 120, 550, 220],
                                                "html": "<table><tr><td>通道</td><td>标称值</td><td>标准值</td><td>结论</td><td>U(k=2)</td></tr><tr><td>A</td><td>10</td><td>10.01</td><td>P</td><td>0.001</td></tr></table>",
                                            }
                                        ]
                                    }
                                ],
                            },
                        ],
                    }
                ],
                "discarded_blocks": [],
            }
        ]
    }


def test_pdf_geometry_recovers_caption_and_row_scope_marks():
    middle = _middle()

    repairs, warnings = repair_cnas_scope_marks_from_pdf_text(
        _pdf_with_scope_marks(),
        middle,
    )

    caption = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]
    html = middle["pdf_info"][0]["para_blocks"][0]["blocks"][1]["lines"][0]["spans"][0]["html"]
    assert caption["lines"][0]["spans"][0]["content"].endswith("▽")
    assert "<td>▽</td>" in html
    assert {repair["repair_type"] for repair in repairs} == {
        "scope_mark_caption_from_pdf_text",
        "scope_mark_table_row_from_pdf_text",
    }
    assert warnings == []


def test_sparse_signal_quality_scope_mark_requires_matching_row_source():
    from langchain_app.services.cnas_scope_mark_repair import repair_cached_scope_marks
    pdf = next(Path("pdf").rglob("2GB25010404-0041.pdf"), None)
    md_path = Path("local_md/2GB25010404-0041.md")
    if pdf is None or not md_path.is_file():
        pytest.skip("真实证书样本不可用")
    markdown = md_path.read_text(encoding="utf-8")
    before = '<td>Phase Error</td><td>1.05</td><td>&lt;3.0</td><td>P</td><td>0.58</td>'
    assert before in markdown
    repaired, count, scope_warnings = repair_cached_scope_marks(pdf, markdown)
    assert count >= 1
    assert scope_warnings == []
    assert before + '<td>▽</td>' in repaired
    warning_match = re.search(r"<!-- TABLE_CELL_WARNINGS_BASE64:([A-Za-z0-9+/=]+) -->", repaired)
    assert warning_match is None
    resolution_match = re.search(r"<!-- TABLE_CELL_WARNING_RESOLUTIONS_BASE64:([A-Za-z0-9+/=]+) -->", repaired)
    assert resolution_match is not None
    resolutions = json.loads(base64.b64decode(resolution_match.group(1)))
    resolved_rows = {
        (item["warning"]["page"], item["warning"]["table"], item["warning"]["row"])
        for item in resolutions
    }
    assert resolved_rows == {(6, 0, 4), (8, 1, 4)}
    assert all(item["evidence"]["source_coordinates_confirmed"] for item in resolutions)
    altered = markdown.replace(before, before.replace('1.05', '1.06'), 1)
    rejected, _, _ = repair_cached_scope_marks(pdf, altered)
    assert before.replace('1.05', '1.06') + '<td>▽</td>' not in rejected
    full_row = '<tr><td>2491.75</td>' + before + '</tr>'
    duplicated = markdown.replace(full_row, full_row + full_row, 1)
    rejected_duplicate, _, _ = repair_cached_scope_marks(pdf, duplicated)
    assert before + '<td>▽</td>' not in rejected_duplicate


def test_scope_mark_resolution_clears_only_marker_only_conflicts():
    confirmation = {
        "page": 8,
        "table": 1,
        "raw_row": 4,
        "mark_column": 5,
        "trailing_unlabelled_marker_column": True,
        "source_coordinates_confirmed": True,
        "source_bbox": [547.5, 350.0, 553.7, 356.0],
    }
    marker_only = {
        "page": 8,
        "table": 1,
        "row": 4,
        "warning_code": "TABLE_CELL_SOURCE_CONFLICT",
        "conflicts": [{"column": 4, "mineru_value": "0.58", "pdf_text_value": "0.58 ▽"}],
    }
    numerical_conflict = {
        **marker_only,
        "conflicts": [{"column": 4, "mineru_value": "0.58", "pdf_text_value": "0.59 ▽"}],
    }
    unrelated_row = {**marker_only, "row": 3}
    remaining, resolutions = _resolve_scope_mark_source_conflicts(
        [marker_only, numerical_conflict, unrelated_row], [confirmation],
    )
    assert remaining == [numerical_conflict, unrelated_row]
    assert len(resolutions) == 1
    assert resolutions[0]["warning"] == marker_only

    # A trailing unlabeled marker column is required before accepting a
    # conflict reported against the immediately preceding measurement cell.
    confirmation["trailing_unlabelled_marker_column"] = False
    remaining, resolutions = _resolve_scope_mark_source_conflicts([marker_only], [confirmation])
    assert remaining == [marker_only]
    assert resolutions == []


def test_json_normalizes_marker_column_and_marker_inside_uncertainty():
    rows = parse_table_to_rows(
        [
            ["参数", "标准值", "U(k=2)", ""],
            ["Phase Error", "0.50", "0.58", "∇"],
            ["IQ Offset", "-61.20", "2.0 ▼", ""],
        ],
        "8 信号质量(Signal Quality)",
    )

    assert len(rows) == 2
    assert rows[0]["数据明细"]["CNAS范围标记"] == "▽"
    assert rows[0]["__parser_meta"]["cnas_scope_mark_raw"] == ["∇"]
    assert rows[1]["数据明细"]["U(k=2)"] == "2.0"
    assert rows[1]["数据明细"]["CNAS范围标记"] == "▽"
    assert rows[1]["__parser_meta"]["cnas_scope_mark_raw"] == ["▼"]


def test_json_keeps_title_marker_out_of_row_details():
    rows = parse_table_to_rows(
        [
            ["频率", "标准值", "U(k=2)"],
            ["10 MHz", "9.999999", "0.000001"],
        ],
        "3 瞬时月差测量范围和测量误差 ▽",
    )

    assert len(rows) == 1
    assert "CNAS范围标记" not in rows[0]["数据明细"]
    assert rows[0]["__cnas_scope"] == "out_of_scope"
    assert rows[0]["__parser_meta"]["cnas_scope_mark_raw"] == ["▽"]


_TRIGGER_HEADING = "3 Trigger Sensitivity"
_TRIGGER_HEADER = ["通道 (Channel)", "频率 (Frequency)", "灵敏度 (Sensitivity)", "U (k=2)"]
_TRIGGER_ROWS = [
    ["", "(MHz)", "(dBm)", "(dB)"],
    ["A", "100", "-19", "1.0"],
    ["", "10", "10", "0.1"],
    ["", "60000", "-10", "2.0"],
    ["C", "30000", "-17", "2.0"],
    ["", "60000", "-10", "2.0"],
]


def _trigger_pdf(rows: list[list[str]], mark_at: int, mark_x: int = 540) -> bytes:
    with fitz.open() as document:
        page = document.new_page(width=600, height=800)
        page.insert_text((55, 80), _TRIGGER_HEADING, fontsize=10)
        pdf_header = ["(Channel)", "(Frequency)", "(Sensitivity)", "(k=2)"]
        for index, row in enumerate([pdf_header, *rows]):
            y = 115 + index * 18
            for x, value in zip((78, 150, 237, 504), row):
                if value:
                    page.insert_text((x, y), value, fontsize=10)
            if index == mark_at + 1:
                page.insert_text((mark_x, y), "▽", fontsize=8, fontname="china-s")
        return document.tobytes()


def _trigger_html(rows: list[list[str]]) -> str:
    tags = ["<tr>" + "".join(f"<td>{value}</td>" for value in row) + "</tr>" for row in [_TRIGGER_HEADER, *rows]]
    return "<table>" + "".join(tags) + "</table>"


def _table_middle(html: str) -> tuple[dict, dict]:
    span = {"type": "table", "bbox": [55, 100, 535, 250], "html": html}
    middle = {"pdf_info": [{"page_idx": 0, "para_blocks": [{"lines": [{"spans": [span]}]}]}]}
    return middle, span


def test_scope_mark_matches_signed_fields_and_inherited_channel():
    html = _trigger_html([*_TRIGGER_ROWS[:-1], _TRIGGER_ROWS[-1][1:]]).replace(
        "<td>C</td><td>30000", '<td rowspan="2">C</td><td>30000',
    )
    middle, span = _table_middle(html)
    pdf = _trigger_pdf(_TRIGGER_ROWS, mark_at=5)

    repairs, warnings = repair_cnas_scope_marks_from_pdf_text(pdf, middle)

    assert warnings == []
    assert [(repair["channel"], repair["row"]) for repair in repairs] == [("c", 4)]
    expected = html.replace(
        "<tr><td>60000</td><td>-10</td><td>2.0</td></tr>",
        "<tr><td>60000</td><td>-10</td><td>2.0</td><td>▽</td></tr>",
    )
    assert span["html"] == expected
    assert repair_cnas_scope_marks_from_pdf_text(pdf, middle) == ([], [])
    span["html"] = expected.replace("<td>2.0</td><td>▽</td>", "<td>2.0 ▼</td>")
    before = span["html"]
    assert repair_cnas_scope_marks_from_pdf_text(pdf, middle) == ([], [])
    assert span["html"] == before


def test_fresh_pdf_parse_clears_only_the_confirmed_scope_glyph_conflict():
    html = _trigger_html(_TRIGGER_ROWS)
    middle, _ = _table_middle(html)
    pdf = _trigger_pdf(_TRIGGER_ROWS, mark_at=5)
    middle["_table_cell_warnings"] = [
        {
            "page": 1, "table": 0, "row": 4,
            "warning_code": "TABLE_CELL_SOURCE_CONFLICT",
            "conflicts": [{"column": 3, "mineru_value": "2.0", "pdf_text_value": "2.0 ▽"}],
        },
        {
            "page": 1, "table": 0, "row": 4,
            "warning_code": "TABLE_CELL_SOURCE_CONFLICT",
            "conflicts": [{"column": 2, "mineru_value": "-10", "pdf_text_value": "-11 ▽"}],
        },
    ]

    repairs, warnings = repair_cnas_scope_marks_from_pdf_text(pdf, middle)

    assert warnings == []
    assert repairs
    assert len(middle["_table_cell_warnings"]) == 1
    assert middle["_table_cell_warnings"][0]["conflicts"][0]["column"] == 2
    assert middle["_table_cell_warning_resolutions"][0]["warning"]["conflicts"][0]["column"] == 3


@pytest.mark.parametrize("has_neighbor", [True, False])
def test_duplicate_scope_rows_require_a_confirmed_neighbor(has_neighbor):
    shared = [["C", "60000", "-10", "2"], ["", "60000", "-10", "2.0"]]
    rows = ([["C", "30000", "-17", "2.0"]] if has_neighbor else []) + shared
    html = _trigger_html(rows)
    middle, span = _table_middle(html)
    pdf = _trigger_pdf(rows, mark_at=0 if not has_neighbor else 1)

    repairs, warnings = repair_cnas_scope_marks_from_pdf_text(pdf, middle)

    if has_neighbor:
        assert len(repairs) == 1 and repairs[0]["row"] == 1
        assert span["html"] == html.replace("<td>2</td></tr>", "<td>2</td><td>▽</td></tr>")
        assert warnings == []
    else:
        assert repairs == [] and span["html"] == html
        assert [warning["warning_code"] for warning in warnings] == ["SCOPE_MARK_HTML_ROW_AMBIGUOUS"]


@pytest.mark.parametrize("mark_x, unit", [(540, "GHz"), (540, "mHz"), (575, "MHz")])
def test_scope_mark_declines_mismatched_units_or_distant_marker(mark_x, unit):
    html = _trigger_html(_TRIGGER_ROWS).replace("(MHz)", f"({unit})")
    middle, span = _table_middle(html)
    pdf = _trigger_pdf(_TRIGGER_ROWS, mark_at=5, mark_x=mark_x)

    repairs, _ = repair_cnas_scope_marks_from_pdf_text(pdf, middle)

    assert repairs == []
    assert span["html"] == html


def test_source_matched_cache_recovers_a_row_scope_mark(tmp_path, monkeypatch):
    monkeypatch.setenv("DOC_VERIFICATION_REUSE_STALE_MD_SOURCE_MATCH", "1")
    monkeypatch.delenv("MINERU_KEEP_DEBUG_ARTIFACTS", raising=False)
    config = replace(AppConfig.from_env(), local_md_dir=tmp_path)
    pdf_path = tmp_path / "certificate.pdf"
    pdf_path.write_bytes(_trigger_pdf(_TRIGGER_ROWS, mark_at=5))
    md_path = pdf_path.with_suffix(".md")
    html = _trigger_html(_TRIGGER_ROWS)
    markdown = f"Certificate\r\n\r\n{_TRIGGER_HEADING}\r\n\r\n{html}\r\n\r\nFooter"
    md_path.write_bytes(markdown.encode("utf-8"))
    metadata = _build_pdf_md_cache_metadata(pdf_path, lang="ch", backend="hybrid-auto-engine")
    metadata["parser_version"] = "previous-version"
    sidecar = _write_pdf_md_cache_metadata(md_path, metadata)
    original_metadata = sidecar.read_bytes()

    assert pdf_to_md_first_step(pdf_path, config) == md_path

    expected = markdown.replace("<td>2.0</td></tr></table>", "<td>2.0</td><td>▽</td></tr></table>")
    assert md_path.read_bytes() == expected.encode("utf-8")
    assert sidecar.read_bytes() == original_metadata
    assert pdf_to_md_first_step(pdf_path, config) == md_path
    assert md_path.read_bytes() == expected.encode("utf-8")
