from __future__ import annotations

from dataclasses import replace
import logging
from pathlib import Path

import fitz
import pytest
from bs4 import BeautifulSoup

from langchain_app.services.md_parser_pipeline import parse_md_to_json
from langchain_app.services.mineru_table_cell_repair import (
    BANDWIDTH_SOURCE_UNCONFIRMED,
    FLATNESS_SOURCE_UNCONFIRMED,
    IMPEDANCE_SOURCE_UNCONFIRMED,
    PULSE_SOURCE_UNCONFIRMED,
    PULSE_TIME_SOURCE_UNCONFIRMED,
    repair_cached_pulse_tables,
    repair_cached_wave_amplitude_tables,
    repair_mineru_table_cells_from_pdf_text,
)
from langchain_app.services import mineru_table_cell_repair as table_repair
from langchain_app.services.parsing import (
    _build_pdf_md_cache_metadata,
    _write_pdf_md_cache_metadata,
    pdf_to_md_first_step,
)
from langchain_app.utils.config import AppConfig


def test_wave_amplitude_merged_channel_and_impedance_require_pdf_evidence():
    def words(values, y):
        return [
            table_repair._PdfWord(text=value, bbox=(x, y, x + 4, y + 4))
            for x, value in zip(range(20, 340, 40), values) if value
        ]

    heading = words(["CH", "Z", "N", "R", "E", "L", "P", "U"], 5)
    values = [
        ["", "", "(Vp-p)", "(Vp-p)", "(Vp-p)", "(Vp-p)", "", "(Vp-p)"],
        ["CH2", "50 Ω", "10.0", "9.9", "0.1", "±0.2", "P", "0.01"],
        ["", "High Z", "20.0", "19.9", "0.1", "±0.2", "P", "0.02"],
        ["", "", "5.0", "4.9", "0.1", "±0.2", "P", "0.01"],
    ]
    section = table_repair._VerifiedTableSection(
        title="正弦波输出幅度", key="wave", kind="wave_amplitude", page=5,
        header=heading, body=[words(row, 20 + i * 10) for i, row in enumerate(values)],
    )
    html = """<table><tr><td>header</td></tr>
      <tr><td rowspan="2">CH2</td><td rowspan="2">50 Ω</td><td>(Vp-p)</td><td>(Vp-p)</td><td>(Vp-p)</td><td>(Vp-p)</td><td></td><td>(Vp-p)</td></tr>
      <tr><td>10.0</td><td>9.9</td><td>0.1</td><td>±0.2</td><td>P</td><td>0.01</td></tr>
      <tr><td colspan="2" rowspan="2">High Z</td><td>20.0</td><td>19.9</td><td>0.1</td><td>±0.2</td><td>P</td><td>0.02</td></tr>
      <tr><td>5.0</td><td>4.9</td><td>0.1</td><td>±0.2</td><td>P</td><td>0.01</td></tr></table>"""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table")
    repairs, warnings = table_repair._read_verified_wave_amplitude_table(
        table_repair._expand_html_rows(table), 1, section,
    )
    assert not warnings
    assert [item["repair_type"] for item in repairs] == ["wave_amplitude_group_span_from_pdf_text"]
    row = table_repair._expand_html_rows(table)[3]
    assert [(cell.start_column, cell.text) for cell in row.cells[:2]] == [(0, "CH2"), (1, "High Z")]
    assert repairs[0]["source_bbox"] and repairs[0]["source_channel_bbox"]

    altered = BeautifulSoup(html.replace("19.9", "19.8"), "html.parser").find("table")
    before = str(altered)
    repairs, warnings = table_repair._read_verified_wave_amplitude_table(
        table_repair._expand_html_rows(altered), 1, section,
    )
    assert not repairs
    assert warnings and warnings[0]["reason"] == "measurement_anchors_disagree"
    assert str(altered) == before


def test_wave_amplitude_uncertainty_uses_corresponding_pdf_row(tmp_path):
    pdf = Path("pdf/通用计数器/2GB26001607-0027.pdf")
    markdown_path = Path("local_md/2GB26001607-0027.md")
    if not pdf.exists() or not markdown_path.exists():
        pytest.skip("本地证书样本不可用")
    markdown = markdown_path.read_text(encoding="utf-8")
    markdown = markdown.replace(
        "<td>4.995</td><td>0.005</td><td>±0.051</td><td>P</td><td>0.003</td>",
        "<td>4.995</td><td>0.005</td><td>±0.051</td><td>P</td><td>0.001</td>",
    )
    markdown = markdown.replace(
        '<td rowspan="3">High Z</td><td>20.0</td><td>19.979</td><td>0.021</td><td>±0.201</td><td>P</td><td>0.010</td>',
        '<td rowspan="3">High Z</td><td>19.979</td><td>0.021</td><td>±0.201</td><td>P</td><td>0.010</td><td>0.003</td>',
    )
    corrected, repairs, _ = repair_cached_wave_amplitude_tables(pdf, markdown)
    target = [r for r in repairs if r["section"].startswith("5 三角波") and r.get("field") == "uncertainty"]
    assert len(target) == 1
    assert (target[0]["old_value"], target[0]["new_value"]) == ("0.001", "0.003")
    assert "<td>4.995</td><td>0.005</td><td>±0.051</td><td>P</td><td>0.003</td>" in corrected
    assert any(r["repair_type"] == "wave_amplitude_row_shift_from_pdf_text" for r in repairs)
    path = tmp_path / "corrected.md"
    path.write_text(corrected, encoding="utf-8")
    parsed = parse_md_to_json(str(path))
    row = next(
        item for item in parsed["依据参数_中间数据"]
        if item.get("项目名称", "").startswith("5 三角波")
        and item.get("__normalized_fields", {}).get("reference_value", "").startswith("4.995")
    )
    assert row["__normalized_fields"]["cert_u"].startswith("0.003")

    altered = markdown.replace("<td>4.995</td>", "<td>4.994</td>", 1)
    unchanged, repairs, warnings = repair_cached_wave_amplitude_tables(pdf, altered)
    assert "<td>4.994</td><td>0.005</td><td>±0.051</td><td>P</td><td>0.001</td>" in unchanged
    assert not any(r["section"].startswith("5 三角波") for r in repairs)
    assert any(w["reason"] == "measurement_anchors_disagree" for w in warnings)


