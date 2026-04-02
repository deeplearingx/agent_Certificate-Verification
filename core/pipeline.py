#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
流水线编排模块 - LangGraph 重构版

**角色说明**: 本模块是 LangGraph 主流程的兼容入口层
- 提供与原始项目完全兼容的接口
- 内部使用 LangGraph 作为主流程编排
- 避免重复业务逻辑实现，职责单一

主要职责:
1. 提供兼容性接口 `run_verification()`
2. 加载和初始化共享资源（embedder、hooks）
3. 调用 LangGraph 并返回结果
"""

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from sentence_transformers import SentenceTransformer

from langchain_app.utils.config import AppConfig, get_app_config
from langchain_app.core.report_generator import build_verification_report_header
from langchain_app.services.parsing import pdf_to_md_first_step


@dataclass
class PipelineHooks:
    """
    流水线钩子 - 用于状态和进度反馈

    与原始项目完全兼容的钩子接口
    """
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


def load_shared_embedder(model_path: str) -> SentenceTransformer:
    """加载共享的嵌入模型"""
    return SentenceTransformer(model_path)


def run_verification(
    pdf_file_path: Path,
    config: AppConfig,
    hooks: Optional[PipelineHooks] = None,
    stop_event=None,
    embedder: Optional[SentenceTransformer] = None,
) -> Optional[str]:
    """
    运行完整的核验流水线 - Graph 兼容入口

    **职责**: 本函数是 LangGraph 主流程的兼容性包装
    - 保持与原始 `run_verification()` 完全相同的接口
    - 内部委托给 LangGraph 执行实际核验
    - 初始化共享资源和报告头

    Args:
        pdf_file_path: PDF文件路径
        config: 应用配置
        hooks: 流水线钩子
        stop_event: 停止事件
        embedder: 嵌入模型

    Returns:
        Optional[str]: 核验报告Markdown，失败返回None
    """
    hooks = hooks or PipelineHooks()
    config.apply_environment()

    # 构建报告头
    report = build_verification_report_header(
        source_name=pdf_file_path.name,
        verified_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        model=config.model,
        temperature=config.temperature,
        topk=config.topk,
    )

    if stop_event is not None and stop_event.is_set():
        return "任务已终止"

    # 阶段 1: PDF -> MD（使用服务层）
    hooks.emit_status("Processing [0/6]: PDF -> MD")
    hooks.emit_progress(5)

    md_path = pdf_to_md_first_step(pdf_file_path, config, hooks, stop_event, lang="ch")

    if stop_event is not None and stop_event.is_set():
        return "任务已终止 (PDF->MD)"
    if not md_path or not md_path.exists():
        hooks.emit_error("PDF -> MD failed: markdown file was not generated")
        return None
    report.add_section(f"## PDF -> MD 成功\n> 生成 MD: `{md_path.name}`\n")

    # 加载嵌入模型
    hooks.emit_status("Preparing embedding model...")
    hooks.emit_progress(10)
    shared_embedder = embedder or load_shared_embedder(config.embed_model_path)

    if stop_event is not None and stop_event.is_set():
        return "任务已终止"

    # 阶段 2: MD -> JSON（直接调用原始模块）
    hooks.emit_status("Processing [1/6]: MD -> JSON")
    hooks.emit_progress(15)

    try:
        import sys
        from pathlib import Path
        import tempfile
        import json

        expected_json_name = md_path.with_suffix(".json").name
        json_path = config.local_json_dir / expected_json_name

        # 检查缓存是否需要刷新
        def _check_json_cache(path):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return False  # 简单假设不需要刷新
            except Exception:
                return True

        if json_path.exists() and _check_json_cache(json_path):
            json_path.unlink()

        if json_path.exists():
            hooks.emit_info(f"Cache hit: reuse JSON {expected_json_name}")
            report.add_section(f"## MD 解析 (跳过)\n> 检测到现有 JSON `{expected_json_name}`，直接使用。\n")
        else:
            sys.path.insert(0, str(config.root_dir))
            import md_parser_no_llm
            result = md_parser_no_llm.parse_md_to_json(
                md_path=str(md_path),
                out_dir=str(config.local_json_dir)
            )
            if not result:
                raise RuntimeError("MD parser returned empty result")
            report.add_section(f"## MD 解析成功\n> 生成 JSON: `{json_path.name}`\n")

    except Exception as exc:
        hooks.emit_error(f"MD -> JSON failed: {exc}")
        return None

    if stop_event is not None and stop_event.is_set():
        return "任务已终止"

    # 阶段 3: 委托给 LangGraph 执行核验
    hooks.emit_status("Processing [2/6]: LangGraph 流程开始")
    hooks.emit_progress(30)

    try:
        from langchain_app.graph.state import create_initial_state
        from langchain_app.graph import run_verification_graph

        initial_state = create_initial_state(
            pdf_path=str(pdf_file_path),
            config=config,
            embedder=shared_embedder,
            llm_client=None,
        )
        initial_state.json_path = str(json_path)
        initial_state.md_path = str(md_path)

        final_state = run_verification_graph(initial_state)

        # 返回 Graph 组装好的最终报告
        hooks.emit_status("Verification completed")
        hooks.emit_progress(100)

        return final_state.final_report

    except Exception as exc:
        hooks.emit_error(f"LangGraph 流程失败: {exc}")
        import traceback
        print("详细错误:", traceback.format_exc())
        return None
