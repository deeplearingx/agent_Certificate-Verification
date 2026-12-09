from __future__ import annotations

import json
import os
import sys
import tempfile
import types
from pathlib import Path

from langchain_app.services.parsing import (
    _MineruProgressFeed,
    _mineru_pipeline_available,
    pdf_to_md_first_step,
)
from langchain_app.utils import AppConfig
from langchain_app.utils.runtime_cache import resolve_mineru_backend


def test_mineru_worker_mode_does_not_import_native_parser_in_parent(monkeypatch):
    import importlib
    from langchain_app.services import parsing

    imported = []
    sentinel = object()
    monkeypatch.setattr(importlib, "import_module", lambda name: imported.append(name) or sentinel)
    monkeypatch.setenv("DOC_VERIFICATION_MINERU_SUBPROCESS", "1")
    assert parsing._load_pdf_md_module() is None
    assert imported == []
    monkeypatch.setenv("DOC_VERIFICATION_MINERU_SUBPROCESS", "0")
    assert parsing._load_pdf_md_module() is sentinel
    assert imported == ["pdf_md"]


def test_mineru_worker_log_is_outside_ephemeral_output_dir(tmp_path):
    from langchain_app.services import parsing

    mineru_tmp_root = tmp_path / "mineru-output"
    mineru_tmp_root.mkdir()
    with tempfile.TemporaryDirectory(dir=mineru_tmp_root) as output_dir:
        output_path = Path(output_dir)
        log_path = parsing._mineru_worker_log_path(output_path)
        log_path.write_text("worker log", encoding="utf-8")

    assert not output_path.exists()
    assert log_path.exists()
    assert output_path not in log_path.parents
    log_path.unlink()


def test_pdf_to_md_timeout_fallback_survives_open_worker_log(tmp_path, monkeypatch):
    from langchain_app.services import parsing

    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    monkeypatch.setitem(sys.modules, "pdf_md", types.SimpleNamespace())
    opened_logs = []

    def timeout_with_open_log(_module, *, output_dir, **_kwargs):
        log_path = parsing._mineru_worker_log_path(Path(output_dir))
        log_stream = log_path.open("w", encoding="utf-8")
        log_stream.write("parse timed out")
        log_stream.flush()
        opened_logs.append((log_path, log_stream))
        raise TimeoutError("MinerU parse timed out")

    def write_fallback(_pdf_path: Path, dst_md_path: Path) -> Path:
        dst_md_path.write_text(
            "<!-- PDF_PARSE_FALLBACK: pymupdf-text -->\\n",
            encoding="utf-8",
        )
        return dst_md_path

    monkeypatch.setattr(parsing, "_run_pdf_md_parse_with_capture", timeout_with_open_log)
    monkeypatch.setattr(parsing, "_write_pymupdf_text_fallback", write_fallback)

    try:
        result = pdf_to_md_first_step(pdf_path, config)
        assert result == config.local_md_dir / "sample.md"
        assert "PDF_PARSE_FALLBACK" in result.read_text(encoding="utf-8")
        assert opened_logs and opened_logs[0][1].closed is False
    finally:
        for log_path, log_stream in opened_logs:
            log_stream.close()
            log_path.unlink(missing_ok=True)


def test_source_matched_cache_rejects_pymupdf_text_fallback(tmp_path):
    from langchain_app.services import parsing

    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 source")
    md_path = tmp_path / "sample.md"
    md_path.write_text(
        "<!-- PDF_PARSE_FALLBACK: pymupdf-text -->\\ntext only",
        encoding="utf-8",
    )
    metadata = {
        "source_sha256": parsing._sha256_file(pdf_path),
        "source_size": pdf_path.stat().st_size,
        "parser_config": {"backend": "pymupdf-text"},
    }
    parsing._pdf_md_cache_meta_path(md_path).write_text(
        json.dumps(metadata),
        encoding="utf-8",
    )

    assert not parsing._pdf_md_cache_source_matches(md_path, metadata)


