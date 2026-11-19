from pathlib import Path

import fitz
import pytest

from langchain_app.checks.parameter.parsing.param_fields import _extract_param_point_value
from langchain_app.checks.parameter.reporting.batch import (
    _resolve_document_parameter_review_reason,
    collect_certificate_params,
)
from langchain_app.services.certificate_flat_table_repair import _match_flat_title
from langchain_app.services.md_parser_pipeline import parse_md_to_json, split_md_to_blocks


RDSS_FLAT_TABLES = """
# 2 参考频率(Reference Frequency)

项目 标称值 标准值 误差 U

（Item） (Nominal) (Reference) (Error) (k=2)

(MHz) (MHz) (Hz) (Hz)

Accuracy 10 9.99999965 0.35 0.02

# RDSS-S

# 3 射频信号载波频率(RF CW Frequency)

频点/信号 标称值 标准值 误差 U

（Signal） (Nominal) (Reference) (Error) (k=2)

(MHz) (MHz) (Hz) (Hz)

RDSS-S 2491.75 2491.7499134 86.6 4.5

# 4 功率控制(Power Control)

# 4.1 功率分辨力（Power Resolution）

频点/信号 标称值 标准值 误差 U

（Signal） (Nominal) (Reference) (Error) (k=2)

(dB) (dB) (dB) (dB)

RDSS-S 0.1 0.09 0.01 0.08

# 4.2 功率准确度(Power Accuracy)

频点/信号 标准值

（Signal） (Reference) (k=2)

(dBm) (dB)

RDSS-S max. 8.21 0.20

min. -29.11 0.20

# 4.3 功率动态范围(Power Dynamic Range)

标准值 允许误差 结论 U

(Reference) (Limit) (Pass/Fail) (k=2)

(dB) (dB) (dB)

81 ≥60 P 2
"""


def test_numeric_limit_result_row_stays_in_its_measurement_block():
    blocks = split_md_to_blocks(
        "# 4.3 功率动态范围(Power Dynamic Range)\n\n"
        "标准值 允许误差 结论 U\n\n"
        "(dB) (dB) (dB)\n\n"
        "81 ≥60 P 2\n"
    )

    assert len(blocks) == 1
    assert "81 ≥60 P 2" in blocks[0][1]


def test_multirow_bilingual_flat_tables_are_recovered_with_system_context(tmp_path: Path):
    md_path = tmp_path / "rdss.md"
    md_path.write_text(RDSS_FLAT_TABLES, encoding="utf-8")

    result = parse_md_to_json(str(md_path))
    rows = result["依据参数_中间数据"]
    rdss_rows = [
        row
        for row in rows
        if row.get("系统上下文", {}).get("系统标识") == "RDSS-S"
    ]
    target_rows = [
        row
        for row in rdss_rows
        if row["项目名称"].startswith(("3 ", "4.1", "4.2", "4.3"))
    ]

    assert [row["项目名称"].split()[0] for row in target_rows] == [
        "3",
        "4.1",
        "4.2",
        "4.2",
        "4.3",
    ]
    assert all(row["__parser_meta"]["parse_source"] == "flat_text_table" for row in target_rows)
    assert all(row["__parser_meta"]["flat_table_reconstructed"] is True for row in target_rows)

    carrier = target_rows[0]["数据明细"]
    assert carrier["点位 (频点/信号)"] == "RDSS-S"
    assert carrier["标称值"] == "2491.75 MHz"
    assert carrier["标准值"] == "2491.7499134 MHz"
    assert carrier["误差"] == "86.6 Hz"
    assert carrier["U (k=2)"] == "4.5 Hz"

    power_accuracy = [row["数据明细"] for row in target_rows if row["项目名称"].startswith("4.2")]
    assert [detail["点位 (频点/信号)"] for detail in power_accuracy] == ["RDSS-S", "RDSS-S"]
    assert [detail["列2"] for detail in power_accuracy] == ["max.", "min."]
    assert [detail["标准值"] for detail in power_accuracy] == ["8.21 dBm", "-29.11 dBm"]
    assert [detail["U (k=2)"] for detail in power_accuracy] == ["0.20 dB", "0.20 dB"]

    dynamic_range = target_rows[-1]["数据明细"]
    assert dynamic_range == {
        "标准值": "81 dB",
        "允许误差": "≥60 dB",
        "结论": "P",
        "U (k=2)": "2 dB",
    }


