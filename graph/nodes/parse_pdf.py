#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
解析PDF到Markdown节点
"""

from typing import Optional
from pathlib import Path
from langchain_app.graph.state import VerificationState
from langchain_app.services.parsing import pdf_to_md_first_step


def parse_pdf_node(state: VerificationState) -> VerificationState:
    """
    将PDF解析为Markdown

    Args:
        state: 当前状态

    Returns:
        VerificationState: 更新后的状态
    """
    state.set_progress(0.1, "PDF解析")
    state.add_log("开始PDF解析")

    try:
        pdf_path = Path(state.source_pdf_path)

        # 调用PDF解析函数
        md_path = pdf_to_md_first_step(
            pdf_file_path=pdf_path,
            config=state.config,
            hooks=None,
            stop_event=None
        )

        if md_path is None:
            raise Exception("PDF解析失败，返回了None")

        state.md_path = str(md_path)
        state.set_progress(0.2, "PDF解析完成")
        state.add_log(f"PDF解析成功: {md_path}")

    except Exception as e:
        state.add_error(f"PDF解析失败: {e}")
        state.should_stop = True
        state.set_progress(0.2, "PDF解析失败")

    return state


# ==================== 兼容旧接口 ====================

def parse_pdf_to_md(pdf_path: str, config) -> Optional[str]:
    """
    兼容性函数，用于直接调用PDF解析

    Args:
        pdf_path: PDF文件路径
        config: 配置对象

    Returns:
        Optional[str]: Markdown文件路径，失败返回None
    """
    try:
        return str(pdf_to_md_first_step(
            pdf_file_path=Path(pdf_path),
            config=config,
            hooks=None,
            stop_event=None
        ))
    except Exception as e:
        return None