def test_pdf_to_md_worker_path_does_not_import_pdf_md_in_parent(tmp_path, monkeypatch):
    import importlib
    from langchain_app.services import parsing

    config = _build_config(tmp_path)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    monkeypatch.setenv("DOC_VERIFICATION_MINERU_SUBPROCESS", "1")
    real_import = importlib.import_module

    def guarded_import(name, *args, **kwargs):
        assert name != "pdf_md", "native parser was imported in the parent"
        return real_import(name, *args, **kwargs)

    def fake_worker(module, *, output_dir, **kwargs):
        assert module is None
        (Path(output_dir) / "sample.md").write_text("# parsed", encoding="utf-8")
        return ""

    monkeypatch.setattr(importlib, "import_module", guarded_import)
    monkeypatch.setattr(parsing, "_run_pdf_md_parse_in_subprocess", fake_worker)
    assert pdf_to_md_first_step(pdf_path, config).read_text(encoding="utf-8") == "# parsed"


def _hybrid_backend() -> str:
    return resolve_mineru_backend("hybrid-auto-engine")


def _build_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        root_dir=tmp_path,
        api_key="test-key",
        api_base="https://api.example.com",
        model="deepseek-chat",
        temperature=0.1,
        max_tokens=1024,
        topk=12,
        batch_size=4,
        max_workers=2,
        embed_model_path=str(tmp_path / "models"),
        cnas_db_dir=str(tmp_path / "vector_db" / "cnas_calibration"),
        temperature_db_dir=str(tmp_path / "vector_db" / "temperature"),
        general_cycle_db_dir=str(tmp_path / "vector_db" / "general_cycle"),
        huawei_cycle_db_dir=str(tmp_path / "vector_db" / "huawei_cycle"),
        address_db_dir=str(tmp_path / "vector_db" / "address"),
        cnas_collection="calibration_data",
        address_collection="calibration_address",
        default_cycle="12个月",
        use_llm_verification=True,
        use_llm_location_check=True,
        must_match_threshold=0.45,
        optional_match_threshold=0.4,
        llm_temperature=0.0,
        llm_max_tokens=256,
        local_pdf_dir=tmp_path / "local_pdf",
        local_md_dir=tmp_path / "local_md",
        local_json_dir=tmp_path / "local_json",
        final_reports_dir=tmp_path / "final_reports",
        reports_dir=tmp_path / "reports",
    )


class _Hooks:
    def __init__(self) -> None:
        self.errors: list[str] = []

    def emit_status(self, _message: str) -> None:
        pass

    def emit_progress(self, _value: int) -> None:
        pass

    def emit_info(self, _message: str) -> None:
        pass

    def emit_error(self, message: str) -> None:
        self.errors.append(message)


def test_pdf_to_md_first_step_uses_hybrid_pytorch_without_forwarding_offload_folder(tmp_path, monkeypatch):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")

    seen: dict[str, str] = {}

    def fake_parse_doc_md_only(*, path_list, output_dir, lang, backend, method, **kwargs):
        seen["backend"] = backend
        seen["output_dir"] = output_dir
        seen["offload_folder"] = str(kwargs.get("offload_folder") or "")
        seen["lmdeploy_backend"] = str(kwargs.get("lmdeploy_backend") or "")
        seen["hybrid_batch_ratio"] = str(os.getenv("MINERU_HYBRID_BATCH_RATIO") or "")
        seen["processing_window_size"] = str(os.getenv("MINERU_PROCESSING_WINDOW_SIZE") or "")
        seen["model_source"] = str(os.getenv("MINERU_MODEL_SOURCE") or "")
        seen["cuda_alloc_conf"] = str(os.getenv("PYTORCH_CUDA_ALLOC_CONF") or "")
        md_path = Path(output_dir) / "sample.md"
        md_path.write_text("# parsed", encoding="utf-8")

    fake_module = types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only)
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)
    monkeypatch.setattr("langchain_app.core.embedding_loader.sys.platform", "linux")
    monkeypatch.delenv("MINERU_MODEL_SOURCE", raising=False)

    md_path = pdf_to_md_first_step(pdf_path, config)

    assert md_path == config.local_md_dir / "sample.md"
    assert md_path.read_text(encoding="utf-8") == "# parsed"
    assert seen["backend"] == _hybrid_backend()
    assert seen["offload_folder"] == ""
    assert seen["lmdeploy_backend"] == "pytorch"
    assert seen["hybrid_batch_ratio"] == "1"
    assert seen["processing_window_size"] == "16"
    assert seen["model_source"] == "modelscope"
    assert seen["cuda_alloc_conf"] == "expandable_segments:True"
    cache_meta = json.loads((config.local_md_dir / "sample.md.meta.json").read_text(encoding="utf-8"))
    assert cache_meta["parser_config"]["backend"] == _hybrid_backend()


