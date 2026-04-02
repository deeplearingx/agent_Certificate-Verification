#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
参数检索模块 - 负责 CNAS 数据库查询和范围过滤

使用 CnasRetrievalService 替代原始 chromadb 直接调用
"""

import re
from typing import Any, Dict, List, Optional
from langchain_core.documents import Document

# 本地导入
from langchain_app.utils import get_app_config, AppConfig
from langchain_app.retrieval import CnasRetrievalService, create_cnas_retrieval_service
from .parser import (
    extract_basis_code,
    norm_code,
    _filter_kb_entries_multidimensional,
)


def get_config(cfg: Optional[AppConfig] = None):
    """获取配置对象"""
    return cfg or get_app_config()


def search_calibration_data(
    query_text: str,
    cfg: Optional[AppConfig] = None,
    topk: int = 20,
) -> List[Dict[str, Any]]:
    """
    查询 CNAS 数据库获取校准依据相关数据

    Args:
        query_text: 查询文本
        cfg: 配置对象
        topk: 返回结果数量

    Returns:
        字典列表，包含查询结果
    """
    cfg = get_config(cfg)
    service = create_cnas_retrieval_service(cfg)

    results = service.search_calibration_by_criterion(query_text, k=topk)

    # 转换为字典格式，保持与原始实现的兼容
    entries = []
    for doc in results:
        metadata = doc.metadata
        entry = {
            "文档内容": doc.page_content,
            "仪器名称": metadata.get("仪器名称", ""),
            "依据编号": metadata.get("依据编号", ""),
            "依据名称": metadata.get("依据名称", ""),
            "FILE_CODE": metadata.get("FILE_CODE", ""),
            "INSTRUMENT_NAME": metadata.get("INSTRUMENT_NAME", ""),
            "FILE_NAME": metadata.get("FILE_NAME", ""),
            "校准依据": metadata.get("校准依据", ""),
            "范围": metadata.get("范围", ""),
            "频率": metadata.get("频率", ""),
            "metadata": metadata,
        }
        entries.append(entry)

    return entries


def filter_kb_entries(
    kb_entries: List[Dict[str, Any]],
    batch_params: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    过滤知识库条目

    Args:
        kb_entries: 知识库条目列表
        batch_params: 批次参数列表

    Returns:
        过滤后的条目列表
    """
    return _filter_kb_entries_multidimensional(kb_entries, batch_params)


def parse_kb_entry(doc: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    """
    解析知识库条目

    Args:
        doc: 文档内容
        meta: 元数据

    Returns:
        解析后的条目字典
    """
    meta = ensure_dict(meta)

    # 1) 仪器名称
    instrument_name = (
        meta.get("仪器名称")
        or meta.get("instrument_name")
        or pick_first(doc, r"仪器名称[：:]\s*(.+?)(?:[。；\n]|$)")
        or "N/A"
    )

    # 2) 校准依据（标准名称）
    standard_name = (
        meta.get("standard_name")
        or meta.get("校准依据")
        or pick_first(doc, r"校准依据[：:]\s*(.+?)(?:[。；\n]|$)")
        or "N/A"
    )

    # 3) 规程代号 file_code
    file_code = meta.get("file_code") or meta.get("规程代号") or None

    # 3.1) meta 没给 -> doc 抓
    if not file_code:
        fc = pick_first(doc, r"\b(JJ[GF]|GJB)\s*\d+(?:\s*-\s*\d{4})?\b")
        if fc:
            m = re.search(r"\b(JJ[GF]|GJB)\s*(\d+)", fc, re.IGNORECASE)
            file_code = f"{m.group(1).upper()} {m.group(2)}" if m else fc

    # 3.2) doc 也没抓到 -> standard_name 抓
    if (not file_code) and standard_name != "N\A":
        m = re.search(r"\b(JJ[GF]|GJB)\s*(\d+)(?:\s*-\s*\d{4})?\b", standard_name, re.IGNORECASE)
        if m:
            file_code = f"{m.group(1).upper()} {m.group(2)}"

    # 3.3) 兜底
    if not file_code:
        file_code = standard_name if standard_name != "N/A" else "未知规程"

    # 4) 被测量
    measured = (
        meta.get("被测量")
        or meta.get("measured")
        or pick_first(doc, r"被测量[：:]\s*(.+?)(?:[。；\n]|$)")
        or "N/A"
    )

    # 5) 测量范围
    measure_range_text = (
        meta.get("测量范围")
        or meta.get("measure_range_text")
        or pick_first(doc, r"测量范围[：:]\s*(.+?)(?:[。；\n]|$)")
        or "-"
    )

    # 6) 不确定度：强制 dict
    raw_u = meta.get("不确定度") or meta.get("uncertainty")
    uncertainty = ensure_uncertainty(raw_u, doc)

    return {
        "instrument_name": instrument_name,
        "standard_name": standard_name,
        "file_code": file_code,
        "measured": measured,
        "measure_range_text": measure_range_text,
        "uncertainty": uncertainty,
        "raw": doc,
        "meta": meta,
    }


def ensure_dict(obj: Any) -> Dict[str, Any]:
    """确保输入是字典类型"""
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    return {}


def pick_first(text: str, pattern: str) -> Optional[str]:
    """从文本中使用正则表达式提取第一个匹配项"""
    if not text or not pattern:
        return None
    match = re.search(pattern, text)
    if match:
        return match.group(1).strip()
    return None


def ensure_uncertainty(u_info: Any, doc: str) -> Dict[str, Any]:
    """确保不确定度是字典格式"""
    if isinstance(u_info, dict):
        return u_info

    if not u_info or u_info == "N/A":
        return {"type": "N/A", "value": "N/A"}

    u_str = str(u_info)
    # 简单的不确定度解析
    match = re.search(r"([\d.]+)\s*(%|urel|Urel|U|urel=|Urel=|U=)", u_str, re.IGNORECASE)
    if match:
        value = match.group(1)
        u_type = match.group(2).lower().strip()
        if "%" in u_type:
            return {"type": "rel", "value": f"{value}%"}
        elif "urel" in u_type or "rel" in u_type:
            return {"type": "urel", "value": value}
        else:
            return {"type": "U", "value": value}

    # 从文档中尝试提取
    u_from_doc = pick_first(doc, r"不确定度[：:]\s*([\d.]+)\s*(%|U)")
    if u_from_doc:
        return {"type": "U" if "U" in u_from_doc else "rel", "value": u_from_doc}

    return {"type": "N/A", "value": str(u_info)}


def select_best_kb_entries(
    kb_entries: List[Dict[str, Any]],
    criterion: str,
) -> List[Dict[str, Any]]:
    """
    选择最佳知识库条目

    Args:
        kb_entries: 知识库条目列表
        criterion: 校准依据

    Returns:
        选择后的条目列表
    """
    if not kb_entries:
        return []

    criterion_code = extract_basis_code(criterion)
    if not criterion_code:
        return kb_entries[:10]

    criterion_norm = norm_code(criterion_code)

    # 优先匹配依据编号
    matched = []
    for entry in kb_entries:
        file_code = entry.get("FILE_CODE", "") or entry.get("依据编号", "")
        file_code_norm = norm_code(file_code) if file_code else ""
        if file_code_norm == criterion_norm:
            matched.append(entry)

    if matched:
        return matched[:10]

    # 如果没有精确匹配，返回前 10 条
    return kb_entries[:10]
