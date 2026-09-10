from pathlib import Path

from langchain_app.services.certificate_flat_table_repair import RecoveredPdfTextTable
from langchain_app.services import md_parser_pipeline as pipeline
from langchain_app.services.md_parser_pipeline import (
    FlatBlockArtifact,
    SystemContext,
    parse_md_to_json,
)


def _measurement_table(item: str = "") -> str:
    item_column = "<td>频点/信号(Signal)</td>" if item else ""
    item_value = f"<td>{item}</td>" if item else ""
    return (
        "<table>"
        f"<tr>{item_column}<td>标称值(Nominal)</td><td>标准值(Reference)</td>"
        "<td>误差(Error)</td><td>U(k=2)</td></tr>"
        f"<tr>{item_value}<td>(MHz)</td><td>(MHz)</td><td>(Hz)</td><td>(Hz)</td></tr>"
        f"<tr>{item_value}<td>10</td><td>10.000001</td><td>-1</td><td>0.1</td></tr>"
        "</table>"
    )


def _parse(tmp_path: Path, markdown: str) -> dict:
    md_path = tmp_path / "certificate.md"
    md_path.write_text(markdown, encoding="utf-8")
    return parse_md_to_json(str(md_path))


def test_multi_system_headings_propagate_without_changing_project_titles(tmp_path):
    result = _parse(
        tmp_path,
        "\n\n".join(
            [
                "# 2 参考频率(Reference Frequency)\n\n" + _measurement_table(),
                "# RDSS-S",
                "# 3 射频信号载波频率(RF CW Frequency)\n\n" + _measurement_table("RDSS-S"),
                "# BDS_B-B2系统",
                "# 3 射频信号载波频率(RF CW Frequency)\n\n" + _measurement_table("BDS_B-B2"),
            ]
        ),
    )

    rows = result["依据参数_中间数据"]
    rdss_rows = [row for row in rows if row.get("系统上下文", {}).get("系统标识") == "RDSS-S"]
    bds_rows = [row for row in rows if row.get("系统上下文", {}).get("系统标识") == "BDS_B-B2"]

    assert rdss_rows and bds_rows
    assert {row["项目名称"] for row in rdss_rows + bds_rows} == {
        "3 射频信号载波频率(RF CW Frequency)"
    }
    assert all(row["__parser_meta"]["system_context_expected"] for row in rdss_rows + bds_rows)
    assert all(row["__parser_meta"]["system_context_key"] for row in rdss_rows + bds_rows)

    document_meta = result["__document_parser_meta"]
    assert document_meta["system_context_schema_version"] == 1
    assert document_meta["system_context_count"] == 2
    assert document_meta["system_context_row_count"] == len(rdss_rows) + len(bds_rows)
    assert document_meta["system_context_warnings"] == []


def test_repeated_system_identifier_keeps_submodules_distinct(tmp_path):
    result = _parse(
        tmp_path,
        "\n\n".join(
            [
                "3 BDS_A-B1系统（模块1）",
                "3.1 射频信号载波频率(RF CW Frequency)\n\n" + _measurement_table(),
                "9 BDS_A-B1系统(模块7)",
                "9.1 射频信号载波频率(RF CW Frequency)\n\n" + _measurement_table(),
            ]
        ),
    )

    contexts = [row["系统上下文"] for row in result["依据参数_中间数据"]]
    assert {context["系统标识"] for context in contexts} == {"BDS_A-B1"}
    assert {context["子模块"] for context in contexts} == {"模块1", "模块7"}
    assert len(result["__document_parser_meta"]["system_context_row_counts"]) == 2


def test_certificate_without_system_boundary_keeps_legacy_row_shape(tmp_path):
    result = _parse(
        tmp_path,
        "# 3 频率测量误差(Frequency Measurement Error)\n\n" + _measurement_table(),
    )

    rows = result["依据参数_中间数据"]
    assert rows
    assert all("系统上下文" not in row for row in rows)
    assert result["__document_parser_meta"]["system_context_count"] == 0
    assert result["__document_parser_meta"]["system_context_row_count"] == 0


def test_pdf_geometry_recovery_uses_exact_flat_block_when_section_numbers_repeat(
    tmp_path,
    monkeypatch,
):
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"placeholder")
    table_data = [
        ["标称值(Nominal)", "标准值(Reference)", "误差(Error)", "U(k=2)"],
        ["(MHz)", "(MHz)", "(Hz)", "(Hz)"],
        ["10", "10.000001", "-1", "0.1"],
    ]
    contexts = [
        SystemContext("RDSS-S", "RDSS-S"),
        SystemContext("BDS_B-B2系统", "BDS_B-B2"),
    ]
    flat_artifacts = [
        FlatBlockArtifact("3 射频信号载波频率", "flat data", index, contexts[index])
        for index in range(2)
    ]
    monkeypatch.setattr(
        pipeline,
        "recover_flat_tables_from_pdf",
        lambda *_args, **_kwargs: [
            RecoveredPdfTextTable(
                project_title="3 射频信号载波频率",
                table_data=table_data,
                page=index + 1,
                source_bbox=(0.0, 0.0, 1.0, 1.0),
                raw_mark="▽",
                source_block_index=index,
            )
            for index in range(2)
        ],
    )

    rows, replaced = pipeline._recover_pdf_geometry_rows(pdf_path, flat_artifacts)

    assert replaced == {0, 1}
    assert [row["系统上下文"]["系统标识"] for row in rows] == ["RDSS-S", "BDS_B-B2"]