def _pdf_bytes(lines: list[tuple[float, float, str]]) -> bytes:
    document = fitz.open()
    page = document.new_page(width=600, height=800)
    for x, y, text in lines:
        page.insert_text((x, y), text, fontsize=10, fontname="china-s" if "Ω" in text else "helv")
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


_IMPEDANCE_HEADING = "5 输入阻抗(Input Impedance)"
_IMPEDANCE_EMPTY_ROW = '<tr><td rowspan="3">10</td><td>1</td><td></td><td></td><td></td><td></td><td></td></tr>'
_IMPEDANCE_RESTORED_ROW = '<tr><td rowspan="3">10</td><td>1</td><td>1.0032</td><td>-3.2</td><td>±10.0</td><td>P</td><td>1.2</td></tr>'
_IMPEDANCE_HTML = (
    '<table><tr><td>通道 (Channel)</td><td>偏转因数 (Defection)</td><td>标称值 (Nominal)</td>'
    '<td>标准值 (Reference)</td><td>误差 (Error)</td><td>允许误差 (Limit)</td><td>结论 (Pass/Fail)</td><td>U (k=2)</td></tr>'
    '<tr><td rowspan="4">CH1</td><td rowspan="4">100</td><td>(MΩ)</td><td>(MΩ)</td><td>(kΩ)</td><td>(kΩ)</td><td></td><td>(kΩ)</td></tr>'
    '<tr><td>1</td><td>1.0012</td><td>-1.2</td><td>±10.0</td><td>P</td><td>1.2</td></tr>'
    '<tr><td>(Ω)</td><td>(Ω)</td><td>(Ω)</td><td>(Ω)</td><td></td><td>(Ω)</td></tr>'
    '<tr><td>50</td><td>50.4</td><td>-0.4</td><td>±0.5</td><td>P</td><td>0.06</td></tr>'
    '<tr><td rowspan="4">CH7</td><td></td><td>(MΩ)</td><td>(MΩ)</td><td>(kΩ)</td><td>(kΩ)</td><td></td><td>(kΩ)</td></tr>'
    + _IMPEDANCE_EMPTY_ROW +
    '<tr><td>(Ω)</td><td>(Ω)</td><td>(Ω)</td><td>(Ω)</td><td></td><td>(Ω)</td></tr>'
    '<tr><td>50</td><td>50.2</td><td>-0.2</td><td>±0.5</td><td>P</td><td>0.06</td></tr></table>'
)


def _input_impedance_pdf(*, duplicate_point: bool = False, heading: str = "5 Input Impedance") -> bytes:
    rows = [
        ("(Channel)", "(Deflection)", "(Nominal)", "(Reference)", "(Error)", "(Limit)", "(Pass/Fail)", "(k=2)"),
        ("", "(mV/div)", "(MΩ)", "(MΩ)", "(kΩ)", "(kΩ)", "", "(kΩ)"),
        ("CH1", "100", "1", "1.0012", "-1.2", "±10.0", "P", "1.2"),
        ("", "", "(Ω)", "(Ω)", "(Ω)", "(Ω)", "", "(Ω)"),
        ("", "", "50", "50.4", "-0.4", "±0.5", "P", "0.06"),
        ("", "", "(MΩ)", "(MΩ)", "(kΩ)", "(kΩ)", "", "(kΩ)"),
        ("CH7", "10", "1", "1.0032", "-3.2", "±10.0", "P", "1.2"),
        ("", "", "(Ω)", "(Ω)", "(Ω)", "(Ω)", "", "(Ω)"),
        ("", "", "50", "50.2", "-0.2", "±0.5", "P", "0.06"),
    ]
    if duplicate_point:
        rows.insert(7, ("", "", "1", "1.0099", "-9.9", "±10.0", "P", "1.2"))
    xs = (57, 119, 183, 245, 309, 371, 431, 503)
    words = [(55, 46, heading), (55, 730, "Data sheet ID: 1000")]
    words.extend(
        (x, 80 + 21 * row_index, value)
        for row_index, row in enumerate(rows)
        for x, value in zip(xs, row)
        if value
    )
    return _pdf_bytes(words)


def test_input_impedance_repair_fills_the_sparse_row_and_recovers_deflection_unit():
    middle = _middle(_IMPEDANCE_HTML)
    span = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]
    pdf = _input_impedance_pdf()

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(pdf, middle)

    assert warnings == []
    assert [record["new_value"] for record in repairs[:5]] == ["1.0032", "-3.2", "±10.0", "P", "1.2"]
    assert all(record["channel"] == "CH7" and record["nominal"] == "1 MΩ" for record in repairs[:5])
    assert all(record["page"] == 1 and record["source_bbox"] for record in repairs)
    assert repairs[5]["field"] == "deflection_unit"
    assert span["html"] == _IMPEDANCE_HTML.replace(_IMPEDANCE_EMPTY_ROW, _IMPEDANCE_RESTORED_ROW).replace(
        "偏转因数 (Defection)", "偏转因数 (Defection) (mV/div)",
    )
    assert repair_mineru_table_cells_from_pdf_text(pdf, middle) == ([], [])


