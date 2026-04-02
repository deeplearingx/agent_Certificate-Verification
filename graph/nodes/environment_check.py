#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
环境条件核验节点
"""

from langchain_app.graph.state import VerificationState
from langchain_app.checks import check_environment, environment_check_wrapper


def environment_check_node(state: VerificationState) -> VerificationState:
    """
    执行环境条件核验

    Args:
        state: 当前状态

    Returns:
        VerificationState: 更新后的状态
    """
    if state.should_stop:
        return state

    state.set_progress(0.7, "环境条件核验")
    state.add_log("开始环境条件核验")

    try:
        # 调用 langchain_app/checks/environment 模块
        report = check_environment(
            state.json_path,
            state.runtime_cfg
        )

        state.environment_result = report
        state.set_progress(0.8, "环境条件核验完成")
        state.add_log("环境条件核验完成")

    except Exception as e:
        state.add_error(f"环境条件核验失败: {e}")
        state.set_progress(0.8, "环境条件核验失败")

    return state


# ==================== 兼容旧接口 ====================

def environment_check_wrapper(json_path: str, config) -> str:
    """
    兼容性函数，用于直接调用环境条件核验

    Args:
        json_path: JSON文件路径
        config: 配置对象

    Returns:
        str: 核验报告
    """
    return check_environment(
        json_path,
        config
    )
