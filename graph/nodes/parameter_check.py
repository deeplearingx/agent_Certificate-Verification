#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
参数与不确定度核验节点
"""

from langchain_app.graph.state import VerificationState
from langchain_app.checks import parameter_check_wrapper, check_parameters, run_llm_mode


def parameter_check_node(state: VerificationState) -> VerificationState:
    """
    执行参数与不确定度核验

    Args:
        state: 当前状态

    Returns:
        VerificationState: 更新后的状态
    """
    if state.should_stop:
        return state

    state.set_progress(0.99, "参数与不确定度核验")
    state.add_log("开始参数与不确定度核验")

    try:
        # 调用 langchain_app/checks/parameter 模块
        report = run_llm_mode(
            state.json_path,
            state.runtime_cfg,
            stop_event=None,
            embedder_obj=state.embedder,
        )

        state.parameter_result = report
        state.set_progress(1.0, "参数与不确定度核验完成")
        state.add_log("参数与不确定度核验完成")

    except Exception as e:
        state.add_error(f"参数与不确定度核验失败: {e}")
        state.set_progress(1.0, "参数与不确定度核验失败")

    return state


# ==================== 兼容旧接口 ====================

def parameter_check_wrapper(json_path: str, config, embedder=None) -> str:
    """
    兼容性函数，用于直接调用参数与不确定度核验

    Args:
        json_path: JSON文件路径
        config: 配置对象
        embedder: 嵌入模型对象（可选）

    Returns:
        str: 核验报告
    """
    return run_llm_mode(
        json_path,
        config,
        stop_event=None,
        embedder_obj=embedder,
    )