@pytest.mark.parametrize("failure", ["duplicate_source_point", "non_empty_conflict", "unconfirmed_title"])
def test_input_impedance_repair_leaves_unconfirmed_tables_untouched(failure):
    html = _IMPEDANCE_HTML
    if failure == "non_empty_conflict":
        html = html.replace(">50.4<", ">50.8<")
    pdf = _input_impedance_pdf(
        duplicate_point=failure == "duplicate_source_point",
        heading="5 Another Measurement" if failure == "unconfirmed_title" else "5 Input Impedance",
    )
    middle = _middle(html)
    span = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(pdf, middle)

    assert repairs == []
    assert span["html"] == html
    assert warnings[0]["warning_code"] == IMPEDANCE_SOURCE_UNCONFIRMED
    assert warnings[0]["points"] == ["CH7 / 10 / 1 MΩ"]


def test_source_matched_input_impedance_cache_restores_measurements_with_source_units(tmp_path, monkeypatch):
    monkeypatch.setenv("DOC_VERIFICATION_REUSE_STALE_MD_SOURCE_MATCH", "1")
    monkeypatch.delenv("MINERU_KEEP_DEBUG_ARTIFACTS", raising=False)
    config = replace(AppConfig.from_env(), local_md_dir=tmp_path)
    pdf_path = tmp_path / "certificate.pdf"
    pdf_path.write_bytes(_input_impedance_pdf())
    md_path = pdf_path.with_suffix(".md")
    prefix = f"# {_IMPEDANCE_HEADING}\r\n\r\n"
    suffix = "\r\n\r\n6 相邻表格\r\n\r\n" + _FREQUENCY_HTML + "\r\n"
    md_path.write_bytes((prefix + _IMPEDANCE_HTML + suffix).encode("utf-8"))
    metadata = _build_pdf_md_cache_metadata(pdf_path, lang="ch", backend="hybrid-auto-engine")
    metadata["parser_version"] = "old-version"
    meta_path = _write_pdf_md_cache_metadata(md_path, metadata)
    original_meta = meta_path.read_bytes()

    assert pdf_to_md_first_step(pdf_path, config) == md_path

    patched = md_path.read_bytes()
    assert patched.startswith(prefix.encode("utf-8")) and patched.endswith(suffix.encode("utf-8"))
    assert pdf_to_md_first_step(pdf_path, config) == md_path
    assert md_path.read_bytes() == patched
    assert meta_path.read_bytes() == original_meta
    result = parse_md_to_json(str(md_path))
    rows = [
        row for row in result["依据参数_中间数据"]
        if row["__parameter_contract"]["semantic_target"] == "impedance_accuracy"
    ]
    assert len(rows) == 4
    assert rows[2]["数据明细"]["偏转因数 (Defection) (mV/div)"] == "10 mV/div"
    assert rows[2]["__normalized_fields"] == {
        "point_value": "CH7", "nominal_value": "1 MΩ", "reference_value": "1.0032 MΩ",
        "error_value": "-3.2 kΩ", "limit_value": "±10.0 kΩ", "result_flag": "P", "cert_u": "1.2 kΩ",
    }
    assert rows[3]["__normalized_fields"] == {
        "point_value": "CH7", "nominal_value": "50 Ω", "reference_value": "50.2 Ω",
        "error_value": "-0.2 Ω", "limit_value": "±0.5 Ω", "result_flag": "P", "cert_u": "0.06 Ω",
    }


_PULSE_AMPLITUDE_TITLE = "2 Pulse Output Amplitude (at 1kHz)"
_PULSE_PERIOD_TITLE = "3 Pulse Period"
_PULSE_CONTINUED_TITLE = "3 Pulse Period (Cont'd)"
_PULSE_ZH = ("标称值", "标准值", "误差", "允许误差", "结论", "U")
_PULSE_EN = ("(Nominal)", "(Reference)", "(Error)", "(Limit)", "(Pass/Fail)", "(k=2)")
_PULSE_AMPLITUDE_ROWS = (
    ("", "(V)", "(V)", "(V)", "(V)", "", "(V)"),
    ("CH1", "1.000", "0.999", "0.001", "±0.011", "P", "0.002"),
    ("", "(mV)", "(mV)", "(mV)", "(mV)", "", "(mV)"),
    ("", "1.000", "1.002", "-0.002", "±0.510", "P", "0.002"),
    ("", "(V)", "(V)", "(V)", "(V)", "", "(V)"),
    ("CH2", "1.000", "0.998", "0.002", "±0.011", "P", "0.002"),
    ("", "(mV)", "(mV)", "(mV)", "(mV)", "", "(mV)"),
    ("", "20.000", "19.993", "0.007", "±0.600", "P", "0.023"),
    ("", "1.000", "1.012", "-0.012", "±0.510", "P", "0.002"),
)
_PULSE_PERIOD_ROWS = (
    ("(μs)", "(μs)", "(ns)", "(ns)", "", "(ns)"),
    ("10.00000000", "10.0000009", "0.0009", "±0.030", "P", "0.0006"),
    ("(ns)", "(ns)", "(ns)", "(ns)", "", "(ns)"),
    ("10.0000000", "10.0000016", "0.0000016", "±0.000000060", "F", "0.0000012"),
)
_PULSE_BASE_ROWS = (
    ("(ms)", "(ms)", "(μs)", "(μs)", "", "(μs)"),
    ("10.00000000", "10.0000009", "0.0009", "±0.030", "P", "0.0006"),
    ("1.00000000", "1.0000001", "0.0001", "±0.003", "P", "0.0001"),
)


def _pulse_html(body, *, amplitude=False):
    chinese, english = _PULSE_ZH, _PULSE_EN
    if amplitude:
        chinese, english = ("通道", *chinese), ("(Channel)", *english)
        headers = [tuple(f"{zh} {en}" for zh, en in zip(chinese, english))]
    else:
        headers = [chinese, english]
    return "<table>" + "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in (*headers, *body)
    ) + "</table>"


