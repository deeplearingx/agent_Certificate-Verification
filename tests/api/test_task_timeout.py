from types import SimpleNamespace

from api import task_store


def test_partial_report_with_graph_error_is_failed_and_not_published(tmp_path, monkeypatch):
    from api import app as api_app

    monkeypatch.setattr(api_app, "TASKS", {})
    root = tmp_path / "local_pdf"
    pdf = root / "failed-task" / "sample.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF-1.4")
    reports = tmp_path / "reports"
    reports.mkdir()
    previous = reports / "Report_sample.md"
    previous.write_text("previous report", encoding="utf-8")
    config = SimpleNamespace(root_dir=tmp_path, local_pdf_dir=root, embed_model_path="model", api_key="secret", final_reports_dir=reports)
    api_app._create_task_record("failed-task", pdf, pdf.name, config)
    monkeypatch.setattr(api_app, "_build_config_for_task", lambda _: config)
    monkeypatch.setattr(api_app, "_get_shared_embedder", lambda _: None)

    def incomplete(**kwargs):
        kwargs["on_result"](SimpleNamespace(errors=["PDF -> MD failed: permission denied"], get_all_results=lambda: {}))
        return "# partial report"

    monkeypatch.setattr(api_app, "run_verification", incomplete)
    api_app._run_verification_task("failed-task")

    record = task_store.get(root, "failed-task")
    assert record["status"] == "failed"
    assert record["report_path"] is None
    assert previous.read_text(encoding="utf-8") == "previous report"


def test_native_panic_marks_task_failed(tmp_path, monkeypatch):
    from api import app as api_app

    class NativePanic(BaseException):
        pass

    monkeypatch.setattr(api_app, "TASKS", {})
    root = tmp_path / "local_pdf"
    pdf = root / "panic-task" / "sample.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF-1.4")
    config = SimpleNamespace(root_dir=tmp_path, local_pdf_dir=root, embed_model_path="model", api_key="secret")
    api_app._create_task_record("panic-task", pdf, pdf.name, config)
    monkeypatch.setattr(api_app, "_build_config_for_task", lambda _: config)
    monkeypatch.setattr(api_app, "_get_shared_embedder", lambda _: None)

    def panic(**kwargs):
        raise NativePanic("database failed secret")

    monkeypatch.setattr(api_app, "run_verification", panic)
    api_app._run_verification_task("panic-task")

    record = task_store.get(root, "panic-task")
    assert record["status"] == "failed"
    assert record["current_step"] == "failed"
    assert "database failed [redacted]" in record["errors"]
    assert task_store.list_tasks(root, statuses=("pending", "running", "cancelling"))[1] == 0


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
