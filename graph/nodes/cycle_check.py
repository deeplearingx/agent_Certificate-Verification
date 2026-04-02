#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
校准周期核验节点
"""

from langchain_app.graph.state import VerificationState
from langchain_app.checks import check_cycle_reasonableness, cycle_check_wrapper


def cycle_check_node(state: VerificationState) -> VerificationState:
    """
    执行校准周期核验

    Args:
        state: 当前状态

    Returns:
        VerificationState: 更新后的状态
    """
    if state.should_stop:
        return state

    state.set_progress(0.95, "校准周期核验")
    state.add_log("开始校准周期核验")

    try:
        # 调用 langchain_app/checks/cycle 模块
        try:
            report = check_cycle_reasonableness(
                state.json_path,
                state.runtime_cfg,
                stop_event=None,
            )
        except TypeError:
            # 处理可能的参数不匹配
            report = check_cycle_reasonableness(
                state.json_path,
                state.runtime_cfg,
            )

        state.cycle_result = report
        state.set_progress(0.98, "校准周期核验完成")
        state.add_log("校准周期核验完成")

    except Exception as e:
        state.add_error(f"校准周期核验失败: {e}")
        state.set_progress(0.98, "校准周期核验失败")

    return state


# ==================== 兼容旧接口 ====================

def cycle_check_wrapper(json_path: str, config) -> str:
    """
    兼容性函数，用于直接调用校准周期核验

    Args:
        json_path: JSON文件路径
        config: 配置对象

    Returns:
        str: 核验报告
    """
    try:
        return check_cycle_reasonableness(
            json_path,
            config,
            stop_event=None,
        )
    except TypeError:
        return check_cycle_reasonableness(
            json_path,
            config,
        )