_PULSE_AMPLITUDE_HTML = _pulse_html(_PULSE_AMPLITUDE_ROWS, amplitude=True)
_PULSE_PERIOD_HTML = _pulse_html(_PULSE_PERIOD_ROWS)
_PULSE_BASE_HTML = _pulse_html(_PULSE_BASE_ROWS)
_PULSE_BAD_AMPLITUDE = _pulse_html((
    *_PULSE_AMPLITUDE_ROWS[:6],
    ("", "(mV)", "(mV)", "mV)", "(mV)", "", "(mV)"),
    _PULSE_AMPLITUDE_ROWS[7],
    ("", "1.000", "1.022", "-0.012", "±0.510", "P", "0.002"),
), amplitude=True)
_PULSE_BAD_PERIOD = _PULSE_PERIOD_HTML.replace("<td>10.0000009</td>", "<td>10.000009</td>")


def _pulse_tables_pdf(period_rows=_PULSE_PERIOD_ROWS) -> bytes:
    with fitz.open() as document:
        page = document.new_page(width=600, height=800)

        def write_table(title, rows, header, x_centers, y):
            page.insert_text((55, y), title, fontsize=10)
            for row_index, row in enumerate((header, *rows)):
                for column, (center, value) in enumerate(zip(x_centers, row)):
                    if not value:
                        continue
                    value = value.replace("μ", "µ")
                    x = center - fitz.get_text_length(value, fontsize=10) / 2
                    if value.startswith("±"):
                        # This layout aligns the sign and digits at a fixed
                        # position, so the long limit crosses the header midpoint.
                        x = center - 13
                        value = "± " + value[1:]
                    page.insert_text((x, y + 26 + 19 * row_index), value, fontsize=10)

        write_table(_PULSE_AMPLITUDE_TITLE, _PULSE_AMPLITUDE_ROWS, ("(Channel)", *_PULSE_EN),
                    (78, 144, 218, 286, 351, 430, 502), 45)
        period_centers = (144, 218, 286, 351, 425, 502)
        write_table(_PULSE_PERIOD_TITLE, _PULSE_BASE_ROWS, _PULSE_EN, period_centers, 310)
        page = document.new_page(width=600, height=800)
        write_table(_PULSE_CONTINUED_TITLE, period_rows, _PULSE_EN, period_centers, 45)
        return document.tobytes()


@pytest.mark.parametrize("page_idx,html,expected,values", [
    (0, _PULSE_BAD_AMPLITUDE, _PULSE_AMPLITUDE_HTML, [("mV)", "(mV)"), ("1.022", "1.012")]),
    (1, _PULSE_BAD_PERIOD, _PULSE_PERIOD_HTML, [("10.000009", "10.0000009")]),
], ids=["amplitude-unit-and-reference", "period-with-wide-limit"])
def test_pulse_reader_restores_verified_cells_only(page_idx, html, expected, values):
    middle = _middle(html)
    middle["pdf_info"][0]["page_idx"] = page_idx
    span = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]
    pdf = _pulse_tables_pdf()

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(pdf, middle)

    assert warnings == []
    assert [(r["old_value"], r["new_value"]) for r in repairs] == values
    assert all(r["source_bbox"] and r["page"] == page_idx + 1 for r in repairs)
    assert span["html"] == expected
    assert repair_mineru_table_cells_from_pdf_text(pdf, middle) == ([], [])


@pytest.mark.parametrize("html,reason", [
    (_PULSE_BAD_AMPLITUDE.replace("<td>mV)</td>", "<td>(V)</td>"), "unit_conflict"),
    (_PULSE_BAD_AMPLITUDE.replace("<td>-0.012</td>", "<td>-0.022</td>"), "measurement_anchors_disagree"),
], ids=["valid-unit-conflict", "non-reference-conflict"])
def test_pulse_reader_leaves_entire_table_unchanged_when_evidence_conflicts(html, reason):
    middle = _middle(html)
    span = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(_pulse_tables_pdf(), middle)

    assert repairs == []
    assert span["html"] == html
    assert [(w["warning_code"], w["reason"]) for w in warnings] == [(PULSE_SOURCE_UNCONFIRMED, reason)]


def test_pulse_reader_rejects_a_duplicate_key_in_the_same_unit_group():
    body = (*_PULSE_PERIOD_ROWS, _PULSE_PERIOD_ROWS[-1])
    html = _pulse_html(body).replace("<td>10.0000009</td>", "<td>10.000009</td>")
    middle = _middle(html)
    middle["pdf_info"][0]["page_idx"] = 1
    span = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(_pulse_tables_pdf(body), middle)

    assert repairs == []
    assert span["html"] == html
    assert [(w["warning_code"], w["reason"]) for w in warnings] == [
        (PULSE_SOURCE_UNCONFIRMED, "duplicate_measurement_key"),
    ]


def test_pulse_cache_rejects_ambiguous_continuation_headings(tmp_path):
    pdf_path = tmp_path / "certificate.pdf"
    pdf_path.write_bytes(_pulse_tables_pdf())
    section = f"# {_PULSE_CONTINUED_TITLE}\n\n{_PULSE_BAD_PERIOD}\n\n"
    markdown = section + section

    result, repairs, warnings = repair_cached_pulse_tables(pdf_path, markdown)

    assert result == markdown and repairs == []
    assert [warning["reason"] for warning in warnings] == ["section_not_unique", "section_not_unique"]


_DUTY_CYCLE_TITLE = "8 Pulse Wave Duty Cycle (10Vpp)"
_DUTY_CYCLE_HEADER = ("(Channel)", "(Frequency)", "(Nominal)", "(Reference)", "(Error)", "(k=2)")
_DUTY_CYCLE_HTML_HEADER = tuple(
    f"{zh} {en}" for zh, en in zip(("通道", "频率", "标称值", "标准值", "误差", "U"), _DUTY_CYCLE_HEADER)
)
_DUTY_CYCLE_UNITS = ("", "(kHz)", "(%)", "(%)", "(%)", "(%)")
_DUTY_CYCLE_ROWS = (
    _DUTY_CYCLE_UNITS,
    ("CH1", "100.00", "50", "50.00", "0.00", "0.12"),
    ("", "", "90", "90.00", "0.00", "0.12"),
    _DUTY_CYCLE_UNITS,
    ("CH2", "100.00", "50", "50.00", "0.00", "0.12"),
    ("", "", "90", "89.98", "0.02", "0.12"),
)


