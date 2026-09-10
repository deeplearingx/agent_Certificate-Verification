from pathlib import Path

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
