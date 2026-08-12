"""Unit tests for dynamic CNAS header/column mapping."""

from langchain_app.services.cnas_pdfplumber_extractor import detect_header_mapping


def test_six_columns_without_optional_sequence_and_note():
    rows = [
        ["仪器名称", "被测量", "校准依据", "范围", "CMC", "有效日期"],
        ["示波器", "频率", "JJG 1", "1 Hz～1 GHz", "U=1 Hz", "2025-01-01"],
    ]
    mapping, header_rows, _ = detect_header_mapping(rows)
    assert header_rows == 1
    assert mapping == {
        0: "测量仪器名称",
        1: "被测量",
        2: "校准规范",
        3: "测量范围",
        4: "扩展不确定度 (k=2)",
        5: "生效日期",
    }


def test_nine_columns_preserve_unknown_column_for_later_extraction():
    rows = [
        [
            "序号",
            "专业领域",
            "测量仪器名称",
            "被测量",
            "校准规范",
            "测量范围",
            "扩展不确定度(k=2)",
            "说明",
            "生效日期",
        ],
        ["1", "无线电", "信号发生器", "频率", "JJF 1", "1~2", "U=1", "", "2025-01-01"],
    ]
    mapping, header_rows, raw_headers = detect_header_mapping(rows)
    assert header_rows == 1
    assert 1 not in mapping
    assert raw_headers[1] == "专业领域"
    assert mapping[8] == "生效日期"


def test_two_row_header_is_combined_semantically():
    rows = [
        ["序号", "测量仪器名称", "被测量", "校准规范", "测量范围", "扩展不确定度", "生效日期"],
        ["", "", "", "", "", "(k=2)", ""],
        ["1", "频率计", "频率", "JJG 1", "1~2 Hz", "U=1 Hz", "2025-01-01"],
    ]
    mapping, header_rows, raw_headers = detect_header_mapping(rows)
    assert header_rows == 2
    assert mapping[5] == "扩展不确定度 (k=2)"
    assert "(k=2)" in raw_headers[5]


def test_unrelated_table_is_rejected():
    rows = [["姓名", "部门", "电话"], ["张三", "实验室", "123"]]
    mapping, header_rows, raw_headers = detect_header_mapping(rows)
    assert mapping == {}
    assert header_rows == 0
    assert raw_headers == {}
