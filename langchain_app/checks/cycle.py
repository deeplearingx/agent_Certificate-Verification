#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
校准周期核验模块 - 与原始 cycle_check.py 功能完全兼容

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
from datetime import datetime

# 本地导入
from langchain_app.utils import get_app_config, AppConfig, coerce_app_config
from langchain_app.core import LLMClient, VerificationReport
from langchain_app.retrieval import CycleRetrievalService, create_cycle_retrieval_service
from langchain_app.retrieval.types import DiagnosticCode
from langchain_app.retrieval.reference_metadata import normalize_reference_metadata
from langchain_app.services.field_normalizer import load_and_normalize_certificate_json
from langchain_app.checks.basic_reference_match import (
    basis_codes as _shared_basis_codes,
    basis_matches as _shared_basis_matches,
    clean_match_text as _shared_clean_match_text,
    entry_matches_note as _shared_entry_matches_note,
    instrument_matches as _shared_instrument_matches,
    model_matches as _shared_model_matches,
)

try:
    from pydantic import BaseModel
except ImportError:  # pragma: no cover - pydantic v1/v2兼容层已由依赖保证
    BaseModel = object  # type: ignore[assignment]


# ========== 配置系统 ==========

def get_config(cfg: Optional[AppConfig] = None):
    """获取配置对象"""
    return coerce_app_config(cfg)


# ========== 工具函数 ==========

def parse_date(date_str: str):
    """尝试解析常见日期格式，失败返回 None"""
    if not date_str:
        return None

    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(date_str.strip(), fmt)
        except ValueError:
            continue
    return None


def _normalize_common(s: str) -> str:
    """通用归一化：去首尾空白、统一全角符号、移除所有空格"""
    if s is None:
        return ""
    s = str(s).strip()

    s = (s.replace("（", "(").replace("）", ")")
           .replace("～", "~").replace("〜", "~")
           .replace("－", "-").replace("–", "-").replace("—", "-"))

    s = re.sub(r"\s+", "", s)
    return s


def normalize_temperature_value(temp_str: str) -> str:
    """温度归一化"""
    s = _normalize_common(temp_str)

    s = s.replace("°C", "℃").replace("°c", "℃")

    if s.startswith("(") and s.endswith("℃") and ")" in s:
        inner = s[1:s.rfind(")")]
        tail = s[s.rfind(")")+1:]
        s = inner + tail
    elif s.startswith("(") and s.endswith(")") and len(s) > 2:
        s = s[1:-1]

    s = re.sub(r"(?<=\d)-(?=\d)", "~", s)

    return s


def normalize_humidity_value(rh_str: str) -> str:
    """湿度归一化"""
    s = _normalize_common(rh_str)
    s = s.replace("％", "%")
    return s


class CycleLLMResult(BaseModel):
    """LLM 周期核验输出的结构化结果。"""

    find: int = 0
    reason: str = ""
    table: str = ""


def _model_dump_compat(model: Any) -> Dict[str, Any]:
    if model is None:
        return {}
    if hasattr(model, "model_dump"):
        return dict(model.model_dump())
    if hasattr(model, "dict"):
        return dict(model.dict())
    if isinstance(model, dict):
        return dict(model)
    return {}


# ========== 确定性周期比较 ==========

def _extract_period_months(text: str) -> Optional[float]:
    """从周期文本中提取月份数。

    支持格式: "12个月"、"1年"、"6月"、"24个月"、"1.5年" 等。
    """
    if not text:
        return None
    s = str(text).strip()

    # "N年" → N*12
    m = re.match(r"^([-+]?\d+\.?\d*)\s*年\s*", s)
    if m:
        return float(m.group(1)) * 12.0

    # "N个月" 或 "N月" → N
    m = re.match(r"^([-+]?\d+\.?\d*)\s*个?月\s*", s)
    if m:
        return float(m.group(1))

    # 纯数字 → 视为月
    m = re.match(r"^([-+]?\d+\.?\d*)\s*$", s)
    if m:
        return float(m.group(1))

    return None


