from __future__ import annotations

import mimetypes
import os
import re
import shutil

mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/wasm", ".wasm")
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Event, Lock, Timer
from typing import Any, Optional
from urllib.parse import urlsplit
from uuid import uuid4

from langchain_app.windows_error_mode import suppress_windows_crash_dialogs

suppress_windows_crash_dialogs()

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from langchain_app.core import PipelineHooks, load_shared_embedder, run_verification
from langchain_app.core.report_generator import separate_markdown_tables
from langchain_app.utils import AppConfig, get_app_config
from api import task_store
from api import cnas_uploads
from api import model_settings
from api import system_settings
from api.analytics import CHECKS, build_analytics, classify_check, overall_outcome
from api.knowledge_catalog import describe_catalog

# MinerU may block inside a native/CUDA call without raising an exception.
# The API process therefore enables the killable parser worker by default;
# operators can still opt out explicitly for a controlled local benchmark.
os.environ.setdefault("DOC_VERIFICATION_MINERU_SUBPROCESS", "1")
os.environ.setdefault("DOC_VERIFICATION_MINERU_PARSE_TIMEOUT_SECONDS", "600")
# Reuse only an MD cache whose sidecar proves the uploaded PDF has the same
# SHA-256 and byte size.  This keeps Streamlit regression runs deterministic
# without allowing same-named certificates to cross-contaminate one another.
os.environ.setdefault("DOC_VERIFICATION_REUSE_STALE_MD_SOURCE_MATCH", "1")


APP = FastAPI(
    title="Document Verification API",
    version="1.0.0",
    description=(
        "Service layer for the calibration-certificate verification pipeline. "
        "Submit a PDF, poll task status, and fetch the generated markdown report."
    ),
)

TASK_LOCK = Lock()
TASKS: dict[str, dict[str, Any]] = {}
EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="verify-api")
EMBEDDER_LOCK = Lock()
EMBEDDER_CACHE: dict[str, Any] = {}
CNAS_SYNC_LOCK = Lock()
STEM_LOCKS_GUARD = Lock()
STEM_LOCKS: dict[str, Lock] = {}


def _get_stem_lock(stem: str) -> Lock:
    key = str(stem or "").strip().lower()
    with STEM_LOCKS_GUARD:
        lock = STEM_LOCKS.get(key)
        if lock is None:
            lock = Lock()
            STEM_LOCKS[key] = lock
        return lock


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str


class TaskCreateResponse(BaseModel):
    task_id: str
    status: str
    filename: str
    status_url: str
    report_url: str
    dry_run: bool = False


class TaskStatusResponse(BaseModel):
    task_id: str
    status: str
    filename: str
    created_at: str
    updated_at: str
    progress: int = 0
    current_step: Optional[str] = None
    logs: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    report_path: Optional[str] = None
    certificate_no: Optional[str] = None
    outcome: str = "UNKNOWN"
    check_outcomes: dict[str, str] = Field(default_factory=dict)
    review_status: Optional[str] = None
    review_note: Optional[str] = None
    reviewed_at: Optional[str] = None


class TaskListResponse(BaseModel):
    items: list[TaskStatusResponse]
    total: int


class VerificationSettingsResponse(BaseModel):
    model: str
    has_api_key: bool
    selected_provider: str
    saved: dict[str, dict[str, Any]]
    temperature: float
    max_tokens: int
    topk: int


class VerificationSettingsUpdate(BaseModel):
    provider: str
    model: str
    api_key: str = ""
    api_base: Optional[str] = None


class SystemSettingsUpdate(BaseModel):
    llm: Optional[dict[str, Any]] = None
    verification: Optional[dict[str, Any]] = None
    paths: Optional[dict[str, Any]] = None


class LlmConnectionTestRequest(BaseModel):
    provider: str = "server"
    model: str = ""
    api_key: str = ""
    api_base: str = ""


class ReviewRequest(BaseModel):
    status: str
    note: str = ""
    reviewer: str = ""


class ReportResponse(BaseModel):
    task_id: str
    status: str
    report: str
    report_path: Optional[str] = None


class CancelResponse(BaseModel):
    task_id: str
    status: str


class DeleteTasksRequest(BaseModel):
    task_ids: list[str] = Field(default_factory=list)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_filename(filename: str) -> str:
    candidate = Path(filename or "uploaded.pdf").name
    return candidate or "uploaded.pdf"


def _serialize_task(task: dict[str, Any]) -> TaskStatusResponse:
    checks = task.get("checks") or {}
    return TaskStatusResponse(
        task_id=task["task_id"],
        status=task["status"],
        filename=task["filename"],
        created_at=task["created_at"],
        updated_at=task["updated_at"],
        progress=task["progress"],
        current_step=task.get("current_step"),
        logs=list(task.get("logs", [])),
        warnings=list(task.get("warnings", [])),
        errors=list(task.get("errors", [])),
        report_path=task.get("report_path"),
        certificate_no=task.get("certificate_no"),
        outcome=overall_outcome(checks),
        check_outcomes={key: classify_check(key, checks.get(key)) for key in CHECKS},
        review_status=task.get("review_status"),
        review_note=task.get("review_note"),
        reviewed_at=task.get("reviewed_at"),
    )


_CERTIFICATE_NO_IN_TEXT = re.compile(r"证书编号\s*\**\s*[：:]\s*([^\s|，,；;）)\]]+)")
_INVALID_CERTIFICATE_NOS = {"", "unknown", "n/a", "na", "none", "null", "/", "-", "—", "未知"}
_BACKFILL_LOCK = Lock()
_BACKFILLED_ROOTS: set[str] = set()


