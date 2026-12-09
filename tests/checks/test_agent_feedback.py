"""agent → 确定性规则 反哺回路测试（feedback）。"""

import json

from langchain_app.checks.parameter.parameter import _feedback_document_key
from langchain_app.checks.parameter.llm_assist.feedback import (
    build_rule_proposals,
    iter_suggestions,
    render_proposals_markdown,
    load_trace_payloads,
)

# 显式 existing_aliases，使测试不依赖真实 catalog 的演进。
EXISTING = {"rise_time": ("上升时间",), "power_accuracy": (), "novel_xyz": ()}


def test_feedback_document_key_uses_pdf_digest_across_different_parsed_files(tmp_path):
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    first.write_text('{"timestamp": 1}', encoding="utf-8")
    second.write_text('{"timestamp": 2}', encoding="utf-8")
    pdf_digest = "ab" * 32
    data = {"__parse_provenance": {"source_pdf": {"sha256": pdf_digest}}}
    assert _feedback_document_key(data, {}, str(first)) == pdf_digest
    assert _feedback_document_key(data, {}, str(second)) == pdf_digest
    assert _feedback_document_key({}, {"证书编号": "cert-1"}, str(first)) == "cert-1"


def test_feedback_loads_nested_trace_snapshots_and_renders_one_table_header(tmp_path):
    nested = tmp_path / "reports" / "pdf" / "函数"
    nested.mkdir(parents=True)
    trace = _planner_trace(title="新条目", target="power_accuracy", document="doc-a")
    (nested / "cert.planner_trace.json").write_text(
        json.dumps({"traces": [trace]}, ensure_ascii=False), encoding="utf-8"
    )
    proposals = build_rule_proposals(load_trace_payloads(tmp_path), existing_aliases=EXISTING)
    assert len(proposals) == 1
    assert render_proposals_markdown(proposals).count("| 语义目标 | 建议新增别名 |") == 1


def _planner_trace(*, title, target, action="adopt", basis="", takeover="nominated_replay", conf=0.9,
                   document="", candidates=(), candidate_ids=(), raw_fields=()):
    return {
        "trace_id": "t", "planner_mode": "live", "basis_code": basis, "param_name": title,
        "source_document_key": document,
        "candidate_summaries": list(candidates),
        "planner_candidate_ids": list(candidate_ids),
        "raw_field_summary": list(raw_fields),
        "summary": {
            "planner_action": action, "planner_semantic_target": target,
            "planner_confidence": conf, "planner_takeover_basis": takeover,
            "planner_candidate_ids": list(candidate_ids),
        },
    }


def _auditor_trace(*, title, target, action="suggest", applied=True, basis="", conf=0.85, signals=("candidate_gap",)):
    return {
        "trace_kind": "semantic_auditor", "trace_id": "a", "basis_code": basis, "param_name": title,
        "suspicion_signals": list(signals),
        "summary": {
            "semantic_auditor_action": action, "semantic_auditor_suggested_target": target,
            "semantic_auditor_confidence": conf, "semantic_auditor_applied": applied,
        },
    }


def test_already_recognized_title_is_filtered():
    # "方波上升时间" 含已有别名 "上升时间" → 已可识别 → 不提案
    traces = [_planner_trace(title="方波上升时间(Square Wave Rise Time)", target="rise_time")]
    props = build_rule_proposals(traces, existing_aliases=EXISTING)
    assert props == []


def test_novel_title_becomes_proposal_and_aggregates_sources():
    traces = [
        _planner_trace(title="新功率线性度XYZ", target="power_accuracy", basis="JJF999", conf=0.8),
        _auditor_trace(title="新功率线性度XYZ", target="power_accuracy", basis="JJF1000", conf=0.85),
        _auditor_trace(title="无关项", target="power_accuracy", action="abstain"),  # abstain → 跳过
    ]
    props = build_rule_proposals(traces, existing_aliases=EXISTING)
    assert len(props) == 1
    p = props[0]
    assert p.semantic_target == "power_accuracy"
    assert p.alias_candidate == "新功率线性度xyz"   # 规范化为小写
    assert p.support_count == 2
    assert p.applied_count == 2
    assert p.sources == {"planner", "auditor"}
    assert {"JJF999", "JJF1000"} <= set(p.example_basis_codes)


