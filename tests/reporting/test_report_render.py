"""report_render 报告渲染/摘要层抽取后的行为/烟雾测试。"""

from langchain_app.checks.parameter.reporting.report_render import (
    _escape_markdown_table_cell,
    _format_explanation_block,
    _format_reason_summary,
    _simplify_review_reason_text,
    _extract_comparison_from_reason,
    _format_scalar_or_interval,
    _summarize_range_check,
    _summarize_error_check,
    _summarize_uncertainty_check,
    _summarize_check_result,
    _summarize_source_anomaly,
    _summarize_semantic_ambiguity,
    _resolve_match_display_value,
    _build_table_row_dict,
    _normalize_review_reason_text,
    _classify_review_reason,
    _render_summary_lines,
    _render_basis_preview_section,
)

SUMMARY = {
    "pass": 3, "fail": 1, "review": 2, "error": 0, "total": 6,
    "kb_missing_review": 1, "field_gap_review": 0, "semantic_review": 1,
    "other_review": 0, "real_fail": 1,
}


def test_escape_markdown_table_cell():
    assert _escape_markdown_table_cell("a|b") == "a\\|b"
    assert _escape_markdown_table_cell("") == ""
    assert _escape_markdown_table_cell("l1\nl2") == "l1<br>l2"


def test_resolve_match_display_value():
    assert _resolve_match_display_value(None, "10 MHz", "") == "10 MHz"
    assert _resolve_match_display_value(None, "", "5 dBm") == "5 dBm"


def test_render_summary_lines():
    lines = _render_summary_lines(SUMMARY, total_expected=8)
    text = "\n".join(lines)
    assert "**通过(PASS)**: 3" in text
    assert "**失败(FAIL)**: 1" in text
    assert "未完成" in text  # total_expected(8) > total(6)
    assert "通过率" in text


def test_render_basis_preview_section():
    lines = _render_basis_preview_section("JJG 841", {1: "md1", 2: "md2"})
    text = "\n".join(lines)
    assert "依据: JJG 841" in text
    assert "md1" in text and "md2" in text


def test_summaries_and_reason_helpers_run_without_nameerror():
    rng = {"status": "PASS", "reason": "测量值 10 MHz 在范围内"}
    err = {"status": "FAIL", "reason": "误差超限"}
    unc = {"status": "REVIEW", "reason": "无法换算"}
    assert isinstance(_summarize_range_check(rng), str)
    assert isinstance(_summarize_error_check(err), str)
    assert isinstance(_summarize_uncertainty_check(unc), str)
    assert isinstance(_summarize_check_result("范围", rng), str)
    assert isinstance(_summarize_source_anomaly({"detected": True, "reason": "x"}), str)
    assert isinstance(_summarize_semantic_ambiguity({"detected": True, "reason": "y"}), str)
    assert isinstance(_format_explanation_block(["a", "b"]), str)
    assert isinstance(_format_reason_summary(["a", "b"]), str)
    assert isinstance(_simplify_review_reason_text("范围核验:REVIEW(...)"), str)
    assert isinstance(_extract_comparison_from_reason("测量值 10 vs KB 20"), tuple)
    assert isinstance(_format_scalar_or_interval("10 MHz"), str)
    assert isinstance(_normalize_review_reason_text("  some reason  "), str)
    assert isinstance(_classify_review_reason("KB无对应参数，需人工核验"), str)
    assert _classify_review_reason("KB能力范围未覆盖（证书测量点超出已选同规程 KB 能力范围）") == "kb_coverage_gap"


def test_simplify_kb_capability_coverage_gap_keeps_coverage_explanation():
    assert _simplify_review_reason_text(
        "KB能力范围未覆盖（同规程候选能力范围不包含证书测量值）"
    ) == "KB能力范围未覆盖（同规程候选能力范围不包含证书测量值）"


def test_sampling_time_kb_gap_is_rendered_and_classified_as_coverage_gap():
    summary = _summarize_uncertainty_check(
        {
            "status": "REVIEW",
            "comparison_mode": "sampling_time_kb_gap",
            "reason": "KB不确定度仅给出总区间，未给出与证书取样时间对应的能力值",
        }
    )

    assert summary == "KB未给出与当前取样时间对应的CMC，需人工确认"
    assert _classify_review_reason(summary) == "kb_coverage_gap"


def test_duty_cycle_uncertainty_review_explains_absolute_vs_relative_percent():
    summary = _summarize_uncertainty_check(
        {
            "status": "REVIEW",
            "reason": (
                "占空比证书 U(%) 按绝对百分点表示，而 KB Urel(%) 是相对不确定度；"
                "当前没有经确认的换算策略"
            ),
        }
    )

    assert "绝对百分点" in summary
    assert "相对不确定度" in summary
    assert "未直接比较" in summary


def test_build_table_row_dict_returns_mapping():
    row = _build_table_row_dict(
        point_value="CH1", param_name="频率准确度", kb_code="JJG 841",
        kb_item="频率", match_value="10 MHz", range_text="PASS",
        cert_error="1 Hz", limit_text="±2 Hz", cert_u="0.1 Hz", kb_u="0.05 Hz",
        status="PASS", reason="ok",
    )
    assert isinstance(row, dict)
