#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
完整性核验节点
"""

from langchain_app.graph.state import VerificationState
from langchain_app.checks import check_certificate_integrity, info_check_wrapper


def integrity_check_node(state: VerificationState) -> VerificationState:
    """
    执行完整性核验

    Args:
        state: 当前状态

    Returns:
        VerificationState: 更新后的状态
    """
    state.set_progress(0.5, "完整性核验")
    state.add_log("开始完整性核验")

    try:
        # 调用 langchain_app/checks/integrity 模块
        report = check_certificate_integrity(
            state.json_path,
            cfg=state.runtime_cfg
        )

        state.integrity_result = report

        # 检查是否需要停止
        if "核验终止报告" in report or "系统拒绝处理" in report:
            state.should_stop = True
            state.add_warning("报告包含终止标记，将提前结束流程")

        state.set_progress(0.6, "完整性核验完成")
        state.add_log("完整性核验完成")

    except Exception as e:
        state.add_error(f"完整性核验失败: {e}")
        state.should_stop = True
        state.set_progress(0.6, "完整性核验失败")

    return state


# ==================== 兼容旧接口 ====================

def info_check_wrapper(json_path: str, config) -> str:
    """
    兼容性函数，用于直接调用完整性核验

    Args:
        json_path: JSON文件路径
        config: 配置对象

    Returns:
        str: 核验报告
    """
    return check_certificate_integrity(
        json_path,
        cfg=config
    )
