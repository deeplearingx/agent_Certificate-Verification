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
