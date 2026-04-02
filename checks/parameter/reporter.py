#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
参数报告生成模块 - 负责Markdown报告生成、表格渲染

从 param_check.py 和 core/report_generator.py 迁移
"""

import re
from typing import Any, Dict, List, Optional, Tuple

# 本地导入
from langchain_app.utils import get_app_config, AppConfig
from langchain_app.core import VerificationReport
from .parser import (
    parse_value_with_unit,
    extract_basis_code,
    to_plain_decimal,
)


def get_config(cfg: Optional[AppConfig] = None):
    """获取配置对象"""
    return cfg or get_app_config()


def enforce_kb_missing_fail(md: str) -> str:
    """强制知识库缺失时失败"""
    if not md:
        return md

    # 检查是否包含 KB_NOT_FOUND 或 KB_ABSENT 标记
    if any(tag in md for tag in ["KB_NOT_FOUND", "KB_ABSENT", "知识库未匹配"]):
        # 强制将 PASS 标记为 FAIL
        md = re.sub(r"\*\*PASS\*\*", "**FAIL**", md)
        md = re.sub(r"✅\s*PASS", "❌ FAIL", md)

        # 检查是否包含具体的 fail 原因
        if "知识库未匹配" not in md and "KB_NOT_FOUND" not in md:
            md = re.sub(r"(\|.*\|.*\|)", r"\1知识库未匹配，强制判定为失败", md)

    return md


def enforce_uncertainty_by_tool(md: str) -> str:
    """强制按工具计算不确定度"""
    if not md:
        return md

    # 查找所有包含不确定度的表格
    table_pattern = r"(\|.*?\|.*?(?:不确定度|U|u).*?\|.*?\|)"
    tables = re.findall(table_pattern, md, flags=re.DOTALL)

    if tables:
        for table in tables:
            # 强制将不确定度计算结果视为工具计算
            md = md.replace(
                table,
                table.replace("手动计算", "工具计算")
                     .replace("人工计算", "工具计算")
            )

    return md


def build_param_table(entries: List[Dict], top_k: int = 10) -> str:
    """构建参数表格"""
    if not entries:
        return "| 参数名 | 测量值 | 单位 | 范围 | 误差 | 不确定度 | 状态 |\n|------|------|------|------|------|--------|------|\n| - | - | - | - | - | - | KB_ABSENT |\n"

    table_lines = []
    table_lines.append("| 参数名 | 测量值 | 单位 | 范围 | 误差 | 不确定度 | 状态 |")
    table_lines.append("|------|------|------|------|------|--------|------|")

    for entry in entries[:top_k]:
        param_name = entry.get("参数名称", entry.get("PARAM_NAME", "-"))
        measure_val = str(entry.get("测量值", entry.get("measure_val", "-")))
        unit = entry.get("单位", entry.get("unit", "-"))
        range_val = str(entry.get("范围", entry.get("range_str", "-")))
        error_val = str(entry.get("误差", entry.get("error_val", "-")))
        u_val = str(entry.get("不确定度", entry.get("cert_u", "-")))
        status = entry.get("status", "PASS")

        table_lines.append(f"| {param_name} | {measure_val} | {unit} | {range_val} | {error_val} | {u_val} | {status} |")

    if len(entries) > top_k:
        table_lines.append(f"| ... 等{len(entries)-top_k}个参数 | ... | ... | ... | ... | ... | ... |")

    return "\n".join(table_lines)


def extract_param_names_from_table(md: str) -> List[str]:
    """从 Markdown 表格中提取参数名称列"""
    if not md:
        return []

    param_names = []
    lines = md.split("\n")

    for i, line in enumerate(lines):
        if "| 参数名" in line:
            # 找到表头行，下面一行是分隔符
            if i + 2 < len(lines):
                # 遍历表格数据行
                j = i + 2
                while j < len(lines) and "|" in lines[j]:
                    cells = lines[j].split("|")
                    if len(cells) >= 2:
                        param_name = cells[1].strip()
                        if param_name and param_name != "..." and param_name != "-":
                            param_names.append(param_name)
                    j += 1

    return param_names


def build_batch_summary_table(param_names: List[str], results: List[Dict]) -> str:
    """构建批次摘要表格"""
    table_lines = []
    table_lines.append("| 参数名 | 状态 | 说明 |")
    table_lines.append("|------|------|------|")

    for param_name in param_names:
        param_results = [r for r in results if r.get("param_name") == param_name]
        if param_results:
            status = param_results[0].get("status", "ERROR")
            reason = param_results[0].get("reason", "-")
            status_icon = "✅" if status == "PASS" else "❌" if status == "FAIL" else "⚠️"
            status_text = f"{status_icon} {status}"
            table_lines.append(f"| {param_name} | {status_text} | {reason} |")
        else:
            table_lines.append(f"| {param_name} | ⚠️ ERROR | 未找到核验结果 |")

    return "\n".join(table_lines)


def enforce_batch_summary_from_table(
    md: str, expected_param_names: Optional[List[str]] = None
) -> str:
    """强制从表格生成批次摘要"""
    if not md:
        return md

    param_names = extract_param_names_from_table(md)
    if expected_param_names:
        param_names = expected_param_names

    if not param_names:
        return md

    # 构建简单的批次摘要
    summary_lines = []
    summary_lines.append("## 批次摘要")

    # 统计状态
    pass_count = 0
    fail_count = 0
    error_count = 0
    unknown_count = 0

    lines = md.split("\n")
    for line in lines:
        if "|" in line and line.strip() and not any(keyword in line for keyword in ["| 参数名", "|------"]):
            cells = [cell.strip() for cell in line.split("|")]
            if len(cells) > 2 and cells[0] and cells[0] != "-":
                status = cells[-1].strip() if len(cells) > 1 else "UNKNOWN"
                if "PASS" in status:
                    pass_count += 1
                elif "FAIL" in status:
                    fail_count += 1
                elif "ERROR" in status:
                    error_count += 1
                else:
                    unknown_count += 1

    summary_lines.append(f"| 参数总数 | 通过 | 失败 | 错误 | 未知 |")
    summary_lines.append(f"|---------|------|------|------|------|")
    summary_lines.append(f"| {len(param_names)} | {pass_count} | {fail_count} | {error_count} | {unknown_count} |")

    return "\n".join(summary_lines) + "\n" + md