def _compare_cycle_periods(
    cert_period: str,
    kb_period: str,
    kb_source: str,
) -> Optional[Dict[str, Any]]:
    """确定性比较证书周期与知识库建议周期。

    Returns:
        可比较时返回 dict {pass, reason, cert_months, kb_months}；
        无法确定性比较时返回 None（此时应降级到 LLM）。
    """
    cert_m = _extract_period_months(cert_period)
    kb_m = _extract_period_months(kb_period)

    if cert_m is None or kb_m is None:
        return None

    match = abs(cert_m - kb_m) < 0.01
    return {
        "pass": match,
        "cert_months": cert_m,
        "kb_months": kb_m,
        "cert_display": cert_period,
        "kb_display": kb_period,
        "kb_source": kb_source,
        "reason": (
            f"证书周期({cert_period}={cert_m}个月) 与 知识库建议({kb_period}={kb_m}个月) 一致"
            if match
            else f"证书周期({cert_period}={cert_m}个月) 与 知识库建议({kb_period}={kb_m}个月) 不一致"
        ),
    }


def _clean_cycle_match_text(value: Any) -> str:
    return _shared_clean_match_text(value)


def _basis_codes(value: Any) -> set[str]:
    return _shared_basis_codes(value)


def _basis_matches(cert_basis: str, kb_basis: str) -> bool:
    return _shared_basis_matches(cert_basis, kb_basis)


def _model_matches(cert_model: str, kb_model: str) -> bool:
    return _shared_model_matches(cert_model, kb_model)


def _instrument_matches(cert_instrument: str, kb_instrument: str) -> bool:
    return _shared_instrument_matches(cert_instrument, kb_instrument)


def _cycle_entry_matches_note(
    entry: Dict[str, Any],
    *,
    instrument_name: str,
    model_name: str,
    criterion: str,
) -> bool:
    return _shared_entry_matches_note(
        entry,
        instrument_name=instrument_name,
        model_name=model_name,
        criterion=criterion,
    )


def _render_cycle_deterministic_table(results: List[Dict[str, Any]]) -> str:
    """渲染确定性周期比较结果表格。"""
    rows = []
    for r in results:
        if r is None:
            continue
        status = "PASS" if r["pass"] else "FAIL"
        rows.append(
            f"| {r['cert_display']} | {r['kb_display']}({r['kb_months']}个月) | "
            f"{r['kb_source']} | {status} | {r['reason']} |"
        )
    if not rows:
        return ""
    header = "| 证书周期 | 知识库建议 | 来源 | 判定 | 说明 |\n| --- | --- | --- | --- | --- |\n"
    return header + "\n".join(rows)


def _evaluate_cycle_against_default(report_cycle: str, default_cycle: str) -> Dict[str, Any]:
    """Evaluate certificate calibration cycle against the default fallback policy."""
    raw = str(report_cycle or "").strip()
    header = "| 证书周期 | 知识库建议 | 来源 | 判定 | 说明 |\n| --- | --- | --- | --- | --- |\n"
    no_expiry_markers = {"", "/", "-", "—", "无", "无有效期", "不适用", "n/a", "na", "none"}
    if raw.lower() in no_expiry_markers or "无有效期" in raw:
        status = "PASS"
        reason = f"证书未指定有效期/无有效期，符合默认规则（≤{default_cycle}或无有效期）"
        row = f"| {raw or '无有效期'} | ≤{default_cycle}或无有效期 | 默认标准(兜底) | PASS | {reason} |"
        return {"status": status, "reason": reason, "table": header + row}

    cert_m = _extract_period_months(raw)
    default_m = _extract_period_months(default_cycle)
    if cert_m is not None and default_m is not None:
        if cert_m <= default_m + 0.01:
            status = "PASS"
            reason = f"证书周期({raw}={cert_m:g}个月) 满足默认标准(≤{default_cycle}={default_m:g}个月)"
        else:
            status = "FAIL"
            reason = f"证书周期({raw}={cert_m:g}个月) 超过默认标准({default_cycle}={default_m:g}个月)且无规程依据支持"
        row = f"| {raw} | ≤{default_cycle}({default_m:g}个月) | 默认标准(兜底) | {status} | {reason} |"
        return {"status": status, "reason": reason, "table": header + row}

    status = "REVIEW"
    reason = f"证书周期({raw})无法与默认标准({default_cycle})确定性比对，需人工复核"
    row = f"| {raw} | ≤{default_cycle} | 默认标准(兜底) | REVIEW | {reason} |"
    return {"status": status, "reason": reason, "table": header + row}


# ========== 日期校准逻辑 ==========

