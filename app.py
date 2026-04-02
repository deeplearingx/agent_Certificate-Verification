#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI 智能文档核验系统 - LangGraph 编排 + LangChain 能力层

与原始 app.py 功能相同，但使用 LangGraph 架构
"""

import os
import sys
import threading
from pathlib import Path

import streamlit as st

# 添加项目根目录到路径
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from langchain_app.utils.config import AppConfig, get_app_config
from langchain_app.core import (
    PipelineHooks,
    run_verification,
    load_shared_embedder,
)


@st.cache_resource
def load_global_model(model_path: str):
    """加载全局嵌入模型 (缓存)"""
    return load_shared_embedder(model_path)


def main():
    """主函数 - 与原始 app.py 功能相同"""
    st.set_page_config(
        page_title="AI 文档核验系统 - LangGraph版",
        page_icon="📄",
        layout="wide"
    )

    st.title("AI 智能文档核验系统")
    st.markdown("对校准证书执行完整性、准确性和合规性检查。")

    # 初始化配置
    APP_CONFIG = get_app_config()

    # 初始化会话状态
    if "running" not in st.session_state:
        st.session_state.running = False
    if "stop_event" not in st.session_state:
        st.session_state.stop_event = threading.Event()

    # 侧边栏配置
    with st.sidebar:
        st.header("系统配置")

        api_key_input = st.text_input(
            "DeepSeek API Key",
            value=APP_CONFIG.api_key,
            type="password"
        )

        with st.expander("LLM 参数", expanded=True):
            temperature = st.slider("Temperature", 0.0, 1.0, APP_CONFIG.temperature, 0.1)
            max_tokens = st.number_input("Max Tokens", 512, 8192, APP_CONFIG.max_tokens, 256)
            top_k = st.number_input("Top K", 1, 100, APP_CONFIG.topk, 5)
            model_name = st.selectbox(
                "Model",
                ["deepseek-chat", "deepseek-coder"],
                index=0 if APP_CONFIG.model == "deepseek-chat" else 1
            )

        with st.expander("路径配置", expanded=False):
            embed_model = st.text_input("Embedding Model Path", value=str(APP_CONFIG.embed_model_path))

    # 更新配置
    current_config = APP_CONFIG.with_overrides(
        api_key=api_key_input,
        temperature=temperature,
        max_tokens=max_tokens,
        topk=top_k,
        model=model_name,
        embed_model_path=embed_model
    ).ensure_directories()

    # 主界面
    uploaded_file = st.file_uploader("请上传待核验的 PDF 文件", type=["pdf"])

    if uploaded_file:
        st.write(f"文件名: **{uploaded_file.name}**")
        st.write(f"大小: {uploaded_file.size / 1024:.2f} KB")

        st.divider()

        button_placeholder = st.empty()

        if st.session_state.running:
            if button_placeholder.button("正在核验中... 点击终止"):
                st.session_state.stop_event.set()
                st.rerun()
        else:
            if button_placeholder.button("开始智能核验 (LangGraph版)"):
                if not api_key_input:
                    st.error("请先提供 API Key")
                else:
                    st.session_state.running = True
                    st.rerun()

    # 执行核验流程
    if st.session_state.running and uploaded_file:
        # 保存上传的PDF
        target_pdf_path = current_config.local_pdf_dir / uploaded_file.name
        target_pdf_path.write_bytes(uploaded_file.getbuffer())

        # 初始化进度和状态显示
        result_container = st.container()
        progress_bar = result_container.progress(0)
        status_text = result_container.empty()

        # 新增：执行信息显示区域
        with result_container:
            st.divider()
            st.subheader("执行信息")

            # 使用占位符来实时更新信息
            info_placeholder = st.empty()

        # 收集日志、警告、错误的列表
        logs_list = []
        warnings_list = []
        errors_list = []

        # 初始化Hook机制，增强版
        def log_info(msg):
            logs_list.append(msg)
            with info_placeholder:
                with st.expander("[日志] 日志", expanded=True):
                    for log in logs_list:
                        st.text(log)
            st.info(msg)

        def log_warning(msg):
            warnings_list.append(msg)
            with info_placeholder:
                col1, col2, col3 = st.columns(3)
                with col1:
                    with st.expander("[日志] 日志", expanded=True):
                        for log in logs_list:
                            st.text(log)
                with col2:
                    with st.expander("[警告] 警告", expanded=True):
                        for warn in warnings_list:
                            st.warning(warn)
                with col3:
                    with st.expander("[错误] 错误", expanded=False):
                        for err in errors_list:
                            st.error(err)
            st.warning(msg)

        def log_error(msg):
            errors_list.append(msg)
            with info_placeholder:
                col1, col2, col3 = st.columns(3)
                with col1:
                    with st.expander("[日志] 日志", expanded=True):
                        for log in logs_list:
                            st.text(log)
                with col2:
                    with st.expander("[警告] 警告", expanded=True):
                        for warn in warnings_list:
                            st.warning(warn)
                with col3:
                    with st.expander("[错误] 错误", expanded=True):
                        for err in errors_list:
                            st.error(err)
            st.error(msg)

        hooks = PipelineHooks(
            set_status=status_text.text,
            set_progress=progress_bar.progress,
            info=log_info,
            warning=log_warning,
            error=log_error,
            success=st.success,
        )

        # 执行核验
        try:
            shared_embedder = load_global_model(str(current_config.embed_model_path))
            final_report = run_verification(
                pdf_file_path=target_pdf_path,
                config=current_config,
                hooks=hooks,
                stop_event=st.session_state.stop_event,
                embedder=shared_embedder,
            )

            if final_report:
                st.success("核验完成")
                st.session_state["last_report"] = final_report

                # 保存报告
                report_path = current_config.final_reports_dir / f"Report_{target_pdf_path.stem}.md"
                report_path.write_text(final_report, encoding="utf-8")

                # 下载按钮
                st.download_button(
                    "下载 Markdown 报告",
                    final_report,
                    file_name=report_path.name,
                    mime="text/markdown"
                )

                # 显示报告
                st.markdown(final_report)

        except Exception as e:
            st.error(f"核验过程中出错: {e}")
            import traceback
            st.exception(e)
        finally:
            st.session_state.running = False
            st.session_state.stop_event.clear()

    # 显示最后一份报告
    if "last_report" in st.session_state and not st.session_state.running:
        with st.expander("查看最后一份核验报告", expanded=False):
            st.markdown(st.session_state["last_report"])


if __name__ == "__main__":
    main()
