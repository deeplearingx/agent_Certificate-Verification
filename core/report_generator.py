#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
报告生成模块 - LangChain重构版
"""

from datetime import datetime
from typing import Optional, List


class VerificationReport:
    """核验报告生成器"""

    def __init__(self):
        self.sections = []
        self.source_name = ""
        self.verified_at = ""
        self.model = ""
        self.temperature = 0.0
        self.topk = 3

    def set_header(
        self,
        source_name: str,
        model: str,
        temperature: float,
        topk: int
    ):
        """设置报告头部"""
        self.source_name = source_name
        self.verified_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.model = model
        self.temperature = temperature
        self.topk = topk

    def add_section(self, content: str, prepend_divider: bool = False):
        """添加报告章节"""
        if prepend_divider and self.sections:
            self.sections.append("\n---\n")
        self.sections.append(content)

    def render(self) -> str:
        """渲染完整报告"""
        header = f"""# 文档核验报告

> 源文件: `{self.source_name}`
> 核验时间: {self.verified_at}
> 使用模型: {self.model}
> 温度参数: {self.temperature}
> Top K: {self.topk}
"""
        return header + "\n" + "\n".join(self.sections)


def build_verification_report_header(
    source_name: str,
    verified_at: str,
    model: str,
    temperature: float,
    topk: int
) -> VerificationReport:
    """构建核验报告头部"""
    report = VerificationReport()
    report.source_name = source_name
    report.verified_at = verified_at
    report.model = model
    report.temperature = temperature
    report.topk = topk
    return report