def _duty_cycle_pdf(rows=_DUTY_CYCLE_ROWS) -> bytes:
    return _pdf_bytes([
        (55, 45, _DUTY_CYCLE_TITLE),
        *(
            (x, 75 + 20 * index, value)
            for index, row in enumerate((_DUTY_CYCLE_HEADER, *rows))
            for x, value in zip((55, 132, 211, 287, 364, 485), row)
            if value
        ),
        (55, 225, "-" * 130),
        (55, 245, "No data hereafter"),
    ])


def _duty_cycle_html(rows=_DUTY_CYCLE_ROWS) -> str:
    def cells(values):
        return "".join(f"<td>{value}</td>" for value in values)

    body = [f"<tr>{cells(_DUTY_CYCLE_HTML_HEADER)}</tr>"]
    for units, first, second in (rows[:3], rows[3:]):
        body.extend([
            f'<tr><td rowspan="3">{first[0]}</td>{cells(units[1:])}</tr>',
            f'<tr><td rowspan="2">{first[1]}</td>{cells(first[2:])}</tr>',
            f"<tr>{cells(second[2:])}</tr>",
        ])
    return "<table>" + "".join(body) + "</table>"


def test_duty_cycle_repairs_only_the_reference_in_the_verified_channel_group():
    expected = _duty_cycle_html()
    middle = _middle(expected.replace("89.98", "80.00"))
    span = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]
    pdf = _duty_cycle_pdf()

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(pdf, middle)

    assert warnings == [] and span["html"] == expected
    assert [(r["page"], r["row"], r["column"], r["old_value"], r["new_value"]) for r in repairs] == [
        (1, 6, 3, "80.00", "89.98"),
    ]
    assert repairs[0]["source_bbox"]
    assert repair_mineru_table_cells_from_pdf_text(pdf, middle) == ([], [])


@pytest.mark.parametrize("failure,reason", [
    ("frequency", "measurement_anchors_disagree"),
    ("uncertainty", "measurement_anchors_disagree"),
    ("split_source_value", "pdf_columns_or_row_count_unconfirmed"),
    ("unit", "unit_conflict"),
    ("duplicate", "duplicate_measurement_key"),
])
def test_duty_cycle_conflicts_leave_the_entire_table_unchanged(failure, reason):
    rows = _DUTY_CYCLE_ROWS
    if failure == "duplicate":
        rows = (*rows[:-1], ("", "", "50", "89.98", "0.02", "0.12"))
    html = _duty_cycle_html(rows).replace("90.00", "80.00", 1)
    if failure == "frequency":
        prefix, _, suffix = html.rpartition("100.00")
        html = prefix + "200.00" + suffix
    if failure == "uncertainty":
        html = html.replace("<td>89.98</td><td>0.02</td><td>0.12</td>",
                            "<td>89.98</td><td>0.02</td><td>0.18</td>")
    if failure == "unit":
        prefix, _, suffix = html.rpartition("(kHz)")
        html = prefix + "(MHz)" + suffix
    if failure == "split_source_value":
        rows = (*rows[:-1], ("", "", "90", "89.98 9", "0.02", "0.12"))
    middle = _middle(html)
    span = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(_duty_cycle_pdf(rows), middle)

    assert repairs == [] and span["html"] == html
    assert [(w["warning_code"], w["reason"]) for w in warnings] == [(PULSE_SOURCE_UNCONFIRMED, reason)]


def test_source_matched_duty_cycle_cache_repairs_markdown_and_preserves_percent_units(tmp_path, monkeypatch):
    monkeypatch.setenv("DOC_VERIFICATION_REUSE_STALE_MD_SOURCE_MATCH", "1")
    monkeypatch.delenv("MINERU_KEEP_DEBUG_ARTIFACTS", raising=False)
    config = replace(AppConfig.from_env(), local_md_dir=tmp_path)
    pdf_path = tmp_path / "certificate.pdf"
    pdf_path.write_bytes(_duty_cycle_pdf())
    md_path = pdf_path.with_suffix(".md")
    expected = f"# {_DUTY_CYCLE_TITLE}\r\n\r\n{_duty_cycle_html()}\r\n\r\n# 9 Next section\r\n"
    md_path.write_bytes(expected.replace("89.98", "80.00").encode("utf-8"))
    metadata = _build_pdf_md_cache_metadata(pdf_path, lang="ch", backend="hybrid-auto-engine")
    metadata["parser_version"] = "old-version"
    _write_pdf_md_cache_metadata(md_path, metadata)

    assert pdf_to_md_first_step(pdf_path, config) == md_path
    assert md_path.read_bytes() == expected.encode("utf-8")
    rows = parse_md_to_json(str(md_path))["依据参数_中间数据"]
    fields = [row["__normalized_fields"] for row in rows]
    assert [
        (r["point_value"], r["measure_value"], r["nominal_value"], r["reference_value"], r["cert_u"])
        for r in fields
    ] == [
        ("CH1", "100.00 kHz", "50 %", "50.00 %", "0.12 %"),
        ("CH1", "100.00 kHz", "90 %", "90.00 %", "0.12 %"),
        ("CH2", "100.00 kHz", "50 %", "50.00 %", "0.12 %"),
        ("CH2", "100.00 kHz", "90 %", "89.98 %", "0.12 %"),
    ]


