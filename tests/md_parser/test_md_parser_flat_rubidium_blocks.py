from pathlib import Path

import pytest

from md_parser_no_llm import parse_md_to_json


def _required_local_sample(path: str) -> Path:
    sample = Path(path)
    if not sample.is_file():
        pytest.skip(f"local integration sample is not available: {sample}")
    return sample


def test_parse_md_to_json_recovers_flattened_rubidium_reference_sections():
    result = parse_md_to_json(
        str(_required_local_sample("local_md/2GB25006390-0009.md")),
        source_pdf_path=Path("local_pdf/2GB25006390-0009.pdf"),
    )
    rows = result["依据参数_中间数据"]
    document_meta = result["__document_parser_meta"]

    assert rows
    assert document_meta["has_nonstandard_parameter_layout"] is False
    assert document_meta["parameter_verification_policy"] == "standard_auto_check"
    assert document_meta["nonstandard_parameter_parse_sources"] == []

    warmup_rows = [row for row in rows if row["测量值"] == "2.2 开机特性"]
    stability_rows = [row for row in rows if row["测量值"] == "3 短期频率稳定度"]
    relative_rows = [row for row in rows if row["测量值"] == "4 相对频率偏差(Relative Frequency Deviation)"]

    lock_rows = [row for row in rows if row["测量值"].startswith("2.1 开机锁定时间")]
    output_rows = [row for row in rows if row["测量值"].startswith("5 输出频率信号特性")]

    assert len(lock_rows) == 1
    assert lock_rows[0]["数据明细"]["开机锁定时间 (time) (min)"] == "5.0 min"
    assert lock_rows[0]["数据明细"]["允许范围 (Limit) (min)"] == "≤6 min"
    assert "CNAS范围标记" not in lock_rows[0]["数据明细"]
    assert lock_rows[0]["__cnas_scope"] == "out_of_scope"

    assert len(warmup_rows) == 3
    assert warmup_rows[0]["数据明细"]["开机时间 (Time) (h)"] == "1 h"
    assert warmup_rows[0]["数据明细"]["标称值 (Nominal) (MHz)"] == "10 MHz"
    assert warmup_rows[0]["数据明细"]["误差 (Error)"] == "5.0×10^-11"

    assert len(stability_rows) == 2
    assert stability_rows[0]["数据明细"]["短期频率稳定度"] == "σ(1s)"
    assert stability_rows[0]["数据明细"]["短期频率稳定度 [2]"] == "1.9×10^-11"
    assert stability_rows[1]["数据明细"]["允许范围 (Limit)"] == "≤1.0×10^-11"

    assert len(relative_rows) == 1
    assert relative_rows[0]["数据明细"]["输出频率 (Frequency) (MHz)"] == "10 MHz"
    assert relative_rows[0]["数据明细"]["相对频率偏差 (Relative Frequency Deviation)"] == "5.0×10^-11"
    assert relative_rows[0]["数据明细"]["U (k=2)"] == "3.0×10^-12"

    assert [row["数据明细"]["输出端口 (Port)"] for row in output_rows] == [
        "10MHz(Ⅰ)",
        "10MHz(Ⅱ)",
        "5MHz",
    ]
    assert all("CNAS范围标记" not in row["数据明细"] for row in output_rows)
    assert all(row["__cnas_scope"] == "out_of_scope" for row in output_rows)
    assert all(row["__parser_meta"]["parse_source"] == "pdf_text_geometry_table" for row in output_rows)

    forbidden_generated_headers = {"点位", "开机特性", "取样时间 (Gate Time)"}
    for row in lock_rows + warmup_rows + stability_rows + output_rows:
        assert forbidden_generated_headers.isdisjoint(row["数据明细"])


def test_parse_md_to_json_marks_standard_html_table_layout_as_auto_check():
    result = parse_md_to_json(str(_required_local_sample("local_md/2GB25026824-0010.md")))
    document_meta = result["__document_parser_meta"]

    assert document_meta["has_nonstandard_parameter_layout"] is False
    assert document_meta["parameter_verification_policy"] == "standard_auto_check"
    assert document_meta["nonstandard_parameter_parse_sources"] == []


def test_parse_rubidium_certificate_excludes_uncertainty_evaluation_standard_from_basis():
    result = parse_md_to_json(str(_required_local_sample("local_md/2GB25001221-0002.md")))
    properties = result["properties"]["证书列表"]["items"]["properties"]

    assert properties["校准依据"] == ["JJF 1957-2021"]