def test_ascii_x_is_only_normalized_inside_numeric_scientific_notation(tmp_path: Path):
    md_path = tmp_path / "max.md"
    md_path.write_text(RDSS_FLAT_TABLES, encoding="utf-8")

    rows = parse_md_to_json(str(md_path))["依据参数_中间数据"]
    max_row = next(
        row
        for row in rows
        if row["项目名称"].startswith("4.2") and row["数据明细"].get("列2") == "max."
    )

    assert max_row["数据明细"]["列2"] == "max."


def test_pdf_geometry_title_matching_advances_across_repeated_system_sections():
    flat_content = "标称值 标准值 误差 U\n(Nominal) (Reference) (Error) (k=2)\n10 10 0 1"
    blocks = [
        ("3 射频信号载波频率(RF CW Frequency)", flat_content),
        ("3 射频信号载波频率(RF CW Frequency)", flat_content),
    ]

    first = _match_flat_title("3 射频信号载波频率(RF CW Frequency)", blocks)
    second = _match_flat_title(
        "3 射频信号载波频率(RF CW Frequency)",
        blocks,
        minimum_source_index=1,
    )

    assert first is not None and first[0] == 0
    assert second is not None and second[0] == 1


def _geometric_pdf(path: Path, title: str, columns: list[int], lines: list[list[str]]) -> None:
    with fitz.open() as document:
        page = document.new_page(width=595, height=842)
        page.insert_text((56, 160), title, fontsize=10)
        for index, line in enumerate(lines):
            for x, value in zip(columns, line, strict=True):
                if not value:
                    continue
                font = "china-s" if any("\u4e00" <= char <= "\u9fff" for char in value) else "helv"
                width = fitz.get_text_length(value, fontname=font, fontsize=10)
                page.insert_text((x - width / 2, 180 + index * 18), value, fontname=font, fontsize=10)
        document.save(path)


@pytest.mark.parametrize("second_markdown_row,verified", [("2 2.1 0.4", True), ("2 9.9 0.4", False)])
def test_pdf_geometry_recovers_port_table_only_when_visible_rows_agree(tmp_path, second_markdown_row, verified):
    title = "3 Rise Time"
    pdf = tmp_path / "ports.pdf"
    _geometric_pdf(pdf, title, [128, 240, 520], [
        ["端口", "测量值", "U"],
        ["(Port)", "(Value of measurement)", "(k=2)"],
        ["(/)", "(ns)", "(ns)"],
        ["1", "2.1", "0.4"],
        ["2", "2.1", "0.4"],
    ])
    markdown = tmp_path / "ports.md"
    markdown.write_text(
        f"# {title}\n\n端口 测量值 U\n\n(Port) (Value of measurement) (k=2)\n\n"
        f"(/) (ns) (ns)\n\n2.1 0.4\n\n{second_markdown_row}\n",
        encoding="utf-8",
    )

    result = parse_md_to_json(str(markdown), source_pdf_path=pdf)

    rows = result["依据参数_中间数据"]
    params = collect_certificate_params(result)
    assert len(rows) == 2
    if verified:
        assert all(row["__parser_meta"]["parse_source"] == "pdf_text_geometry_table" for row in rows)
        assert rows[0]["数据明细"] == {
            "端口 (Port) (/)": "1", "测量值 (Value of measurement) (ns)": "2.1 ns", "U (k=2) (ns)": "0.4 ns",
        }
        assert [_extract_param_point_value(param) for param in params] == ["1", "2"]
        assert _resolve_document_parameter_review_reason(result, params) == ""
    else:
        assert all(row["__parser_meta"]["parse_source"] == "flat_text_table" for row in rows)
        assert "flat_text_table" in _resolve_document_parameter_review_reason(result, params)