def test_source_matched_pulse_cache_repairs_units_and_keeps_period_sections_separate(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("DOC_VERIFICATION_REUSE_STALE_MD_SOURCE_MATCH", "1")
    monkeypatch.delenv("MINERU_KEEP_DEBUG_ARTIFACTS", raising=False)
    config = replace(AppConfig.from_env(), local_md_dir=tmp_path)
    pdf_path = tmp_path / "certificate.pdf"
    pdf_path.write_bytes(_pulse_tables_pdf())
    md_path = pdf_path.with_suffix(".md")
    middle_text = f"\r\n\r\n# {_PULSE_PERIOD_TITLE}\r\n\r\n{_PULSE_BASE_HTML}\r\n\r\n# {_PULSE_CONTINUED_TITLE}\r\n\r\n"
    prefix = f"# Original title\r\n\r\n# {_PULSE_AMPLITUDE_TITLE}\r\n\r\n"
    suffix = "\r\n\r\n# 4 Following Section\r\n\r\n" + _PULSE_BAD_PERIOD + "\r\n"
    md_path.write_bytes((prefix + _PULSE_BAD_AMPLITUDE + middle_text + _PULSE_BAD_PERIOD + suffix).encode("utf-8"))
    metadata = _build_pdf_md_cache_metadata(pdf_path, lang="ch", backend="hybrid-auto-engine")
    metadata["parser_version"] = "old-version"
    meta_path = _write_pdf_md_cache_metadata(md_path, metadata)
    original_meta = meta_path.read_bytes()

    with caplog.at_level(logging.INFO, logger="langchain_app.services.parsing"):
        assert pdf_to_md_first_step(pdf_path, config) == md_path

    updated = (prefix + _PULSE_AMPLITUDE_HTML + middle_text + _PULSE_PERIOD_HTML + suffix).encode("utf-8")
    assert md_path.read_bytes() == updated
    assert pdf_to_md_first_step(pdf_path, config) == md_path
    assert md_path.read_bytes() == updated
    assert meta_path.read_bytes() == original_meta
    log = next(record for record in caplog.records if record.msg.startswith("Repaired pulse tables"))
    repairs = log.args[1]
    assert [(r["page"], r["field"]) for r in repairs] == [(1, "unit"), (1, "reference"), (2, "reference")]
    assert all(r["source_bbox"] for r in repairs)
    data = parse_md_to_json(str(md_path))["依据参数_中间数据"]
    amplitude = [r["__normalized_fields"] for r in data if r["项目名称"] == _PULSE_AMPLITUDE_TITLE]
    assert len(amplitude) == 5
    assert [r["reference_value"] for r in amplitude if r["point_value"] == "CH2"] == ["0.998 V", "19.993 mV", "1.012 mV"]
    continued = [r["__normalized_fields"] for r in data if r["项目名称"] == _PULSE_CONTINUED_TITLE]
    assert len(continued) == 2
    assert continued[0]["reference_value"] == "10.0000009 μs"
    assert continued[0]["error_value"] == "0.0009 ns"


_FLATNESS_TITLE = "7 Amplitude Flatness (Sine Wave)"
_FLATNESS_EN = ("(Channel)", "(Frequency)", "(Amplitude)", "(Flatness)", "", "", "(k=2)")
_FLATNESS_HTML_HEADER = tuple(
    f"{zh} {en}".strip()
    for zh, en in zip(("通道", "频率", "输出幅度", "平坦度", "", "", "U"), _FLATNESS_EN)
)
_FLATNESS_BODY = (
    ("", "(kHz)", "(mVp-p)", "(dB)", "", "", "(dB)"),
    ("CH1", "1", "100", "0.00", "(Ref.)", "", ""),
    ("", "50", "100", "0.01", "", "", "0.03"),
    ("", "500", "100", "0.05", "", "", "0.14"),
    ("", "(MHz)", "(mVp-p)", "(dB)", "", "", ""),
    ("", "50", "100", "0.06", "", "", "0.15"),
    ("", "(kHz)", "(Vp-p)", "(dB)", "(dB)", "", "(dB)"),
    ("", "1", "4.0", "0.00", "(Ref.)", "---", ""),
    ("", "50", "4.0", "0.01", "±0.10", "P", "0.06"),
    ("", "500", "4.0", "0.03", "±0.10", "P", "0.16"),
)


def _flatness_html(channel: str = "CH1", shift: tuple[str, str, str] | None = None) -> str:
    rows = [_FLATNESS_HTML_HEADER, *_FLATNESS_BODY]
    rows[2] = (channel, *rows[2][1:])
    if shift:
        for i, value in enumerate(shift, start=2):
            rows[i] = (*rows[i][:-1], value)
    return "<table>" + "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows
    ) + "</table>"


def _flatness_pdf(*, reference_u: str = "") -> bytes:
    with fitz.open() as document:
        for channel, suffix in (("CH1", ""), ("CH2", " (Cont'd)")):
            rows = [_FLATNESS_EN, *_FLATNESS_BODY]
            rows[2] = (channel, *rows[2][1:-1], reference_u)
            words = [(55, 45, _FLATNESS_TITLE + suffix)]
            words.extend(
                (x, 75 + 18 * index, value)
                for index, row in enumerate(rows)
                for x, value in zip((56, 131, 201, 270, 350, 421, 493), row)
                if value
            )
            with fitz.open(stream=_pdf_bytes(words), filetype="pdf") as part:
                document.insert_pdf(part)
        return document.tobytes()


def test_flatness_repair_only_changes_verified_shifted_uncertainties():
    html = _flatness_html(shift=("0.03", "0.14", ""))
    middle = _middle(html)
    span = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]
    pdf = _flatness_pdf()

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(pdf, middle)

    assert warnings == []
    assert [(r["row"], r["old_value"], r["new_value"]) for r in repairs] == [
        (2, "0.03", ""), (3, "0.14", "0.03"), (4, "", "0.14"),
    ]
    assert repairs[0]["source_bbox"] is None and repairs[0]["source_row_bbox"]
    assert all(r["source_bbox"] for r in repairs[1:])
    assert span["html"] == _flatness_html()
    assert repair_mineru_table_cells_from_pdf_text(pdf, middle) == ([], [])


