import json
from pathlib import Path
from types import SimpleNamespace

from scripts.e2e_time_frequency_test import _parameter_summary
from scripts.e2e_pdf_folders_verify import (
    _llm_usage_for_document,
    group_pdf_paths_by_sha256,
    parse_report,
    write_summary,
)
import scripts.e2e_pdf_folders_verify as batch_runner


def test_e2e_summary_reads_merged_primary_result_only():
    report = """# 【主结果】多依据参数核验结果汇总
## 📊 最终核验统计
- **通过(PASS)**: 13 个测量点
- **失败(FAIL)**: 0 个测量点
- **需人工复核(REVIEW)**: 0 个测量点
## 依据级明细
## 依据: JJF1471
## 📊 依据核验统计
- **通过(PASS)**: 8 个测量点
- **失败(FAIL)**: 0 个测量点
- **需人工复核(REVIEW)**: 5 个测量点
## 依据: JJF1931
## 📊 依据核验统计
- **通过(PASS)**: 5 个测量点
- **失败(FAIL)**: 0 个测量点
- **需人工复核(REVIEW)**: 8 个测量点
"""
    assert _parameter_summary(report) == {"pass": 13, "fail": 0, "review": 0}


def test_batch_summary_counts_review_total_once():
    report = """# 【主结果】多依据参数核验结果汇总
## 📊 最终核验统计
- **通过(PASS)**: 68 个测量点
- **失败(FAIL)**: 0 个测量点
- **需人工复核(REVIEW)**: 63 个测量点
- **KB未覆盖型待人工核验**: 56 个测量点
- **其他待人工核验**: 7 个测量点
## 依据级明细
"""
    assert parse_report(report)["review"] == 63


def test_batch_report_extracts_total_measurement_points():
    report = """# 【主结果】多依据参数核验结果汇总
- **通过(PASS)**: 2 个测量点
- **失败(FAIL)**: 1 个测量点
- **需人工复核(REVIEW)**: 3 个测量点
- **总数**: 6 个测量点
## 依据级明细
"""

    assert parse_report(report)["measurement_points"] == 6


def test_batch_pipeline_exception_is_error_not_measurement_review():
    report = """# 全流程智能核验报告
## PDF -> MD 成功
## MD -> JSON 失败
> Error: [Errno 13] Permission denied: 'local_md/certificate.md'
## 流程异常
- MD -> JSON failed: [Errno 13] Permission denied: 'local_md/certificate.md'
"""

    result = parse_report(report)

    assert result["status"] == "ERROR"
    assert result["measurement_points"] == 0
    assert "Permission denied" in result["reasons"]


def test_pdf_groups_use_sha256_to_identify_duplicate_paths(tmp_path):
    first = tmp_path / "a.pdf"
    duplicate = tmp_path / "copy.pdf"
    distinct = tmp_path / "other.pdf"
    first.write_bytes(b"same certificate")
    duplicate.write_bytes(b"same certificate")
    distinct.write_bytes(b"different certificate")

    groups = group_pdf_paths_by_sha256([first, duplicate, distinct])

    assert len(groups) == 2
    matching = next(group for group in groups if len(group[2]) == 1)
    assert matching[1] == first.resolve()
    assert matching[2] == [duplicate.resolve()]


def test_identical_pdf_in_distinct_routing_categories_is_verified_separately(tmp_path):
    first = tmp_path / "函数" / "cert.pdf"
    second = tmp_path / "通用计数器" / "cert.pdf"
    first.parent.mkdir()
    second.parent.mkdir()
    first.write_bytes(b"same certificate")
    second.write_bytes(b"same certificate")

    groups = group_pdf_paths_by_sha256([first, second])

    assert len(groups) == 2
    assert groups[0][0] == groups[1][0]
    assert all(not duplicates for _, _, duplicates in groups)