def check_date_logic(receive_date_str: str, calibrate_date_str: str):
    """判断接收日期是否早于校准日期"""
    receive_date = parse_date(receive_date_str)
    calibrate_date = parse_date(calibrate_date_str)

    if not receive_date or not calibrate_date:
        return {
            "pass": False,
            "reason": "接收日期或校准日期缺失或格式无法识别"
        }

    if receive_date <= calibrate_date:
        return {
            "pass": True,
            "reason": f"接收日期({receive_date_str}) 早于或等于 校准日期({calibrate_date_str})，日期逻辑正确"
        }
    else:
        return {
            "pass": False,
            "reason": f"接收日期({receive_date_str}) 晚于 校准日期({calibrate_date_str})，日期逻辑错误"
        }


def check_env_consistency(temp: str, rh: str, temp_in: str, rh_in: str):
    """比较温度/湿度与内页是否一致"""
    def _is_empty(x):
        return x is None or str(x).strip() == ""

    if any(_is_empty(x) for x in [temp, rh, temp_in, rh_in]):
        return {
            "enabled": False,
            "pass": False,
            "reason": "温度/湿度字段存在空值，跳过一致性比对。",
            "detail": {}
        }

    t1 = normalize_temperature_value(temp)
    t2 = normalize_temperature_value(temp_in)
    h1 = normalize_humidity_value(rh)
    h2 = normalize_humidity_value(rh_in)

    temp_same = (t1 == t2)
    rh_same = (h1 == h2)

    overall = temp_same and rh_same

    detail = {
        "温度_raw": temp,
        "温度_内页_raw": temp_in,
        "温度_norm": t1,
        "温度_内页_norm": t2,
        "相对湿度_raw": rh,
        "相对湿度_内页_raw": rh_in,
        "相对湿度_norm": h1,
        "相对湿度_内页_norm": h2,
        "温度一致": temp_same,
        "湿度一致": rh_same,
    }

    if overall:
        reason = "温度与温度_内页一致，且相对湿度与相对湿度_内页一致。"
    else:
        parts = []
        if not temp_same:
            parts.append("温度不一致")
        if not rh_same:
            parts.append("湿度不一致")
        reason = "；".join(parts) + "（基于归一化后对比）"

    return {
        "enabled": True,
        "pass": overall,
        "reason": reason,
        "detail": detail
    }


# ========== LLM 调用模块 ==========