@pytest.mark.parametrize("shift,reference_u", [(("0.03", "0.15", ""), ""), (("0.03", "0.14", ""), "0.01")])
def test_flatness_repair_requires_the_exact_shift_and_a_truly_empty_source_reference(shift, reference_u):
    html = _flatness_html(shift=shift)
    middle = _middle(html)
    span = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(_flatness_pdf(reference_u=reference_u), middle)

    assert repairs == [] and span["html"] == html
    assert [(w["warning_code"], w["reason"]) for w in warnings] == [
        (FLATNESS_SOURCE_UNCONFIRMED, "uncertainty_shift_not_verified"),
    ]


def test_source_matched_flatness_cache_repairs_both_pages_and_retains_reference_markers(tmp_path, monkeypatch):
    monkeypatch.setenv("DOC_VERIFICATION_REUSE_STALE_MD_SOURCE_MATCH", "1")
    monkeypatch.delenv("MINERU_KEEP_DEBUG_ARTIFACTS", raising=False)
    config = replace(AppConfig.from_env(), local_md_dir=tmp_path)
    pdf_path = tmp_path / "certificate.pdf"
    pdf_path.write_bytes(_flatness_pdf())
    md_path = pdf_path.with_suffix(".md")
    prefix = f"# {_FLATNESS_TITLE}\r\n\r\n"
    continuation = f"\r\n\r\n# {_FLATNESS_TITLE} (Cont'd)\r\n\r\n"
    suffix = "\r\n\r\n# 8 Another Section\r\n"
    shift = ("0.03", "0.14", "")
    md_path.write_bytes((prefix + _flatness_html(shift=shift) + continuation + _flatness_html("CH2", shift) + suffix).encode("utf-8"))
    metadata = _build_pdf_md_cache_metadata(pdf_path, lang="ch", backend="hybrid-auto-engine")
    metadata["parser_version"] = "old-version"
    _write_pdf_md_cache_metadata(md_path, metadata)

    assert pdf_to_md_first_step(pdf_path, config) == md_path

    assert md_path.read_bytes() == (prefix + _flatness_html() + continuation + _flatness_html("CH2") + suffix).encode("utf-8")
    rows = parse_md_to_json(str(md_path))["依据参数_中间数据"]
    assert len(rows) == 14
    for channel in ("CH1", "CH2"):
        channel_rows = [row for row in rows if row["数据明细"]["通道 (Channel)"] == channel]
        assert [r["__normalized_fields"].get("cert_u") for r in channel_rows] == [
            None, "0.03 dB", "0.14 dB", "0.15 dB", None, "0.06 dB", "0.16 dB",
        ]
        assert [r["数据明细"].get("列5") for r in channel_rows] == [
            "(Ref.)", None, None, None, "(Ref.)", "±0.10 dB", "±0.10 dB",
        ]


_BANDWIDTH_TEST_TITLE = "4 Frequecy Bandwidth"
_BANDWIDTH_HEADERS = ("(Channel)", "(Deflection)", "(Bandwidth)", "(Limit)", "(Pass/Fail)", "(k=2)")
_BANDWIDTH_ROWS = (
    ("", "(mV/div)", "(MHz)", "(MHz)", "", "(MHz)"),
    ("CH1", "1", "189", ">= 100", "P", "2"),
    ("", "5", "192", ">= 100", "P", "2"),
    ("", "100", "198", ">= 100", "P", "2"),
    ("CH2", "1", "189", ">= 100", "P", "2"),
    ("", "5", "193", ">= 100", "P", "2"),
    ("", "100", "202", ">= 100", "P", "2"),
)
_PULSE_TIME_TEST_TITLE = "3 Continuous Pulse Width"
_PULSE_TIME_HEADERS = ("(Amplitude)", "(Nominal)", "(Measurement Value)", "(Error)", "(k=2)")
_PULSE_TIME_ROWS = (
    ("(V)", "(ns)", "(ns)", "(ns)", "(ns)"),
    ("+1", "50", "50.1", "-0.1", "2.4"),
    ("", "(ms)", "(ms)", "(ns)", "(ns)"),
    ("", "50", "50.0000018", "-1.8", "2.4"),
    ("(V)", "(ns)", "(ns)", "(ns)", "(ns)"),
    ("-1", "50", "50.1", "-0.1", "2.4"),
    ("", "(ms)", "(ms)", "(ns)", "(ns)"),
    ("", "50", "50.0000018", "-1.8", "2.4"),
)


def _grouped_measurement_pdf(title, headers, body, positions):
    return _pdf_bytes([
        (55, 45, title),
        *(
            (x, 75 + 20 * index, value)
            for index, row in enumerate((headers, *body))
            for x, value in zip(positions, row)
            if value
        ),
    ])


def _bandwidth_pdf():
    return _grouped_measurement_pdf(
        _BANDWIDTH_TEST_TITLE, _BANDWIDTH_HEADERS, _BANDWIDTH_ROWS, (55, 134, 215, 310, 385, 495),
    )


def _measurement_cells(values):
    return "".join(f"<td>{value}</td>" for value in values)


def _bandwidth_html(*, shifted):
    labels = tuple(
        f"{zh} {en}" for zh, en in zip(("通道", "偏转因数", "频带宽度", "允许误差", "结论", "U"), _BANDWIDTH_HEADERS)
    )
    rows = [
        f'<tr><td rowspan="2">{labels[0]}</td>{_measurement_cells(labels[1:])}</tr>',
        f"<tr>{_measurement_cells(_BANDWIDTH_ROWS[0][1:])}</tr>",
    ]
    boundary = 2 if shifted else 3
    group_starts = {0: ("CH1", boundary), boundary: ("CH2", 6 - boundary)}
    for index, row in enumerate(_BANDWIDTH_ROWS[1:]):
        channel, span = group_starts.get(index, ("", 0))
        first_cell = f'<td rowspan="{span}">{channel}</td>' if span else ""
        rows.append(f"<tr>{first_cell}{_measurement_cells((*row[1:3], '&gt;=100', *row[4:]))}</tr>")
    return "<table>" + "".join(rows) + "</table>"