def test_duplicate_path_record_reuses_snapshot_without_recounting_llm(tmp_path, monkeypatch):
    project_root = tmp_path / "project"
    pdf_root = project_root / "pdf"
    representative = pdf_root / "A" / "cert.pdf"
    duplicate_pdf = pdf_root / "B" / "cert.pdf"
    representative.parent.mkdir(parents=True)
    duplicate_pdf.parent.mkdir(parents=True)
    representative.write_bytes(b"same pdf")
    duplicate_pdf.write_bytes(b"same pdf")
    monkeypatch.setattr(batch_runner, "PROJECT_ROOT", project_root)

    reports_dir = tmp_path / "reports"
    source_snapshot = reports_dir / "pdf" / "A" / "cert.md"
    source_snapshot.parent.mkdir(parents=True)
    source_snapshot.write_text("identical report", encoding="utf-8")
    source_record = {
        "run_id": "run", "top_folder": "A", "rel_path": "pdf/A/cert.pdf",
        "status": "REVIEW", "pass": 2, "fail": 0, "review": 3,
        "measurement_points": 5, "llm_calls": 4, "llm_elapsed_ms": 1200,
        "report_snapshot": str(source_snapshot),
    }

    linked = batch_runner._linked_duplicate_record(
        source_record,
        duplicate_pdf=duplicate_pdf,
        pdf_root=pdf_root,
        reports_dir=reports_dir,
        digest="abc",
        run_id="run",
    )

    assert linked["duplicate_of"] == "pdf/A/cert.pdf"
    assert linked["status"] == "REVIEW"
    assert linked["measurement_points"] == 5
    assert linked["llm_calls"] == 0
    assert Path(linked["report_snapshot"]).read_text(encoding="utf-8") == "identical report"


def test_batch_report_counts_unique_evidence_and_llm_usage_once(tmp_path):
    summary_path = tmp_path / "summary.md"
    records = [
        {
            "top_folder": "A", "rel_path": "pdf/A/cert.pdf", "status": "REVIEW",
            "pass": 2, "policy_pass": 0, "fail": 0, "review": 3,
            "duration_s": 4, "reasons": "source reason", "llm_calls": 4,
            "llm_elapsed_ms": 1200, "measurement_points": 5, "sha256": "abc",
            "duplicate_of": "",
        },
        {
            "top_folder": "B", "rel_path": "pdf/B/cert.pdf", "status": "REVIEW",
            "pass": 2, "policy_pass": 0, "fail": 0, "review": 3,
            "duration_s": 0, "reasons": "duplicate", "llm_calls": 0,
            "llm_elapsed_ms": 0, "measurement_points": 5, "sha256": "abc",
            "duplicate_of": "pdf/A/cert.pdf",
        },
    ]

    write_summary(
        summary_path, "run", records, [], "2026-12-01T00:00:00",
        total_paths=2, unique_certificates=1,
    )
    summary = summary_path.read_text(encoding="utf-8")

    assert "文件路径数: 2" in summary
    assert "去重证书数: 1" in summary
    assert "唯一证书测量点数: 5" in summary
    assert "LLM调用: 4 次" in summary


def test_summary_uses_most_severe_result_for_same_pdf_across_routes(tmp_path):
    summary = tmp_path / "summary.md"
    records = [
        {"top_folder": "A", "rel_path": "pdf/A/cert.pdf", "status": "PASS", "sha256": "abc", "measurement_points": 5},
        {"top_folder": "B", "rel_path": "pdf/B/cert.pdf", "status": "REVIEW", "sha256": "abc", "measurement_points": 5},
    ]
    write_summary(summary, "run", records, [], "now", total_paths=2, unique_certificates=1)
    text = summary.read_text(encoding="utf-8")
    assert "| 0 | 0 | 1 | 0 | 0 | 5 |" in text
    assert "状态统计以参数主结果为准" in text
    assert "最高风险状态" in text


