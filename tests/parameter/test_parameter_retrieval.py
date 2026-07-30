from types import SimpleNamespace

from langchain_app.checks.parameter.knowledge import retrieval


def test_search_calibration_data_backfills_chinese_metadata_fields(monkeypatch):
    doc_text = (
        "仪器名称：石英晶体频率标准。"
        "校准依据：石英晶体频率标准校准规范 JJF 2090。"
        "规程代号：JJF2090。"
        "被测量：频率。"
        "测量范围：相对频率偏差：±(1×10⁻⁸～1×10⁻¹⁰)。"
        "不确定度：Urel=1.6×10⁻¹²。"
    )
    metadata = {
        "file_code": "JJF2090",
        "standard_name": "石英晶体频率标准校准规范 JJF 2090",
        "仪器名称": "石英晶体频率标准",
        "校准依据": "石英晶体频率标准校准规范 JJF 2090",
        "被测量": "频率",
        "测量范围": "相对频率偏差：±(1×10⁻⁸～1×10⁻¹⁰)",
        "不确定度": "Urel=1.6×10⁻¹²",
    }

    monkeypatch.setattr(retrieval, "_load_raw_records", lambda cfg: [(doc_text, metadata)])

    cfg = SimpleNamespace()
    rows = retrieval.search_calibration_data(
        query_text="JJF 2090 频率 相对频率偏差",
        cfg=cfg,
        instrument_name="石英晶体频率标准",
        topk=5,
    )

    assert len(rows) == 1
    row = rows[0]
    assert row["measured"] == "频率"
    assert row["measure_range_text"] == "相对频率偏差：±(1×10⁻⁸～1×10⁻¹⁰)"
    assert row["u_text"] == "Urel=1.6×10⁻¹²"
    assert row["FILE_CODE"] == "JJF2090"
    assert row["校准依据"] == "石英晶体频率标准校准规范 JJF 2090"


def test_filter_exact_basis_entries_matches_nested_metadata_and_ignores_year():
    items = [
        {
            "page_content": "函数发生器校准能力",
            "metadata": {
                "file_code": "JJG840",
                "校准依据": "函数发生器检定规程 JJG 840",
            },
        },
        {
            "page_content": "示波器校准能力",
            "metadata": {
                "file_code": "JJF1057",
                "校准依据": "数字存储示波器校准规范 JJF 1057",
            },
        },
    ]

    matched = retrieval.filter_exact_basis_entries(items, "JJG 840-2015")

    assert matched == [items[0]]


def test_filter_exact_basis_entries_does_not_accept_semantically_similar_standard():
    items = [
        {
            "page_content": "函数信号发生器的幅度和频率能力",
            "metadata": {
                "file_code": "JJF1057",
                "校准依据": "数字存储示波器校准规范 JJF 1057",
            },
        }
    ]

    assert retrieval.filter_exact_basis_entries(items, "JJG 840-2015") == []


def test_ensure_uncertainty_preserves_explicit_relative_expression():
    result = retrieval.ensure_uncertainty(
        "Urel=0.1%",
        "扩展不确定度(k=2)为“Urel=0.1%”。",
    )

    assert result["type"] == "Urel"
    assert result["value"] == "0.1%"
    assert result["value_display"] == "Urel=0.1%"


def test_ensure_uncertainty_recovers_urel_prefix_from_document():
    result = retrieval.ensure_uncertainty(
        {"value_display": "0.1%", "value": "0.1%"},
        "扩展不确定度(k=2)为“Urel=0.1%”。",
    )

    assert result["type"] == "Urel"
    assert result["value"] == "0.1%"
    assert result["value_display"] == "Urel=0.1%"


def test_ensure_uncertainty_preserves_explicit_absolute_percent_expression():
    result = retrieval.ensure_uncertainty(
        "U=0.5%",
        "扩展不确定度(k=2)为“U=0.5%”。",
    )

    assert result["type"] == "U"
    assert result["value"] == "0.5%"
    assert result["value_display"] == "U=0.5%"