def test_pdf_geometry_recovers_bulk_reference_rows_and_source_units(tmp_path):
    title = "3.1 RF CW Frequency"
    pdf = tmp_path / "reference.pdf"
    _geometric_pdf(pdf, title, [126, 245, 365, 520], [
        ["标称值", "标准值", "误差", "U"],
        ["(Nominal)", "(Reference)", "(Error)", "(k=2)"],
        ["(MHz)", "(MHz)", "(Hz)", "(Hz)"],
        ["1561.098", "1561.09805423", "-54.23", "4.5"],
    ])
    markdown = tmp_path / "reference.md"
    markdown.write_text(
        f"# BDS_A-B1系统（模块1）\n\n# {title}\n\n标称值 标准值 误差 U\n\n"
        "(Nominal) (Reference) (Error) (k=2)\n\n(MHz) (MHz) (Hz) (Hz)\n\n1561.098 1561.09805423 -54.23 4.5\n",
        encoding="utf-8",
    )

    result = parse_md_to_json(str(markdown), source_pdf_path=pdf)

    row, = result["依据参数_中间数据"]
    assert row["__parser_meta"]["parse_source"] == "pdf_text_geometry_table"
    assert row["系统上下文"]["系统标识"] == "BDS_A-B1"
    assert row["数据明细"] == {
        "标称值 (Nominal) (MHz)": "1561.098 MHz", "标准值 (Reference) (MHz)": "1561.09805423 MHz",
        "误差 (Error) (Hz)": "-54.23 Hz", "U (k=2) (Hz)": "4.5 Hz",
    }


def test_pdf_geometry_recovers_unlabeled_max_min_with_signal_group(tmp_path):
    title = "4.2 Power Accuracy"
    pdf = tmp_path / "power.pdf"
    _geometric_pdf(pdf, title, [100, 179, 260, 520], [
        ["频点/信号", "", "标准值", "U"],
        ["(Signal)", "", "(Reference)", "(k=2)"],
        ["", "", "(dBm)", "(dB)"],
        ["RDSS-S", "max.", "8.21", "0.20"],
        ["", "min.", "-29.11", "0.20"],
    ])
    markdown = tmp_path / "power.md"
    markdown.write_text(
        f"# RDSS-S系统\n\n# {title}\n\n频点/信号 标准值\n\n(Signal) (Reference) (k=2)\n\n"
        "(dBm) (dB)\n\nRDSS-S max. 8.21 0.20\n\nmin. -29.11 0.20\n",
        encoding="utf-8",
    )

    result = parse_md_to_json(str(markdown), source_pdf_path=pdf)

    rows = result["依据参数_中间数据"]
    assert all(row["__parser_meta"]["parse_source"] == "pdf_text_geometry_table" for row in rows)
    assert all(row["系统上下文"]["系统标识"] == "RDSS-S" for row in rows)
    assert [_extract_param_point_value(param) for param in collect_certificate_params(result)] == ["RDSS-S", "RDSS-S"]
    details = [row["数据明细"] for row in rows]
    assert [row["列2"] for row in details] == ["max.", "min."]
    assert [row["标准值 (Reference) (dBm)"] for row in details] == ["8.21 dBm", "-29.11 dBm"]
    assert [row["U (k=2) (dB)"] for row in details] == ["0.20 dB", "0.20 dB"]


@pytest.mark.parametrize("first_reference,expected_page", [("10.01", 2), ("10.02", None)])
def test_pdf_geometry_distinguishes_repeated_source_titles_by_visible_values(tmp_path, first_reference, expected_page):
    title = "3.1 RF CW Frequency"
    columns = [126, 245, 365, 520]
    headers = [
        ["标称值", "标准值", "误差", "U"],
        ["(Nominal)", "(Reference)", "(Error)", "(k=2)"],
        ["(MHz)", "(MHz)", "(Hz)", "(Hz)"],
    ]
    first = tmp_path / "first.pdf"
    second = tmp_path / "second.pdf"
    _geometric_pdf(first, title, columns, [*headers, ["10", first_reference, "-2", "0.1"]])
    _geometric_pdf(second, title, columns, [*headers, ["10", "10.02", "-2", "0.1"]])
    pdf = tmp_path / "systems.pdf"
    with fitz.open(first) as document, fitz.open(second) as appendix:
        document.insert_pdf(appendix)
        document.save(pdf)
    markdown = tmp_path / "systems.md"
    markdown.write_text(
        f"# BDS_A-B1系统（模块1）\n\n# {title}\n\n标称值 标准值 误差 U\n\n"
        "(Nominal) (Reference) (Error) (k=2)\n\n(MHz) (MHz) (Hz) (Hz)\n\n10 10.02 -2 0.1\n",
        encoding="utf-8",
    )

    parsed = parse_md_to_json(str(markdown), source_pdf_path=pdf)

    row, = parsed["依据参数_中间数据"]
    if expected_page:
        assert row["__parser_meta"]["parse_source"] == "pdf_text_geometry_table"
        assert row["__parser_meta"]["source_page"] == expected_page
    else:
        assert row["__parser_meta"]["parse_source"] == "flat_text_table"
