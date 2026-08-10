from __future__ import annotations

from langchain_app.services.certificate_cover_meta import (
    CoverTextSpan,
    extract_cover_meta_from_spans,
)
from langchain_app.services.md_parser_pipeline import (
    MetaFallbackDecision,
    _apply_cover_meta,
    _apply_llm_meta_repair,
    extract_meta_from_text,
)


def _span(text: str, x0: float, y0: float, x1: float, y1: float = 112.0) -> CoverTextSpan:
    return CoverTextSpan(text=text, bbox=(x0, y0, x1, y1))


def test_cover_geometry_splits_two_fields_on_the_same_row() -> None:
    spans = [
        _span("接收日期：", 50.0, 100.0, 110.0),
        _span("2025-07-02", 130.0, 98.0, 190.0, 110.0),
        _span("校准日期：", 260.0, 100.0, 320.0),
        _span("2025-07-10", 350.0, 98.0, 410.0, 110.0),
    ]

    result = extract_cover_meta_from_spans(spans, page_width=500.0)

    assert result.values["接收日期"] == "2025-07-02"
    assert result.values["校准日期"] == "2025-07-10"


def test_cover_geometry_accepts_brand_and_explicit_slash_manufacturer() -> None:
    brand_result = extract_cover_meta_from_spans(
        [
            _span("制造商：", 50.0, 100.0, 105.0),
            _span("KERETE", 200.0, 98.0, 250.0, 110.0),
        ],
        page_width=500.0,
    )
    slash_result = extract_cover_meta_from_spans(
        [
            _span("制造商：", 50.0, 100.0, 105.0),
            _span("/", 200.0, 98.0, 205.0, 110.0),
        ],
        page_width=500.0,
    )

    assert brand_result.values["制造商"] == "KERETE"
    assert slash_result.values["制造商"] == "/"


def test_stamp_label_bounds_the_approver_value() -> None:
    spans = [
        _span("签发：", 50.0, 100.0, 90.0),
        _span("刘君荣", 150.0, 98.0, 185.0, 110.0),
        _span("印章：", 260.0, 100.0, 300.0),
    ]

    result = extract_cover_meta_from_spans(spans, page_width=500.0)

    assert result.values["签发人"] == "刘君荣"
    assert "_boundary_stamp" not in result.values


def test_pending_device_fields_do_not_consume_conclusion_text() -> None:
    text = "\n".join(
        [
            "仪器名称：",
            "Description",
            "型号规格：",
            "Model/Type",
            "制造商：",
            "Manufacturer",
            "机身号：",
            "Serial No.",
            "管理号：",
            "Asset No.",
            "结论：",
            "Conclusion",
            "按校准结果使用(Calibrated)",
            "校准:",
        ]
    )

    meta = extract_meta_from_text(text)

    assert meta.get("仪器名称", "") == ""
    assert meta.get("型号规格", "") == ""


def test_cover_meta_overrides_conflict_and_records_source() -> None:
    cover_meta = {
        "backend": "pymupdf_text_geometry",
        "parser_version": 1,
        "fields": {
            "仪器名称": {
                "value": "采集回放仪",
                "label": "仪器名称",
                "page": 1,
                "bbox": [100.0, 200.0, 180.0, 215.0],
                "parse_source": "pymupdf_text_geometry",
                "confidence": 0.99,
            }
        },
        "warnings": [],
    }

    merged, debug, protected = _apply_cover_meta(
        {"仪器名称": "校准结果使用(Calibrated)"},
        cover_meta,
    )

    assert merged["仪器名称"] == "采集回放仪"
    assert protected == {"仪器名称"}
    assert debug["cover_meta_conflicts"]["仪器名称"] == {
        "markdown": "校准结果使用(Calibrated)",
        "pdf_text": "采集回放仪",
    }


def test_plain_english_brand_is_valid_without_company_suffix() -> None:
    meta = extract_meta_from_text("制造商： KERETE\n校准:")

    assert meta["制造商"] == "KERETE"


def test_llm_repair_cannot_overwrite_protected_cover_field() -> None:
    repaired, debug = _apply_llm_meta_repair(
        "仪器名称： 错误候选\n校准:",
        {"仪器名称": "采集回放仪"},
        MetaFallbackDecision(
            action="suggest",
            field_slots={"仪器名称": 1},
            confidence=0.9,
            reason="test",
        ),
        protected_fields={"仪器名称"},
    )

    assert repaired["仪器名称"] == "采集回放仪"
    assert debug == {}
