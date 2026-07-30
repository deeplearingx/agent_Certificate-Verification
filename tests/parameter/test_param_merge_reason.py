from langchain_app.checks.parameter import parameter as parameter_module
from langchain_app.checks.parameter.reporting import batch as batch_module


def _make_row(*, basis_code: str, status: str, reason: str) -> parameter_module.ParamCheckRow:
    raw_row = {
        "点位": "N/A",
        "测量点": "示例参数",
        "测试条件": "N/A",
        "KB编号": "无",
        "KB条目": "N/A",
        "证书匹配项": "N/A",
        "范围": "N/A",
        "证书误差": "N/A",
        "允许误差": "N/A",
        "证书U": "N/A",
        "KB_U": "N/A",
        "判定": status,
        "说明": reason,
    }
    return parameter_module.ParamCheckRow(
        basis_code=basis_code,
        batch_label="示例参数",
        batch_index=1,
        row_index=1,
        cert_index=1,
        param_name="示例参数",
        point_key="示例参数|N/A|N/A",
        match_value="N/A",
        point_value="N/A",
        status=status,
        reason=reason,
        kb_code="无",
        kb_item="N/A",
        range_text="N/A",
        cert_error="N/A",
        limit_text="N/A",
        cert_u="N/A",
        kb_u="N/A",
        raw_row=raw_row,
    )


def test_summarize_structured_rows_splits_review_categories():
    rows = [
        _make_row(basis_code="JJF 1471-2014", status="REVIEW", reason="`待人工核验` same basis missing kb subtype: iq_offset"),
        _make_row(basis_code="JJF 1931-2021", status="REVIEW", reason="`待人工核验` missing required fields: error_value"),
        _make_row(basis_code="JJF 9999-2024", status="REVIEW", reason="`待人工核验` unknown semantic"),
    ]

    summary = parameter_module._summarize_structured_rows(rows)

    assert summary["review"] == 3
    assert summary["kb_missing_review"] == 1
    assert summary["field_gap_review"] == 1
    assert summary["semantic_review"] == 1
    assert summary["other_review"] == 0


def test_build_merged_reason_reports_review_categories():
    rows = [
        _make_row(basis_code="JJF 1471-2014", status="REVIEW", reason="`待人工核验` same basis missing kb subtype: power_dynamic_range"),
        _make_row(basis_code="JJF 1931-2021", status="REVIEW", reason="`待人工核验` missing required fields: error_value"),
    ]

    merged_reason = batch_module._build_merged_reason(
        rows,
        final_status="REVIEW",
        final_rationale="没有 PASS，但存在 REVIEW，因此最终按 REVIEW 归并",
    )

    assert "`REVIEW分类`" in merged_reason
    assert "KB覆盖缺口:1" in merged_reason
    assert "源字段缺口:1" in merged_reason
    assert "`REVIEW原因`" in merged_reason
    assert "同规程下没有可直接匹配的KB条目，需人工核验" in merged_reason


def test_single_basis_pass_reason_keeps_all_three_comparison_details():
    detail = (
        "范围比较PASS（证书测量点: 120 MHz；KB范围: [0.1 Hz, 3 GHz]）；"
        "误差比较PASS（证书error_value: 0.12 kHz；证书允许误差: 0.24 kHz）；"
        "不确定度比较PASS（证书cert_u: 0.04 kHz；KB_U: 0.01104 kHz）"
    )
    merged_reason = batch_module._build_merged_reason(
        [_make_row(basis_code="JJG 840-2015", status="PASS", reason=detail)],
        final_status="PASS",
        final_rationale="至少一个依据判定为 PASS，因此最终按 PASS 归并",
    )

    assert "`最终结论` JJG 840-2015:PASS" in merged_reason
    assert "`三项比较`" in merged_reason
    assert "范围比较PASS" in merged_reason
    assert "误差比较PASS" in merged_reason
    assert "不确定度比较PASS" in merged_reason
    assert "`归并结论`" not in merged_reason


def test_multi_basis_pass_reason_includes_pass_basis_comparison_details():
    rows = [
        _make_row(
            basis_code="JJG 840-2015",
            status="PASS",
            reason="范围比较PASS；误差比较PASS；不确定度比较PASS",
        ),
        _make_row(
            basis_code="JJF 9999-2025",
            status="REVIEW",
            reason="证书允许误差缺失",
        ),
    ]

    merged_reason = batch_module._build_merged_reason(
        rows,
        final_status="PASS",
        final_rationale="至少一个依据判定为 PASS，因此最终按 PASS 归并",
    )

    assert "`归并结论`" in merged_reason
    assert "`PASS比较明细`" in merged_reason
    assert "JJG 840-2015:范围比较PASS；误差比较PASS；不确定度比较PASS" in merged_reason
