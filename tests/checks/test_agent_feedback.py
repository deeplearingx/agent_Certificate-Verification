"""agent → 确定性规则 反哺回路测试（feedback）。"""

import json

from langchain_app.checks.parameter.llm_assist.feedback import (
    build_rule_proposals,
    iter_suggestions,
    render_proposals_markdown,
    load_trace_payloads,
)

# 显式 existing_aliases，使测试不依赖真实 catalog 的演进。
EXISTING = {"rise_time": ("上升时间",), "power_accuracy": (), "novel_xyz": ()}


def _planner_trace(*, title, target, action="adopt", basis="", takeover="nominated_replay", conf=0.9):
    return {
        "trace_id": "t", "planner_mode": "live", "basis_code": basis, "param_name": title,
        "summary": {
            "planner_action": action, "planner_semantic_target": target,
            "planner_confidence": conf, "planner_takeover_basis": takeover,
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