def _normalize_certificate_no(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    text = " ".join(str(value).split()) if value is not None else ""
    if text.casefold() in _INVALID_CERTIFICATE_NOS:
        return ""
    return text


def _certificate_no_from_json(json_path: Path) -> str:
    try:
        from langchain_app.services.field_normalizer import load_and_normalize_certificate_json

        _, props = load_and_normalize_certificate_json(json_path)
    except Exception:
        return ""
    return _normalize_certificate_no((props or {}).get("证书编号"))


def _certificate_no_from_report(report_text: str) -> str:
    for match in _CERTIFICATE_NO_IN_TEXT.finditer(report_text or ""):
        value = _normalize_certificate_no(match.group(1))
        if value:
            return value
    return ""


def _resolve_certificate_no(report: str, state: Optional[Any] = None) -> str:
    """Prefer the JSON parsed during this run; the report text is only a fallback."""
    json_path = getattr(state, "json_path", None)
    if json_path:
        path = Path(json_path)
        if path.is_file():
            value = _certificate_no_from_json(path)
            if value:
                return value
    return _certificate_no_from_report(report)


def _backfill_certificate_numbers(root: Path) -> None:
    """Fill the certificate number of records created before this column existed."""
    key = str(Path(root).resolve())
    with _BACKFILL_LOCK:
        if key in _BACKFILLED_ROOTS:
            return
        _BACKFILLED_ROOTS.add(key)
    for task_id, report in task_store.list_reports_missing_certificate_no(root):
        value = _certificate_no_from_report(report)
        if value:
            task_store.set_certificate_no(root, task_id, value)


def _remove_record_files(root: Path, record: dict[str, Any], keep_report: Optional[Path] = None) -> None:
    report_path = record.get("report_path")
    if report_path:
        path = Path(report_path)
        protected = keep_report is not None and path.resolve() == keep_report
        # Several records may share ``Report_<stem>.md`` when filenames repeat.
        if not protected and task_store.report_path_in_use(root, report_path, [record["task_id"]]):
            protected = True
        if not protected:
            try:
                path.unlink()
            except OSError:
                pass
    pdf_path = record.get("pdf_path")
    if pdf_path:
        task_dir = Path(pdf_path).parent
        # Only remove the per-task upload directory created on submit; legacy
        # records may point at files shared with other tasks.
        if task_dir.name == record.get("task_id") and task_dir.is_dir():
            shutil.rmtree(task_dir, ignore_errors=True)


def _replace_duplicate_records(task_id: str, certificate_no: str, config: AppConfig) -> int:
    """Delete earlier finished records with the same certificate number."""
    root = config.local_pdf_dir
    _backfill_certificate_numbers(root)
    duplicates = task_store.find_by_certificate_no(root, certificate_no, exclude_task_id=task_id)
    if not duplicates:
        return 0
    task = _get_task(task_id)
    keep_report = Path(task["report_path"]).resolve() if task.get("report_path") else None
    removed = task_store.delete_tasks(root, [item["task_id"] for item in duplicates])
    for item in removed:
        with TASK_LOCK:
            TASKS.pop(item["task_id"], None)
        _remove_record_files(root, item, keep_report)
    return len(removed)


def _get_task(task_id: str) -> dict[str, Any]:
    with TASK_LOCK:
        task = TASKS.get(task_id)
    if task:
        return task
    task = task_store.get(get_app_config().ensure_directories().local_pdf_dir, task_id)
    if not task:
        raise HTTPException(status_code=404, detail=f"Task not found: {task_id}")
    if task["status"] in {"pending", "running", "cancelling"}:
        task["status"] = "failed"
        task["current_step"] = "interrupted"
        task["errors"].append("API 服务重启，任务已中断；请重新提交。")
        task_store.save(get_app_config().ensure_directories().local_pdf_dir, task)
    return task


def _create_task_record(task_id: str, pdf_path: Path, original_name: str, config: AppConfig) -> str:
    timestamp = _utc_now()
    record = {
        "task_id": task_id,
        "status": "pending",
        "filename": original_name,
        "pdf_path": str(pdf_path),
        "report_path": None,
        "report": None,
        "created_at": timestamp,
        "updated_at": timestamp,
        "progress": 0,
        "current_step": "queued",
        "logs": [],
        "warnings": [],
        "errors": [],
        "checks": {},
        "finished_at": None,
        "certificate_no": None,
        "stop_event": Event(),
        "config_overrides": {},
        "config_root": str(config.root_dir),
        "review_status": None,
        "review_note": None,
        "reviewed_at": None,
    }
    with TASK_LOCK:
        TASKS[task_id] = record
    task_store.save(config.local_pdf_dir, record)
    return task_id


def _update_task(task_id: str, **changes: Any) -> None:
    with TASK_LOCK:
        task = TASKS.get(task_id)
        # A concurrent upload of the same certificate may have already replaced
        # this record; late updates from its worker must not recreate it.
        if task is None:
            return
        # A timed-out worker may continue inside a native parser call for a
        # while after the watchdog has exposed the terminal failure.  Ignore
        # late lifecycle updates from that worker so the API cannot report a
        # contradictory state such as ``failed`` + ``Verification completed``.
        if task.get("status") == "failed" and any(
            key in changes for key in ("status", "progress", "current_step", "report", "report_path", "checks")
        ):
            return
        task.update(changes)
        task["updated_at"] = _utc_now()
        if changes.get("status") in {"completed", "failed", "cancelled"} and not task.get("finished_at"):
            task["finished_at"] = task["updated_at"]
        task_store.save(Path(task["pdf_path"]).parent.parent, task)


def _append_task_message(task_id: str, key: str, message: str) -> None:
    with TASK_LOCK:
        task = TASKS.get(task_id)
        if task is None:
            return
        bucket = task.setdefault(key, [])
        bucket.append(str(message))
        if len(bucket) > 200:
            del bucket[:-200]
        task["updated_at"] = _utc_now()
        task_store.save(Path(task["pdf_path"]).parent.parent, task)


def _task_hooks(task_id: str) -> PipelineHooks:
    def set_status(message: str) -> None:
        _update_task(task_id, current_step=message)
        _append_task_message(task_id, "logs", f"STATUS: {message}")

    def set_progress(value: int) -> None:
        _update_task(task_id, progress=int(value))

    def info(message: str) -> None:
        _append_task_message(task_id, "logs", message)

    def warning(message: str) -> None:
        _append_task_message(task_id, "warnings", message)

    def error(message: str) -> None:
        _append_task_message(task_id, "errors", message)

    def success(message: str) -> None:
        _append_task_message(task_id, "logs", f"SUCCESS: {message}")

    return PipelineHooks(
        set_status=set_status,
        set_progress=set_progress,
        info=info,
        warning=warning,
        error=error,
        success=success,
    )


def _get_shared_embedder(model_path: str) -> Any:
    with EMBEDDER_LOCK:
        if model_path not in EMBEDDER_CACHE:
            EMBEDDER_CACHE[model_path] = load_shared_embedder(model_path)
        return EMBEDDER_CACHE[model_path]


def _verification_timeout_seconds() -> int:
    """Maximum wall-clock time for one API task (0 disables the guard)."""
    raw_value = os.getenv("VERIFICATION_TASK_TIMEOUT_SECONDS", "900")
    try:
        return max(0, int(raw_value))
    except (TypeError, ValueError):
        return 900


def _mark_task_timeout(task_id: str) -> None:
    with TASK_LOCK:
        task = TASKS.get(task_id)
        if not task or task.get("status") not in {"pending", "running"}:
            return
        task["stop_event"].set()
        task.setdefault("errors", []).append(
            "Verification task timed out; the parser was stopped and no automatic result was accepted."
        )
        task["status"] = "failed"
        task["current_step"] = "timeout"
        task["updated_at"] = _utc_now()
        task["finished_at"] = task["updated_at"]
        task.get("config_overrides", {}).pop("api_key", None)
        # The list endpoint reads SQLite, not TASKS. Persist the terminal state
        # here even when the verification thread never reaches its finally block.
        task_store.save(Path(task["pdf_path"]).parent.parent, task)


def _build_config_for_task(task_id: str) -> AppConfig:
    task = _get_task(task_id)
    base_config = get_app_config()
    overrides = task.get("config_overrides", {})
    if overrides:
        return base_config.with_overrides(**overrides).ensure_directories()
    return base_config


def _save_report(task_id: str, config: AppConfig, pdf_path: Path, report: str) -> Path:
    report = separate_markdown_tables(report)
    report_path = config.final_reports_dir / f"Report_{pdf_path.stem}.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")
    _update_task(task_id, report_path=str(report_path), report=report)
    return report_path


