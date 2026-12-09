from types import SimpleNamespace

from langchain_app.services import cnas_date_evidence


def _record():
    return {
        "仪器名称": "*全球导航卫星系统（GNSS）信号转发器",
        "file_code": "全球导航卫星系统（GNSS）信号转发器校准规范 JJF(电子) 0029",
        "被测量": "接收通道数",
        "测量范围": "10个～100个",
        "不确定度": "U=1",
        "生效日期": "2025-11-27",
    }


def test_date_key_matches_index_format_without_relaxing_capability_fields():
    source = _record()
    indexed = {
        **source,
        "仪器名称": "关于测量仪器“*全球导航卫星系统（GNSS）信号转发器”（序号：21），其校准能力详情如下：",
        "file_code": "JJF电子0029",
    }
    assert cnas_date_evidence._key(source) == cnas_date_evidence._key(indexed)
    assert cnas_date_evidence._key(source) != cnas_date_evidence._key({**indexed, "不确定度": "U=2"})
    assert cnas_date_evidence._key(source) != cnas_date_evidence._key({**indexed, "file_code": "JJF电子0030"})


def test_date_index_discards_normalized_ambiguous_rows(monkeypatch, tmp_path):
    from langchain_app.services import cnas_parser, cnas_pdfplumber_extractor

    first = _record()
    second = {
        **first,
        "仪器名称": "关于测量仪器“*全球导航卫星系统（GNSS）信号转发器”（序号：21），其校准能力详情如下：",
        "file_code": "JJF电子0029",
        "生效日期": "2024-01-01",
    }
    monkeypatch.setattr(
        cnas_pdfplumber_extractor, "extract_cnas_rows",
        lambda _: SimpleNamespace(rows=[], quality={"errors": [], "pages_with_tables": 1, "pdf_pages": 1}),
    )
    monkeypatch.setattr(
        cnas_parser, "_build_source_records",
        lambda *args, **kwargs: ([("a", "", first), ("b", "", second)], {}),
    )
    assert cnas_date_evidence._build_index(tmp_path / "scope.pdf") == {}
