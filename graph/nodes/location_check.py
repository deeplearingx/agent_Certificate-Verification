#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
校准地点核验节点
"""

from langchain_app.graph.state import VerificationState
from langchain_app.checks import check_location, location_check_wrapper


def location_check_node(state: VerificationState) -> VerificationState:
    """
    执行校准地点核验

    Args:
        state: 当前状态

    Returns:
        VerificationState: 更新后的状态
    """
    if state.should_stop:
        return state

    state.set_progress(0.85, "校准地点核验")
    state.add_log("开始校准地点核验")

    try:
        # 调用 langchain_app/checks/location 模块
        report = check_location(
            json_file=state.json_path,
            cfg=state.runtime_cfg,
            embedder_obj=state.embedder,
            stop_event=None,
        )

        state.location_result = report
        state.set_progress(0.9, "校准地点核验完成")
        state.add_log("校准地点核验完成")

    except Exception as e:
        state.add_error(f"校准地点核验失败: {e}")
        state.set_progress(0.9, "校准地点核验失败")

    return state


# ==================== 兼容旧接口 ====================

def location_check_wrapper(json_path: str, config, embedder=None) -> str:
    """
    兼容性函数，用于直接调用校准地点核验

    Args:
        json_path: JSON文件路径
        config: 配置对象
        embedder: 嵌入模型对象（可选）

    Returns:
        str: 核验报告
    """
    return check_location(
        json_file=json_path,
        cfg=config,
        embedder_obj=embedder,
        stop_event=None,
    )