def _run_verification_task(task_id: str) -> None:
    task = _get_task(task_id)
    pdf_path = Path(task["pdf_path"])
    stop_event = task["stop_event"]
    config = _build_config_for_task(task_id)

    _update_task(task_id, status="running", current_step="starting", progress=0)
    timeout_seconds = _verification_timeout_seconds()
    timeout_timer = (
        Timer(timeout_seconds, _mark_task_timeout, args=(task_id,))
        if timeout_seconds > 0
        else None
    )
    if timeout_timer is not None:
        timeout_timer.daemon = True
        timeout_timer.start()

    try:
        embedder = _get_shared_embedder(str(config.embed_model_path))
        final_state: dict[str, Any] = {}

        def _capture_result(state: Any) -> None:
            final_state["value"] = state
            _update_task(task_id, checks=state.get_all_results())

        with _get_stem_lock(pdf_path.stem):
            report = run_verification(
                pdf_file_path=pdf_path,
                config=config,
                hooks=_task_hooks(task_id),
                stop_event=stop_event,
                embedder=embedder,
                on_result=_capture_result,
            )

            with TASK_LOCK:
                timed_out = TASKS.get(task_id, {}).get("status") == "failed"

            if timed_out:
                # The worker may finish after the watchdog has already exposed a
                # terminal timeout to the client.  Do not overwrite that status or
                # publish a late report as if the task had succeeded.
                return

            if stop_event.is_set():
                if report:
                    _save_report(task_id, config, pdf_path, report)
                _update_task(task_id, status="cancelled", current_step="cancelled")
                return

            if not report:
                raise RuntimeError("Verification finished without producing a report.")

            completed_state = final_state.get("value")
            if completed_state is not None and getattr(completed_state, "errors", None):
                # A graph can produce a partial report after a parser/check error.
                # Preserve the earlier report and expose this task as failed.
                raise RuntimeError("核验未完成，请查看任务中的错误信息。")

            _save_report(task_id, config, pdf_path, report)
        with TASK_LOCK:
            if TASKS.get(task_id, {}).get("status") == "failed":
                return
        _update_task(task_id, status="completed", current_step="completed", progress=100)

        certificate_no = _resolve_certificate_no(report, final_state.get("value"))
        if certificate_no:
            _update_task(task_id, certificate_no=certificate_no)
            try:
                replaced = _replace_duplicate_records(task_id, certificate_no, config)
            except Exception as exc:
                replaced = 0
                _append_task_message(task_id, "warnings", f"同编号历史记录替换失败: {exc}")
            if replaced:
                _append_task_message(
                    task_id, "logs",
                    f"证书编号 {certificate_no} 已有 {replaced} 条历史核验记录，已替换为本次结果。",
                )
        else:
            _append_task_message(task_id, "warnings", "未能识别证书编号，本次记录未参与重复替换。")
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit, GeneratorExit)):
            raise
        with TASK_LOCK:
            if TASKS.get(task_id, {}).get("status") == "failed":
                return
        error_message = str(exc)
        if config.api_key:
            error_message = error_message.replace(config.api_key, "[redacted]")
        _append_task_message(task_id, "errors", error_message)
        _update_task(task_id, status="failed", current_step="failed")
    finally:
        if timeout_timer is not None:
            timeout_timer.cancel()
        with TASK_LOCK:
            task = TASKS.get(task_id)
            if task:
                task.get("config_overrides", {}).pop("api_key", None)


