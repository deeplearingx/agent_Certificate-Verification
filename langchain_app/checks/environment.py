#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
环境条件核验模块 - 与原始 env_check.py 功能完全兼容

重构后的 module 特点：
1. 使用 langchain_app 配置系统
2. 使用 retrieval 服务替代原始的 chroma 客户端
3. 使用 langchain_app 的 LLMClient
4. 与 VerificationState 状态类兼容
"""

import json
import re
import os
from typing import Dict, Any, Optional, List
from pathlib import Path

# 本地导入
from langchain_app.utils import get_app_config, AppConfig, coerce_app_config
from langchain_app.core import LLMClient, VerificationReport
from langchain_app.retrieval import TemperatureRetrievalService, create_temperature_retrieval_service
from langchain_app.retrieval.types import DiagnosticCode
from langchain_app.retrieval.reference_metadata import normalize_reference_metadata
from langchain_app.services.field_normalizer import load_and_normalize_certificate_json
from langchain_app.checks.basic_reference_match import basis_matches, entry_matches_note, pick_first


# ========== 配置系统 ==========

def get_config(cfg: Optional[AppConfig] = None):
    """获取配置对象"""
    return coerce_app_config(cfg)


def _retrieval_source_label(collection: str) -> str:
    return str(collection or "N/A")


# ========== 工具函数 ==========

def extract_numbers_from_str(s: str):
    """提取字符串中的数值（支持范围如 20～25）"""
    if not s:
        return []
    s = re.sub(r"(?<=\d)-(?=\d)", "~", s)
    s = s.replace("～", " ").replace("~", " ").replace("至", " ")
    matches = re.findall(r"-?\d+\.?\d*", s)
    return [float(x) for x in matches] if matches else []


def _normalize_temperature_entry(metadata: Dict[str, Any], page_content: str = "") -> Dict[str, str]:
    metadata = normalize_reference_metadata(metadata, page_content)
    return {
        "INSTRUMENT_NAME": str(metadata.get("仪器名称", "") or metadata.get("INSTRUMENT_NAME", "") or "").strip(),
        "型号规格": str(metadata.get("型号规格", "") or metadata.get("型号", "") or metadata.get("MODEL_TYPE", "") or "").strip(),
        "依据": str(metadata.get("依据", "") or "").strip(),
        "FILE_CODE": str(metadata.get("FILE_CODE", "") or metadata.get("文件编号", "") or "").strip(),
        "FILE_NAME": str(metadata.get("FILE_NAME", "") or metadata.get("文件名称", "") or "").strip(),
        "温度要求": str(metadata.get("温度要求", "") or "").strip(),
        "相对湿度要求": str(metadata.get("相对湿度要求", "") or metadata.get("湿度要求", "") or "").strip(),
        "最大温度变化范围": str(metadata.get("最大温度变化范围", "") or metadata.get("最大温差", "") or "").strip(),
        "认可组织": str(metadata.get("认可组织", "") or metadata.get("ACCREDITATION_BODY", "") or "").strip(),
        "备注": str(metadata.get("备注", "") or metadata.get("NOTE", "") or metadata.get("remark", "") or "").strip(),
    }


def _has_meaningful_temperature_entry(entry: Dict[str, Any]) -> bool:
    return any(
        str(entry.get(key, "") or "").strip()
        for key in (
            "INSTRUMENT_NAME",
            "FILE_CODE",
            "FILE_NAME",
            "温度要求",
            "相对湿度要求",
            "最大温度变化范围",
            "认可组织",
            "备注",
        )
    )


def _render_environment_unavailable_table() -> str:
    return (
        "| 项目 | 要求 | 实际 | 判定 | 说明 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| 温度 | 未获取到要求 | 未知 | REVIEW | 环境温度知识库未返回有效要求记录，无法自动判断。 |\n"
        "| 湿度 | 未获取到要求 | 未知 | REVIEW | 环境湿度知识库未返回有效要求记录，无法自动判断。 |\n"
        "| 温差 | 未获取到要求 | 未知 | REVIEW | 环境温差知识库未返回有效要求记录，无法自动判断。 |"
    )


def _is_guangzhou_lab_entry(entry: Dict[str, Any]) -> bool:
    org = str(entry.get("认可组织", "") or "").strip()
    return org == "广州实验室"


def _filter_entries_by_org(
    entries: List[Dict[str, Any]],
    distances: List[Optional[float]],
    cfg: Any,
) -> tuple[List[Dict[str, Any]], List[Optional[float]]]:
    """按配置的认可组织过滤温度条目；未配置时返回全部有意义的条目。"""
    org_filter = str(getattr(cfg, "temperature_org", "") or "").strip() if cfg else ""
    zipped = [(e, d) for e, d in zip(entries, distances)
               if _has_meaningful_temperature_entry(e)]
    if org_filter:
        zipped = [(e, d) for e, d in zipped
                   if str(e.get("认可组织", "") or "").strip() == org_filter]
    if not zipped:
        zipped = [(e, d) for e, d in zip(entries, distances)
                   if _has_meaningful_temperature_entry(e)]
        if org_filter and zipped:
            # 全部被 org 过滤掉了，回退到不过滤 org
            pass
    return [e for e, d in zipped], [d for e, d in zipped]


def _filter_entries_by_reference_note(
    entries: List[Dict[str, Any]],
    distances: List[Optional[float]],
    *,
    instrument_name: str,
    model_name: str,
    criterion: str,
) -> tuple[List[Dict[str, Any]], List[Optional[float]]]:
    """温湿度要求必须匹配同一校准依据；有备注时再按备注细化。"""
    zipped = [
        (entry, dist)
        for entry, dist in zip(entries, distances)
        if basis_matches(
            criterion, pick_first(entry, "依据", "FILE_CODE", "FILE_NAME", "文件编号", "文件名称"),
        ) and (
            entry_matches_note(
                entry,
                instrument_name=instrument_name,
                model_name=model_name,
                criterion=criterion,
            )
            if str(entry.get("备注", "") or "").strip()
            else basis_matches(
                criterion,
                pick_first(entry, "依据", "FILE_CODE", "FILE_NAME", "文件编号", "文件名称"),
            )
        )
    ]
    return [e for e, d in zipped], [d for e, d in zipped]


# ========== 确定性温度/湿度范围比较 ==========

def _parse_range(text: str) -> Optional[tuple[float, float]]:
    """从 '20±5'、'20～25'、'18℃～26℃'、'15~30' 等格式中提取数值范围。

    Returns:
        (lower, upper) 或 None（无法解析时）。
    """
    if not text:
        return None
    s = str(text).strip()
    # 统一分隔符
    s = s.replace("～", "~").replace("—", "~").replace("－", "~").replace("至", "~")
    s = s.replace("℃", "").replace("°C", "").replace("°c", "").replace("%", "").replace("％", "").strip()

    # "20±5" → lower=15, upper=25
    m = re.match(r"^\s*([-+]?\d+\.?\d*)\s*[±±]\s*([-+]?\d+\.?\d*)\s*$", s)
    if m:
        center, delta = float(m.group(1)), float(m.group(2))
        return (center - delta, center + delta)

    # "20~25" or "20-25"
    m = re.match(r"^\s*([-+]?\d+\.?\d*)\s*(?:~|-)\s*([-+]?\d+\.?\d*)\s*$", s)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        return (min(a, b), max(a, b))

    # 单个数值 → 视为单点，允许 ±0.5 容差
    m = re.match(r"^\s*([-+]?\d+\.?\d*)\s*$", s)
    if m:
        v = float(m.group(1))
        return (v - 0.5, v + 0.5)

    return None


def _check_value_in_range(
    cert_value: Optional[float],
    required_text: str,
    item_name: str,
    unit: str,
    cert_upper: Optional[float] = None,
) -> dict:
    """确定性比较单个环境条件值是否在要求范围内。

    Returns:
        {"pass": bool, "required": str, "actual": str, "deterministic": bool,
         "detail": str} 其中 deterministic=False 表示无法用代码判断。
    """
    if not required_text or str(required_text).strip() in {"/", "—"}:
        return {"pass": False, "required": "未提供要求", "actual": str(cert_value) if cert_value is not None else "未知",
                "deterministic": False, "detail": f"知识库未提供{item_name}要求，需人工复核"}
    if cert_value is None:
        return {"pass": False, "required": required_text, "actual": "未知",
                "deterministic": False, "detail": f"证书未提供{item_name}值，需人工复核"}

    # Common knowledge-base limits such as ≤75%, <80%, or ≥15℃.
    compact = re.sub(r"\s+", "", required_text).replace("％", "%")
    compact = compact.replace("℃", "").replace("°C", "").replace("%", "")
    upper_value = cert_upper if cert_upper is not None else cert_value
    bound = re.fullmatch(r"(≤|<=|<|≥|>=|>)([-+]?\d+(?:\.\d+)?)", compact)
    if bound:
        op, limit = bound.group(1), float(bound.group(2))
        passed = {"≤": upper_value <= limit, "<=": upper_value <= limit,
                  "<": upper_value < limit, "≥": cert_value >= limit,
                  ">=": cert_value >= limit, ">": cert_value > limit}[op]
        return {"pass": passed, "required": required_text,
                "actual": f"{cert_value}~{upper_value} {unit}" if cert_upper is not None else f"{cert_value} {unit}",
                "deterministic": True,
                "detail": f"证书{item_name}{'符合' if passed else '超出'}知识库限制{required_text}"}

    if item_name == "温差":
        m_delta = re.fullmatch(
            r"(?:温度变化)?(?:不超过|不大于|小于等于|≤|<=|<)?\s*[±+]?\s*(\d+(?:\.\d+)?)",
            compact,
        )
        if m_delta:
            req_range = (0.0, abs(float(m_delta.group(1))))
        else:
            req_range = _parse_range(required_text)
    else:
        req_range = _parse_range(required_text)
    if req_range is None:
        return {"pass": False, "required": required_text,
                "actual": f"{cert_value} {unit}",
                "deterministic": False,
                "detail": f"要求值'{required_text}'格式无法解析，需人工判断"}

    lower, upper = req_range
    in_range = lower <= cert_value <= upper_value <= upper
    actual = f"{cert_value}~{upper_value}{unit}" if cert_upper is not None else f"{cert_value}{unit}"
    detail = (
        f"证书值{actual}在要求范围[{lower}, {upper}]{unit}内"
        if in_range
        else f"证书值{actual}超出要求范围[{lower}, {upper}]{unit}"
    )
    return {"pass": in_range, "required": required_text,
            "actual": actual,
            "deterministic": True, "detail": detail}


def _render_deterministic_environment_table(
    temp_result: dict,
    hum_result: dict,
    range_result: dict,
) -> str:
    """渲染确定性比较结果表格。"""
    rows = []
    for item_name, result in [("温度", temp_result), ("湿度", hum_result), ("温差", range_result)]:
        if result.get("deterministic", False):
            status = "PASS" if result.get("pass") else "FAIL"
        else:
            status = "REVIEW"
        rows.append(
            f"| {item_name} | {result['required']} | {result['actual']} | "
            f"{status} | {result['detail']} |"
        )
    header = "| 项目 | 要求 | 实际 | 判定 | 说明 |\n| --- | --- | --- | --- | --- |\n"
    return header + "\n".join(rows)


def _evaluate_environment_values(
    current_temp_vals: List[float],
    current_hum_vals: List[float],
    temp_req: str,
    hum_req: str,
    range_req: str,
    *,
    single_point_delta_pass: bool = True,
) -> tuple[dict, dict, dict]:
    """Compare certificate temperature, humidity, and delta against requirements."""
    current_temp_val = min(current_temp_vals) if current_temp_vals else None
    temp_result = _check_value_in_range(
        current_temp_val,
        temp_req,
        "温度",
        "℃",
        cert_upper=max(current_temp_vals) if len(current_temp_vals) > 1 else None,
    )
    hum_result = _check_value_in_range(
        min(current_hum_vals) if current_hum_vals else None,
        hum_req,
        "湿度",
        "%",
        cert_upper=max(current_hum_vals) if len(current_hum_vals) > 1 else None,
    )
    range_cert_val = (
        (max(current_temp_vals) - min(current_temp_vals))
        if len(current_temp_vals) >= 2
        else None
    )
    if range_cert_val is None and current_temp_val is not None and single_point_delta_pass:
        range_result = {
            "pass": True,
            "required": range_req or "不适用",
            "actual": "单值记录(无区间温差)",
            "deterministic": True,
            "detail": "证书为单值温度记录，不涉及区间温差，默认通过",
        }
    else:
        range_result = _check_value_in_range(range_cert_val, range_req, "温差", "℃")
    return temp_result, hum_result, range_result


def _render_default_environment_fallback_section(
    code: str,
    diag_code_value: str,
    cfg: AppConfig,
    current_temp_vals: List[float],
    current_hum_vals: List[float],
) -> str:
    """Render environment verification result using default thresholds."""
    temp_req = getattr(cfg, "default_temp_range", "15℃～30℃")
    hum_req = getattr(cfg, "default_humidity_range", "≤80%")
    delta_req = getattr(cfg, "default_temp_delta", "≤2℃")
    temp_result, hum_result, range_result = _evaluate_environment_values(
        current_temp_vals,
        current_hum_vals,
        temp_req,
        hum_req,
        delta_req,
    )
    deterministic_table = _render_deterministic_environment_table(
        temp_result, hum_result, range_result
    )
    fail_note = (
        "> **FAIL** 证书环境条件明确超出默认要求范围\n"
        if any(
            r.get("deterministic") and not r.get("pass")
            for r in (temp_result, hum_result, range_result)
        )
        else ""
    )
    return (
        f"## 依据 {code} 核验结果（默认标准兜底）：\n"
        f"> **默认标准(政策兜底):** 温度知识库未匹配到与 {code} 对应的有效要求（诊断码: {diag_code_value}），"
        f"已按默认环境条件（温度 {temp_req}，相对湿度 {hum_req}，温差 {delta_req}）核验。\n"
        f"{fail_note}{deterministic_table}\n"
    )


# ========== LLM 调用模块 ==========

def verify_with_llm(
    llm_client: Optional[LLMClient],
    criterion: str,
    temp_text: str,
    humidity_text: str,
    db_entries: List[Dict[str, Any]]
) -> str:
    """
    使用 LangChain LLMClient 进行环境条件核验。

    Args:
        llm_client: LLMClient 实例
        criterion: 校准依据
        temp_text: 温度原文（如 "24.2℃" 或 "(24.2~24.5)℃"）
        humidity_text: 相对湿度原文
        db_entries: 数据库匹配记录

    Returns:
        核验结果（Markdown 格式）
    """
    system_prompt = (
        "你是一名实验室质量核验专家，根据温度、湿度和温差判断环境条件是否符合校准要求。\n"
        "请严格按照下表输出：\n"
        "| 项目 | 要求 | 实际 | 判定 | 说明 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "只输出表格，不要额外文本。"
    )

    db_text = ""
    for i, rec in enumerate(db_entries, 1):
        db_text += (
            f"\n[{i}] 仪器 {rec['INSTRUMENT_NAME']}，依据编号 {rec['FILE_CODE']}，"
            f"依据名称 {rec['FILE_NAME']}，温度要求 {rec['温度要求']}，"
            f"湿度要求 {rec['相对湿度要求']}，温差 {rec['最大温度变化范围']}"
        )

    user_prompt = (
        f"校准依据：{criterion}\n"
        f"当前温度：{temp_text}\n"
        f"当前湿度：{humidity_text}\n"
        f"向量数据库检索的前5条相关要求：{db_text}\n"
        f"请判断当前温度、湿度和温差是否符合要求，并在表格中说明理由。"
    )

    client = llm_client
    if client is None:
        return "> **LLM核验跳过**：LLM 客户端未初始化"

    try:
        return client.invoke_text(user_prompt, system_prompt)
    except Exception as exc:
        return f"> **LLM核验失败**：{exc}"


# ========== 核验逻辑 ==========

def check_environment(
    json_file: str,
    cfg: Optional[AppConfig] = None,
    stop_event=None,
    embedder_obj=None,
    llm_client: Optional[LLMClient] = None,
) -> str:
    """
    核验环境条件 - 与原始函数完全兼容

    Args:
        json_file: JSON 文件路径
        cfg: 配置对象

    Returns:
        核验报告（Markdown 格式）
    """
    cfg = get_config(cfg)

    data, props = load_and_normalize_certificate_json(json_file)

    instrument_name = props.get("仪器名称", "")
    model_name = props.get("型号规格", "")
    temp_text = props.get("温度", "")
    humidity_text = props.get("相对湿度", "")
    criteria_list = props.get("校准依据", [])

    current_temp_vals = extract_numbers_from_str(temp_text)
    current_temp_val = min(current_temp_vals) if current_temp_vals else None
    current_hum_vals = extract_numbers_from_str(humidity_text)

    temp_service = create_temperature_retrieval_service(cfg)
    client = llm_client
    if client is None:
        try:
            client = LLMClient(config=cfg)
        except Exception:
            client = None

    report = VerificationReport()
    report.set_header(
        source_name=Path(json_file).name,
        model=getattr(cfg, "model", ""),
        temperature=getattr(cfg, "temperature", 0.0),
        topk=getattr(cfg, "topk", 3),
    )
    report.add_section("# 第二步：环境条件核验")

    for criterion in criteria_list:
        code_match = re.match(
            r"((?:JJG|JJF|GJB)\s*(?:[（(][^）)]*[）)]\s*)?\d+(?:\.\d+)?(?:[-－—]\d{4})?)",
            criterion, flags=re.IGNORECASE,
        )

        if not code_match:
            report.add_section(f"⚠️ 未识别的依据格式：{criterion}")
            continue

        code = code_match.group(1).strip()

        db_entries = []

        temp_response = temp_service.search_temperature_requirements(
            instrument_name=instrument_name,
            criterion=criterion,
            k=getattr(cfg, "topk", 5),
            basis_code=code,
        )

        diag = temp_response.diagnostic

        # Phase 2: 系统异常 → ERROR，跳过该依据
        if diag.code.is_system_error:
            report.add_section(f"## 依据 {code} 检索异常")
            report.add_section(f"> **ERROR:** 温度知识库检索异常 [{diag.code.value}] — {diag.message}")
            report.add_section(f"> **知识库版本:** {cfg.sync_kb_version} | **检索来源:** {_retrieval_source_label(temp_response.collection)}")
            if diag.fallback_used:
                report.add_section("> **降级:** 已使用词法降级（fallback_used=True）")
            report.add_section("")
            continue

        # Phase 5: collect hit distances for traceability
        entry_distances = []
        for hit in temp_response:
            db_entries.append(_normalize_temperature_entry(hit.metadata, hit.page_content))
            entry_distances.append(hit.distance)

        db_entries, entry_distances = _filter_entries_by_org(db_entries, entry_distances, cfg)
        db_entries, entry_distances = _filter_entries_by_reference_note(
            db_entries, entry_distances, instrument_name=instrument_name,
            model_name=model_name, criterion=criterion,
        )

        fallback_policy = getattr(cfg, "default_fallback_policy", "pass")

        # Phase 2: METADATA_INCOMPLETE → 按策略默认兜底或 REVIEW，不送入 LLM
        if diag.code == DiagnosticCode.METADATA_INCOMPLETE and db_entries:
            report.add_section(f"## 依据 {code} 向量数据库检索结果：")
            report.add_section(f"> **知识库版本:** {cfg.sync_kb_version} | **检索来源:** {_retrieval_source_label(temp_response.collection)} | **诊断码:** {diag.code.value}")
            if diag.fallback_used:
                report.add_section("> **降级:** 已使用词法降级（fallback_used=True）")
            report.add_section("| 仪器名称 | 文件编号 | 文件名称 | 温度要求 | 湿度要求 | 最大温差 | 认可组织 |")
            report.add_section("| --- | --- | --- | --- | --- | --- | --- |")
            for rec in db_entries:
                report.add_section(
                    f"| {rec['INSTRUMENT_NAME']} | {rec['FILE_CODE']} | {rec['FILE_NAME']} | "
                    f"{rec['温度要求']} | {rec['相对湿度要求']} | {rec['最大温度变化范围']} | {rec['认可组织']} |"
                )
            report.add_section("")
            if fallback_policy == "pass":
                report.add_section(
                    _render_default_environment_fallback_section(
                        code, diag.code.value, cfg, current_temp_vals, current_hum_vals
                    )
                )
            else:
                report.add_section(
                    f"## 依据 {code} 核验结果：\n"
                    "> **REVIEW / 元数据不完整:** 温度知识库返回的条目缺失关键字段（温度要求/相对湿度要求/最大温度变化范围），"
                    "无法自动判断环境条件是否合格，需人工复核。\n"
                    + _render_environment_unavailable_table()
                    + "\n"
                )
            continue

        if not db_entries:
            report.add_section(f"## 依据 {code} 向量数据库检索结果：")
            report.add_section(f"> **知识库版本:** {cfg.sync_kb_version} | **检索来源:** {_retrieval_source_label(temp_response.collection)} | **诊断码:** {diag.code.value}")
            if diag.fallback_used:
                report.add_section("> **降级:** 已使用词法降级（fallback_used=True）")
            report.add_section("| 仪器名称 | 文件编号 | 文件名称 | 温度要求 | 湿度要求 | 最大温差 | 认可组织 |")
            report.add_section("| --- | --- | --- | --- | --- | --- | --- |")
            report.add_section("|  |  |  |  |  |  |  |")
            report.add_section("")

            if fallback_policy == "pass":
                report.add_section(
                    _render_default_environment_fallback_section(
                        code, diag.code.value, cfg, current_temp_vals, current_hum_vals
                    )
                )
            elif diag.code == DiagnosticCode.NO_SAME_BASIS:
                report.add_section(
                    f"## 依据 {code} 核验结果：\n"
                    f"> **REVIEW / 无对应依据记录:** 当前温度知识库没有与 {code} 对应的有效要求，需人工复核。\n"
                    + _render_environment_unavailable_table() + "\n"
                )
            elif diag.code == DiagnosticCode.LOW_SIMILARITY:
                report.add_section(
                    f"## 依据 {code} 核验结果：\n"
                    f"> **REVIEW / 低相似度:** 温度知识库未返回足够相似的要求记录。\n"
                    + _render_environment_unavailable_table()
                    + "\n"
                )
            else:
                report.add_section(
                    f"## 依据 {code} 核验结果：\n"
                    "> 温度环境知识库未返回有效记录；当前索引可能为空白占位数据，"
                    "或未返回与证书仪器/型号/依据规则一致的有效记录；"
                    "已停止自动环境判定，需人工复核。\n"
                    + _render_environment_unavailable_table()
                    + "\n"
                )
            continue

        report.add_section(f"## 依据 {code} 向量数据库检索结果：")
        report.add_section(f"> **知识库版本:** {cfg.sync_kb_version} | **检索来源:** {_retrieval_source_label(temp_response.collection)} | **诊断码:** {diag.code.value}")
        if diag.fallback_used:
            report.add_section("> **降级:** 已使用词法降级（fallback_used=True）")
        report.add_section("| 仪器名称 | 文件编号 | 文件名称 | 温度要求 | 湿度要求 | 最大温差 | 认可组织 | 距离 |")
        report.add_section("| --- | --- | --- | --- | --- | --- | --- | --- |")

        for rec, dist in zip(db_entries, entry_distances):
            dist_str = f"{dist:.4f}" if dist is not None else "N/A"
            report.add_section(
                f"| {rec['INSTRUMENT_NAME']} | {rec['FILE_CODE']} | {rec['FILE_NAME']} | "
                f"{rec['温度要求']} | {rec['相对湿度要求']} | {rec['最大温度变化范围']} | {rec['认可组织']} | {dist_str} |"
            )

        # ========== 确定性比较（优先于 LLM） ==========
        # 仅取第一条最匹配的记录做比较
        first_entry = db_entries[0]
        temp_req = first_entry.get("温度要求", "")
        hum_req = first_entry.get("相对湿度要求", "")
        range_req = first_entry.get("最大温度变化范围", "")

        temp_result, hum_result, range_result = _evaluate_environment_values(
            current_temp_vals,
            current_hum_vals,
            temp_req,
            hum_req,
            range_req,
        )

        results = (temp_result, hum_result, range_result)
        deterministic_table = _render_deterministic_environment_table(*results)
        fail_note = "> **FAIL** 证书环境条件明确超出要求范围\n" if any(
            r.get("deterministic") and not r.get("pass") for r in results
        ) else ""
        report.add_section(
            f"\n## 依据 {code} 核验结果（确定性比较）：\n{fail_note}{deterministic_table}\n"
        )
        if any("格式无法解析" in r.get("detail", "") for r in results):
            # 只有实际存在的复杂要求才调用模型；缺字段本身只标记待复核。
            llm_result = verify_with_llm(client, criterion, temp_text, humidity_text, db_entries)
            report.add_section(f"\n## 依据 {code} 核验结果（LLM辅助）：\n{llm_result}\n")

    return report.render()


# ==================== 兼容旧接口 ====================

def environment_check_wrapper(json_path: str, config):
    """
    兼容性函数，用于直接调用环境条件核验

    Args:
        json_path: JSON 文件路径
        config: 配置对象（原始 AppConfig）

    Returns:
        核验报告
    """
    return check_environment(json_path, config)