def verify_cycle_with_llm(
    llm_client: Optional[LLMClient],
    client_name: str,
    instrument_name: str,
    criterion: str,
    report_cycle: str,
    db_entries: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """调用 LLM 判断证书记录周期是否合理"""
    system_prompt = (
        "你是一名实验室质量核验专家。任务是：判断证书中记录的校准周期是否与建议周期一致。\n"
        "输出必须严格遵守 JSON 格式，不允许有其他文字。\n"
        "JSON 字段要求：\n"
        "- find: 0表示数据库没有匹配, 1表示有匹配(包括使用了默认标准)\n"
        "- reason: 核验说明文字\n"
        "- table: Markdown 表格字符串，如无匹配可为空\n"
        "如果数据库建议周期为空且无默认标准，请返回 find:0。\n"
        "如果有匹配记录（或默认标准），请返回 find:1，并生成表格对比证书值与建议值。\n"
    )

    db_text = ""
    for i, rec in enumerate(db_entries, 1):
        db_text += (
            f"\n[{i}] 仪器名称：{rec.get('仪器名称', '')}，依据：{rec.get('依据', '')}，"
            f"建议校准周期：{rec.get('建议校准周期', '')}，来源：{rec.get('来源', '')}"
        )

    user_prompt = (
        f"客户：{client_name}\n"
        f"仪器名称：{instrument_name}\n"
        f"校准依据：{criterion}\n"
        f"证书记录的周期：{report_cycle}\n"
        f"参考建议周期：{db_text}\n"
        "请判断证书记录的校准周期是否合理，并严格返回 JSON。"
    )

    client = llm_client
    if client is None:
        return {
            "find": 0,
            "reason": "LLM客户端未初始化",
            "table": "",
        }

    structured_result: Optional[Dict[str, Any]] = None
    try:
        result = client.invoke_structured(user_prompt, CycleLLMResult, system_prompt)
        structured_result = _model_dump_compat(result)
        result_json = {
            "find": int(structured_result.get("find", 0) or 0),
            "reason": str(structured_result.get("reason", "") or ""),
            "table": str(structured_result.get("table", "") or ""),
        }
    except Exception as e:
        print(f"[错误] LLM 结构化解析失败: {e}")
        try:
            resp = client.invoke_text(user_prompt, system_prompt)
            content = resp.strip()
            if content.startswith("```json"):
                content = content[7:]
            if content.endswith("```"):
                content = content[:-3]
            result_json = json.loads(content)
        except Exception as fallback_exc:
            print(f"[错误] LLM JSON 解析失败: {fallback_exc}")
            result_json = {
                "find": 0,
                "reason": f"LLM输出无法解析: {str(fallback_exc)}",
                "table": "",
            }

    return result_json


# ========== 主核验函数 ==========

def check_cycle_reasonableness(
    json_file: str,
    cfg: Optional[AppConfig] = None,
    stop_event=None,
    embedder_obj=None,
    llm_client: Optional[LLMClient] = None,
) -> str:
    """
    校准周期合理性核验（与原始函数完全兼容）

    Args:
        json_file: JSON 文件路径
        cfg: 配置对象

    Returns:
        核验报告（Markdown 格式）
    """
    cfg = get_config(cfg)

    data, props = load_and_normalize_certificate_json(json_file)

    receive_date = props.get("接收日期", "")
    calibrate_date = props.get("校准日期", "")

    client_name = props.get("委托单位", "") or "未知客户"
    instrument_name = props.get("仪器名称", "")
    model_name = props.get("型号规格", "")
    criterion_list = props.get("校准依据", [])
    report_cycle = props.get("建议校准周期", "")

    date_check_result = check_date_logic(receive_date, calibrate_date)

    temp = props.get("温度", "")
    rh = props.get("相对湿度", "")
    temp_in = props.get("温度_内页", "")
    rh_in = props.get("相对湿度_内页", "")

    env_consistency_result = check_env_consistency(temp, rh, temp_in, rh_in)

    client = llm_client
    if client is None:
        try:
            client = LLMClient(config=cfg)
        except Exception:
            client = None
    cycle_service = create_cycle_retrieval_service(cfg)

    all_db_entries = []
    llm_results = []
    is_huawei = "华为" in client_name

    def _try_deterministic_then_llm(
        db_entries: List[Dict[str, Any]],
        source_label: str,
    ) -> Dict[str, Any]:
        """尝试确定性比较 → 只有无法确定时才降级到 LLM。"""
        matched_entries = [
            entry for entry in db_entries
            if _cycle_entry_matches_note(
                entry,
                instrument_name=instrument_name,
                model_name=model_name,
                criterion=criterion,
            )
        ]
        if not matched_entries:
            return {
                "find": 0,
                "reason": (
                    f"{source_label}未检索到与证书仪器/型号/依据规则一致的周期记录，"
                    "不应使用相似候选直接判定，需人工复核"
                ),
                "table": "",
                "deterministic": True,
                "cycle_match_gap": True,
                "candidate_count": len(db_entries),
            }

        deterministic_results = []
        for entry in matched_entries:
            kb_period = entry.get("建议校准周期", "")
            result = _compare_cycle_periods(report_cycle, kb_period, source_label)
            if result is not None:
                deterministic_results.append(result)

        if deterministic_results:
            # 全部确定性结果一致？取第一个
            first = deterministic_results[0]
            table_str = _render_cycle_deterministic_table(deterministic_results)
            return {
                "find": 1,
                "reason": first["reason"],
                "table": table_str,
                "deterministic": True,
                "matched_entries": matched_entries,
            }

        # 无法确定性比较 → 降级到 LLM
        llm_out = verify_cycle_with_llm(
            client, client_name, instrument_name, criterion, report_cycle, matched_entries
        )
        llm_out["deterministic"] = False
        llm_out["matched_entries"] = matched_entries
        return llm_out

    for criterion in criterion_list:
        result = {"find": 0}

        if is_huawei:
            huawei_response = cycle_service.search_huawei_cycle(f"{model_name} {criterion}")
            diag = huawei_response.diagnostic

            # Phase 5: retrieval traceability
            result["_retrieval_code"] = diag.code.value
            result["_retrieval_fallback"] = diag.fallback_used
            result["_retrieval_collection"] = huawei_response.collection
            result["_retrieval_db_dir"] = huawei_response.db_dir

            if diag.code.is_system_error:
                result["_huawei_error"] = f"[{diag.code.value}] {diag.message}"
            else:
                db_entries = []
                for hit in huawei_response:
                    metadata = normalize_reference_metadata(hit.metadata, hit.page_content)
                    db_entries.append({
                        "仪器名称": metadata.get("仪器名称", "") or metadata.get("INSTRUMENT_NAME", ""),
                        "型号规格": metadata.get("型号规格", "") or metadata.get("MODEL_TYPE", ""),
                        "制造商": metadata.get("制造商", "") or metadata.get("MANUFACTURER", ""),
                        "依据": metadata.get("依据", "") or metadata.get("FILE_NAME", ""),
                        "建议校准周期": metadata.get("建议校准周期", ""),
                        "备注": metadata.get("备注", ""),
                        "来源": "华为数据库",
                        "距离": hit.distance,
                    })

                if db_entries:
                    # 保存检索元数据，避免被 _try_deterministic_then_llm 覆盖
                    _retrieval_snapshot = {k: result.get(k) for k in (
                        "_retrieval_code", "_retrieval_fallback",
                        "_retrieval_collection", "_retrieval_db_dir",
                    ) if result.get(k) is not None}
                    result = _try_deterministic_then_llm(db_entries, "华为数据库")
                    # 恢复检索元数据
                    for k, v in _retrieval_snapshot.items():
                        result[k] = v
                    if result.get("find", 0) == 1:
                        all_db_entries.extend(result.get("matched_entries", db_entries))

        if result.get("find", 0) == 0:
            general_response = cycle_service.search_general_cycle(f"{instrument_name} {criterion}")
            diag = general_response.diagnostic

            # Phase 5: retrieval traceability
            result["_retrieval_code"] = diag.code.value
            result["_retrieval_fallback"] = diag.fallback_used
            result["_retrieval_collection"] = general_response.collection
            result["_retrieval_db_dir"] = general_response.db_dir

            if diag.code.is_system_error:
                result["_general_error"] = f"[{diag.code.value}] {diag.message}"
            else:
                db_entries = []
                for hit in general_response:
                    metadata = normalize_reference_metadata(hit.metadata, hit.page_content)
                    db_entries.append({
                        "仪器名称": metadata.get("仪器名称", "") or metadata.get("INSTRUMENT_NAME", ""),
                        "型号规格": metadata.get("型号规格", "") or metadata.get("MODEL_TYPE", ""),
                        "依据": metadata.get("依据", "") or metadata.get("FILE_NAME", ""),
                        "建议校准周期": metadata.get("建议校准周期", ""),
                        "备注": metadata.get("备注", ""),
                        "来源": "通用数据库",
                        "距离": hit.distance,
                    })

                if db_entries:
                    # 保存检索元数据，避免被 _try_deterministic_then_llm 覆盖
                    _retrieval_snapshot = {k: result.get(k) for k in (
                        "_retrieval_code", "_retrieval_fallback",
                        "_retrieval_collection", "_retrieval_db_dir",
                    ) if result.get(k) is not None}
                    result = _try_deterministic_then_llm(db_entries, "通用数据库")
                    # 恢复检索元数据
                    for k, v in _retrieval_snapshot.items():
                        result[k] = v
                    if result.get("find", 0) == 1:
                        all_db_entries.extend(result.get("matched_entries", db_entries))

        if result.get("find", 0) == 0:
            # 文档规范 4.5：数据库异常不应误判为业务结果
            # 若华为/通用库均出现系统异常，不降级到默认值，直接标记 ERROR
            hw_err = result.get("_huawei_error")
            gen_err = result.get("_general_error")
            both_system_error = (is_huawei and hw_err and gen_err) or (not is_huawei and gen_err)
            if both_system_error:
                result["_system_error"] = True
                result["find"] = 0
                result["reason"] = "知识库系统异常，无法获取周期建议，跳过默认兜底"
                llm_results.append(result)
                continue

            default_cycle = cfg.default_cycle
            default_entry = [{
                "仪器名称": instrument_name,
                "依据": "通用计量常规要求 (无特定规程匹配)",
                "建议校准周期": default_cycle,
                "来源": "默认标准(兜底)",
                "policy_fallback": True
            }]

            # 保留前置步骤（华为/通用库）检索异常信息，避免被后续赋值覆盖
            _prev_errors = {k: result.get(k) for k in (
                "_huawei_error", "_general_error",
                "_retrieval_code", "_retrieval_fallback",
                "_retrieval_collection", "_retrieval_db_dir",
            ) if result.get(k)}

            fallback_policy = getattr(cfg, "default_fallback_policy", "pass")
            if fallback_policy == "pass":
                eval_res = _evaluate_cycle_against_default(report_cycle, default_cycle)
                result = {
                    "find": 1,
                    "policy_fallback": True,
                    "deterministic": True,
                    "fallback_status": eval_res["status"],
                    "reason": eval_res["reason"],
                    "table": eval_res["table"],
                }
            else:
                # 无正式依据时只展示默认值对比；不让模型补造适用周期。
                comparison = _compare_cycle_periods(report_cycle, default_cycle, "默认标准(兜底)")
                result = {
                    "find": 1,
                    "policy_fallback": True,
                    "deterministic": True,
                    "fallback_status": "REVIEW",
                    "reason": "未匹配到适用的知识库周期记录；默认周期仅供参考，需人工复核。",
                    "table": _render_cycle_deterministic_table([comparison]) if comparison else "",
                }
                # 默认周期不是该仪器的正式依据；即便数值不同也只能待复核。
                result["table"] = re.sub(
                    r"\|\s*(?:PASS|FAIL)\s*\|", "| REVIEW |", result.get("table", ""),
                )

            # 恢复前置检索异常信息
            for k, v in _prev_errors.items():
                result[k] = v

            all_db_entries.extend(default_entry)

            # Phase 5: retrieval traceability for policy fallback
            if "_retrieval_code" not in result:
                result["_retrieval_code"] = "POLICY_FALLBACK"

        llm_results.append(result)

    seen = set()
    merged_entries = []
    for rec in all_db_entries:
        key = (rec["仪器名称"], rec["依据"], rec["来源"])
        if key not in seen:
            merged_entries.append(rec)
            seen.add(key)

    report = VerificationReport()
    report.set_header(
        source_name=Path(json_file).name,
        model=getattr(cfg, "model", ""),
        temperature=getattr(cfg, "temperature", 0.0),
        topk=getattr(cfg, "topk", 3),
    )
    report.add_section("# [报告] 校准周期合理性核验报告")
    report.add_section("")
    report.add_section(f"**客户名称：** {client_name}")
    report.add_section(f"**仪器名称：** {instrument_name}")
    report.add_section(f"**型号：** {model_name}")
    report.add_section(f"**校准依据：** {', '.join(criterion_list)}")
    report.add_section(f"**证书记录周期：** {report_cycle}")
    report.add_section(f"**知识库版本：** {cfg.sync_kb_version}")
    report.add_section("")
    report.add_section("## [参考] 参考标准来源")
    report.add_section("")
    report.add_section("| 序号 | 仪器/依据 | 建议校准周期 | 数据来源 | 距离 |")
    report.add_section("| ---- | ---------- | ---------------- | ---------- | ---- |")

    for idx, rec in enumerate(merged_entries, 1):
        source_display = rec['来源']
        if rec.get('policy_fallback'):
            source_display = f"{source_display} **[政策兜底]**"
        dist = rec.get("距离")
        dist_str = f"{dist:.4f}" if dist is not None else "—"
        report.add_section(
            f"| {idx} | {rec['仪器名称']} / {rec['依据']} | {rec['建议校准周期']} | {source_display} | {dist_str} |"
        )

    # Phase 5: 检索追溯信息（诊断码 + 降级 + 来源）
    retrieval_diags = set()
    for r in llm_results:
        code = r.get("_retrieval_code", "N/A")
        fb = r.get("_retrieval_fallback", False)
        col = r.get("_retrieval_collection", "N/A")
        retrieval_diags.add(f"诊断码={code}, 降级={fb}, 来源={col}")
    for info in retrieval_diags:
        report.add_section(f"> 周期库检索: {info}")
    report.add_section("")

    # Phase 2: 报告检索诊断信息（系统异常等）
    diag_errors = []
    has_system_error = False
    for r in llm_results:
        if r.get("_huawei_error"):
            diag_errors.append(f"- 华为库检索异常: {r['_huawei_error']}")
        if r.get("_general_error"):
            diag_errors.append(f"- 通用库检索异常: {r['_general_error']}")
        if r.get("_system_error"):
            has_system_error = True
    if has_system_error:
        report.add_section("\n> **🔴 ERROR** 系统异常导致周期核验无法完成\n")
        report.add_section("> 华为/通用知识库均不可用，已跳过默认兜底，避免错误建议。请检查知识库状态后重试。\n")
    if diag_errors:
        report.add_section("\n> **⚠️ 检索诊断信息**\n")
        for err in diag_errors:
            report.add_section(f"> {err}\n")

    report.add_section("\n## [智能] 智能核验结论\n")

    matched_results = [r for r in llm_results if r.get("find", 0) == 1]
    if not matched_results:
        report.add_section("> [警告] 系统异常：未能生成有效核验结论。\n")
    else:
        for i, r in enumerate(matched_results, 1):
            reason = r.get("reason", "").strip()
            table = r.get("table", "").strip()
            is_fallback = r.get("policy_fallback", False)
            is_deterministic = r.get("deterministic", False)

            result_method = "确定性比较" if is_deterministic else "LLM辅助判断"
            fb_status = r.get("fallback_status", "REVIEW")
            status_tag = f" **[{fb_status} / 政策兜底]**" if is_fallback else ""
            method_tag = f" **[{result_method}]**"

            report.add_section(f"### [完成] 核验项 {i}{status_tag}{method_tag}\n")
            report.add_section(f"> **分析说明：** {reason}\n")
            if is_fallback:
                if fb_status == "PASS":
                    report.add_section(
                        f"> ℹ️ **说明：** 当前使用的为默认政策兜底标准（≤{cfg.default_cycle}或无有效期），证书周期满足默认条件。\n"
                    )
                else:
                    report.add_section(
                        "> ⚠️ **注意：** 当前使用的为默认政策兜底值，非知识库精确匹配，请核查或人工复核。\n"
                    )
            if table:
                report.add_section("\n" + table + "\n")
            else:
                report.add_section("\n> (无详细对比表)\n")

    report.add_section("## [日期] 日期逻辑核验")
    report.add_section("")
    report.add_section(f"- **接收日期：** {receive_date or '未提供'}")
    report.add_section(f"- **校准日期：** {calibrate_date or '未提供'}")
    report.add_section("")

    if date_check_result["pass"]:
        report.add_section(f"> [完成] {date_check_result['reason']}\n")
    else:
        report.add_section(f"> [错误] {date_check_result['reason']}\n")

    report.add_section("## [温湿度] 温湿度一致性核验")
    report.add_section("")
    report.add_section(f"- **温度：** {temp or '未提供'}")
    report.add_section(f"- **相对湿度：** {rh or '未提供'}")
    report.add_section(f"- **温度_内页：** {temp_in or '未提供'}")
    report.add_section(f"- **相对湿度_内页：** {rh_in or '未提供'}")
    report.add_section("")

    if not env_consistency_result["enabled"]:
        report.add_section(f"> [警告] {env_consistency_result['reason']}\n")
    else:
        if env_consistency_result["pass"]:
            report.add_section(f"> [完成] {env_consistency_result['reason']}\n")
        else:
            report.add_section(f"> [错误] {env_consistency_result['reason']}\n")

        d = env_consistency_result["detail"]
        report.add_section("| 项目 | 原始值 | 归一化后 |")
        report.add_section("| --- | --- | --- |")
        report.add_section(f"| 温度 | {d['温度_raw']} | {d['温度_norm']} |")
        report.add_section(f"| 温度_内页 | {d['温度_内页_raw']} | {d['温度_内页_norm']} |")
        report.add_section(f"| 相对湿度 | {d['相对湿度_raw']} | {d['相对湿度_norm']} |")
        report.add_section(f"| 相对湿度_内页 | {d['相对湿度_内页_raw']} | {d['相对湿度_内页_norm']} |")
        report.add_section("")

    return report.render()


# ==================== 兼容旧接口 ====================

def cycle_check_wrapper(json_path: str, config):
    """
    兼容性函数，用于直接调用校准周期核验

    Args:
        json_path: JSON 文件路径
        config: 配置对象（原始 AppConfig）

    Returns:
        核验报告
    """
    return check_cycle_reasonableness(json_path, config)