def test_pdf_to_md_text_fallback_records_actual_backend_and_retries_mineru(tmp_path, monkeypatch):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    calls: list[str] = []

    def fake_parse_doc_md_only(*, backend, **_kwargs):
        calls.append(backend)
        raise RuntimeError("MinerU unavailable")

    def fake_text_fallback(_pdf_path: Path, dst_md_path: Path) -> Path:
        dst_md_path.write_text("<!-- PDF_PARSE_FALLBACK: pymupdf-text -->\n", encoding="utf-8")
        return dst_md_path

    monkeypatch.setitem(
        sys.modules,
        "pdf_md",
        types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only),
    )
    monkeypatch.setattr(
        "langchain_app.services.parsing._write_pymupdf_text_fallback",
        fake_text_fallback,
    )

    assert pdf_to_md_first_step(pdf_path, config) == config.local_md_dir / "sample.md"
    cache_meta = json.loads((config.local_md_dir / "sample.md.meta.json").read_text(encoding="utf-8"))
    assert cache_meta["parser_config"]["backend"] == "pymupdf-text"

    assert pdf_to_md_first_step(pdf_path, config) == config.local_md_dir / "sample.md"
    assert calls == [_hybrid_backend(), _hybrid_backend()]


def test_pdf_to_md_first_step_keeps_optional_mineru_debug_artifacts(
    tmp_path,
    monkeypatch,
):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    parse_calls = 0

    def fake_parse_doc_md_only(
        *,
        path_list,
        output_dir,
        lang,
        backend,
        method,
        **kwargs,
    ):
        nonlocal parse_calls
        parse_calls += 1
        Path(output_dir, "sample.md").write_text(
            "# parsed",
            encoding="utf-8",
        )
        debug_root = Path(kwargs["debug_output_dir"])
        debug_dir = debug_root / "sample"
        debug_dir.mkdir(parents=True, exist_ok=True)
        (debug_dir / "middle.json").write_text(
            '{"pdf_info": []}',
            encoding="utf-8",
        )
        (debug_dir / "model.json").write_text(
            "[]",
            encoding="utf-8",
        )

    monkeypatch.setenv("MINERU_KEEP_DEBUG_ARTIFACTS", "1")
    fake_module = types.SimpleNamespace(
        parse_doc_md_only=fake_parse_doc_md_only,
    )
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)
    monkeypatch.setattr(
        "langchain_app.core.embedding_loader.sys.platform",
        "linux",
    )

    first_md_path = pdf_to_md_first_step(pdf_path, config)
    second_md_path = pdf_to_md_first_step(pdf_path, config)

    assert first_md_path == config.local_md_dir / "sample.md"
    assert second_md_path == first_md_path
    assert parse_calls == 1
    debug_dir = config.local_md_dir / ".debug" / "sample"
    assert json.loads(
        (debug_dir / "middle.json").read_text(encoding="utf-8")
    ) == {"pdf_info": []}
    assert json.loads(
        (debug_dir / "model.json").read_text(encoding="utf-8")
    ) == []
    cache_meta = json.loads(
        (config.local_md_dir / "sample.md.meta.json").read_text(
            encoding="utf-8"
        )
    )
    assert (
        cache_meta["parser_config"]["keep_debug_artifacts"]
        is True
    )


