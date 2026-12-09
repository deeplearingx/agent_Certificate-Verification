import json
from types import SimpleNamespace

import pytest

from api import task_store


def test_task_store_persists_and_pages_records(tmp_path):
    for index in range(3):
        task_store.save(tmp_path, {
            "task_id": f"task-{index}", "status": "completed" if index < 2 else "failed",
            "filename": f"certificate-{index}.pdf", "pdf_path": str(tmp_path / f"task-{index}" / "source.pdf"),
            "report_path": None, "report": "# Report" if index < 2 else None,
            "created_at": f"2026-11-13T00:00:0{index}+00:00", "updated_at": "2026-11-13T00:01:00+00:00",
            "progress": 100, "current_step": "completed", "logs": ["started"],
            "warnings": [], "errors": [], "checks": {"integrity": "PASS"},
            "review_status": None, "review_note": None,
            "reviewed_at": None,
        })

    assert task_store.get(tmp_path, "task-0")["report"] == "# Report"
    assert task_store.get(tmp_path, "task-0")["logs"] == ["started"]
    assert task_store.get(tmp_path, "task-0")["checks"] == {"integrity": "PASS"}
    items, total = task_store.list_tasks(tmp_path, limit=2)
    assert total == 3
    assert [item["task_id"] for item in items] == ["task-2", "task-1"]
    filtered, total = task_store.list_tasks(tmp_path, search="certificate-0")
    assert total == 1 and filtered[0]["task_id"] == "task-0"
    assert task_store.status_counts(tmp_path) == {"completed": 2, "failed": 1}
    task_store.add_review(
        tmp_path, task_id="task-0", status="needs_followup", note="需补充依据",
        reviewer="张工", created_at="2026-11-13T01:00:00+00:00",
    )
    task_store.add_review(
        tmp_path, task_id="task-0", status="confirmed", note="依据已补齐",
        reviewer="李工", created_at="2026-11-13T02:00:00+00:00",
    )
    assert [item["status"] for item in task_store.list_reviews(tmp_path, "task-0")] == ["confirmed", "needs_followup"]


def test_task_store_marks_abandoned_jobs(tmp_path):
    for task_id in ("live", "abandoned"):
        task_store.save(tmp_path, {
            "task_id": task_id, "status": "running", "filename": "source.pdf",
            "pdf_path": str(tmp_path / task_id / "source.pdf"), "created_at": "2026-11-13T00:00:00+00:00",
            "updated_at": "2026-11-13T00:00:00+00:00", "progress": 25,
            "logs": [], "warnings": [], "errors": [],
        })
    task_store.mark_interrupted(tmp_path, {"live"})
    assert task_store.get(tmp_path, "live")["status"] == "running"
    abandoned = task_store.get(tmp_path, "abandoned")
    assert abandoned["status"] == "failed"
    assert "任务已中断" in abandoned["errors"][0]


def test_task_store_finds_and_deletes_records_by_certificate_no(tmp_path):
    for index, certificate_no in enumerate(("CERT-001", "cert-001", "CERT-002")):
        task_store.save(tmp_path, {
            "task_id": f"task-{index}", "status": "completed", "filename": f"source-{index}.pdf",
            "pdf_path": str(tmp_path / f"task-{index}" / "source.pdf"),
            "created_at": f"2026-11-13T00:00:0{index}+00:00",
            "updated_at": f"2026-11-13T00:00:0{index}+00:00",
            "progress": 100, "logs": [], "warnings": [], "errors": [],
            "certificate_no": certificate_no,
        })
    matches = task_store.find_by_certificate_no(tmp_path, "CERT-001", exclude_task_id="task-0")
    assert [item["task_id"] for item in matches] == ["task-1"]
    assert task_store.list_tasks(tmp_path, search="CERT-002")[1] == 1
    removed = task_store.delete_tasks(tmp_path, ["task-1"])
    assert [item["task_id"] for item in removed] == ["task-1"]
    assert task_store.get(tmp_path, "task-1") is None
    assert task_store.get(tmp_path, "task-0") is not None


def test_certificate_no_is_read_from_json_then_report(tmp_path):
    from api import app as api_app

    json_path = tmp_path / "certificate.json"
    json_path.write_text(json.dumps({
        "properties": {"证书列表": {"items": {"properties": {"证书编号": " 2026-ABC-001 "}}}},
    }, ensure_ascii=False), encoding="utf-8")
    assert api_app._certificate_no_from_json(json_path) == "2026-ABC-001"

    assert api_app._certificate_no_from_report("- 证书编号：2026-ABC-001") == "2026-ABC-001"
    assert api_app._certificate_no_from_report("**证书编号**：2026-ABC-002") == "2026-ABC-002"
    assert api_app._certificate_no_from_report("- 证书编号：unknown") == ""


