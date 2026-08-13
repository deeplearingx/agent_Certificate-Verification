from __future__ import annotations

import fitz

from langchain_app.services.mineru_table_cell_repair import (
    repair_mineru_table_cells_from_pdf_text,
)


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