def test_abstain_and_empty_target_skipped():
    traces = [
        _planner_trace(title="x", target="", action="adopt"),
        _auditor_trace(title="y", target="power_accuracy", action="abstain"),
    ]
    assert iter_suggestions(traces) == []


def test_require_applied_filters_shadow_suggestions():
    traces = [
        _planner_trace(title="影子建议项", target="power_accuracy", takeover="deterministic_retained", conf=0.7),
    ]
    # 默认纳入；require_applied=True 时被过滤（未真正接管）
    assert len(build_rule_proposals(traces, existing_aliases=EXISTING)) == 1
    assert build_rule_proposals(traces, require_applied=True, existing_aliases=EXISTING) == []


def test_min_confidence_filter():
    traces = [_planner_trace(title="低置信项", target="power_accuracy", conf=0.3)]
    assert build_rule_proposals(traces, min_confidence=0.5, existing_aliases=EXISTING) == []


def test_priority_missing_flag():
    traces = [
        _planner_trace(title="全新指标A", target="novel_xyz", conf=0.9),     # 不在优先级表
        _planner_trace(title="某功率项B", target="power_accuracy", conf=0.9),  # 在优先级表
    ]
    props = {p.semantic_target: p for p in build_rule_proposals(traces, existing_aliases=EXISTING)}
    assert props["novel_xyz"].priority_missing is True
    assert props["power_accuracy"].priority_missing is False


def test_render_markdown_contains_alias_and_priority_warning():
    traces = [_planner_trace(title="全新指标A", target="novel_xyz", conf=0.9)]
    md = render_proposals_markdown(build_rule_proposals(traces, existing_aliases=EXISTING))
    assert "novel_xyz" in md and "全新指标a" in md and "⚠" in md


def test_render_empty():
    assert "无" in render_proposals_markdown([])


def test_load_trace_payloads(tmp_path):
    payload = {"traces": [_planner_trace(title="新功率线性度XYZ", target="power_accuracy", basis="B1")]}
    (tmp_path / "Report_x.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    traces = load_trace_payloads(tmp_path)
    assert len(traces) == 1
    props = build_rule_proposals(traces, existing_aliases=EXISTING)
    assert props and props[0].alias_candidate == "新功率线性度xyz"


def test_duplicate_pdf_paths_count_once_and_proposal_keeps_conditions_and_counterexamples():
    candidates = [
        {
            "candidate_id": "replay-power",
            "measured": "GNSS 回放功率电平",
            "capability_target": "power_accuracy",
            "condition_evidence": "frequency=1575.42 MHz; channel=L1 C/A",
        },
        {
            "candidate_id": "power-linearity",
            "measured": "功率线性度",
            "capability_target": "power_linearity",
            "condition_evidence": "frequency=1575.42 MHz; input level sweep",
        },
    ]
    traces = [
        _planner_trace(
            title="GNSS 回放电平校准",
            target="power_accuracy",
            basis="JJF1471",
            document="same-pdf-content-hash",
            candidates=candidates,
            candidate_ids=("replay-power",),
            raw_fields=({"header": "回放功率电平", "value": "-100 dBm"},),
        ),
        _planner_trace(
            title="GNSS 回放电平校准",
            target="power_accuracy",
            basis="JJF1471",
            document="same-pdf-content-hash",
            candidates=candidates,
            candidate_ids=("replay-power",),
            raw_fields=({"header": "回放功率电平", "value": "-100 dBm"},),
        ),
    ]

    proposal = build_rule_proposals(traces, existing_aliases=EXISTING)[0]
    rendered = render_proposals_markdown([proposal])

    assert proposal.support_count == 1
    assert proposal.applied_count == 1
    assert proposal.application_conditions == ["frequency=1575.42 MHz; channel=L1 C/A"]
    assert "回放功率电平=-100 dBm" in proposal.source_examples[0]
    assert "功率线性度" in proposal.confusable_examples[0]
    assert "易混淆反例" in rendered and "frequency=1575.42 MHz" in rendered
