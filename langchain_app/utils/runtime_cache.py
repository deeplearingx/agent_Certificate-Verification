#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Windows runtime cache relocation helpers.
"""

from __future__ import annotations

import os
import sys
import json
from pathlib import Path


DEFAULT_WINDOWS_AI_CACHE_ROOT = Path(r"D:\ai_cache")

_WINDOWS_CACHE_SUBDIRS = {
    "HF_HOME": "hf",
    "HF_HUB_CACHE": "hf\\hub",
    "HUGGINGFACE_HUB_CACHE": "hf\\hub",
    "MODELSCOPE_CACHE": "modelscope",
    "MODELSCOPE_HOME": "modelscope",
    "TORCH_HOME": "torch",
    "PIP_CACHE_DIR": "pip",
    "CONDA_PKGS_DIRS": "conda_pkgs",
    "TMP": "temp",
    "TEMP": "temp",
    "TMPDIR": "temp",
    "TEMPDIR": "temp",
    "DOC_VERIFICATION_MINERU_TMP_DIR": "mineru_output",
}

_WINDOWS_NATIVE_RUNTIME_DEFAULTS = {
    # Conda environments on Windows can load libiomp5md.dll from more than one
    # numerical package. Without this, torch/sentence-transformers may abort the
    # process before Python can raise a normal exception.
    "KMP_DUPLICATE_LIB_OK": "TRUE",
    "OMP_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    # The Windows Triton build can overflow while Torch Inductor autotunes
    # MinerU's VLM kernels. Eager CUDA inference remains enabled; only the
    # unstable compile path is disabled.
    "TORCH_COMPILE_DISABLE": "1",
}


def _is_windows_platform() -> bool:
    return sys.platform.startswith("win")


def resolve_mineru_backend(backend: str) -> str:
    """Resolve the backend that MinerU will actually receive on this platform."""
    normalized = str(backend or "").strip().lower()
    if not _is_windows_platform() or normalized != "hybrid-auto-engine":
        return backend
    override = str(os.getenv("MINERU_WINDOWS_HYBRID_BACKEND", "") or "").strip()
    return override or "hybrid-transformers"


def _project_fallback_ai_cache_root() -> Path:
    return Path(__file__).resolve().parents[2] / ".runtime" / "ai_cache"


def _default_windows_ai_cache_root() -> Path:
    if DEFAULT_WINDOWS_AI_CACHE_ROOT.exists():
        return DEFAULT_WINDOWS_AI_CACHE_ROOT
    anchor = DEFAULT_WINDOWS_AI_CACHE_ROOT.anchor
    if anchor and Path(anchor).exists():
        return DEFAULT_WINDOWS_AI_CACHE_ROOT
    return _project_fallback_ai_cache_root()


def resolve_windows_ai_cache_root() -> Path | None:
    if not _is_windows_platform():
        return None
    configured = str(os.getenv("AI_CACHE_ROOT", "") or "").strip()
    return Path(configured) if configured else _default_windows_ai_cache_root()


def _find_local_mineru_models(root: Path) -> dict[str, Path] | None:
    """Return complete local VLM and pipeline roots required by hybrid parsing."""
    vlm_candidates = (
        root / "modelscope" / "models" / "OpenDataLab" / "MinerU2___5-2509-1___2B",
        root / "modelscope" / "hub" / "models" / "OpenDataLab" / "MinerU2___5-2509-1___2B",
    )
    pipeline_candidates = (
        root / "modelscope" / "models" / "OpenDataLab" / "PDF-Extract-Kit-1___0",
        root / "modelscope" / "hub" / "models" / "OpenDataLab" / "PDF-Extract-Kit-1___0",
    )
    vlm_model = None
    for candidate in vlm_candidates:
        if (candidate / "model.safetensors").is_file() and (candidate / "config.json").is_file():
            vlm_model = candidate
            break
    pipeline_model = None
    for candidate in pipeline_candidates:
        if (candidate / "models" / "OCR" / "paddleocr_torch").is_dir():
            pipeline_model = candidate
            break
    if vlm_model is None or pipeline_model is None:
        return None
    return {"vlm": vlm_model, "pipeline": pipeline_model}


def _configure_local_mineru_vlm(root: Path) -> None:
    """Prefer an already-downloaded MinerU VLM model over ModelScope locks.

    MinerU's ModelScope lookup can block indefinitely on Windows while waiting
    for a cache lock even when the complete VLM model is already present.  A
    small generated MinerU config lets its supported ``local`` source load the
    same model directly.  Explicit user settings always take precedence.
    """
    if str(os.getenv("MINERU_MODEL_SOURCE", "") or "").strip():
        return
    model_dirs = _find_local_mineru_models(root)
    if model_dirs is None:
        return
    payload = {"models-dir": {name: str(path) for name, path in model_dirs.items()}}
    # The shared cache can be read-only (for example, under a managed desktop
    # sandbox).  Prefer it, but keep a writable project-local fallback so a
    # cache permission issue cannot prevent MinerU from loading its local VLM.
    project_root = Path(__file__).resolve().parents[2]
    candidates = (root / "mineru.local.json", project_root / ".runtime" / "mineru.local.json")
    for config_path in candidates:
        try:
            config_path.parent.mkdir(parents=True, exist_ok=True)
            existing = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else None
            if existing != payload:
                config_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            continue
        os.environ.setdefault("MINERU_MODEL_SOURCE", "local")
        os.environ.setdefault("MINERU_TOOLS_CONFIG_JSON", str(config_path))
        return


def _ensure_cache_tree(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for relative in set(_WINDOWS_CACHE_SUBDIRS.values()):
        (root / relative).mkdir(parents=True, exist_ok=True)


def apply_default_windows_ai_cache_env() -> Path | None:
    root = resolve_windows_ai_cache_root()
    if root is None:
        return None

    try:
        _ensure_cache_tree(root)
    except OSError:
        fallback = _project_fallback_ai_cache_root()
        if fallback == root:
            raise
        root = fallback
        _ensure_cache_tree(root)

    for env_name, relative in _WINDOWS_CACHE_SUBDIRS.items():
        os.environ.setdefault(env_name, str(root / relative))

    for env_name, value in _WINDOWS_NATIVE_RUNTIME_DEFAULTS.items():
        os.environ.setdefault(env_name, value)

    _configure_local_mineru_vlm(root)

    return root


def get_mineru_tmp_dir() -> Path | None:
    configured = str(os.getenv("DOC_VERIFICATION_MINERU_TMP_DIR", "") or "").strip()
    if configured:
        return Path(configured)
    root = resolve_windows_ai_cache_root()
    if root is None:
        return None
    return root / "mineru_output"