def test_fallback_report_without_points_explains_review():
    report = """## PDF -> MD 降级
> MinerU 后端不可用，已使用 PyMuPDF 文本层提取。
# 【主结果】多依据参数核验结果汇总
## 📊 最终核验统计
- **通过(PASS)**: 0 个测量点
- **失败(FAIL)**: 0 个测量点
## 依据级明细
"""
    result = parse_report(report)
    assert result["status"] == "REVIEW"
    assert "PyMuPDF降级解析" in result["notes"]


def test_incomplete_points_do_not_produce_pass():
    report = """# 【主结果】多依据参数核验结果汇总
## 📊 最终核验统计
- **通过(PASS)**: 5 个测量点
- **失败(FAIL)**: 0 个测量点
- **未完成**: 2 个测量点
## 依据级明细
"""
    result = parse_report(report)
    assert result["status"] == "REVIEW"
    assert "未完成 2 个测量点" in result["reasons"]


def test_batch_report_exposes_structured_review_cause_and_location():
    report = """# 【主结果】参数核验结果汇总
## 📊 最终核验统计
- **通过(PASS)**: 0 个测量点
- **失败(FAIL)**: 0 个测量点
- **需人工复核(REVIEW)**: 1 个测量点
| 1 | 10 MHz | 输出幅度 | 1 kHz | 无 | N/A | 3.01 V | N/A | N/A | N/A | 0.12 V | N/A | REVIEW | 局部表格来源无法确认；原因码 TABLE_WAVE_AMPLITUDE_SOURCE_UNCONFIRMED；影响范围 table；原文位置 PDF 第5页 / 表1 / 输出幅度 |
## 依据级明细
"""

    result = parse_report(report)

    assert result["review_reason_codes"] == "TABLE_WAVE_AMPLITUDE_SOURCE_UNCONFIRMED"
    assert result["evidence_locations"] == "PDF 第5页 / 表1 / 输出幅度"


def test_batch_usage_counts_planner_auditor_and_row_repair_calls(tmp_path):
    final_reports = tmp_path / "final_reports"
    trace_dir = final_reports / "_planner_traces"
    trace_dir.mkdir(parents=True)
    local_json = tmp_path / "local_json"
    local_json.mkdir()
    (trace_dir / "Report_cert.json").write_text(json.dumps({"traces": [
        {"request": {"ok": True, "attempt_count": 2, "elapsed_ms": 800}},
        {"request": {"ok": False, "error_stage": "timeout", "elapsed_ms": 450}},
    ]}), encoding="utf-8")
    (local_json / "cert.json").write_text(json.dumps({"依据参数_中间数据": [
        {"__parser_meta": {"llm_fallback_request_count": 1, "llm_fallback_elapsed_ms": 250}},
    ]}), encoding="utf-8")
    config = SimpleNamespace(final_reports_dir=final_reports, local_json_dir=local_json)

    calls, elapsed_ms = _llm_usage_for_document(config, "cert")

    assert calls == 4
    assert elapsed_ms == 1500


def test_batch_usage_ignores_artifacts_from_before_current_document(tmp_path):
    import os

    final_reports = tmp_path / "final_reports"
    trace_dir = final_reports / "_planner_traces"
    trace_dir.mkdir(parents=True)
    local_json = tmp_path / "local_json"
    local_json.mkdir()
    trace = trace_dir / "Report_cert.json"
    trace.write_text(json.dumps({"traces": [{"request": {"ok": True, "elapsed_ms": 500}}]}), encoding="utf-8")
    data = local_json / "cert.json"
    data.write_text(json.dumps({"依据参数_中间数据": [{"__parser_meta": {"llm_fallback_request_count": 2}}]}), encoding="utf-8")
    os.utime(trace, (1000, 1000))
    os.utime(data, (1000, 1000))
    config = SimpleNamespace(final_reports_dir=final_reports, local_json_dir=local_json)

    assert _llm_usage_for_document(config, "cert", since=2000) == (0, 0)