def test_same_certificate_no_replaces_previous_finished_record(tmp_path, monkeypatch):
    monkeypatch.setenv("DOC_VERIFICATION_MINERU_SUBPROCESS", "0")
    from api import app as api_app

    monkeypatch.setattr(api_app, "TASKS", {})
    root = tmp_path / "local_pdf"
    reports = tmp_path / "final_reports"
    reports.mkdir()
    config = SimpleNamespace(
        root_dir=tmp_path, local_pdf_dir=root,
        local_json_dir=tmp_path / "local_json", final_reports_dir=reports,
    )
    created = {}
    for task_id in ("old-task", "new-task"):
        pdf = root / task_id / "source.pdf"
        pdf.parent.mkdir(parents=True)
        pdf.write_bytes(b"%PDF-1.4")
        report = reports / f"Report_{task_id}.md"
        report.write_text(f"# 报告\n\n- 证书编号：CERT-001\n", encoding="utf-8")
        api_app._create_task_record(task_id, pdf, pdf.name, config)
        api_app._update_task(
            task_id, status="completed", report=report.read_text(encoding="utf-8"),
            report_path=str(report), certificate_no="CERT-001",
        )
        created[task_id] = (pdf, report)

    assert api_app._replace_duplicate_records("new-task", "CERT-001", config) == 1

    assert task_store.get(root, "old-task") is None
    assert not created["old-task"][0].parent.exists()
    assert not created["old-task"][1].exists()
    assert task_store.get(root, "new-task")["certificate_no"] == "CERT-001"
    assert created["new-task"][1].exists()


def test_overall_outcome_uses_the_worst_check_status():
    from api.analytics import overall_outcome

    assert overall_outcome({}) == "UNKNOWN"
    assert overall_outcome({"integrity": "**状态**：PASS"}) == "UNKNOWN"
    complete = {
        "integrity": "**状态**：PASS",
        "environment": "| PASS |",
        "location": "- 判定: **PASS**",
        "cycle": "| PASS |",
        "parameter": "最终核验统计\n- **通过(PASS)**: 1 个测量点",
    }
    assert overall_outcome(complete) == "PASS"
    complete["parameter"] = "unrecognized output"
    assert overall_outcome(complete) == "UNKNOWN"
    checks = {"integrity": "**状态**：PASS", "location": "- 判定: **FAIL**", "cycle": "| REVIEW |"}
    assert overall_outcome(checks) == "FAIL"


def test_delete_task_records_removes_record_and_files(tmp_path, monkeypatch):
    monkeypatch.setenv("DOC_VERIFICATION_MINERU_SUBPROCESS", "0")
    from api import app as api_app

    monkeypatch.setattr(api_app, "TASKS", {})
    root = tmp_path / "local_pdf"
    reports = tmp_path / "final_reports"
    reports.mkdir()
    config = SimpleNamespace(root_dir=tmp_path, local_pdf_dir=root, final_reports_dir=reports)
    pdf = root / "task-a" / "source.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF-1.4")
    report = reports / "Report_source.md"
    report.write_text("# 报告\n", encoding="utf-8")
    api_app._create_task_record("task-a", pdf, pdf.name, config)
    api_app._update_task("task-a", status="completed", report=report.read_text(encoding="utf-8"), report_path=str(report))

    assert api_app._delete_task_records(["task-a"], config) == {"deleted": ["task-a"], "missing": []}
    assert task_store.get(root, "task-a") is None
    assert not pdf.parent.exists()
    assert not report.exists()


def test_delete_task_records_refuses_running_task(tmp_path, monkeypatch):
    monkeypatch.setenv("DOC_VERIFICATION_MINERU_SUBPROCESS", "0")
    from api import app as api_app

    monkeypatch.setattr(api_app, "TASKS", {})
    root = tmp_path / "local_pdf"
    pdf = root / "running-task" / "source.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF-1.4")
    config = SimpleNamespace(root_dir=tmp_path, local_pdf_dir=root)
    api_app._create_task_record("running-task", pdf, pdf.name, config)

    with pytest.raises(api_app.HTTPException) as excinfo:
        api_app._delete_task_records(["running-task"], config)
    assert excinfo.value.status_code == 409
    assert task_store.get(root, "running-task") is not None


def test_task_store_filters_active_tasks_before_paging(tmp_path):
    for index, status in enumerate(("running", "completed", "pending", "failed", "cancelling")):
        task_store.save(tmp_path, {
            "task_id": f"task-{index}", "status": status, "filename": f"source-{index}.pdf",
            "pdf_path": str(tmp_path / f"task-{index}" / "source.pdf"),
            "created_at": f"2026-11-13T00:00:0{index}+00:00",
            "updated_at": f"2026-11-13T00:00:0{index}+00:00",
            "progress": 0, "logs": [], "warnings": [], "errors": [],
        })
    items, total = task_store.list_tasks(
        tmp_path, limit=2, statuses=("pending", "running", "cancelling"),
    )
    assert total == 3
    assert [item["status"] for item in items] == ["cancelling", "pending"]
