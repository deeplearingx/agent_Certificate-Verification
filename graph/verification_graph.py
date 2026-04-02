#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LangGraph 验证流程主图构建

使用 StateGraph 构建完整的文档核验流程
"""

from typing import Optional, Any
from pathlib import Path

# LangGraph 导入
from langgraph.graph import StateGraph, END

# 本地导入
from langchain_app.graph.state import VerificationState, create_initial_state
from langchain_app.graph.nodes.parse_pdf import parse_pdf_node
from langchain_app.graph.nodes.parse_json import parse_json_node
from langchain_app.graph.nodes.integrity_check import integrity_check_node
from langchain_app.graph.nodes.environment_check import environment_check_node
from langchain_app.graph.nodes.location_check import location_check_node
from langchain_app.graph.nodes.cycle_check import cycle_check_node
from langchain_app.graph.nodes.parameter_check import parameter_check_node
from langchain_app.graph.nodes.assemble_report import assemble_report_node
from langchain_app.core import load_shared_embedder, create_llm_client


def build_verification_graph() -> StateGraph:
    """
    构建文档核验流程图

    Returns:
        StateGraph: 配置好的 StateGraph 对象
    """
    # 1. 创建状态图
    graph = StateGraph(VerificationState)

    # 2. 添加节点
    graph.add_node("parse_pdf", parse_pdf_node)
    graph.add_node("parse_json", parse_json_node)
    graph.add_node("integrity_check", integrity_check_node)
    graph.add_node("environment_check", environment_check_node)
    graph.add_node("location_check", location_check_node)
    graph.add_node("cycle_check", cycle_check_node)
    graph.add_node("parameter_check", parameter_check_node)
    graph.add_node("assemble_report", assemble_report_node)

    # 3. 设置入口点
    graph.set_entry_point("parse_pdf")

    # 4. 添加边和条件边
    # 串行流程，每个步骤完成后进入下一步
    # parse_pdf -> parse_json
    graph.add_edge("parse_pdf", "parse_json")

    # parse_json -> integrity_check (或直接到 assemble_report)
    graph.add_edge("parse_json", "integrity_check")

    # integrity_check -> environment_check (或直接到 assemble_report)
    graph.add_conditional_edges(
        "integrity_check",
        lambda state: "assemble_report" if state.should_stop else "environment_check",
        {
            "assemble_report": "assemble_report",
            "environment_check": "environment_check",
        },
    )

    # environment_check -> location_check
    graph.add_edge("environment_check", "location_check")

    # location_check -> cycle_check
    graph.add_edge("location_check", "cycle_check")

    # cycle_check -> parameter_check
    graph.add_edge("cycle_check", "parameter_check")

    # parameter_check -> assemble_report
    graph.add_edge("parameter_check", "assemble_report")

    # assemble_report -> END
    graph.add_edge("assemble_report", END)

    return graph


def create_graph():
    """
    创建可执行的图

    Returns:
        Graph: 编译好的可执行图
    """
    graph = build_verification_graph()
    return graph.compile()


def run_verification_graph(
    initial_state: VerificationState,
) -> VerificationState:
    """
    使用 LangGraph 运行完整的文档核验流程

    接受初始状态，执行图流程，返回最终状态

    Args:
        initial_state: 初始状态对象

    Returns:
        VerificationState: 最终状态
    """
    # 构建并执行图
    try:
        graph = create_graph()
        final_state = graph.invoke(initial_state)
        return final_state

    except Exception as e:
        print(f"Graph执行失败: {e}")
        import traceback
        traceback.print_exc()
        initial_state.add_error(f"Graph执行失败: {e}")
        return initial_state


def run_verification_graph_with_config(
    pdf_path: str,
    config: Any,
    embedder: Optional[Any] = None,
    llm_client: Optional[Any] = None,
    hooks: Optional[Any] = None,
    stop_event=None,
) -> Optional[str]:
    """
    使用 LangGraph 运行完整的文档核验流程（兼容旧接口）

    这是与原始 run_verification 完全兼容的接口，
    但内部使用 LangGraph 实现流程编排

    Args:
        pdf_path: PDF文件路径
        config: 应用配置
        embedder: 嵌入模型（可选）
        llm_client: LLM客户端（可选）
        hooks: 钩子（可选，暂不支持）
        stop_event: 停止事件（可选，暂不支持）

    Returns:
        Optional[str]: 最终报告，失败返回 None
    """
    # 初始化资源
    if embedder is None:
        embedder = load_shared_embedder(str(config.embed_model_path))

    if llm_client is None:
        llm_client = create_llm_client(config)

    # 创建初始状态
    state = create_initial_state(
        pdf_path=pdf_path,
        config=config,
        embedder=embedder,
        llm_client=llm_client,
    )

    # 构建并执行图
    try:
        graph = create_graph()
        result = graph.invoke(state)

        # 返回最终报告
        if result.final_report:
            return result.final_report

        if result.errors:
            print(f"Graph执行过程中有错误: {result.errors}")
            return None

        return None

    except Exception as e:
        print(f"Graph执行失败: {e}")
        import traceback
        traceback.print_exc()
        return None


# ==================== 兼容性入口 ====================

def build_graph() -> StateGraph:
    """
    兼容性函数，创建核验流程图

    Returns:
        StateGraph: 状态图对象
    """
    return build_verification_graph()


# ==================== 快速测试 ====================

if __name__ == "__main__":
    # 快速测试图构建
    print("测试构建 LangGraph...")
    try:
        graph = build_verification_graph()
        compiled = graph.compile()
        print("✓ Graph构建成功!")
        print(f"✓ 节点: {compiled.nodes.keys()}")
    except Exception as e:
        print(f"✗ Graph构建失败: {e}")
        import traceback
        traceback.print_exc()
