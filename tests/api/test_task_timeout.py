from types import SimpleNamespace

from api import task_store


def test_timeout_is_persisted_and_removed_from_active_list(tmp_path, monkeypatch):
    # API import enables the real parser worker by default. Keep that setting
    # scoped to this test so mock-parser tests do not start real model jobs.
    monkeypatch.setenv("DOC_VERIFICATION_MINERU_SUBPROCESS", "0")
    monkeypatch.setenv("DOC_VERIFICATION_MINERU_PARSE_TIMEOUT_SECONDS", "600")
    monkeypatch.setenv("DOC_VERIFICATION_REUSE_STALE_MD_SOURCE_MATCH", "0")
    from api import app as api_app

    monkeypatch.setattr(api_app, "TASKS", {})
    root = tmp_path / "local_pdf"
    pdf = root / "timeout-task" / "sample.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF-1.4")
    config = SimpleNamespace(root_dir=tmp_path, local_pdf_dir=root)
    api_app._create_task_record("timeout-task", pdf, pdf.name, config)

    api_app._mark_task_timeout("timeout-task")

    record = task_store.get(root, "timeout-task")
    assert record["status"] == "failed"
    assert record["current_step"] == "timeout"
    assert record["finished_at"] == record["updated_at"]
    assert record["errors"]
    assert api_app.TASKS["timeout-task"]["stop_event"].is_set()
    active, total = task_store.list_tasks(root, statuses=("pending", "running", "cancelling"))
    assert active == []
    assert total == 0

    api_app._update_task("timeout-task", status="completed", progress=100)
    assert task_store.get(root, "timeout-task")["status"] == "failed"
