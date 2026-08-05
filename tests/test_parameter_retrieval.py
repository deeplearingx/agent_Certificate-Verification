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


def test_retrieval_keeps_authoritative_plain_frequency_label_before_raw_block_heuristics(monkeypatch):
    doc_text = (
        "仪器名称：微波频率计。校准依据：微波频率计数器检定规程 JJG 841。"
        "被测量：频率。测量范围：10 Hz～50 GHz。"
        "raw_block also mentions frequency measurement range and input sensitivity."
    )
    metadata = {
        "file_code": "JJG841",
        "standard_name": "微波频率计数器检定规程 JJG 841",
        "仪器名称": "微波频率计",
        "被测量": "频率",
        "测量范围": "10 Hz～50 GHz",
        "不确定度": "Urel=2×10⁻¹¹",
    }
    monkeypatch.setattr(retrieval, "_load_raw_records", lambda cfg: [(doc_text, metadata)])

    rows = retrieval.search_calibration_data(
        query_text="JJG 841",
        cfg=SimpleNamespace(),
        instrument_name="微波频率计",
    )

    assert len(rows) == 1
    assert rows[0]["measured"] == "频率"


def test_retrieval_recovers_parenthesized_basis_from_legacy_unknown_metadata(monkeypatch):
    matching = {
        "file_code": "未知规程",
        "standard_name": "GNSS信号转发器校准规范 JJF(电子)0029",
        "仪器名称": "GNSS信号转发器",
        "被测量": "频率",
        "测量范围": "300 MHz～3 GHz",
        "不确定度": "Urel=4×10⁻⁸",
    }
    other = {
        **matching,
        "standard_name": "其他校准规范 JJF(电子)0030",
        "被测量": "增益",
    }
    monkeypatch.setattr(
        retrieval,
        "_load_raw_records",
        lambda cfg: [("校准依据：JJF(电子)0029", matching), ("校准依据：JJF(电子)0030", other)],
    )

    rows = retrieval.search_calibration_data(
        query_text="JJF（电子）0029",
        cfg=SimpleNamespace(),
        instrument_name="GNSS信号转发器",
    )

    assert len(rows) == 1
    assert rows[0]["FILE_CODE"] == "JJF电子 0029"
    parsed = retrieval.parse_kb_entry(rows[0]["page_content"], rows[0]["metadata"])
    assert parsed["file_code"] == "JJF电子 0029"