def _submit_verification_task(task_id: str) -> None:
    EXECUTOR.submit(_run_verification_task, task_id)


def _normalize_overrides(
    *,
    provider: str,
    api_key: Optional[str],
    api_base: Optional[str],
    model: Optional[str],
    temperature: Optional[float],
    max_tokens: Optional[int],
    topk: Optional[int],
) -> dict[str, Any]:
    provider = provider.strip().lower()
    if provider not in {"server", "deepseek", "qwen", "zhipu", "siliconflow"}:
        raise HTTPException(status_code=400, detail="Unsupported model provider.")
    key = (api_key or "").strip()
    if provider != "server" and not key:
        raise HTTPException(status_code=400, detail="API Key is required for the selected provider.")
    if provider != "server" and not (model or "").strip():
        raise HTTPException(status_code=400, detail="Model name is required for the selected provider.")
    if provider != "qwen" and api_base:
        raise HTTPException(status_code=400, detail="A custom API address is only supported for Qwen workspaces.")
    overrides: dict[str, Any] = {}
    if key:
        overrides["api_key"] = key
    if provider == "deepseek":
        overrides["api_base"] = "https://api.deepseek.com"
    elif provider == "qwen":
        base = (api_base or "https://dashscope.aliyuncs.com/compatible-mode/v1").strip().rstrip("/")
        parsed = urlsplit(base)
        if (parsed.scheme != "https" or not parsed.hostname
                or not (parsed.hostname == "dashscope.aliyuncs.com" or parsed.hostname.endswith(".maas.aliyuncs.com"))
                or parsed.path != "/compatible-mode/v1"
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise HTTPException(status_code=400, detail="Use an HTTPS Aliyun Model Studio API address.")
        overrides["api_base"] = base
    elif provider == "zhipu":
        overrides["api_base"] = "https://open.bigmodel.cn/api/paas/v4"
    elif provider == "siliconflow":
        overrides["api_base"] = "https://api.siliconflow.cn/v1"
    if model:
        overrides["model"] = model.strip()
    if temperature is not None:
        overrides["temperature"] = temperature
    if max_tokens is not None:
        overrides["max_tokens"] = max_tokens
    if topk is not None:
        overrides["topk"] = topk
    return overrides


def _complete_dry_run_task(task_id: str) -> None:
    task = _get_task(task_id)
    pdf_path = Path(task["pdf_path"])
    content = "\n".join(
        [
            "# Dry Run Verification Report",
            "",
            f"- task_id: `{task_id}`",
            f"- filename: `{task['filename']}`",
            f"- source_path: `{pdf_path}`",
            "",
            "This is a smoke-test report generated by the FastAPI service layer.",
            "It proves the HTTP upload -> task creation -> polling -> report retrieval",
            "workflow is working without invoking the heavy verification pipeline.",
        ]
    )
    config = _build_config_for_task(task_id)
    _update_task(task_id, status="running", current_step="dry_run", progress=30)
    _append_task_message(task_id, "logs", "Dry-run task accepted.")
    _append_task_message(task_id, "logs", "Skipped heavy verification pipeline.")
    _save_report(task_id, config, pdf_path, content)
    _update_task(task_id, status="completed", current_step="completed", progress=100)
    with TASK_LOCK:
        task.get("config_overrides", {}).pop("api_key", None)


def _serve_frontend_enabled() -> bool:
    return os.getenv("DOC_VERIFICATION_SERVE_FRONTEND", "0").strip().lower() in {"1", "true", "yes", "on"}


@APP.get("/")
def root() -> Any:
    if _serve_frontend_enabled():
        dist_index = get_app_config().root_dir / "frontend" / "dist" / "index.html"
        if dist_index.is_file():
            return FileResponse(dist_index)
    return HealthResponse(
        status="ok",
        service="document-verification-api",
        version=APP.version,
    )


@APP.get("/api/v1/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        service="document-verification-api",
        version=APP.version,
    )


@APP.get("/api/v1/tasks", response_model=TaskListResponse)
def list_tasks(limit: int = 50, offset: int = 0, search: str = "", active: bool = False) -> TaskListResponse:
    with TASK_LOCK:
        active_ids = set(TASKS)
    root = get_app_config().ensure_directories().local_pdf_dir
    task_store.mark_interrupted(root, active_ids)
    _backfill_certificate_numbers(root)
    items, total = task_store.list_tasks(
        root,
        limit=max(1, min(limit, 200)), offset=max(0, offset), search=search.strip(),
        statuses=("pending", "running", "cancelling") if active else (),
    )
    return TaskListResponse(items=[_serialize_task(item) for item in items], total=total)


@APP.get("/api/v1/verification-settings", response_model=VerificationSettingsResponse)
def verification_settings() -> VerificationSettingsResponse:
    config = get_app_config()
    try:
        saved = model_settings.summary(config.root_dir, config.model, bool(config.api_key))
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return VerificationSettingsResponse(
        **saved, temperature=config.temperature,
        max_tokens=config.max_tokens, topk=config.topk,
    )


@APP.put("/api/v1/verification-settings", response_model=VerificationSettingsResponse)
def save_verification_settings(request: VerificationSettingsUpdate) -> VerificationSettingsResponse:
    config = get_app_config()
    provider = request.provider.strip().lower()
    if provider not in model_settings.PROVIDERS:
        raise HTTPException(status_code=400, detail="Unsupported model provider.")
    try:
        previous = model_settings.saved_profile(config.root_dir, provider)
        effective_key = request.api_key.strip() or previous.get("api_key", "")
        effective_base = request.api_base.strip() if request.api_base is not None else previous.get("api_base", "")
        _normalize_overrides(
            provider=provider, api_key=effective_key, api_base=effective_base,
            model=request.model, temperature=None, max_tokens=None, topk=None,
        )
        if not request.model.strip():
            raise HTTPException(status_code=400, detail="Model name is required.")
        model_settings.save(
            config.root_dir, provider, request.model.strip(),
            api_key=request.api_key.strip(), api_base=effective_base,
        )
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return verification_settings()


@APP.get("/api/v1/system-settings")
def get_system_settings() -> dict[str, Any]:
    config = get_app_config()
    return system_settings.read_system_settings(config)


@APP.put("/api/v1/system-settings")
def update_system_settings(request: SystemSettingsUpdate) -> dict[str, Any]:
    config = get_app_config()
    payload = request.model_dump(exclude_none=True)
    previous_embed = str(config.embed_model_path)
    try:
        updated = system_settings.save_system_settings(config, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if str(get_app_config().embed_model_path) != previous_embed:
        with EMBEDDER_LOCK:
            EMBEDDER_CACHE.clear()
    return updated


@APP.post("/api/v1/system-settings/test-llm")
async def test_system_llm_connection(request: LlmConnectionTestRequest) -> dict[str, Any]:
    config = get_app_config()
    try:
        return await run_in_threadpool(
            system_settings.test_llm_connection,
            config,
            provider=request.provider,
            model=request.model,
            api_key=request.api_key,
            api_base=request.api_base,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@APP.get("/api/v1/system-settings/diagnostics")
async def get_system_diagnostics() -> dict[str, Any]:
    config = get_app_config()
    return await run_in_threadpool(
        system_settings.collect_environment_diagnostics,
        config,
        {**_KB_CONFIG, "cnas": _CNAS_KB_CONFIG},
    )


@APP.get("/api/v1/overview")
def overview() -> dict[str, Any]:
    root = get_app_config().ensure_directories().local_pdf_dir
    with TASK_LOCK:
        active_ids = set(TASKS)
    task_store.mark_interrupted(root, active_ids)
    items, total = task_store.list_tasks(root, limit=8)
    counts = {state: 0 for state in ("pending", "running", "completed", "failed", "cancelled", "cancelling")}
    counts.update(task_store.status_counts(root))
    return {"total": total, "counts": counts, "recent": [_serialize_task(item).model_dump() for item in items]}


@APP.get("/api/v1/analytics")
def analytics(start: Optional[str] = None, end: Optional[str] = None, instrument: str = "") -> dict[str, Any]:
    today = datetime.now(timezone(timedelta(hours=8))).date()
    try:
        end_date = date.fromisoformat(end) if end else today
        start_date = date.fromisoformat(start) if start else end_date - timedelta(days=29)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD") from exc
    if start_date > end_date or (end_date - start_date).days > 366:
        raise HTTPException(status_code=400, detail="日期范围应为 1 至 367 天")
    root = get_app_config().ensure_directories().local_pdf_dir
    with TASK_LOCK:
        active_ids = set(TASKS)
    task_store.mark_interrupted(root, active_ids)
    return build_analytics(
        task_store.analytics_rows(root),
        start=start_date.isoformat(), end=end_date.isoformat(), instrument=instrument.strip(),
    )


@APP.post("/api/v1/tasks/verify", response_model=TaskCreateResponse, status_code=202)
async def submit_verification_task(
    file: UploadFile = File(...),
    provider: str = Form(default="server"),
    api_key: Optional[str] = Form(default=None),
    api_base: Optional[str] = Form(default=None),
    model: Optional[str] = Form(default=None),
    temperature: Optional[float] = Form(default=None),
    max_tokens: Optional[int] = Form(default=None),
    topk: Optional[int] = Form(default=None),
    dry_run: bool = Form(default=False),
) -> TaskCreateResponse:
    filename = _safe_filename(file.filename)
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    config = get_app_config()
    try:
        previous = model_settings.saved_profile(config.root_dir, provider.strip().lower())
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    overrides = _normalize_overrides(
        provider=provider,
        api_key=api_key or previous.get("api_key"),
        api_base=api_base or previous.get("api_base"),
        model=model or previous.get("model"),
        temperature=temperature,
        max_tokens=max_tokens,
        topk=topk,
    )

    config = config.ensure_directories()
    upload_bytes = await file.read()
    if not upload_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    record_id = str(uuid4())
    # Keep the certificate stem intact so the production parser can reuse
    # ``local_md/<certificate>.md`` and ``local_json/<certificate>.json`` caches,
    # and so reports keep the stable ``Report_<certificate>.md`` name.  The
    # per-task directory still prevents concurrent uploads from overwriting
    # each other's source PDF.
    task_upload_dir = config.local_pdf_dir / record_id
    task_upload_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = task_upload_dir / filename
    pdf_path.write_bytes(upload_bytes)

    record_id = _create_task_record(
        task_id=record_id,
        pdf_path=pdf_path,
        original_name=filename,
        config=config,
    )
    _update_task(record_id, config_overrides=overrides)
    if dry_run:
        _complete_dry_run_task(record_id)
    else:
        _submit_verification_task(record_id)

    return TaskCreateResponse(
        task_id=record_id,
        status="completed" if dry_run else "pending",
        filename=filename,
        status_url=f"/api/v1/tasks/{record_id}",
        report_url=f"/api/v1/tasks/{record_id}/report",
        dry_run=dry_run,
    )


@APP.get("/api/v1/tasks/{task_id}", response_model=TaskStatusResponse)
def get_task_status(task_id: str) -> TaskStatusResponse:
    return _serialize_task(_get_task(task_id))


@APP.post("/api/v1/tasks/{task_id}/cancel", response_model=CancelResponse)
def cancel_task(task_id: str) -> CancelResponse:
    task = _get_task(task_id)
    if task["status"] in {"completed", "failed", "cancelled"}:
        return CancelResponse(task_id=task_id, status=task["status"])

    task["stop_event"].set()
    _update_task(task_id, status="cancelling", current_step="cancelling")
    return CancelResponse(task_id=task_id, status="cancelling")


def _delete_task_records(task_ids: list[str], config: AppConfig) -> dict[str, Any]:
    root = config.local_pdf_dir
    missing: list[str] = []
    blocked: list[str] = []
    for task_id in task_ids:
        record = task_store.get(root, task_id)
        if record is None:
            missing.append(task_id)
        elif record["status"] in {"pending", "running", "cancelling"}:
            blocked.append(task_id)
    if blocked:
        raise HTTPException(status_code=409, detail=f"任务 {blocked[0]} 正在运行，请先取消后再删除")
    if missing and len(missing) == len(task_ids):
        raise HTTPException(status_code=404, detail=f"Task not found: {missing[0]}")
    removed = task_store.delete_tasks(root, [task_id for task_id in task_ids if task_id not in missing])
    for item in removed:
        with TASK_LOCK:
            TASKS.pop(item["task_id"], None)
        _remove_record_files(root, item)
    return {"deleted": [item["task_id"] for item in removed], "missing": missing}


@APP.delete("/api/v1/tasks/{task_id}")
def delete_task(task_id: str) -> dict[str, Any]:
    return _delete_task_records([task_id], get_app_config().ensure_directories())


@APP.post("/api/v1/tasks/delete")
def delete_tasks(request: DeleteTasksRequest) -> dict[str, Any]:
    task_ids = [task_id for task_id in dict.fromkeys(request.task_ids) if task_id]
    if not task_ids:
        raise HTTPException(status_code=400, detail="至少选择一个任务")
    return _delete_task_records(task_ids, get_app_config().ensure_directories())


@APP.get("/api/v1/tasks/{task_id}/report", response_model=ReportResponse)
def get_task_report(task_id: str) -> ReportResponse:
    task = _get_task(task_id)
    if task["status"] not in {"completed", "cancelled"}:
        raise HTTPException(
            status_code=409,
            detail=f"Task {task_id} is not finished yet. Current status: {task['status']}.",
        )
    if not task.get("report"):
        raise HTTPException(status_code=404, detail=f"Report not found for task: {task_id}")

    return ReportResponse(
        task_id=task_id,
        status=task["status"],
        report=separate_markdown_tables(task["report"]),
        report_path=task.get("report_path"),
    )


@APP.get("/api/v1/tasks/{task_id}/pdf")
def get_task_pdf(task_id: str) -> FileResponse:
    task = _get_task(task_id)
    path = Path(task["pdf_path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="PDF source not found")
    return FileResponse(path, media_type="application/pdf", filename=task["filename"], content_disposition_type="inline")


@APP.get("/api/v1/tasks/{task_id}/checks")
def get_task_checks(task_id: str) -> dict[str, Optional[str]]:
    checks = _get_task(task_id).get("checks") or {}
    return {name: separate_markdown_tables(text) if text else text for name, text in checks.items()}


@APP.post("/api/v1/tasks/{task_id}/review", response_model=TaskStatusResponse)
def review_task(task_id: str, request: ReviewRequest) -> TaskStatusResponse:
    if request.status not in {"confirmed", "rejected", "needs_followup"}:
        raise HTTPException(status_code=400, detail="Invalid review status")
    if not request.note.strip():
        raise HTTPException(status_code=400, detail="Review note is required")
    if not request.reviewer.strip():
        raise HTTPException(status_code=400, detail="Reviewer is required")
    task = _get_task(task_id)
    if task["status"] != "completed":
        raise HTTPException(status_code=409, detail="Only completed tasks can be reviewed")
    with TASK_LOCK:
        live = TASKS.get(task_id)
        if live:
            live.update(review_status=request.status, review_note=request.note.strip(), reviewed_at=_utc_now())
            live["updated_at"] = _utc_now()
            task = live
        else:
            task.update(review_status=request.status, review_note=request.note.strip(), reviewed_at=_utc_now())
            task["updated_at"] = _utc_now()
        task_store.save(Path(task["pdf_path"]).parent.parent, task)
        task_store.add_review(
            Path(task["pdf_path"]).parent.parent, task_id=task_id,
            status=request.status, note=request.note.strip(), reviewer=request.reviewer.strip(),
            created_at=task["reviewed_at"],
        )
    return _serialize_task(task)


@APP.get("/api/v1/tasks/{task_id}/reviews")
def get_task_reviews(task_id: str) -> list[dict[str, Any]]:
    task = _get_task(task_id)
    return task_store.list_reviews(Path(task["pdf_path"]).parent.parent, task_id)


# ── 知识库同步 ────────────────────────────────────────

_KB_CONFIG: dict[str, dict[str, str]] = {
    "temperature": {
        "db_dir_env": "TEMPERATURE_DB_DIR",
        "db_dir_default": "vector_db/temperature",
        "collection": "temperature_data",
        "id_column": "id",
        "text_column": "content",
        "label": "温度条件",
    },
    "address": {
        "db_dir_env": "ADDRESS_DB_DIR",
        "db_dir_default": "vector_db/address",
        "collection": "calibration_address",
        "id_column": "id",
        "text_column": "content",
        "label": "校准地点",
    },
    "general_cycle": {
        "db_dir_env": "GENERAL_CYCLE_DB_DIR",
        "db_dir_default": "vector_db/general_cycle",
        "collection": "general_cycle_data",
        "id_column": "id",
        "text_column": "content",
        "label": "通用周期",
    },
    "huawei_cycle": {
        "db_dir_env": "HUAWEI_CYCLE_DB_DIR",
        "db_dir_default": "vector_db/huawei_cycle",
        "collection": "huawei_cycle_data",
        "id_column": "id",
        "text_column": "content",
        "label": "华为周期",
    },
}


_CNAS_KB_CONFIG = {
    "db_dir_env": "CNAS_DB_DIR",
    "db_dir_default": "vector_db/cnas_calibration",
    "collection": "calibration_data",
    "label": "CNAS能力",
}


@APP.get("/api/v1/knowledge-base/status")
def knowledge_base_status() -> list[dict[str, Any]]:
    return describe_catalog(
        get_app_config().root_dir, {**_KB_CONFIG, "cnas": _CNAS_KB_CONFIG}
    )


@APP.get("/api/v1/knowledge-base/search")
def search_knowledge_base(kb_type: str, query: str, limit: int = 5) -> dict[str, Any]:
    specs = {**_KB_CONFIG, "cnas": _CNAS_KB_CONFIG}
    if kb_type not in specs:
        raise HTTPException(status_code=400, detail="未知知识库类型")
    query = query.strip()
    if not query or len(query) > 200:
        raise HTTPException(status_code=400, detail="请输入不超过 200 字的检索内容")
    catalog = next(item for item in knowledge_base_status() if item["type"] == kb_type)
    if not catalog["usable"]:
        raise HTTPException(status_code=409, detail="该知识库尚无可检索条目")
    config = get_app_config()
    spec = specs[kb_type]
    configured = Path(os.getenv(spec["db_dir_env"], spec["db_dir_default"]))
    directory = configured if configured.is_absolute() else config.root_dir / configured
    try:
        from langchain_app.core.vector_db import VectorDatabase

        db = VectorDatabase(
            collection_name=catalog["collection"],
            persist_directory=str(directory),
            embedding_function=_get_shared_embedder(str(config.embed_model_path)),
        )
        matches = db.similarity_search_with_score(query, k=max(1, min(limit, 10)))
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"知识库检索失败：{exc}") from exc
    hits = []
    for document, score in matches:
        metadata = document.metadata or {}
        source = next((str(metadata[key]) for key in ("source_file", "FILE_CODE", "file_code", "依据") if metadata.get(key)), "未标注来源")
        hits.append({"content": document.page_content[:900], "source": source, "distance": round(float(score), 4)})
    return {"type": kb_type, "query": query, "used_fallback": db.last_search_used_fallback, "hits": hits}


class SyncResponse(BaseModel):
    success: bool
    kb_version: str
    kb_type: str
    collection: str
    changes: dict[str, int] = Field(default_factory=dict)
    validation_warnings: list[str] = Field(default_factory=list)
    error_message: str = ""
    duration_seconds: float = 0.0
    total_after_sync: int = 0
    needs_rebuild: bool = False


class CnasSyncRequest(BaseModel):
    parse_id: str
    kb_version: str = ""


@APP.post("/api/v1/knowledge-base/cnas/parse")
async def parse_cnas_upload(
    file: UploadFile = File(...),
    force_reparse: bool = Form(default=False),
) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="仅支持 PDF 文件")
    config = get_app_config()
    parse_id = str(uuid4())
    upload_dir = config.local_pdf_dir / "_cnas_uploads" / parse_id
    upload_dir.mkdir(parents=True, exist_ok=True)
    filename = _safe_filename(file.filename)
    pdf_path = upload_dir / filename
    pdf_path.write_bytes(await file.read())
    if pdf_path.stat().st_size == 0:
        raise HTTPException(status_code=400, detail="PDF 文件为空")
    try:
        from langchain_app.services.cnas_parser import build_cnas_preview, parse_cnas_pdf_detailed

        parsed = await run_in_threadpool(
            parse_cnas_pdf_detailed, pdf_path, config, lang="ch",
            force_reparse=force_reparse, use_cache=True, persist_intermediate=True,
        )
        preview = build_cnas_preview(parsed.records)
        if not preview["total"] or parsed.intermediate_path is None:
            raise ValueError("未解析到可入库的 CNAS 能力记录")
        intermediate = parsed.intermediate_path.resolve()
        trusted_dir = Path(config.cnas_intermediate_dir or config.local_json_dir / "cnas").resolve()
        if not intermediate.is_relative_to(trusted_dir):
            raise ValueError("解析中间文件路径不在配置目录内")
        cnas_uploads.save_manifest(config.local_pdf_dir, parse_id, {
            "filename": filename, "intermediate_path": str(intermediate),
        })
        return {
            "parse_id": parse_id, "filename": filename, "preview": preview,
            "backend": parsed.backend, "cache_hit": parsed.cache_hit,
            "warnings": [str(item) for item in (parsed.quality or {}).get("warnings", [])],
        }
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"CNAS PDF 解析失败：{exc}") from exc


@APP.post("/api/v1/knowledge-base/cnas/sync", response_model=SyncResponse)
async def sync_cnas_upload(request: CnasSyncRequest) -> SyncResponse:
    config = get_app_config()
    try:
        manifest = cnas_uploads.load_manifest(config.local_pdf_dir, request.parse_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    intermediate = Path(manifest["intermediate_path"]).resolve()
    trusted_dir = Path(config.cnas_intermediate_dir or config.local_json_dir / "cnas").resolve()
    if not intermediate.is_relative_to(trusted_dir):
        raise HTTPException(status_code=400, detail="无效的 CNAS 中间文件路径")

    def execute_sync():
        from langchain_app.services.cnas_intermediate import cnas_intermediate_is_stale, load_cnas_records
        from langchain_app.retrieval.sync.sync_api import run_sync

        with CNAS_SYNC_LOCK:
            latest = cnas_uploads.load_manifest(config.local_pdf_dir, request.parse_id)
            if latest.get("synced_at"):
                raise ValueError("该解析结果已同步，请重新上传 PDF 发起新任务")
            parsed = load_cnas_records(intermediate)
            stale, reason = cnas_intermediate_is_stale(parsed.provenance, config)
            if stale:
                raise ValueError(reason)
            if not parsed.records:
                raise ValueError("中间文件没有可入库的记录")
            cfg = _CNAS_KB_CONFIG
            configured = Path(os.getenv(cfg["db_dir_env"], cfg["db_dir_default"]))
            directory = configured if configured.is_absolute() else config.root_dir / configured
            result = run_sync(
                config, db_dir=str(directory), collection=cfg["collection"],
                source_records=parsed.records, kb_version=request.kb_version.strip() or None,
                source_type="cnas",
                source_file=str(parsed.provenance.get("source_pdf_name") or manifest["filename"]),
            )
            if result.success:
                cnas_uploads.save_manifest(config.local_pdf_dir, request.parse_id, {
                    **latest, "synced_at": _utc_now(),
                })
            return result

    try:
        result = await run_in_threadpool(execute_sync)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"CNAS 同步失败：{exc}") from exc
    return SyncResponse(
        success=result.success, kb_version=result.kb_version,
        kb_type="cnas", collection=_CNAS_KB_CONFIG["collection"],
        changes={
            "adds": len(result.changes.adds),
            "updates": len(result.changes.updates),
            "deletes": len(result.changes.deletes),
        } if result.changes else {},
        validation_warnings=result.validation_warnings,
        error_message=result.error_message,
        duration_seconds=result.duration_seconds,
        total_after_sync=result.total_after_sync,
        needs_rebuild=result.needs_rebuild,
    )


@APP.post("/api/v1/knowledge-base/sync", response_model=SyncResponse)
async def sync_knowledge_base(
    file: UploadFile = File(...),
    kb_type: str = Form(...),
    kb_version: Optional[str] = Form(default=None),
    sheet_name: str = Form(default=""),
    id_column: Optional[str] = Form(default=None),
    text_column: Optional[str] = Form(default=None),
) -> SyncResponse:
    """上传知识库 Excel 并执行增量同步。"""
    if kb_type not in _KB_CONFIG:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown kb_type: {kb_type}. Supported: {', '.join(_KB_CONFIG.keys())}",
        )

    if not file.filename or not file.filename.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="Only Excel files (.xlsx/.xls) are supported.")

    cfg = _KB_CONFIG[kb_type]
    resolve_id_column = id_column or cfg["id_column"]
    resolve_text_column = text_column or cfg["text_column"]

    try:
        from langchain_app.retrieval.sync.sync_api import read_excel_records, run_sync
        from langchain_app.utils.config import get_app_config

        config = get_app_config()

        # 解析 db_dir
        db_dir = os.getenv(cfg["db_dir_env"], str(config.root_dir / cfg["db_dir_default"]))

        # 保存上传文件
        upload_dir = config.local_pdf_dir / "_kb_uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        upload_path = upload_dir / _safe_filename(file.filename)
        upload_path.write_bytes(await file.read())

        # 从 Excel 构建记录
        try:
            records, source_file = read_excel_records(
                str(upload_path),
                sheet_name=sheet_name,
                id_column=resolve_id_column,
                text_column=resolve_text_column,
                kb_type=kb_type,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not records:
            raise HTTPException(status_code=400, detail="工作表中没有可导入的记录，请检查数据行。")

        # 执行同步
        result = run_sync(
            config,
            db_dir=db_dir,
            collection=cfg["collection"],
            source_records=records,
            kb_version=kb_version,
            source_type=kb_type if source_file else "",
            source_file=source_file,
        )

        return SyncResponse(
            success=result.success,
            kb_version=result.kb_version,
            kb_type=kb_type,
            collection=cfg["collection"],
            changes={
                "adds": len(result.changes.adds),
                "updates": len(result.changes.updates),
                "deletes": len(result.changes.deletes),
            }
            if result.changes
            else {},
            validation_warnings=result.validation_warnings,
            error_message=result.error_message,
            duration_seconds=result.duration_seconds,
            total_after_sync=result.total_after_sync,
            needs_rebuild=result.needs_rebuild,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@APP.get("/{full_path:path}", include_in_schema=False)
def serve_spa_fallback(full_path: str) -> FileResponse:
    if (
        not _serve_frontend_enabled()
        or full_path.startswith("api/")
        or full_path in {"api", "docs", "redoc", "openapi.json"}
    ):
        raise HTTPException(status_code=404, detail="Not Found")
    dist_dir = (get_app_config().root_dir / "frontend" / "dist").resolve()
    if not (dist_dir / "index.html").is_file():
        raise HTTPException(status_code=404, detail="Not Found")
    if full_path:
        candidate = (dist_dir / full_path).resolve()
        if candidate.is_relative_to(dist_dir) and candidate.is_file():
            if candidate.suffix.lower() == ".mjs":
                return FileResponse(candidate, media_type="application/javascript")
            return FileResponse(candidate)
    return FileResponse(dist_dir / "index.html")


app = APP