def test_pdf_to_md_debug_mode_rebuilds_when_debug_artifact_is_missing(
    tmp_path,
    monkeypatch,
):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    parse_calls = 0

    def fake_parse_doc_md_only(
        *,
        path_list,
        output_dir,
        lang,
        backend,
        method,
        **kwargs,
    ):
        nonlocal parse_calls
        parse_calls += 1
        Path(output_dir, "sample.md").write_text(
            "# parsed",
            encoding="utf-8",
        )
        debug_dir = Path(kwargs["debug_output_dir"]) / "sample"
        debug_dir.mkdir(parents=True, exist_ok=True)
        (debug_dir / "middle.json").write_text(
            '{"pdf_info": []}',
            encoding="utf-8",
        )
        (debug_dir / "model.json").write_text(
            "[]",
            encoding="utf-8",
        )

    monkeypatch.setenv("MINERU_KEEP_DEBUG_ARTIFACTS", "true")
    fake_module = types.SimpleNamespace(
        parse_doc_md_only=fake_parse_doc_md_only,
    )
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)
    monkeypatch.setattr(
        "langchain_app.core.embedding_loader.sys.platform",
        "linux",
    )

    pdf_to_md_first_step(pdf_path, config)
    (
        config.local_md_dir
        / ".debug"
        / "sample"
        / "model.json"
    ).unlink()
    pdf_to_md_first_step(pdf_path, config)

    assert parse_calls == 2


def test_pdf_to_md_first_step_skips_expandable_segments_on_windows(tmp_path, monkeypatch):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")

    seen: dict[str, str] = {}

    def fake_parse_doc_md_only(*, path_list, output_dir, lang, backend, method, **kwargs):
        seen["cuda_alloc_conf"] = str(os.getenv("PYTORCH_CUDA_ALLOC_CONF") or "")
        md_path = Path(output_dir) / "sample.md"
        md_path.write_text("# parsed", encoding="utf-8")

    monkeypatch.delenv("PYTORCH_CUDA_ALLOC_CONF", raising=False)
    monkeypatch.setattr("langchain_app.core.embedding_loader.sys.platform", "win32")
    fake_module = types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only)
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)

    md_path = pdf_to_md_first_step(pdf_path, config)

    assert md_path == config.local_md_dir / "sample.md"
    assert seen["cuda_alloc_conf"] == ""


def test_pdf_to_md_first_step_keeps_user_mineru_runtime_overrides(tmp_path, monkeypatch):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")

    seen: dict[str, str] = {}

    def fake_parse_doc_md_only(*, path_list, output_dir, lang, backend, method, **kwargs):
        seen["hybrid_batch_ratio"] = str(os.getenv("MINERU_HYBRID_BATCH_RATIO") or "")
        seen["processing_window_size"] = str(os.getenv("MINERU_PROCESSING_WINDOW_SIZE") or "")
        seen["model_source"] = str(os.getenv("MINERU_MODEL_SOURCE") or "")
        md_path = Path(output_dir) / "sample.md"
        md_path.write_text("# parsed", encoding="utf-8")

    monkeypatch.setenv("MINERU_HYBRID_BATCH_RATIO", "3")
    monkeypatch.setenv("MINERU_PROCESSING_WINDOW_SIZE", "8")
    monkeypatch.setenv("MINERU_MODEL_SOURCE", "local")
    fake_module = types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only)
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)

    md_path = pdf_to_md_first_step(pdf_path, config)

    assert md_path == config.local_md_dir / "sample.md"
    assert seen["hybrid_batch_ratio"] == "3"
    assert seen["processing_window_size"] == "8"
    assert seen["model_source"] == "local"


