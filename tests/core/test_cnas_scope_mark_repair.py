from __future__ import annotations

import fitz

from langchain_app.services.cnas_scope_mark_repair import (
    repair_cnas_scope_marks_from_pdf_text,
)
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
