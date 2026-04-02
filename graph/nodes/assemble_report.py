#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
报告组装节点
"""

from pathlib import Path

from langchain_app.graph.state import VerificationState
from langchain_app.core import VerificationReport


def assemble_report_node(state: VerificationState) -> VerificationState:
    """
    组装最终核验报告

    Args:
        state: 当前状态

    Returns:
        VerificationState: 更新后的状态
    """
    state.set_progress(1.0, "报告组装")
    state.add_log("开始报告组装")

    try:
        report = VerificationReport()
        source_name = Path(state.source_pdf_path).name if state.source_pdf_path else ""
        report.set_header(
            source_name=source_name,
            model=getattr(state.runtime_cfg, "model", ""),
            temperature=getattr(state.runtime_cfg, "temperature", 0.0),
            topk=getattr(state.runtime_cfg, "topk", 3)
        )

        # 添加完整性核验报告
        if state.integrity_result:
            report.add_section("## 第一步：完整性核验")
            report.add_section(state.integrity_result)

        # 添加环境条件核验报告
        if state.environment_result:
            report.add_section("## 第二步：环境条件核验", prepend_divider=True)
            report.add_section(state.environment_result)

        # 添加校准地点核验报告
        if state.location_result:
            report.add_section("## 第三步：校准地点核验", prepend_divider=True)
            report.add_section(state.location_result)

        # 添加校准周期核验报告
        if state.cycle_result:
            report.add_section("## 第四步：校准周期核验", prepend_divider=True)
            report.add_section(state.cycle_result)

        # 添加参数与不确定度核验报告
        if state.parameter_result:
            report.add_section("## 第五步：参数与不确定度核验", prepend_divider=True)
            report.add_section(state.parameter_result)

        # 保存最终报告
        state.final_report = report.render()
        state.set_progress(1.0, "报告组装完成")
        state.add_log("报告组装成功")

    except Exception as e:
        state.add_error(f"报告组装失败: {e}")
        state.set_progress(1.0, "报告组装失败")

    return state


# ==================== 兼容旧接口 ====================

def assemble_report_from_results(results) -> str:
    """
    兼容性函数，用于直接从结果组装报告

    Args:
        results: 包含各个核验结果的字典

    Returns:
        str: 完整的报告
    """
    report = VerificationReport()

    sections = [
        ("第一步：完整性核验", results.get("integrity")),
        ("第二步：环境条件核验", results.get("environment")),
        ("第三步：校准地点核验", results.get("location")),
        ("第四步：校准周期核验", results.get("cycle")),
        ("第五步：参数与不确定度核验", results.get("parameter")),
    ]

    first_section = True
    for section_title, section_content in sections:
        if section_content:
            if first_section:
                report.add_section(f"## {section_title}")
                first_section = False
            else:
                report.add_section(f"## {section_title}", prepend_divider=True)

            report.add_section(section_content)

    return report.render()
