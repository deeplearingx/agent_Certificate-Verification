#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LangGraph pipeline that reproduces the original verification flow inside langchain_app.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from langchain_app.graph import create_initial_state, run_verification_graph
from langchain_app.services.parsing import (
    json_cache_needs_refresh as json_cache_needs_refresh_service,
    pdf_to_md_first_step as pdf_to_md_first_step_service,
)
from langchain_app.utils.config import AppConfig


@dataclass
class PipelineHooks:
    set_status: Optional[Callable[[str], None]] = None
    set_progress: Optional[Callable[[int], None]] = None
    info: Optional[Callable[[str], None]] = None
    warning: Optional[Callable[[str], None]] = None
    error: Optional[Callable[[str], None]] = None
    success: Optional[Callable[[str], None]] = None

    def emit_status(self, message: str) -> None:
        if self.set_status:
            self.set_status(message)

    def emit_progress(self, value: int) -> None:
        if self.set_progress:
            self.set_progress(value)

    def emit_info(self, message: str) -> None:
        if self.info:
            self.info(message)

    def emit_warning(self, message: str) -> None:
        if self.warning:
            self.warning(message)

    def emit_error(self, message: str) -> None:
        if self.error:
            self.error(message)

    def emit_success(self, message: str) -> None:
        if self.success:
            self.success(message)


@dataclass
class SentenceTransformerAdapter:
    """Wrap SentenceTransformer with the LangChain embedding interface."""

    model: Any

    def embed_documents(self, texts):
        return self.model.encode(list(texts), convert_to_numpy=True).tolist()

    def embed_query(self, text):
        return self.model.encode(text, convert_to_numpy=True).tolist()


def load_shared_embedder(model_path: str) -> Any:
    try:
        from sentence_transformers import SentenceTransformer as _SentenceTransformer
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError("sentence_transformers is required to load the shared embedder") from exc

    model_path_obj = Path(model_path)
    if model_path_obj.exists():
        return SentenceTransformerAdapter(_SentenceTransformer(str(model_path_obj)))

    local_models = Path(__file__).resolve().parents[2] / "models"
    if local_models.exists():
        import os

        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        return SentenceTransformerAdapter(_SentenceTransformer(str(local_models)))

    return SentenceTransformerAdapter(_SentenceTransformer(model_path))


def pdf_to_md_first_step(
    pdf_path: Path,
    config: AppConfig,
    hooks: Optional[PipelineHooks],
    stop_event,
    lang: str = "ch",
):
    return pdf_to_md_first_step_service(pdf_path, config, hooks or PipelineHooks(), stop_event, lang=lang)


def json_cache_needs_refresh(json_path: Path) -> bool:
    return json_cache_needs_refresh_service(json_path)


def run_verification(
    pdf_file_path: Path,
    config: AppConfig,
    hooks: Optional[PipelineHooks] = None,
    stop_event=None,
    embedder: Optional[Any] = None,
    llm_client: Optional[Any] = None,
) -> Optional[str]:
    """
    Run the LangGraph verification flow and return the final report.
    """
    hooks = hooks or PipelineHooks()
    config.apply_environment()

    shared_embedder = embedder
    shared_llm_client = llm_client
    if shared_llm_client is None:
        try:
            from langchain_app.core import create_llm_client

            shared_llm_client = create_llm_client(config)
        except Exception:
            shared_llm_client = None

    initial_state = create_initial_state(
        pdf_path=str(pdf_file_path),
        config=config,
        runtime_cfg=config,
        embedder=shared_embedder,
        llm_client=shared_llm_client,
        hooks=hooks,
        stop_event=stop_event,
    )

    final_state = run_verification_graph(initial_state)
    return final_state.final_report or None
