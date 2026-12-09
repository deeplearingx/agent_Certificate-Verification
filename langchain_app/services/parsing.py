#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Parsing services for LangGraph mainline.
"""

from __future__ import annotations

import contextlib
import base64
import atexit
import importlib
import importlib.util
import io
import json
import logging
import subprocess
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Optional
import hashlib
from datetime import datetime, timezone

from langchain_app.checks.parameter.foundation.contracts import parameter_contract_schema_version
from langchain_app.core.embedding_loader import configure_torch_cuda_allocator
from langchain_app.services.field_normalizer import normalize_certificate_json_file
from langchain_app.services.certificate_cover_meta import extract_certificate_cover_meta
from langchain_app.services.md_parser_pipeline import md_parser_pipeline_signature
from langchain_app.services.mineru_caption_repair import (
    table_caption_boundary_repair_config,
)
from langchain_app.services.mineru_table_cell_repair import (
    PULSE_TIME_SOURCE_UNCONFIRMED,
    WAVE_AMPLITUDE_SOURCE_UNCONFIRMED,
    repair_cached_bandwidth_tables,
    repair_cached_flatness_tables,
    repair_cached_frequency_table,
    repair_cached_input_impedance_table,
    repair_cached_pulse_tables,
    repair_cached_wave_amplitude_tables,
    table_cell_repair_config,
)
from langchain_app.services.cnas_scope_mark_repair import (
    repair_cached_scope_marks,
    scope_mark_repair_config,
)
from langchain_app.utils.runtime_cache import (
    apply_default_windows_ai_cache_env,
    get_mineru_tmp_dir,
    resolve_mineru_backend,
)
from langchain_app.utils.config import AppConfig


_MINERU_INTERNAL_ENGINE_ERROR_PATTERNS = ("responsetype.internal_engine_error",)

# PDF -> Markdown 缓存元数据结构版本。
# 如果未来修改 metadata 字段结构，可以把它提升到 2。
_PDF_MD_CACHE_SCHEMA_VERSION = 1

# 当前 PDF -> Markdown 的默认解析配置。
# 将这些配置集中成常量，避免调用 MinerU 时写一套，
# 构建缓存键时又写另一套。
_PDF_MD_BACKEND = "hybrid-auto-engine"
_PDF_MD_METHOD = "auto"
_PDF_MD_LMDEPLOY_BACKEND = "pytorch"
_MINERU_KEEP_DEBUG_ARTIFACTS_ENV = "MINERU_KEEP_DEBUG_ARTIFACTS"
_REUSE_STALE_SOURCE_CACHE_ENV = "DOC_VERIFICATION_REUSE_STALE_MD_SOURCE_MATCH"
_MINERU_SUBPROCESS_ENV = "DOC_VERIFICATION_MINERU_SUBPROCESS"
_MINERU_SUBPROCESS_TIMEOUT_ENV = "DOC_VERIFICATION_MINERU_PARSE_TIMEOUT_SECONDS"
_MINERU_STARTUP_TIMEOUT_ENV = "DOC_VERIFICATION_MINERU_STARTUP_TIMEOUT_SECONDS"

_MINERU_WORKER_LOCK = threading.RLock()
_PDF_MD_PUBLICATION_LOCK = threading.Lock()
_MINERU_WORKER_PROCESS: Optional[subprocess.Popen] = None
_MINERU_WORKER_RESPONSES: Optional[queue.Queue] = None


def _sha256_file(path: Path) -> str:
    """
    计算文件的 SHA256。

    使用分块读取，避免把整个 PDF 一次性加载到内存。
    每次读取 1 MB，因此即使 PDF 很大，内存占用也基本固定。
    """
    digest = hashlib.sha256()

    with path.open("rb") as source:
        for chunk in iter(
            lambda: source.read(1024 * 1024),
            b"",
        ):
            digest.update(chunk)

    return digest.hexdigest()


def _pdf_md_parser_version() -> str:
    """
    根据 PDF 解析相关源代码计算解析器版本。

    当前纳入版本计算的文件：

    1. langchain_app/services/parsing.py
    2. 项目根目录 pdf_md.py
    3. langchain_app/services/mineru_caption_repair.py
    4. langchain_app/services/mineru_table_cell_repair.py
    5. langchain_app/services/cnas_scope_mark_repair.py

    只要这些文件中的任意一个发生变化，
    parser_version 就会变化，从而使旧 Markdown 缓存失效。
    """
    root_dir = Path(__file__).resolve().parents[2]
    digest = hashlib.sha256()

    source_files = (
        Path(__file__).resolve(),
        root_dir / "pdf_md.py",
        root_dir / "langchain_app" / "services" / "mineru_caption_repair.py",
        root_dir / "langchain_app" / "services" / "mineru_table_cell_repair.py",
        root_dir / "langchain_app" / "services" / "cnas_scope_mark_repair.py",
    )

    for source_path in source_files:
        try:
            digest.update(source_path.read_bytes())
        except Exception:
            # 极端情况下源文件不可读，仍然加入路径信息，
            # 避免直接导致主流程失败。
            digest.update(
                str(source_path).encode("utf-8")
            )

    # 取前 16 位已经足够用于缓存版本标识。
    return digest.hexdigest()[:16]


def _pdf_md_parser_config(lang: str, *, backend: str) -> dict:
    """
    收集会影响 Markdown 解析结果的配置。

    环境变量没有配置时，使用项目当前默认值。
    """
    return {
        "backend": backend,
        "method": _PDF_MD_METHOD,
        "lang": str(lang or "ch"),
        "lmdeploy_backend": str(
            os.getenv(
                "MINERU_LMDEPLOY_BACKEND",
                "",
            )
            or _PDF_MD_LMDEPLOY_BACKEND
        ),
        "hybrid_batch_ratio": str(
            os.getenv(
                "MINERU_HYBRID_BATCH_RATIO",
                "",
            )
            or "1"
        ),
        "processing_window_size": str(
            os.getenv(
                "MINERU_PROCESSING_WINDOW_SIZE",
                "",
            )
            or "16"
        ),
        "allow_pipeline_fallback": (
            _allow_pipeline_fallback()
        ),
        "formula_enable": True,
        "table_enable": True,
        "table_caption_boundary_repair": (
            table_caption_boundary_repair_config()
        ),
        "table_cell_text_layer_repair": table_cell_repair_config(),
        "cnas_scope_mark_repair": scope_mark_repair_config(),
        "keep_debug_artifacts": _mineru_debug_artifacts_enabled(),
    }


def _mineru_debug_artifacts_enabled() -> bool:
    return str(
        os.getenv(
            _MINERU_KEEP_DEBUG_ARTIFACTS_ENV,
            "",
        )
        or ""
    ).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _mineru_subprocess_enabled() -> bool:
    """Whether MinerU should run in a killable child process."""
    return str(os.getenv(_MINERU_SUBPROCESS_ENV, "") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _load_pdf_md_module():
    """Load native MinerU in this process only for explicitly in-process runs."""
    if _mineru_subprocess_enabled():
        return None
    import importlib

    return importlib.import_module("pdf_md")


def _mineru_subprocess_timeout_seconds() -> float:
    raw_value = os.getenv(_MINERU_SUBPROCESS_TIMEOUT_ENV, "600")
    try:
        return max(1.0, float(raw_value))
    except (TypeError, ValueError):
        return 600.0


def _mineru_startup_timeout_seconds() -> float:
    raw_value = os.getenv(_MINERU_STARTUP_TIMEOUT_ENV, "300")
    try:
        return max(1.0, float(raw_value))
    except (TypeError, ValueError):
        return 300.0


def _mineru_debug_artifact_root(config: AppConfig) -> Path:
    return config.local_md_dir / ".debug"


def _safe_mineru_tmp_dir(config: Optional[AppConfig] = None) -> Optional[Path]:
    """Pick a writable temporary root instead of looping on locked cache dirs."""
    candidates: list[Path] = []
    configured = get_mineru_tmp_dir()
    if configured is not None:
        candidates.append(Path(configured))
    if config is not None:
        candidates.append(Path(config.root_dir) / ".runtime" / "mineru_output")
    candidates.append(Path(tempfile.gettempdir()) / "document-verification-mineru")

    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return candidate
        except (OSError, PermissionError):
            continue
    return None


def _mineru_debug_artifacts_are_complete(
    config: AppConfig,
    stem: str,
) -> bool:
    if not _mineru_debug_artifacts_enabled():
        return True
    artifact_dir = _mineru_debug_artifact_root(config) / stem
    return (
        (artifact_dir / "middle.json").is_file()
        and (artifact_dir / "model.json").is_file()
    )


def _pdf_md_cache_meta_path(
    md_path: Path,
) -> Path:
    """
    根据 Markdown 路径生成 metadata 路径。

    sample.md
    ->
    sample.md.meta.json
    """
    return md_path.with_name(
        f"{md_path.name}.meta.json"
    )


def _build_pdf_md_cache_metadata(
    pdf_path: Path,
    *,
    lang: str,
    backend: str,
) -> dict:
    """
    根据当前 PDF、代码版本和解析配置，
    构建本次期望的缓存元数据。
    """
    source_stat = pdf_path.stat()

    return {
        "cache_schema_version": (
            _PDF_MD_CACHE_SCHEMA_VERSION
        ),
        "source_name": pdf_path.name,
        "source_sha256": _sha256_file(pdf_path),
        "source_size": int(source_stat.st_size),
        "parser_version": _pdf_md_parser_version(),
        "parser_config": _pdf_md_parser_config(lang, backend=backend),
    }


def _pdf_md_cache_is_fresh(
    md_path: Path,
    expected_metadata: dict,
) -> bool:
    """
    判断现有 Markdown 缓存是否可以复用。

    必须同时满足：

    1. Markdown存在并且非空。
    2. metadata存在并且是合法 JSON。
    3. metadata结构版本一致。
    4. PDF SHA256一致。
    5. PDF大小一致。
    6. 解析器版本一致。
    7. 解析配置一致。
    """
    if not md_path.exists():
        return False

    if md_path.stat().st_size <= 0:
        return False

    meta_path = _pdf_md_cache_meta_path(md_path)

    try:
        cached_metadata = json.loads(
            meta_path.read_text(encoding="utf-8")
        )
    except Exception:
        # metadata不存在、损坏或无法读取，
        # 都不能证明 Markdown 对应当前 PDF。
        return False

    cache_keys = (
        "cache_schema_version",
        "source_sha256",
        "source_size",
        "parser_version",
        "parser_config",
    )

    for key in cache_keys:
        if (
            cached_metadata.get(key)
            != expected_metadata.get(key)
        ):
            return False

    return True


def _pdf_md_cache_source_matches(
    md_path: Path,
    expected_metadata: dict,
) -> bool:
    """Return whether an old MD cache still belongs to this exact PDF.

    Parser-version drift normally invalidates a cache.  The opt-in source-match
    reuse path is deliberately narrower: it only accepts a non-empty Markdown
    file whose sidecar has the same SHA-256 and byte size as the uploaded PDF.
    This is useful when the local MinerU model bundle is unavailable, while
    avoiding the previous UUID-prefixed upload paths that could accidentally
    reuse a different certificate's output.
    """
    if not md_path.exists() or md_path.stat().st_size <= 0:
        return False
    # A source hash proves which PDF a cache came from, but text-only
    # fallback output has no reconstructed tables and cannot support
    # parameter verification. Never promote it to a reusable MinerU cache.
    if is_pdf_text_fallback(md_path):
        return False
    try:
        cached_metadata = json.loads(
            _pdf_md_cache_meta_path(md_path).read_text(encoding="utf-8")
        )
    except Exception:
        cached_metadata = None

    if isinstance(cached_metadata, dict):
        parser_config = cached_metadata.get("parser_config")
        if (
            isinstance(parser_config, dict)
            and str(parser_config.get("backend") or "").strip().lower()
            == "pymupdf-text"
        ):
            return False
        if (
            cached_metadata.get("source_sha256") == expected_metadata.get("source_sha256")
            and cached_metadata.get("source_size") == expected_metadata.get("source_size")
        ):
            return True

    # Older project runs stored the same provenance in local_json rather than
    # creating a Markdown sidecar.  Accept that record only in the explicit
    # source-match opt-in path, and require both PDF and Markdown hashes so a
    # same-named stale file cannot be reused accidentally.
    provenance_path = md_path.parent.parent / "local_json" / f"{md_path.stem}.json"
    try:
        provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
        source_pdf = provenance.get("__parse_provenance", {}).get("source_pdf", {})
        source_md = provenance.get("__parse_provenance", {}).get("source_md", {})
        return (
            source_pdf.get("sha256") == expected_metadata.get("source_sha256")
            and int(source_pdf.get("size") or -1) == int(expected_metadata.get("source_size") or -2)
            and source_md.get("sha256") == _sha256_file(md_path)
            and int(source_md.get("size") or -1) == int(md_path.stat().st_size)
        )
    except Exception:
        return False


def _reuse_stale_source_cache_enabled() -> bool:
    return str(os.getenv(_REUSE_STALE_SOURCE_CACHE_ENV, "") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _clear_verified_wave_group_warnings(markdown: str, repairs: list[dict]) -> str:
    """Remove only a warning resolved by a source-located, verified repair."""
    verified = {
        (item.get("page"), item.get("table"), item.get("section"))
        for item in repairs
        if item.get("repair_type") == "wave_amplitude_group_span_from_pdf_text"
        and isinstance(item.get("page"), int)
        and isinstance(item.get("table"), int)
        and item.get("section")
    }
    if not verified:
        return markdown

    def replace_marker(match: re.Match) -> str:
        try:
            warnings = json.loads(base64.b64decode(match.group(1), validate=True))
            if not isinstance(warnings, list) or not all(isinstance(item, dict) for item in warnings):
                return match.group(0)
        except (ValueError, UnicodeError):
            return match.group(0)
        remaining = [
            item for item in warnings
            if not (
                item.get("warning_code") == WAVE_AMPLITUDE_SOURCE_UNCONFIRMED
                and item.get("reason") == "unsupported_html_spans"
                and (item.get("page"), item.get("table"), item.get("section")) in verified
            )
        ]
        if len(remaining) == len(warnings):
            return match.group(0)
        if not remaining:
            return ""
        encoded = base64.b64encode(json.dumps(remaining, ensure_ascii=False).encode("utf-8")).decode("ascii")
        return f"<!-- TABLE_CELL_WARNINGS_BASE64:{encoded} -->"

    return re.sub(r"<!-- TABLE_CELL_WARNINGS_BASE64:([A-Za-z0-9+/=]+) -->", replace_marker, markdown)


def _refresh_source_matched_markdown(pdf_path: Path, md_path: Path, metadata: dict, hooks) -> bool:
    try:
        with _PDF_MD_PUBLICATION_LOCK:
            if not _pdf_md_cache_source_matches(md_path, metadata):
                return False
            original = md_path.read_bytes()
        markdown, cell_count, frequency_review = repair_cached_frequency_table(pdf_path, original.decode("utf-8"))
        markdown, impedance_count, impedance_warnings = repair_cached_input_impedance_table(pdf_path, markdown)
        markdown, bandwidth_repairs, bandwidth_warnings = repair_cached_bandwidth_tables(pdf_path, markdown)
        markdown, pulse_repairs, pulse_warnings = repair_cached_pulse_tables(pdf_path, markdown)
        markdown, flatness_repairs, flatness_warnings = repair_cached_flatness_tables(pdf_path, markdown)
        markdown, wave_repairs, wave_warnings = repair_cached_wave_amplitude_tables(pdf_path, markdown)
        markdown = _clear_verified_wave_group_warnings(markdown, wave_repairs)
        markdown, mark_count, mark_warnings = repair_cached_scope_marks(pdf_path, markdown)
        if (cell_count or impedance_count or bandwidth_repairs or pulse_repairs or flatness_repairs
                or wave_repairs or mark_count or markdown.encode("utf-8") != original):
            with tempfile.TemporaryDirectory(prefix=".md-repair-", dir=md_path.parent) as temp_dir:
                staged_md = Path(temp_dir) / md_path.name
                staged_md.write_bytes(markdown.encode("utf-8"))
                with _PDF_MD_PUBLICATION_LOCK:
                    if not _pdf_md_cache_source_matches(md_path, metadata):
                        return False
                    if md_path.read_bytes() != original:
                        # A concurrent request already published new Markdown.
                        return True
                    staged_md.replace(md_path)
            if hooks and cell_count:
                hooks.emit_info(f"已按 PDF 原页核对并更新频率测量误差表的 {cell_count} 个单元格")
            if hooks and impedance_count:
                hooks.emit_info(f"已按 PDF 原页补回输入阻抗表的 {impedance_count} 处缺失内容")
            if bandwidth_repairs:
                logging.getLogger(__name__).info("Repaired bandwidth channels for %s: %s", pdf_path.name, bandwidth_repairs)
                if hooks:
                    hooks.emit_info(f"已按 PDF 原页修正频带宽度表的 {len(bandwidth_repairs)} 个测量点通道")
            if pulse_repairs:
                logging.getLogger(__name__).info("Repaired pulse tables for %s: %s", pdf_path.name, pulse_repairs)
                if hooks:
                    hooks.emit_info(f"已按 PDF 原页修正脉冲表的 {len(pulse_repairs)} 个单元格")
            if flatness_repairs:
                logging.getLogger(__name__).info("Repaired amplitude flatness for %s: %s", pdf_path.name, flatness_repairs)
                if hooks:
                    hooks.emit_info(f"已按 PDF 原页修正幅度平坦度的 {len(flatness_repairs)} 个 U 单元格")
            if wave_repairs:
                logging.getLogger(__name__).info("Repaired waveform amplitude for %s: %s", pdf_path.name, wave_repairs)
                if hooks:
                    hooks.emit_info(f"已按 PDF 原页修正输出幅度表的 {len(wave_repairs)} 个单元格")
            if hooks and mark_count:
                hooks.emit_info(f"已按 PDF 原页补回 {mark_count} 个行级 CNAS 范围标记")
        if frequency_review and hooks:
            hooks.emit_warning("频率测量误差表无法与 PDF 原页唯一对应，请人工核对指示值和允许误差")
        for warning in impedance_warnings:
            points = "、".join(warning.get("points", [])) or "测量行"
            message = f"输入阻抗表的 {points} 无法与 PDF 原页唯一核对，请人工复核"
            logging.getLogger(__name__).warning("%s: %s (%s)", pdf_path.name, message, warning["reason"])
            if hooks:
                hooks.emit_warning(message)
        for warning in bandwidth_warnings:
            message = f"「{warning['section']}」无法与 PDF 原页唯一核对，请复核通道分组"
            logging.getLogger(__name__).warning("%s: %s (%s)", pdf_path.name, message, warning["reason"])
            if hooks:
                hooks.emit_warning(message)
        for warning in pulse_warnings:
            fields = "幅度分组和 U" if warning["warning_code"] == PULSE_TIME_SOURCE_UNCONFIRMED else "单位行和标准值"
            message = f"「{warning['section']}」无法与 PDF 原页唯一核对，请复核{fields}"
            logging.getLogger(__name__).warning("%s: %s (%s)", pdf_path.name, message, warning["reason"])
            if hooks:
                hooks.emit_warning(message)
        for warning in flatness_warnings:
            message = f"「{warning['section']}」无法与 PDF 原页唯一核对，请复核参考点和 U"
            logging.getLogger(__name__).warning("%s: %s (%s)", pdf_path.name, message, warning["reason"])
            if hooks:
                hooks.emit_warning(message)
        for warning in wave_warnings:
            message = f"「{warning['section']}」无法与 PDF 原页唯一核对，请复核输出幅度和 U"
            logging.getLogger(__name__).warning("%s: %s (%s)", pdf_path.name, message, warning["reason"])
            if hooks:
                hooks.emit_warning(message)
        if mark_warnings and hooks:
            hooks.emit_warning("部分 CNAS 范围标记无法唯一对应测量行，请核对 PDF 原页")
        return True
    except (OSError, UnicodeError, RuntimeError) as exc:
        logging.getLogger(__name__).warning("Cached table verification failed for %s: %s", pdf_path.name, exc)
        if hooks:
            hooks.emit_warning("旧 Markdown 表格核对失败，请核对 PDF 原页")
        with _PDF_MD_PUBLICATION_LOCK:
            return _pdf_md_cache_source_matches(md_path, metadata)


def is_pdf_text_fallback(md_path: Path) -> bool:
    """Whether a Markdown file was generated by the text-only PDF fallback."""
    try:
        first_chunk = md_path.read_text(encoding="utf-8", errors="ignore")[:1200]
    except Exception:
        return False
    return "PDF_PARSE_FALLBACK: pymupdf-text" in first_chunk


def _write_pymupdf_text_fallback(pdf_path: Path, dst_md_path: Path) -> Optional[Path]:
    """Create a deterministic text Markdown when MinerU cannot run.

    The fallback is intentionally conservative: it never invents table cells
    or measurements.  It preserves page boundaries and raw extracted text so
    the downstream parser/LLM can route rows for REVIEW instead of leaving the
    Streamlit task running forever.
    """
    try:
        import fitz  # pymupdf

        document = fitz.open(pdf_path)
        pages: list[str] = []
        for page_index in range(document.page_count):
            text = document.load_page(page_index).get_text("text") or ""
            pages.append(
                f"## Page {page_index + 1}\n\n{text.strip()}"
                if text.strip()
                else f"## Page {page_index + 1}\n\n[No text layer extracted]"
            )
        document.close()
    except Exception:
        return None

    if not pages or all("[No text layer extracted]" in page for page in pages):
        return None

    dst_md_path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        "<!-- PDF_PARSE_FALLBACK: pymupdf-text -->\n"
        "> **解析降级提示**：MinerU 模型/后端不可用，已保留 PDF 文本层；"
        "表格版式和图片内容未重建，相关参数不得仅凭降级文本自动判定。\n\n"
        f"# {pdf_path.stem}\n\n"
        + "\n\n".join(pages)
        + "\n"
    )
    dst_md_path.write_text(content, encoding="utf-8")
    return dst_md_path


def _write_pdf_md_cache_metadata(
    md_path: Path,
    metadata: dict,
) -> Path:
    """
    将缓存 metadata 写到 Markdown旁边。

    使用临时文件 + replace，避免程序中途中断时
    留下半个 JSON 文件。
    """
    meta_path = _pdf_md_cache_meta_path(md_path)

    payload = dict(metadata)
    payload["generated_at"] = (
        datetime.now(timezone.utc).isoformat()
    )

    tmp_path = meta_path.with_name(
        f"{meta_path.name}.tmp"
    )

    tmp_path.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # 同一磁盘上的 replace 通常是原子操作。
    tmp_path.replace(meta_path)

    return meta_path



def _is_mineru_offload_error(exc: Exception) -> bool:
    text = str(exc or "").lower()
    return "offload_folder" in text or "offloaded to disk" in text


def _is_mineru_cuda_oom_error(exc: Exception) -> bool:
    text = str(exc or "").lower()
    return any(
        token in text
        for token in (
            "cuda out of memory",
            "torch.outofmemoryerror",
            "cublas_status_alloc_failed",
            "cuda error: out of memory",
        )
    )


def _is_mineru_windows_pagefile_error(exc: Exception) -> bool:
    text = str(exc or "").lower()
    return any(
        token in text
        for token in (
            "os error 1455",
            "pagefile too small",
            "page file too small",
            "页面文件太小",
        )
    )


def _allow_pipeline_fallback() -> bool:
    return str(os.getenv("DOC_VERIFICATION_ALLOW_MINERU_PIPELINE_FALLBACK", "") or "").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def _mineru_pipeline_available() -> bool:
    required_modules = (
        "mineru.backend.pipeline.pipeline_analyze",
        "mineru.backend.pipeline.pipeline_middle_json_mkcontent",
        "mineru.backend.pipeline.model_json_to_middle_json",
    )
    for module_name in required_modules:
        if importlib.util.find_spec(module_name) is None:
            return False
        try:
            importlib.import_module(module_name)
        except Exception:
            return False
    return True


def _should_retry_pipeline_after_hybrid_error(exc: Exception) -> bool:
    if _is_mineru_cuda_oom_error(exc):
        return True
    if _is_mineru_windows_pagefile_error(exc):
        return True
    if _is_mineru_offload_error(exc) and _allow_pipeline_fallback():
        return True
    return False


def _apply_default_mineru_runtime_env(backend: str) -> None:
    if not str(os.getenv("MINERU_MODEL_SOURCE", "") or "").strip():
        os.environ["MINERU_MODEL_SOURCE"] = "modelscope"
    normalized_backend = str(backend or "").strip().lower()
    if not normalized_backend.startswith("hybrid-"):
        return
    configure_torch_cuda_allocator()
    if not str(os.getenv("MINERU_HYBRID_BATCH_RATIO", "") or "").strip():
        os.environ["MINERU_HYBRID_BATCH_RATIO"] = "1"
    if not str(os.getenv("MINERU_PROCESSING_WINDOW_SIZE", "") or "").strip():
        os.environ["MINERU_PROCESSING_WINDOW_SIZE"] = "16"


def _stop_mineru_worker() -> None:
    """Terminate the persistent MinerU worker and clear its reader state."""
    global _MINERU_WORKER_PROCESS, _MINERU_WORKER_RESPONSES
    process = _MINERU_WORKER_PROCESS
    _MINERU_WORKER_PROCESS = None
    _MINERU_WORKER_RESPONSES = None
    if process is None:
        return
    try:
        if process.poll() is None:
            if sys.platform.startswith("win"):
                # MinerU starts multiprocessing children which inherit stdout.
                # Stopping only their parent leaves the output reader blocked.
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                        check=False,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass
    def close_streams() -> None:
        # TextIOWrapper.close() can wait indefinitely for another thread's
        # readline lock if a surviving child still holds the pipe open. Never
        # let stream cleanup prevent the task's timeout/fallback from running.
        for stream in (process.stdin, process.stdout, process.stderr):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass

    threading.Thread(target=close_streams, daemon=True, name="mineru-worker-cleanup").start()


def _read_mineru_worker_output(process, responses: queue.Queue) -> None:
    stream = process.stdout
    if stream is None:
        responses.put(None)
        return
    try:
        for line in stream:
            responses.put(line)
    finally:
        responses.put(None)


def _read_mineru_worker_message(
    responses: queue.Queue,
    timeout_seconds: float,
) -> Optional[dict]:
    deadline = time.monotonic() + timeout_seconds
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("MinerU worker did not return a response before the deadline")
        try:
            line = responses.get(timeout=remaining)
        except queue.Empty as exc:
            raise TimeoutError("MinerU worker did not return a response before the deadline") from exc
        if line is None:
            return None
        try:
            value = json.loads(str(line))
        except (TypeError, ValueError):
            # Import-time libraries may print a warning before the worker's
            # JSON readiness/response line.  Those diagnostics are not a
            # protocol message and can safely be skipped.
            continue
        if isinstance(value, dict):
            return value


def _ensure_mineru_worker(
    *,
    root_dir: Path,
    env: dict[str, str],
) -> tuple[subprocess.Popen, queue.Queue]:
    global _MINERU_WORKER_PROCESS, _MINERU_WORKER_RESPONSES
    if (
        _MINERU_WORKER_PROCESS is not None
        and _MINERU_WORKER_PROCESS.poll() is None
        and _MINERU_WORKER_RESPONSES is not None
    ):
        return _MINERU_WORKER_PROCESS, _MINERU_WORKER_RESPONSES

    _stop_mineru_worker()
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        str(root_dir)
        if not existing_pythonpath
        else str(root_dir) + os.pathsep + existing_pythonpath
    )
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "langchain_app.services.mineru_worker",
            "--server",
        ],
        cwd=str(root_dir),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    responses: queue.Queue = queue.Queue()
    threading.Thread(
        target=_read_mineru_worker_output,
        args=(process, responses),
        daemon=True,
        name="mineru-worker-reader",
    ).start()
    _MINERU_WORKER_PROCESS = process
    _MINERU_WORKER_RESPONSES = responses
    try:
        ready = _read_mineru_worker_message(responses, _mineru_startup_timeout_seconds())
    except Exception:
        _stop_mineru_worker()
        raise
    if not ready or ready.get("ready") is not True:
        _stop_mineru_worker()
        raise RuntimeError(f"MinerU worker failed to start: {ready or 'process exited'}")
    return process, responses


atexit.register(_stop_mineru_worker)


def _run_pdf_md_parse_in_subprocess(
    pdf_md_module,
    *,
    path_list,
    output_dir: str,
    lang: str,
    backend: str,
    method: str,
    hooks=None,
    **kwargs,
) -> str:
    """Run MinerU in a persistent, killable child process."""
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    log_path = _mineru_worker_log_path(output_path)
    root_dir = Path(__file__).resolve().parents[2]
    module_name = str(getattr(pdf_md_module, "__name__", "pdf_md") or "pdf_md")
    request = {
        "root_dir": str(root_dir),
        "module_name": module_name,
        "path_list": [str(Path(value)) for value in path_list],
        "output_dir": str(output_path),
        "lang": lang,
        "backend": backend,
        "method": method,
        "kwargs": kwargs,
        "log_path": str(log_path),
    }
    env = os.environ.copy()
    timeout_seconds = _mineru_subprocess_timeout_seconds()
    with _MINERU_WORKER_LOCK:
        try:
            process, responses = _ensure_mineru_worker(root_dir=root_dir, env=env)
            if process.stdin is None:
                raise RuntimeError("MinerU worker stdin is unavailable")
            process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
            process.stdin.flush()
            if hooks:
                hooks.emit_info(
                    f"MinerU 已启用持久子进程隔离，单次解析超时阈值 {timeout_seconds:g} 秒"
                )
            response = _read_mineru_worker_message(responses, timeout_seconds)
        except TimeoutError as exc:
            _stop_mineru_worker()
            if hooks:
                hooks.emit_warning(
                    f"MinerU 子进程超过 {timeout_seconds:g} 秒未返回，已终止并回退 PyMuPDF 文本解析"
                )
            partial_log = ""
            try:
                partial_log = log_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
            detail = partial_log[-4000:] if partial_log else str(exc)
            raise TimeoutError(
                f"MinerU subprocess timed out after {timeout_seconds:g} seconds"
                + (f"; tail={detail}" if detail else "")
            ) from exc
        except Exception:
            _stop_mineru_worker()
            raise

    if not response or response.get("ok") is not True:
        worker_exit_code = process.poll()
        if response:
            detail = str(response.get("error") or "worker returned an unsuccessful response")
        elif worker_exit_code is not None:
            unsigned_exit_code = int(worker_exit_code) & 0xFFFFFFFF
            detail = (
                "worker exited without a response "
                f"(exit code {worker_exit_code}, 0x{unsigned_exit_code:08X})"
            )
        else:
            detail = "worker returned no success response"
        if response and response.get("raw"):
            detail = f"{detail}; raw={response['raw']}"
        try:
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            log_text = ""
        if log_text:
            detail = f"{detail}; tail={log_text[-4000:]}"
        _stop_mineru_worker()
        raise RuntimeError(f"MinerU subprocess failed: {detail}")
    try:
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        log_text = ""
    try:
        log_path.unlink()
    except OSError:
        # A late native child can briefly retain the file on Windows.  Keep
        # the parse result successful; the log lives outside the disposable
        # MinerU output directory and can be cleaned up later.
        pass
    return log_text


def _mineru_worker_log_path(output_path: Path) -> Path:
    """Return a unique worker log path outside a disposable parse directory."""
    log_dir = output_path.parent / ".mineru_worker_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    unique_id = f"{os.getpid()}-{time.time_ns()}-{uuid.uuid4().hex[:8]}"
    return log_dir / f"mineru-{unique_id}.log"


def _count_pdf_pages(pdf_path: Path) -> int:
    try:
        import fitz  # pymupdf

        doc = fitz.open(pdf_path)
        return int(doc.page_count or 0)
    except Exception:
        return 0


def _extract_pdf_header_text(pdf_path: Path, *, max_pages: int = 2, max_chars: int = 6000) -> str:
    try:
        import fitz  # pymupdf

        doc = fitz.open(pdf_path)
        chunks: list[str] = []
        for page_index in range(min(int(doc.page_count or 0), max_pages)):
            page_text = doc.load_page(page_index).get_text("text")
            if page_text:
                chunks.append(page_text)
            merged = "\n".join(chunks)
            if len(merged) >= max_chars or "DIRECTIONS" in merged or "说 明" in merged:
                break
        return "\n".join(chunks)[:max_chars]
    except Exception:
        return ""


def _is_trustworthy_pdf_header_probe(text: str) -> bool:
    normalized = str(text or "").strip()
    if not normalized:
        return False
    if len(re.sub(r"\s+", "", normalized)) < 80:
        return False

    hint_tokens = (
        "校准证书",
        "CALIBRATION CERTIFICATE",
        "证书编号",
        "Certificate No",
        "委托单位",
        "型号",
        "制造商",
    )
    hint_count = sum(1 for token in hint_tokens if token.lower() in normalized.lower())
    return hint_count >= 2


def _extract_meta_from_header_text(header_text: str) -> dict:
    import md_parser_no_llm

    meta = md_parser_no_llm.extract_meta_from_text(header_text) or {}
    if not isinstance(meta, dict):
        return {}
    return meta


def _extract_pdf_header_text_with_mineru_probe(
    pdf_path: Path,
    config: AppConfig,
    *,
    hooks=None,
    lang: str = "ch",
) -> str:
    apply_default_windows_ai_cache_env()
    mineru_tmp_dir = _safe_mineru_tmp_dir(config)
    if mineru_tmp_dir is not None:
        mineru_tmp_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=str(mineru_tmp_dir) if mineru_tmp_dir is not None else None) as tmp_out:
        tmp_out_dir = Path(tmp_out)
        try:
            import sys

            sys.path.insert(0, str(config.root_dir))
            pdf_md = _load_pdf_md_module()

            _apply_default_mineru_runtime_env("hybrid-auto-engine")
            _run_pdf_md_parse_with_capture(
                pdf_md,
                path_list=[pdf_path],
                output_dir=str(tmp_out_dir),
                lang=lang,
                backend="hybrid-auto-engine",
                method="auto",
                lmdeploy_backend="pytorch",
                start_page_id=0,
                end_page_id=0,
                hooks=hooks,
            )
            md_path = _collect_single_md_file(tmp_out_dir)
            if md_path is None:
                return ""
            return md_path.read_text(encoding="utf-8", errors="ignore")
        except Exception as exc:
            if hooks:
                hooks.emit_info(f"PDF 页眉轻量探测失败，回退完整解析: {exc}")
            return ""


def probe_pdf_header_meta(
    pdf_path: Path,
    config: Optional[AppConfig] = None,
    *,
    hooks=None,
    lang: str = "ch",
) -> dict:
    header_text = _extract_pdf_header_text(pdf_path)
    if _is_trustworthy_pdf_header_probe(header_text):
        return _extract_meta_from_header_text(header_text)

    if config is None:
        return {}

    probe_text = _extract_pdf_header_text_with_mineru_probe(pdf_path, config, hooks=hooks, lang=lang)
    if not _is_trustworthy_pdf_header_probe(probe_text):
        return {}
    return _extract_meta_from_header_text(probe_text)


def _mineru_internal_engine_error_count(log_text: str) -> int:
    lowered = str(log_text or "").lower()
    return sum(lowered.count(pattern) for pattern in _MINERU_INTERNAL_ENGINE_ERROR_PATTERNS)


_MINERU_WINDOW_RE = re.compile(
    r"window\s+(\d+)\s*/\s*(\d+)\s*:\s*pages\s+(\d+)-(\d+)/(\d+)",
    re.IGNORECASE,
)
_MINERU_STEP_PROGRESS_START = 6
_MINERU_STEP_PROGRESS_END = 9


class _MineruProgressFeed:
    """Translate MinerU window logs into optional UI progress callbacks."""

    def __init__(self, hooks=None):
        self._hooks = hooks
        self._buffer = ""

    def feed(self, text: str) -> None:
        if self._hooks is None:
            return
        self._buffer += str(text or "")
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            self._handle_line(line.strip())
        if len(self._buffer) > 16384:
            self._buffer = self._buffer[-16384:]

    def flush(self) -> None:
        if self._buffer and self._hooks is not None:
            self._handle_line(self._buffer.strip())
        self._buffer = ""

    def _handle_line(self, line: str) -> None:
        match = _MINERU_WINDOW_RE.search(line)
        if not match:
            return
        current, total = int(match.group(1)), int(match.group(2))
        if total <= 0:
            return
        page_start, page_end, page_total = map(int, match.groups()[2:])
        ratio = min(current / total, 1.0)
        progress = int(
            _MINERU_STEP_PROGRESS_START
            + (_MINERU_STEP_PROGRESS_END - _MINERU_STEP_PROGRESS_START) * ratio
        )
        self._emit("emit_progress", progress)
        self._emit("emit_status", f"Processing [0/7]: PDF -> MD (MinerU {current}/{total} window)")
        self._emit(
            "emit_info",
            f"MinerU 正在解析 PDF：窗口 {current}/{total}（第 {page_start}-{page_end}/{page_total} 页）",
        )

    def _emit(self, name: str, value) -> None:
        handler = getattr(self._hooks, name, None) if self._hooks is not None else None
        if handler is None:
            return
        try:
            handler(value)
        except Exception:
            # Progress reporting must never change parser behavior.
            pass


class _MineruCapturingStream(io.TextIOBase):
    def __init__(self, sink: io.StringIO, feed: _MineruProgressFeed):
        self._sink = sink
        self._feed = feed

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        self._sink.write(text)
        self._feed.feed(text)
        return len(text)

    def flush(self) -> None:
        self._sink.flush()
        self._feed.flush()


def _run_pdf_md_parse_with_capture(
    pdf_md_module,
    *,
    path_list,
    output_dir: str,
    lang: str,
    backend: str,
    method: str,
    hooks=None,
    **kwargs,
) -> str:
    if _mineru_subprocess_enabled():
        return _run_pdf_md_parse_in_subprocess(
            pdf_md_module,
            path_list=path_list,
            output_dir=output_dir,
            lang=lang,
            backend=backend,
            method=method,
            hooks=hooks,
            **kwargs,
        )

    stdout_buffer = io.StringIO()
    stderr_buffer = io.StringIO()
    feed = _MineruProgressFeed(hooks=hooks)
    stdout_stream = _MineruCapturingStream(stdout_buffer, feed)
    stderr_stream = _MineruCapturingStream(stderr_buffer, feed)
    with contextlib.redirect_stdout(stdout_stream), contextlib.redirect_stderr(stderr_stream):
        pdf_md_module.parse_doc_md_only(
            path_list=path_list,
            output_dir=output_dir,
            lang=lang,
            backend=backend,
            method=method,
            **kwargs,
        )
    feed.flush()
    return stdout_buffer.getvalue() + "\n" + stderr_buffer.getvalue()


def _collect_single_md_file(output_dir: Path) -> Optional[Path]:
    md_files = sorted(output_dir.glob("**/*.md"))
    if not md_files:
        return None
    return md_files[0]


def _offset_table_warning_pages(markdown: str, page_offset: int) -> str:
    """Restore original page numbers in warnings from a sliced PDF."""
    pattern = r"<!-- TABLE_CELL_WARNINGS_BASE64:([A-Za-z0-9+/=]+) -->"

    def replace(match):
        try:
            warnings = json.loads(base64.b64decode(match.group(1), validate=True))
            if not isinstance(warnings, list):
                return match.group(0)
            for warning in warnings:
                if isinstance(warning, dict) and isinstance(warning.get("page"), int):
                    warning["page"] += page_offset
            encoded = base64.b64encode(json.dumps(warnings, ensure_ascii=False).encode("utf-8")).decode("ascii")
            return f"<!-- TABLE_CELL_WARNINGS_BASE64:{encoded} -->"
        except (ValueError, UnicodeError):
            return match.group(0)

    text = re.sub(pattern, replace, markdown)

    resolution_pattern = r"<!-- TABLE_CELL_WARNING_RESOLUTIONS_BASE64:([A-Za-z0-9+/=]+) -->"

    def offset_resolutions(match):
        try:
            resolutions = json.loads(base64.b64decode(match.group(1), validate=True))
            if not isinstance(resolutions, list):
                return match.group(0)
            for resolution in resolutions:
                if not isinstance(resolution, dict):
                    continue
                for evidence in (resolution.get("warning"), resolution.get("evidence")):
                    if isinstance(evidence, dict) and isinstance(evidence.get("page"), int):
                        evidence["page"] += page_offset
            encoded = base64.b64encode(json.dumps(resolutions, ensure_ascii=False).encode("utf-8")).decode("ascii")
            return f"<!-- TABLE_CELL_WARNING_RESOLUTIONS_BASE64:{encoded} -->"
        except (ValueError, UnicodeError):
            return match.group(0)

    text = re.sub(resolution_pattern, offset_resolutions, text)

    def offset_table_source(match):
        try:
            return f'{match.group(1)}{int(match.group(2)) + page_offset}{match.group(3)}'
        except (TypeError, ValueError):
            return match.group(0)

    # Table locators are emitted by MinerU on each page. Hybrid page retries
    # concatenate one-page Markdown files, so restore the same global page
    # numbering used by the warning metadata.
    text = re.sub(
        r'(data-docverify-source-page\s*=\s*["\'])(\d+)(["\'])',
        offset_table_source,
        text,
        flags=re.IGNORECASE,
    )
    return text


def _rerun_hybrid_per_page(
    pdf_md_module,
    *,
    pdf_path: Path,
    output_dir: Path,
    lang: str,
    backend: str,
    debug_output_dir: Optional[Path] = None,
    hooks=None,
) -> Path:
    page_count = _count_pdf_pages(pdf_path)
    if page_count <= 0:
        raise RuntimeError("MinerU hybrid parse degraded and page count could not be determined for page-level retry")

    page_md_chunks: list[str] = []
    retry_error_details: list[str] = []

    for page_index in range(page_count):
        if hooks:
            hooks.emit_info(
                f"MinerU hybrid degraded; retry page {page_index + 1}/{page_count} with conservative hybrid settings"
            )
        page_output_dir = output_dir / f"page_retry_{page_index + 1:03d}"
        page_output_dir.mkdir(parents=True, exist_ok=True)
        captured = _run_pdf_md_parse_with_capture(
            pdf_md_module,
            path_list=[pdf_path],
            output_dir=str(page_output_dir),
            lang=lang,
            backend=backend,
            method="auto",
            lmdeploy_backend="pytorch",
            start_page_id=page_index,
            end_page_id=page_index,
            hooks=hooks,
            debug_output_dir=(
                str(
                    debug_output_dir
                    / f"page_{page_index + 1:03d}"
                )
                if debug_output_dir is not None
                else None
            ),
        )
        if _mineru_internal_engine_error_count(captured) > 0:
            retry_error_details.append(f"page {page_index + 1}")
            continue
        page_md_path = _collect_single_md_file(page_output_dir)
        if page_md_path is None:
            retry_error_details.append(f"page {page_index + 1} missing md")
            continue
        page_md_chunks.append(_offset_table_warning_pages(page_md_path.read_text(encoding="utf-8"), page_index))

    if retry_error_details:
        raise RuntimeError(
            "MinerU hybrid parse degraded and page-level retry still failed: "
            + ", ".join(retry_error_details)
        )

    combined_md_path = output_dir / f"{pdf_path.stem}.md"
    combined_md_path.write_text("\n\n".join(chunk.strip() for chunk in page_md_chunks if chunk.strip()), encoding="utf-8")
    return combined_md_path


def pdf_to_md_first_step(
    pdf_path: Path,
    config: AppConfig,
    hooks=None,
    stop_event=None,
    lang: str = "ch",
) -> Optional[Path]:
    """
    Convert PDF to Markdown using MinerU, preserving the original cache behavior.
    """
    if stop_event is not None and stop_event.is_set():
        return None

    stem = pdf_path.stem
    effective_backend = resolve_mineru_backend(_PDF_MD_BACKEND)

    # 确保 Markdown 输出目录存在。
    config.local_md_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    cached_md = (
        config.local_md_dir
        / f"{stem}.md"
    )

    # 根据当前 PDF、代码版本和解析配置，
    # 计算这次运行期望的缓存身份信息。
    expected_cache_metadata = (
        _build_pdf_md_cache_metadata(
            pdf_path,
            lang=lang,
            backend=effective_backend,
        )
    )
    debug_output_dir = (
        _mineru_debug_artifact_root(config)
        if _mineru_debug_artifacts_enabled()
        else None
    )

    # 只有 Markdown及其 sidecar metadata
    # 都与当前输入完全匹配时才复用。
    if _pdf_md_cache_is_fresh(
        cached_md,
        expected_cache_metadata,
    ) and _mineru_debug_artifacts_are_complete(
        config,
        stem,
    ):
        if hooks:
            hooks.emit_status(
                "Processing [0/7]: "
                "PDF -> MD (cache hit)"
            )
            hooks.emit_progress(10)
            hooks.emit_info(
                f"Cache hit: reuse MD "
                f"{cached_md.name}"
            )

        return cached_md

    # An exact source match is still safe to reuse when an operator explicitly
    # opts in.  This is primarily for deployments whose local MinerU model
    # bundle is incomplete; the default remains strict parser-version cache
    # invalidation so parser fixes are not silently skipped.
    if (
        _reuse_stale_source_cache_enabled()
        and _mineru_debug_artifacts_are_complete(config, stem)
        and _refresh_source_matched_markdown(pdf_path, cached_md, expected_cache_metadata, hooks)
    ):
        if hooks:
            hooks.emit_status("Processing [0/7]: PDF -> MD (source-matched cache)")
            hooks.emit_progress(10)
            hooks.emit_warning(
                "MinerU 解析未执行：复用与当前 PDF SHA/大小完全一致的旧 MD；"
                "请复核解析器版本差异"
            )
            hooks.emit_info(f"Source-matched cache reuse: {cached_md.name}")
        return cached_md

    # 存在旧 Markdown但缓存身份不匹配。
    # 不立即删除旧文件，等新的 MinerU 解析成功后再覆盖。
    if (
        cached_md.exists()
        and cached_md.stat().st_size > 0
        and hooks
    ):
        hooks.emit_info(
            "MD cache metadata missing or stale; "
            f"reparsing {pdf_path.name}"
        )


        if hooks:
            hooks.emit_status("Processing [0/7]: PDF -> MD")
            hooks.emit_progress(3)

    apply_default_windows_ai_cache_env()
    mineru_tmp_dir = _safe_mineru_tmp_dir(config)
    if mineru_tmp_dir is not None:
        mineru_tmp_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(mineru_tmp_dir) if mineru_tmp_dir is not None else None) as tmp_out:
        tmp_out_dir = Path(tmp_out)
        offload_dir = tmp_out_dir / "mineru_offload"
        offload_dir.mkdir(parents=True, exist_ok=True)
        if hooks:
            hooks.emit_status("Processing [0/7]: PDF -> MD (MinerU running)")
            hooks.emit_progress(6)
        try:
            import sys

            sys.path.insert(0, str(config.root_dir))
            pdf_md = _load_pdf_md_module()

            try:
                _apply_default_mineru_runtime_env(effective_backend)
                parse_log = _run_pdf_md_parse_with_capture(
                    pdf_md,
                    path_list=[pdf_path],
                    output_dir=str(tmp_out_dir),
                    lang=lang,
                    backend=effective_backend,
                    method=_PDF_MD_METHOD,
                    lmdeploy_backend=(
                        _PDF_MD_LMDEPLOY_BACKEND
                    ),
                    debug_output_dir=(
                        str(debug_output_dir)
                        if debug_output_dir is not None
                        else None
                    ),
                    hooks=hooks,
                )
            except Exception as exc:
                if not _should_retry_pipeline_after_hybrid_error(exc):
                    raise
                if not _mineru_pipeline_available():
                    raise
                if hooks:
                    if _is_mineru_cuda_oom_error(exc):
                        hooks.emit_info(
                            "MinerU hybrid backend hit CUDA OOM during model startup; retry with pipeline backend"
                        )
                    elif _is_mineru_windows_pagefile_error(exc):
                        hooks.emit_info(
                            "MinerU hybrid backend hit Windows pagefile/memory-map limit during model startup; retry with pipeline backend"
                        )
                    else:
                        hooks.emit_info(
                            "MinerU hybrid backend hit offload-folder runtime issue; retry with pipeline backend"
                        )
                parse_log = _run_pdf_md_parse_with_capture(
                    pdf_md,
                    path_list=[pdf_path],
                    output_dir=str(tmp_out_dir),
                    lang=lang,
                    backend="pipeline",
                    method="auto",
                    debug_output_dir=(
                        str(debug_output_dir)
                        if debug_output_dir is not None
                        else None
                    ),
                    hooks=hooks,
                )
                actual_backend = "pipeline"
            else:
                actual_backend = effective_backend
            if _mineru_internal_engine_error_count(parse_log) > 0:
                if hooks:
                    hooks.emit_info(
                        "MinerU hybrid emitted INTERNAL_ENGINE_ERROR; discard degraded output and retry page-by-page"
                    )
                md_path = _rerun_hybrid_per_page(
                    pdf_md,
                    pdf_path=pdf_path,
                    output_dir=tmp_out_dir,
                    lang=lang,
                    backend=effective_backend,
                    debug_output_dir=debug_output_dir,
                    hooks=hooks,
                )
                actual_backend = effective_backend
            else:
                md_path = _collect_single_md_file(tmp_out_dir)
            if stop_event is not None and stop_event.is_set():
                return None
            if md_path is None:
                if hooks:
                    hooks.emit_error("PDF -> MD failed: no markdown output found")
                return None
        except Exception as exc:
            # Keep the API finite and useful when MinerU is unavailable (for
            # example, a missing local ONNX file or a blocked model download).
            # The marker makes the downgrade visible to the report layer; no
            # measurement values are synthesized here.
            with _PDF_MD_PUBLICATION_LOCK:
                fallback_path = _write_pymupdf_text_fallback(pdf_path, cached_md)
                if fallback_path is not None:
                    expected_cache_metadata["parser_config"]["backend"] = "pymupdf-text"
                    _write_pdf_md_cache_metadata(fallback_path, expected_cache_metadata)
            if fallback_path is not None:
                if hooks:
                    hooks.emit_warning(
                        "MinerU 解析失败，已回退到 PyMuPDF 文本提取；"
                        "表格/图片内容未重建，参数核验需人工复核"
                    )
                    hooks.emit_status("Processing [0/7]: PDF -> MD (PyMuPDF fallback)")
                    hooks.emit_progress(10)
                return fallback_path
            if hooks:
                hooks.emit_error(f"PDF -> MD failed: {exc}")
            return None

        if hooks:
            hooks.emit_status("Processing [0/7]: PDF -> MD (finalizing)")
            hooks.emit_progress(9)
        dst_md_path = (
            config.local_md_dir
            / f"{stem}.md"
        )

        with _PDF_MD_PUBLICATION_LOCK:
            # Publish Markdown before the metadata identifying it.
            shutil.copyfile(md_path, dst_md_path)
            expected_cache_metadata["parser_config"]["backend"] = actual_backend
            _write_pdf_md_cache_metadata(dst_md_path, expected_cache_metadata)

        if hooks:
            hooks.emit_status(
                "Processing [0/7]: PDF -> MD completed"
            )
            hooks.emit_progress(10)
            hooks.emit_info(
                "PDF -> MD cache metadata written: "
                f"{_pdf_md_cache_meta_path(dst_md_path).name}"
            )
        return dst_md_path


def json_cache_needs_refresh(json_path: Path) -> bool:
    """
    Recreate the original stale-cache detection for JSON parsing output.
    """
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        return True

    if int(data.get("__parameter_contract_schema_version") or 0) != parameter_contract_schema_version():
        return True

    if str(data.get("__md_parser_pipeline_signature") or "").strip() != md_parser_pipeline_signature():
        return True

    rows = next((value for value in data.values() if isinstance(value, list)), None)
    if not isinstance(rows, list):
        return True
    if not rows:
        return True

    props = (
        data.get("properties", {})
        .get("证书列表", {})
        .get("items", {})
        .get("properties", {})
    )

    def meta_contains_embedded_label(value: object) -> bool:
        text = str(value or "").strip()
        if not text:
            return False
        return bool(
            re.search(
                r"(?:委托单位|委托方地址|仪器名称|型号规格|制造商|制造厂|机身号|管理号)\s*[：:]",
                text,
            )
        )

    for key in ("委托单位", "委托方地址", "制造商", "制造厂"):
        if meta_contains_embedded_label(props.get(key)):
            return True

    def row_has_only_channel(details: dict) -> bool:
        if not isinstance(details, dict) or len(details) != 1:
            return False
        key = next(iter(details.keys()), "")
        key_text = str(key).lower()
        return "channel" in key_text or "閫氶亾" in key_text

    def values_include_any_unit(details: dict, candidate_keys: tuple[str, ...]) -> bool:
        for key, value in (details or {}).items():
            key_text = str(key).lower()
            if any(token in key_text for token in candidate_keys):
                value_text = str(value)
                if any(
                    unit in value_text
                    for unit in ("kHz", "MHz", "Hz", "ns", "μs", "us", "mV", "V", "m/s", "m/s2", "m/s3", "m/s²", "m/s³")
                ):
                    return True
        return False

    def motion_row_needs_refresh(title: str, details: dict, parser_meta: dict | None) -> bool:
        lowered_title = str(title or "").lower()
        if not any(token in lowered_title for token in ("accelerated speed", "stacking velocity", "加速度", "加加速度", "速度")):
            return False
        if isinstance(parser_meta, dict) and parser_meta.get("unit_inherited"):
            return False
        return not values_include_any_unit(details, ("nominal", "reference", "indicated", "error", "limit", "u"))

    def looks_like_condition_frequency(value: object) -> bool:
        text = str(value or "").strip().lower()
        if not text or "dbc/hz" in text or "/hz" in text:
            return False
        return bool(re.search(r"[-+]?\d+(?:\.\d+)?\s*(?:g|m|k)?hz\b", text))

    def needs_signal_quality_refresh(title: str, normalized: dict, parser_meta: dict | None) -> bool:
        section_rule = str((parser_meta or {}).get("section_rule") or "").strip().lower()
        lowered_title = str(title or "").lower()
        is_signal_quality = (
            section_rule in {"modulation_quality", "phase_noise", "spectral_purity"}
            or any(token in lowered_title for token in ("信号质量", "signal quality", "相位噪声", "phase noise", "信号纯度", "spectral purity"))
        )
        if not is_signal_quality:
            return False

        measure_value = str((normalized or {}).get("measure_value") or "").strip()
        reference_value = str((normalized or {}).get("reference_value") or "").strip()
        if not measure_value or not reference_value:
            return False
        return looks_like_condition_frequency(measure_value) and not looks_like_condition_frequency(reference_value)

    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("测量值", row.get("标题", "")))
        details = row.get("数据明细", row.get("详细数据", {}))
        parser_meta = row.get("__parser_meta", {})
        normalized = row.get("__normalized_fields", {})
        contract = row.get("__parameter_contract", {})
        if not isinstance(details, dict):
            continue
        if not isinstance(contract, dict):
            return True
        if int(contract.get("schema_version") or 0) != parameter_contract_schema_version():
            return True

        if row_has_only_channel(details):
            return True

        if motion_row_needs_refresh(title, details, parser_meta):
            return True

        if isinstance(normalized, dict) and needs_signal_quality_refresh(title, normalized, parser_meta):
            return True

        if "Frequency Measurement Error" in title:
            channel = str(details.get("通道 (Channel)", details.get("Channel", ""))).strip()
            if channel and channel not in {"1", "2"}:
                return True
            if not values_include_any_unit(details, ("reference", "indicated", "error", "limit")):
                return True

        if "Period Measurement Error" in title:
            channel = str(details.get("通道 (Channel)", details.get("Channel", ""))).strip()
            if channel and channel not in {"1", "2"}:
                return True
            if not values_include_any_unit(details, ("reference", "indicated", "error")):
                return True

        if "Input Sensitivity Check" in title:
            if not values_include_any_unit(details, ("frequency", "sensitivity")):
                return True

    return False


def parse_md_to_json(
    md_path: str,
    out_dir: Optional[Path] = None,
    *,
    source_pdf_path: Optional[Path] = None,
    llm_client: Optional[object] = None,
    allow_llm_fallback: bool = False,
    hooks=None,
) -> Optional[Path]:
    """
    Parse Markdown to JSON and return the generated JSON path.
    """
    md_path_obj = Path(md_path)
    output_dir = Path(out_dir) if out_dir is not None else md_path_obj.parent
    try:
        import md_parser_no_llm

        cover_meta = None
        if source_pdf_path is not None and Path(source_pdf_path).is_file():
            cover_meta = extract_certificate_cover_meta(Path(source_pdf_path)).to_dict()

        result = md_parser_no_llm.parse_md_to_json(
            md_path=str(md_path_obj),
            out_dir=output_dir,
            source_pdf_path=source_pdf_path,
            llm_client=llm_client if allow_llm_fallback else None,
            cover_meta=cover_meta,
            progress_callback=getattr(hooks, "parser_progress_callback", None) if hooks is not None else None,
        )
        if not result:
            raise RuntimeError(f"MD parser returned empty result for {md_path_obj.name}")

        json_path = output_dir / md_path_obj.with_suffix(".json").name
        if not json_path.exists():
            raise FileNotFoundError(f"MD parser did not write JSON: {json_path}")
        try:
            normalize_certificate_json_file(json_path)
        except Exception as exc:
            if hooks is not None and hasattr(hooks, "emit_info"):
                hooks.emit_info(f"字段归一化失败，保留原始 JSON: {exc}")
        return json_path
    except Exception as exc:
        if isinstance(exc, (RuntimeError, FileNotFoundError)):
            raise
        raise RuntimeError(f"MD parser failed for {md_path_obj.name}: {exc}") from exc
