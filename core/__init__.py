#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
核心模块 - LangChain重构版

包含：
- LLM客户端：封装与DeepSeek的通信
- 向量数据库：ChromaDB管理
- 报告生成：核验报告生成
- 流水线编排：完整的核验流程（按需导入）
"""

from .llm_client import LLMClient, create_llm_client
from .vector_db import VectorDatabase, load_vector_db
from .report_generator import VerificationReport, build_verification_report_header

# 轻量导出 - 避免在包初始化时导入可能触发循环依赖的模块
__all__ = [
    "LLMClient",
    "create_llm_client",
    "VectorDatabase",
    "load_vector_db",
    "VerificationReport",
    "build_verification_report_header",
]

# 按需导入的模块（避免循环导入）
def __getattr__(name):
    if name == "PipelineHooks":
        from .pipeline import PipelineHooks
        return PipelineHooks
    if name == "run_verification":
        from .pipeline import run_verification
        return run_verification
    if name == "load_shared_embedder":
        from .pipeline import load_shared_embedder
        return load_shared_embedder
    if name == "pdf_to_md_first_step":
        from .pipeline import pdf_to_md_first_step
        return pdf_to_md_first_step
    if name == "json_cache_needs_refresh":
        from .pipeline import json_cache_needs_refresh
        return json_cache_needs_refresh
    raise AttributeError(f"module 'langchain_app.core' has no attribute '{name}'")