def test_pdf_to_md_first_step_reports_real_mineru_error_when_parse_raises(tmp_path, monkeypatch):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    hooks = _Hooks()

    def fake_parse_doc_md_only(**_kwargs):
        raise ValueError("At least one submodule requires offload_folder")

    fake_module = types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only)
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)

    md_path = pdf_to_md_first_step(pdf_path, config, hooks=hooks)

    assert md_path is None
    assert hooks.errors
    assert "offload_folder" in hooks.errors[-1]


def test_pdf_to_md_first_step_keeps_hybrid_error_by_default_when_offload_runtime_error(tmp_path, monkeypatch):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")

    seen: list[tuple[str, str, str]] = []

    def fake_parse_doc_md_only(*, path_list, output_dir, lang, backend, method, **kwargs):
        seen.append((backend, method, str(kwargs.get("lmdeploy_backend") or "")))
        if backend == _hybrid_backend():
            raise ValueError(
                "At least one of the model submodule will be offloaded to disk, please pass along an `offload_folder`."
            )
        md_path = Path(output_dir) / "sample.md"
        md_path.write_text("# parsed via pipeline", encoding="utf-8")

    fake_module = types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only)
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)

    md_path = pdf_to_md_first_step(pdf_path, config)

    assert md_path is None
    assert seen == [(_hybrid_backend(), "auto", "pytorch")]


def test_pdf_to_md_first_step_retries_pipeline_only_when_explicitly_enabled(tmp_path, monkeypatch):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")

    seen: list[tuple[str, str, str]] = []

    def fake_parse_doc_md_only(*, path_list, output_dir, lang, backend, method, **kwargs):
        seen.append((backend, method, str(kwargs.get("lmdeploy_backend") or "")))
        if backend == _hybrid_backend():
            raise ValueError(
                "At least one of the model submodule will be offloaded to disk, please pass along an `offload_folder`."
            )
        md_path = Path(output_dir) / "sample.md"
        md_path.write_text("# parsed via pipeline", encoding="utf-8")

    monkeypatch.setenv("DOC_VERIFICATION_ALLOW_MINERU_PIPELINE_FALLBACK", "1")
    monkeypatch.setattr(
        "langchain_app.services.parsing._mineru_pipeline_available",
        lambda: True,
    )
    fake_module = types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only)
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)

    md_path = pdf_to_md_first_step(pdf_path, config)

    assert md_path == config.local_md_dir / "sample.md"
    assert md_path.read_text(encoding="utf-8") == "# parsed via pipeline"
    assert seen == [
        (_hybrid_backend(), "auto", "pytorch"),
        ("pipeline", "auto", ""),
    ]
    cache_meta = json.loads((config.local_md_dir / "sample.md.meta.json").read_text(encoding="utf-8"))
    assert cache_meta["parser_config"]["backend"] == "pipeline"


def test_pdf_to_md_first_step_retries_pipeline_on_cuda_oom_without_extra_flag(tmp_path, monkeypatch):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")

    seen: list[tuple[str, str, str]] = []

    def fake_parse_doc_md_only(*, path_list, output_dir, lang, backend, method, **kwargs):
        seen.append((backend, method, str(kwargs.get("lmdeploy_backend") or "")))
        if backend == _hybrid_backend():
            raise RuntimeError("torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 20.00 MiB")
        md_path = Path(output_dir) / "sample.md"
        md_path.write_text("# parsed via pipeline after oom", encoding="utf-8")

    monkeypatch.setattr(
        "langchain_app.services.parsing._mineru_pipeline_available",
        lambda: True,
    )
    fake_module = types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only)
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)

    md_path = pdf_to_md_first_step(pdf_path, config)

    assert md_path == config.local_md_dir / "sample.md"
    assert md_path.read_text(encoding="utf-8") == "# parsed via pipeline after oom"
    assert seen == [
        (_hybrid_backend(), "auto", "pytorch"),
        ("pipeline", "auto", ""),
    ]


