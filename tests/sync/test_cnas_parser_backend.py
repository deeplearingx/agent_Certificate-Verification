"""CNAS parser backend selection and canonical-record tests."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from langchain_app.services import cnas_parser
from langchain_app.services.cnas_pdfplumber_extractor import PdfPlumberExtractionResult


def _raw_row():
    return {
        "序号": "1",
        "测量仪器名称": "*总磷总氮水质 在线分析仪",
        "被测量": "浓 度",
        "校准规范": "总磷总氮水质在线分析仪 检定规程JJG 1094",
        "测量范围": "P: (0.1～10)mg/L",
        "扩展不确定度 (k=2)": "U =1.5%\nrel",
        "说明": "",
        "生效日期": "2024-08- 14",
        "__source_page": 7,
        "__source_table": 1,
        "__source_row": 3,
    }


def _config(backend="pdfplumber", fallback=False):
    return SimpleNamespace(
        cnas_parser_backend=backend,
        cnas_allow_mineru_fallback=fallback,
        cnas_parse_cache_enabled=False,
    )


def test_pdfplumber_backend_builds_canonical_sync_contract(monkeypatch, tmp_path):
    monkeypatch.setattr(
        cnas_parser,
        "extract_cnas_rows",
        lambda *args, **kwargs: PdfPlumberExtractionResult(
            rows=[_raw_row()],
            quality={"parser_backend": "pdfplumber", "warnings": [], "errors": []},
        ),
    )
    result = cnas_parser.parse_cnas_pdf_detailed(
        tmp_path / "scope.pdf",
        _config(),
        use_cache=False,
        persist_intermediate=False,
    )
    assert result.backend == "pdfplumber"
    assert len(result.records) == 1
    business_key, text, metadata = result.records[0]
    assert "*总磷总氮水质在线分析仪" in business_key
    assert "浓度" in business_key
    assert "Urel=1.5%" in business_key
    assert "2024-08-14" in business_key
    assert metadata["file_code"] == "JJG 1094"
    assert metadata["source_page"] == 7
    assert metadata["instrument_markers"] == "*"
    assert "不确定度: Urel=1.5%" in text


def test_auto_backend_falls_back_to_mineru(monkeypatch, tmp_path):
    def fail_pdfplumber(*args, **kwargs):
        raise RuntimeError("no text layer")

    monkeypatch.setattr(cnas_parser, "extract_cnas_rows", fail_pdfplumber)
    monkeypatch.setattr(
        cnas_parser,
        "_parse_rows_with_mineru",
        lambda *args, **kwargs: (
            [_raw_row()],
            {"parser_backend": "mineru", "warnings": [], "errors": []},
        ),
    )
    result = cnas_parser.parse_cnas_pdf_detailed(
        tmp_path / "scan.pdf",
        _config(backend="auto", fallback=True),
        use_cache=False,
        persist_intermediate=False,
    )
    assert result.backend == "mineru"
    assert result.fallback_reason == "no text layer"
    assert len(result.records) == 1


def test_forced_pdfplumber_does_not_silently_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(
        cnas_parser,
        "extract_cnas_rows",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("bad table")),
    )
    with pytest.raises(RuntimeError, match="pdfplumber CNAS 解析失败"):
        cnas_parser.parse_cnas_pdf_detailed(
            tmp_path / "scope.pdf",
            _config(backend="pdfplumber", fallback=True),
            use_cache=False,
            persist_intermediate=False,
        )
