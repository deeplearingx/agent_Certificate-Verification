#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
解析Markdown到JSON节点
"""

import sys
from typing import Optional
from pathlib import Path
from langchain_app.graph.state import VerificationState

# 添加项目根目录到路径以支持旧模块
import os
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent))

# 动态导入旧的解析器
try:
    import md_parser_no_llm
except ImportError as e:
    raise ImportError(f"无法导入 md_parser_no_llm: {e}") from e


def parse_json_node(state: VerificationState) -> VerificationState:
    """
    将Markdown解析为JSON

    Args:
        state: 当前状态

    Returns:
        VerificationState: 更新后的状态
    """
    state.set_progress(0.3, "Markdown解析")
    state.add_log("开始Markdown解析")

    try:
        md_path = Path(state.md_path)

        # 调用 Markdown 解析函数
        json_path = md_parser_no_llm.parse_md_to_json(
            str(md_path),
            str(state.config.local_json_dir)
        )

        if json_path is None:
            raise Exception("Markdown解析失败，返回了None")

        state.json_path = str(json_path)
        state.set_progress(0.4, "Markdown解析完成")
        state.add_log(f"Markdown解析成功: {json_path}")

    except Exception as e:
        state.add_error(f"Markdown解析失败: {e}")
        state.should_stop = True
        state.set_progress(0.4, "Markdown解析失败")

    return state


# ==================== 兼容旧接口 ====================

def parse_md_to_json(md_path: str, config) -> Optional[str]:
    """
    兼容性函数，用于直接调用Markdown解析

    Args:
        md_path: Markdown文件路径
        config: 配置对象

    Returns:
        Optional[str]: JSON文件路径，失败返回None
    """
    try:
        return md_parser_no_llm.parse_md_to_json(
            str(md_path),
            str(config.local_json_dir)
        )
    except Exception as e:
        return None