def test_pdf_to_md_first_step_reports_cuda_oom_when_pipeline_backend_missing(tmp_path, monkeypatch):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    hooks = _Hooks()

    def fake_parse_doc_md_only(**_kwargs):
        raise RuntimeError("torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 20.00 MiB")

    monkeypatch.setattr(
        "langchain_app.services.parsing._mineru_pipeline_available",
        lambda: False,
    )
    fake_module = types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only)
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)

    md_path = pdf_to_md_first_step(pdf_path, config, hooks=hooks)

    assert md_path is None
    assert hooks.errors
    assert "out of memory" in hooks.errors[-1].lower()


def test_mineru_progress_feed_emits_window_progress_within_pdf_md_step():
    calls: list[tuple[str, object]] = []

    class Hooks:
        def emit_progress(self, value):
            calls.append(("progress", value))

        def emit_status(self, message):
            calls.append(("status", message))

        def emit_info(self, message):
            calls.append(("info", message))

    feed = _MineruProgressFeed(hooks=Hooks())
    feed.feed("Hybrid processing window 1/11: pages 1-16/169 (16 pages)\n")
    feed.feed("Hybrid processing window 10/11: pages 145-160/169 (16 pages)\n")
    feed.flush()

    progress_values = [value for name, value in calls if name == "progress"]
    # 窗口 1/11 -> 6，窗口 10/11 -> 8，均落在 PDF->MD 步骤的 [6, 9] 区间内。
    assert progress_values == [6, 8]

    infos = [value for name, value in calls if name == "info"]
    assert any("窗口 1/11" in str(value) for value in infos)
    assert any("窗口 10/11" in str(value) for value in infos)


def test_mineru_progress_feed_tolerates_no_hooks_and_tqdm_no_newline_lines():
    feed = _MineruProgressFeed(hooks=None)
    # tqdm 用 \r 更新进度、不带换行，不应抛错也不应阻塞解析。
    feed.feed("Processing pages: 10%|#         | 2/16\r")
    feed.feed("Hybrid processing window 1/11: pages 1-16/169 (16 pages)\n")
    feed.flush()

    assert feed._buffer == ""

    # 单个捕获流独立工作
    call_count = []

    class Hooks:
        def emit_progress(self, value):
            call_count.append(value)

    wrapped = _MineruProgressFeed(hooks=Hooks())
    wrapped.feed("VLM processing window 3/5: pages 33-48/80 (16 pages)\n")
    wrapped.flush()
    assert call_count == [6 + int(3 * (3 / 5))]


def test_mineru_pipeline_available_requires_successful_import(monkeypatch):
    required_modules = {
        "mineru.backend.pipeline.pipeline_analyze",
        "mineru.backend.pipeline.pipeline_middle_json_mkcontent",
        "mineru.backend.pipeline.model_json_to_middle_json",
    }

    monkeypatch.setattr(
        "langchain_app.services.parsing.importlib.util.find_spec",
        lambda module_name: object() if module_name in required_modules else None,
    )

    def fake_import_module(module_name: str):
        if module_name == "mineru.backend.pipeline.pipeline_middle_json_mkcontent":
            raise ImportError("broken pipeline install")
        return object()

    monkeypatch.setattr(
        "langchain_app.services.parsing.importlib.import_module",
        fake_import_module,
    )

    assert _mineru_pipeline_available() is False


def test_pdf_to_md_first_step_retries_pipeline_on_windows_pagefile_error(tmp_path, monkeypatch):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")

    seen: list[tuple[str, str, str]] = []

    def fake_parse_doc_md_only(*, path_list, output_dir, lang, backend, method, **kwargs):
        seen.append((backend, method, str(kwargs.get("lmdeploy_backend") or "")))
        if backend == _hybrid_backend():
            raise OSError("页面文件太小，无法完成操作。 (os error 1455)")
        md_path = Path(output_dir) / "sample.md"
        md_path.write_text("# parsed via pipeline after pagefile", encoding="utf-8")

    monkeypatch.setattr(
        "langchain_app.services.parsing._mineru_pipeline_available",
        lambda: True,
    )
    fake_module = types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only)
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)

    md_path = pdf_to_md_first_step(pdf_path, config)

    assert md_path == config.local_md_dir / "sample.md"
    assert md_path.read_text(encoding="utf-8") == "# parsed via pipeline after pagefile"
    assert seen == [
        (_hybrid_backend(), "auto", "pytorch"),
        ("pipeline", "auto", ""),
    ]


