"""CNAS scope precheck must not hide KB availability failures as out-of-scope."""

from langchain_app.checks.parameter.parameter import _filter_non_accredited_criteria, _resolve_cnas_scope
from langchain_app.checks.parameter.reporting.batch import _is_cnas_out_of_scope_row
from langchain_app.checks.parameter.rule_sets.cnas_scope_rules import (
    is_cnas_scope_excluded_parameter,
)
from langchain_app.retrieval.types import (
    Diagnostic,
    DiagnosticCode,
    RetrievalHit,
    RetrievalResponse,
)


def _response(code: DiagnosticCode, *basis_codes: str) -> RetrievalResponse:
    return RetrievalResponse(
        query="JJF 1471-2014",
        hits=[
            RetrievalHit(page_content="capability", metadata={"file_code": basis_code})
            for basis_code in basis_codes
        ],
        diagnostic=Diagnostic(code=code, message=code.value),
    )


def test_cnas_scope_marks_same_basis_hit_as_in_scope():
    state, note = _resolve_cnas_scope(
        _response(DiagnosticCode.OK, "JJF 1471-2014"),
        "JJF1471",
    )

    assert state == "in_scope"
    assert note == ""


def test_explicit_non_accredited_basis_is_excluded_with_edition_preserved():
    criteria = ["JJF 1471-2014", "JJF1922-2021", "JJF 1922-2024"]
    eligible, excluded = _filter_non_accredited_criteria(criteria, ["JJF 1922-2021"])
    assert eligible == ["JJF 1471-2014", "JJF 1922-2024"]
    assert excluded == ["JJF1922-2021"]


def test_cnas_scope_marks_normal_empty_result_as_out_of_scope():
    state, note = _resolve_cnas_scope(_response(DiagnosticCode.OK), "JJF1471")

    assert state == "out_of_scope"
    assert "未找到同一规程号" in note


def test_cnas_empty_collection_is_unknown_and_must_continue_to_kb_review():
    state, note = _resolve_cnas_scope(
        _response(DiagnosticCode.EMPTY_COLLECTION),
        "JJF1471",
    )

    assert state == "unknown"
    assert "EMPTY_COLLECTION" in note


def test_legacy_cached_row_triangle_mark_is_still_out_of_scope():
    """Old JSON without __cnas_scope must still honor a raw ▽ certificate mark."""
    param = {
        "项目名称": "频率测量",
        "数据明细": {"U(k=2)": "0.00006 ▽ MHz"},
        "__normalized_fields": {"cert_u": "0.00006 ▽ MHz"},
    }

    assert _is_cnas_out_of_scope_row(param) is True


def test_structured_scope_mark_is_recognized_by_common_rule():
    param = {
        "项目名称": "频率测量",
        "数据明细": {"CNAS范围标记": "▽"},
        "__cnas_scope": "out_of_scope",
    }

    assert is_cnas_scope_excluded_parameter(param) is True


def test_legacy_cached_row_down_triangle_mark_is_still_out_of_scope():
    """PDF extraction may emit the visually equivalent ``▼`` glyph."""
    param = {
        "项目名称": "输入端电压驻波比 ▼",
        "数据明细": {"U(k=2)": "0.05"},
        "__normalized_fields": {"cert_u": "0.05"},
    }

    assert _is_cnas_out_of_scope_row(param) is True
