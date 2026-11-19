from __future__ import annotations

from dataclasses import replace

import fitz
import pytest

from langchain_app.services.mineru_table_cell_repair import (
    repair_mineru_table_cells_from_pdf_text,
)
from langchain_app.services.parsing import (
    _build_pdf_md_cache_metadata,
    _write_pdf_md_cache_metadata,
    pdf_to_md_first_step,
)
from langchain_app.utils.config import AppConfig


def _pdf_bytes(lines: list[tuple[float, float, str]]) -> bytes:
    document = fitz.open()
    page = document.new_page(width=600, height=800)
    for x, y, text in lines:
        page.insert_text((x, y), text, fontsize=10)
    payload = document.tobytes()
    document.close()
    return payload


def _middle(html: str) -> dict:
    return {
        "pdf_info": [
            {
                "page_idx": 0,
                "page_size": [600, 800],
                "para_blocks": [
                    {
                        "type": "table",
                        "bbox": [50, 50, 550, 400],
                        "blocks": [
                            {
                                "type": "table_body",
                                "bbox": [50, 50, 550, 400],
                                "lines": [
                                    {
                                        "spans": [
                                            {
                                                "type": "table",
                                                "bbox": [50, 50, 550, 400],
                                                "html": html,
                                            }
                                        ]
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
    }


def _table_pdf_rows() -> list[tuple[float, float, str]]:
    xs = [80, 145, 215, 285, 355, 425, 495]
    rows = [
        ["A", "1", "1.01", "0.01", "0.1", "P", "0.001"],
        ["A", "10", "10.01", "0.01", "0.1", "P", "0.001"],
        ["B", "100", "99.99", "0.01", "0.1", "P", "0.002"],
        ["B", "1000", "999.9", "0.1", "1.0", "P", "0.02"],
    ]
    words = []
    for row_index, row in enumerate(rows):
        y = 100 + row_index * 30
        words.extend((x, y, value) for x, value in zip(xs, row))
    return words


def _html_rows(rows: list[list[str]]) -> str:
    header = ["项目", "标称值 (Nominal)", "标准值 (Reference)", "误差 (Error)", "允许误差 (Limit)", "结论 (Pass/Fail)", "U (k=2)"]
    return "<table>" + "<tr>" + "".join(f"<td>{value}</td>" for value in header) + "</tr>" + "".join(
        "<tr>" + "".join(f"<td>{value}</td>" for value in row) + "</tr>"
        for row in rows
    ) + "</table>"


def test_repairs_one_explicit_empty_cell_from_pdf_text():
    html = _html_rows(
        [
            ["A", "1", "1.01", "0.01", "0.1", "P", "0.001"],
            ["A", "10", "10.01", "0.01", "0.1", "P", "0.001"],
            ["B", "", "99.99", "0.01", "0.1", "P", "0.002"],
            ["B", "1000", "999.9", "0.1", "1.0", "P", "0.02"],
        ]
    )
    middle = _middle(html)

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(
        _pdf_bytes(_table_pdf_rows()),
        middle,
    )

    repaired_html = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]["html"]
    assert ">100<" in repaired_html
    assert repairs[0]["repair_type"] == "missing_cell_from_pdf_text"
    assert repairs[0]["column"] == 1
    assert repairs[0]["new_value"] == "100"
    assert repairs[0]["source_bbox"] is not None
    assert warnings == []


def test_repairs_one_missing_value_and_one_spurious_tail_value():
    html = _html_rows(
        [
            ["A", "1", "1.01", "0.01", "0.1", "P", "0.001"],
            ["A", "10", "10.01", "0.01", "0.1", "P", "0.001"],
            ["B", "99.99", "0.01", "0.1", "P", "0.002", "junk"],
            ["B", "1000", "999.9", "0.1", "1.0", "P", "0.02"],
        ]
    )
    middle = _middle(html)

    repairs, _ = repair_mineru_table_cells_from_pdf_text(
        _pdf_bytes(_table_pdf_rows()),
        middle,
    )

    repaired_html = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]["html"]
    assert "<td>B</td><td>100</td><td>99.99</td>" in repaired_html
    assert "junk" not in repaired_html
    assert repairs[0]["repair_type"] == "single_cell_row_shift_from_pdf_text"
    assert len(repairs[0]["source_bboxes"]) == 7


def test_non_empty_source_conflict_is_warned_but_not_overwritten():
    html = _html_rows(
        [
            ["A", "1", "1.01", "0.01", "0.1", "P", "0.001"],
            ["A", "10", "10.01", "0.01", "0.1", "P", "0.001"],
            ["B", "16", "99.99", "0.01", "0.1", "P", "0.002"],
            ["B", "1000", "999.9", "0.1", "1.0", "P", "0.02"],
        ]
    )
    middle = _middle(html)

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(
        _pdf_bytes(_table_pdf_rows()),
        middle,
    )

    output_html = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]["html"]
    assert ">16<" in output_html
    assert repairs == []
    assert warnings[0]["warning_code"] == "TABLE_CELL_SOURCE_CONFLICT"
    assert warnings[0]["conflicts"][0]["pdf_text_value"] == "100"


def test_rowspan_inherited_column_is_not_treated_as_missing_cell():
    html = """
    <table>
      <tr><td>通道</td><td>标称值 (Nominal)</td><td>标准值 (Reference)</td><td>误差 (Error)</td><td>结论 (Pass/Fail)</td><td>U (k=2)</td></tr>
      <tr><td rowspan="2">CH1</td><td>10</td><td>10.01</td><td>0.01</td><td>P</td><td>0.001</td></tr>
      <tr><td>5</td><td>5.01</td><td>0.01</td><td>P</td><td>0.001</td></tr>
      <tr><td rowspan="2">CH2</td><td>10</td><td>10.02</td><td>0.02</td><td>P</td><td>0.001</td></tr>
      <tr><td>5</td><td>5.02</td><td>0.02</td><td>P</td><td>0.001</td></tr>
    </table>
    """
    words = []
    xs = [80, 160, 240, 320, 400, 480]
    rows = [
        ["CH1", "10", "10.01", "0.01", "P", "0.001"],
        ["", "5", "5.01", "0.01", "P", "0.001"],
        ["CH2", "10", "10.02", "0.02", "P", "0.001"],
        ["", "5", "5.02", "0.02", "P", "0.001"],
    ]
    for row_index, row in enumerate(rows):
        words.extend(
            (x, 100 + row_index * 30, value)
            for x, value in zip(xs, row)
            if value
        )
    middle = _middle(html)

    repairs, _ = repair_mineru_table_cells_from_pdf_text(_pdf_bytes(words), middle)

    assert repairs == []
    output_html = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]["html"]
    assert 'rowspan="2"' in output_html


def test_non_measurement_table_is_outside_the_repair_boundary():
    html = _html_rows(
        [
            ["A", "1", "1.01", "0.01", "0.1", "P", "0.001"],
            ["A", "10", "10.01", "0.01", "0.1", "P", "0.001"],
            ["B", "", "99.99", "0.01", "0.1", "P", "0.002"],
            ["B", "1000", "999.9", "0.1", "1.0", "P", "0.02"],
        ]
    ).replace("标称值 (Nominal)", "设备名称").replace("标准值 (Reference)", "型号").replace("误差 (Error)", "编号").replace("允许误差 (Limit)", "日期").replace("结论 (Pass/Fail)", "状态").replace("U (k=2)", "备注")
    middle = _middle(html)

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(
        _pdf_bytes(_table_pdf_rows()),
        middle,
    )

    assert repairs == []
    assert warnings == []
    output_html = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]["html"]
    assert "<td></td>" in output_html


def _frequency_table_pdf(heading: str) -> bytes:
    rows = [
        ("(Channel)", "(Reference)", "(Indicated)", "(Error)", "(Limit)", "(Pass/Fail)", "(k=2)"),
        ("", "(kHz)", "(kHz)", "(Hz)", "(Hz)", "", "(Hz)"),
        ("1", "100.000000", "100.00005", "0.05", "±0.20", "P", "0.01"),
        ("", "(MHz)", "(MHz)", "(kHz)", "(kHz)", "", "(kHz)"),
        ("", "10.00000000", "10.000005", "0.005", "±0.020", "P", "0.001"),
        ("", "(MHz)", "(MHz)", "(kHz)", "(kHz)", "", "(kHz)"),
        ("2", "10.00000000", "10.000006", "0.006", "±0.021", "P", "0.001"),
        ("", "225.000000", "225.00038", "0.38", "±0.68", "P", "0.013"),
    ]
    xs = (60, 133, 206, 279, 352, 425, 498)
    words = [(55, 46, heading)]
    words.extend(
        (x, 80 + 20 * row_index, value)
        for row_index, row in enumerate(rows)
        for x, value in zip(xs, row)
        if value
    )
    words.append((55, 430, "5 Following Section"))
    return _pdf_bytes(words)


_FREQUENCY_HTML = (
    '<table><tr><td rowspan="2">通道 (Channel)</td><td>标准值 (Reference)</td>'
    '<td>指示值 (Indicated)</td><td>误差 (Error)</td><td>允许误差 (Limit)</td>'
    '<td>结论 (Pass/Fail)</td><td>U (k=2)</td></tr>'
    '<tr><td>(kHz)</td><td>(kHz)</td><td>(Hz)</td><td>(Hz)</td><td></td><td>(Hz)</td></tr>'
    '<tr><td rowspan="4">1</td><td>100.0000000</td><td>100.00005</td><td>0.05</td><td>±0.20</td><td>P</td><td>0.01</td></tr>'
    '<tr><td>(MHz)</td><td>(MHz)</td><td>(kHz)</td><td>(kHz)</td><td></td><td>(kHz)</td></tr>'
    '<tr><td>10.00000000</td><td>10.00005</td><td>0.005</td><td>±0.020</td><td>P</td><td>0.001</td></tr>'
    '<tr><td>(MHz)</td><td>(MHz)</td><td>(kHz)</td><td>(kHz)</td><td></td><td>(kHz)</td></tr>'
    '<tr><td>2</td><td>10.00000000</td><td>10.00006</td><td>0.006</td><td>±0.0021</td><td>P</td><td>0.001</td></tr>'
    '<tr><td></td><td>225.000000</td><td>10.00038</td><td>0.38</td><td>±0.68</td><td>P</td><td>0.013</td></tr></table>'
)


def test_frequency_table_reads_only_indicated_values_and_limits_from_pdf():
    middle = _middle(_FREQUENCY_HTML)
    span = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]
    pdf = _frequency_table_pdf("4 Frequency Measurement Error")

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(pdf, middle)

    assert [(r["channel"], r["field"], r["new_value"]) for r in repairs] == [
        ("1", "indicated", "10.000005"),
        ("2", "indicated", "10.000006"),
        ("2", "limit", "±0.021"),
        ("2", "indicated", "225.00038"),
    ]
    assert all(r["page"] == 1 and r["source_bbox"] for r in repairs)
    expected = (
        _FREQUENCY_HTML.replace("10.00000000</td><td>10.00005<", "10.00000000</td><td>10.000005<")
        .replace(">10.00006<", ">10.000006<")
        .replace(">±0.0021<", ">±0.021<")
        .replace(">10.00038<", ">225.00038<")
    )
    assert span["html"] == expected
    assert warnings == []
    assert repair_mineru_table_cells_from_pdf_text(pdf, middle) == ([], [])


@pytest.mark.parametrize("heading,html,expected_warning", [
    ("5 Period Measurement Error", _FREQUENCY_HTML, "TABLE_CELL_SOURCE_CONFLICT"),
    ("4 Frequency Measurement Error", _FREQUENCY_HTML.replace("<td>2</td>", "<td>3</td>"), "TABLE_FREQUENCY_SOURCE_UNCONFIRMED"),
    ("4 Frequency Measurement Error", _FREQUENCY_HTML.replace("(MHz)", "(GHz)"), "TABLE_FREQUENCY_SOURCE_UNCONFIRMED"),
    ("4 Frequency Measurement Error", _FREQUENCY_HTML.replace(">10.00038<", "><b>10.00038</b><"), "TABLE_FREQUENCY_SOURCE_UNCONFIRMED"),
])
def test_frequency_reader_leaves_other_or_unconfirmed_tables_unchanged(heading, html, expected_warning):
    middle = _middle(html)

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(_frequency_table_pdf(heading), middle)

    span = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]
    assert span["html"] == html
    assert repairs == []
    assert expected_warning in {warning["warning_code"] for warning in warnings}


@pytest.mark.parametrize("heading", ["4 Frequency Measurement Error", "4 Period Measurement Error"])
def test_source_matched_markdown_cache_refreshes_only_the_frequency_section(tmp_path, monkeypatch, heading):
    monkeypatch.setenv("DOC_VERIFICATION_REUSE_STALE_MD_SOURCE_MATCH", "1")
    monkeypatch.delenv("MINERU_KEEP_DEBUG_ARTIFACTS", raising=False)
    config = replace(AppConfig.from_env(), local_md_dir=tmp_path)
    pdf_path = tmp_path / "certificate.pdf"
    pdf_path.write_bytes(_frequency_table_pdf(heading))
    md_path = pdf_path.with_suffix(".md")
    prefix = "# Original title\r\n\r\n" + heading + "\r\n\r\n"
    suffix = "\r\n\r\n5 Following Section\r\n\r\n" + _FREQUENCY_HTML + "\r\n"
    md_path.write_bytes((prefix + _FREQUENCY_HTML + suffix).encode("utf-8"))
    metadata = _build_pdf_md_cache_metadata(pdf_path, lang="ch", backend="hybrid-auto-engine")
    metadata["parser_version"] = "old-version"
    meta_path = _write_pdf_md_cache_metadata(md_path, metadata)
    original_meta = meta_path.read_bytes()

    assert pdf_to_md_first_step(pdf_path, config) == md_path

    expected_table = _FREQUENCY_HTML
    if "Frequency" in heading:
        expected_table = (
            expected_table.replace("10.00000000</td><td>10.00005<", "10.00000000</td><td>10.000005<")
            .replace(">10.00006<", ">10.000006<")
            .replace(">±0.0021<", ">±0.021<")
            .replace(">10.00038<", ">225.00038<")
        )
    assert md_path.read_bytes() == (prefix + expected_table + suffix).encode("utf-8")
    assert meta_path.read_bytes() == original_meta