def test_pdf_to_md_first_step_retries_hybrid_page_by_page_after_internal_engine_error(tmp_path, monkeypatch):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")

    calls: list[tuple[str, int | None, int | None]] = []

    def fake_parse_doc_md_only(*, path_list, output_dir, lang, backend, method, **kwargs):
        start_page_id = kwargs.get("start_page_id")
        end_page_id = kwargs.get("end_page_id")
        calls.append((backend, start_page_id, end_page_id))
        md_path = Path(output_dir) / "sample.md"
        if start_page_id is None:
            print("ResponseType.INTERNAL_ENGINE_ERROR")
            md_path.write_text("# degraded", encoding="utf-8")
            return
        md_path.write_text(f"# page {start_page_id + 1}", encoding="utf-8")

    monkeypatch.setattr("langchain_app.services.parsing._count_pdf_pages", lambda _pdf_path: 3)
    fake_module = types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only)
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)

    md_path = pdf_to_md_first_step(pdf_path, config)

    assert md_path == config.local_md_dir / "sample.md"
    assert md_path.read_text(encoding="utf-8") == "# page 1\n\n# page 2\n\n# page 3"
    assert calls == [
        (_hybrid_backend(), None, None),
        (_hybrid_backend(), 0, 0),
        (_hybrid_backend(), 1, 1),
        (_hybrid_backend(), 2, 2),
    ]


def test_pdf_to_md_first_step_does_not_retry_pages_for_generic_warnings(tmp_path, monkeypatch):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")

    calls: list[tuple[str, int | None, int | None]] = []

    def fake_parse_doc_md_only(*, path_list, output_dir, lang, backend, method, **kwargs):
        start_page_id = kwargs.get("start_page_id")
        end_page_id = kwargs.get("end_page_id")
        calls.append((backend, start_page_id, end_page_id))
        print("line does not match layout format: benign warning")
        md_path = Path(output_dir) / "sample.md"
        md_path.write_text("# parsed once", encoding="utf-8")

    fake_module = types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only)
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)

    md_path = pdf_to_md_first_step(pdf_path, config)

    assert md_path == config.local_md_dir / "sample.md"
    assert md_path.read_text(encoding="utf-8") == "# parsed once"
    assert calls == [(_hybrid_backend(), None, None)]


def test_pdf_to_md_first_step_rejects_output_when_page_retry_still_has_internal_engine_error(tmp_path, monkeypatch):
    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    hooks = _Hooks()

    def fake_parse_doc_md_only(*, path_list, output_dir, lang, backend, method, **kwargs):
        start_page_id = kwargs.get("start_page_id")
        md_path = Path(output_dir) / "sample.md"
        if start_page_id is None:
            print("ResponseType.INTERNAL_ENGINE_ERROR")
            md_path.write_text("# degraded", encoding="utf-8")
            return
        if start_page_id == 1:
            print("ResponseType.INTERNAL_ENGINE_ERROR")
            md_path.write_text("# still bad", encoding="utf-8")
            return
        md_path.write_text(f"# page {start_page_id + 1}", encoding="utf-8")

    monkeypatch.setattr("langchain_app.services.parsing._count_pdf_pages", lambda _pdf_path: 3)
    fake_module = types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only)
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)

    md_path = pdf_to_md_first_step(pdf_path, config, hooks=hooks)

    assert md_path is None
    assert hooks.errors
    assert "page-level retry still failed" in hooks.errors[-1]