def _pulse_time_pdf(*, source_u="2.4"):
    body = (*_PULSE_TIME_ROWS[:-1], (*_PULSE_TIME_ROWS[-1][:-1], source_u))
    return _grouped_measurement_pdf(_PULSE_TIME_TEST_TITLE, _PULSE_TIME_HEADERS, body, (56, 137, 225, 365, 495))


def _pulse_time_html(*, u):
    headers = tuple(f"{zh} {en}" for zh, en in zip(("幅度", "标称值", "测量值", "误差", "U"), _PULSE_TIME_HEADERS))
    body = (*_PULSE_TIME_ROWS[:-1], (*_PULSE_TIME_ROWS[-1][:-1], u))
    return "<table>" + "".join(f"<tr>{_measurement_cells(row)}</tr>" for row in (headers, *body)) + "</table>"


@pytest.mark.parametrize("conflict", [False, True])
def test_bandwidth_repairs_channel_boundary_only_when_measurements_align(conflict):
    html = _bandwidth_html(shifted=True)
    if conflict:
        html = html.replace("<td>202</td>", "<td>204</td>")
    middle = _middle(html)
    span = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(_bandwidth_pdf(), middle)

    if conflict:
        assert repairs == [] and span["html"] == html
        assert [(w["warning_code"], w["reason"]) for w in warnings] == [
            (BANDWIDTH_SOURCE_UNCONFIRMED, "measurement_anchors_disagree"),
        ]
    else:
        assert warnings == [] and span["html"] == _bandwidth_html(shifted=False)
        assert [(r["row"], r["old_value"], r["new_value"]) for r in repairs] == [(4, "CH2", "CH1")]
        assert repairs[0]["source_bbox"] and repairs[0]["source_row_bbox"]
        assert repair_mineru_table_cells_from_pdf_text(_bandwidth_pdf(), middle) == ([], [])


@pytest.mark.parametrize("source_u,case", [
    ("2.4", "verified_decimal"), ("2,4", "original_comma"),
    ("2.5", "different_value"), ("2.4", "wrong_amplitude"),
])
def test_pulse_time_repairs_only_a_verified_uncertainty_decimal(source_u, case):
    html = _pulse_time_html(u="2,4")
    if case == "wrong_amplitude":
        html = html.replace("<td>-1</td>", "<td>-2</td>")
    middle = _middle(html)
    span = middle["pdf_info"][0]["para_blocks"][0]["blocks"][0]["lines"][0]["spans"][0]

    repairs, warnings = repair_mineru_table_cells_from_pdf_text(_pulse_time_pdf(source_u=source_u), middle)

    if case == "verified_decimal":
        assert warnings == [] and span["html"] == _pulse_time_html(u="2.4")
        assert [(r["row"], r["column"], r["old_value"], r["new_value"]) for r in repairs] == [(8, 4, "2,4", "2.4")]
        assert repairs[0]["source_bbox"]
    else:
        assert repairs == [] and span["html"] == html
        assert [w["warning_code"] for w in warnings] == (
            [] if case == "original_comma" else [PULSE_TIME_SOURCE_UNCONFIRMED]
        )


def test_source_matched_cache_repairs_bandwidth_channels_and_pulse_time_uncertainty(tmp_path, monkeypatch):
    monkeypatch.setenv("DOC_VERIFICATION_REUSE_STALE_MD_SOURCE_MATCH", "1")
    monkeypatch.delenv("MINERU_KEEP_DEBUG_ARTIFACTS", raising=False)
    config = replace(AppConfig.from_env(), local_md_dir=tmp_path)
    pdf_path = tmp_path / "certificate.pdf"
    md_path = pdf_path.with_suffix(".md")
    with fitz.open(stream=_bandwidth_pdf(), filetype="pdf") as combined:
        with fitz.open(stream=_pulse_time_pdf(), filetype="pdf") as pulses:
            combined.insert_pdf(pulses)
        pdf_path.write_bytes(combined.tobytes())
    prefix, between = f"# {_BANDWIDTH_TEST_TITLE}\n\n", f"\n\n# {_PULSE_TIME_TEST_TITLE}\n\n"
    before = prefix + _bandwidth_html(shifted=True) + between + _pulse_time_html(u="2,4")
    expected = prefix + _bandwidth_html(shifted=False) + between + _pulse_time_html(u="2.4")
    md_path.write_bytes(before.encode("utf-8"))
    metadata = _build_pdf_md_cache_metadata(pdf_path, lang="ch", backend="hybrid-auto-engine")
    metadata["parser_version"] = "old-version"
    _write_pdf_md_cache_metadata(md_path, metadata)

    for _ in range(2):
        assert pdf_to_md_first_step(pdf_path, config) == md_path
        assert md_path.read_bytes() == expected.encode("utf-8")
    rows = parse_md_to_json(str(md_path))["依据参数_中间数据"]
    bandwidth = [row["数据明细"] for row in rows if "Frequecy Bandwidth" in row["项目名称"]]
    assert [row["通道 (Channel)"] for row in bandwidth] == ["CH1"] * 3 + ["CH2"] * 3
    pulse_time = [row["数据明细"] for row in rows if "Continuous Pulse Width" in row["项目名称"]]
    assert [row["幅度 (Amplitude)"] for row in pulse_time] == ["+1 V"] * 2 + ["-1 V"] * 2
    assert [row["U (k=2)"] for row in pulse_time] == ["2.4 ns"] * 4
