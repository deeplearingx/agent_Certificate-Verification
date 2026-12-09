#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
校准地点核验模块 - 与原始 location_check.py 功能完全兼容

重构后的 module 特点：
1. 使用 langchain_app 配置系统
2. 使用 retrieval 服务替代原始的 chroma 客户端
3. 使用 langchain_app 的 LLMClient
4. 与 VerificationState 状态类兼容
"""

import json
import re
import os
from typing import Dict, Any, Optional, List, Tuple
from pathlib import Path

try:
    from pydantic import BaseModel
except ImportError:  # pragma: no cover - pydantic 依赖已由运行时保证
    BaseModel = object  # type: ignore[assignment]

# 本地导入
from langchain_app.utils import get_app_config, AppConfig, coerce_app_config
from langchain_app.core import LLMClient, VerificationReport
from langchain_app.retrieval import AddressRetrievalService, create_address_retrieval_service
from langchain_app.retrieval import CnasRetrievalService, create_cnas_retrieval_service
from langchain_app.retrieval.types import DiagnosticCode
from langchain_app.services.field_normalizer import load_and_normalize_certificate_json
from langchain_app.checks.parameter.parsing.parser_core import (
    extract_basis_code as _shared_extract_basis_code,
    norm_code as _shared_norm_code,
)


# ========== 配置系统 ==========

def get_config(cfg: Optional[AppConfig] = None):
    """获取配置对象"""
    return coerce_app_config(cfg)


# ========== 工具函数 ==========

def extract_basis_code(text: str) -> Optional[str]:
    """规程代号解析/归一化（保留专业限定符，如 JJF(电子)0029）"""
    return _shared_extract_basis_code(text)


def norm_code(code: str) -> str:
    """归一化代码格式（保留专业限定符，如 JJF电子0029）"""
    return _shared_norm_code(code)


def has_star_mark(name: str) -> bool:
    """检查仪器名称是否带*（含全角＊）"""
    return ("*" in (name or "")) or ("＊" in (name or ""))


CNAS_RESTRICTIVE_MARKS = {
    "*": "认可范围内",
    "＊": "认可范围内",
    "△": "限制范围",
    "▽": "不在认可范围",
    "▼": "不在认可范围",
}


def get_cnas_restrictive_marks(name: str) -> list[tuple[str, str]]:
    """识别仪器名称中携带的所有 CNAS 限制标记。

    Returns:
        list of (mark_symbol, meaning) 元组，按在字符串中出现的顺序排列。
    """
    if not name:
        return []
    found: list[tuple[str, str]] = []
    for mark, meaning in CNAS_RESTRICTIVE_MARKS.items():
        if mark in name:
            found.append((mark, meaning))
    return found


def has_any_cnas_restrictive_mark(name: str) -> bool:
    """仪器名称是否携带任何 CNAS 限制标记（*, △, ▽, ▼ 等）。"""
    return bool(get_cnas_restrictive_marks(name))


def is_specific_location(text: str) -> bool:
    """regex：库外地点“足够具体”判定"""
    if not text:
        return False
    s = str(text).strip()

    room_pat = r"(\broom\s*\d+\b)|(\d+\s*室)|(\d+\s*房)|(\d+\s*号房)|(\d+\s*楼\s*\d+\s*室)|(\d+\s*栋\s*\d+\s*室)|([A-Za-z]\s*\d{2,4})|(\d+-\d+)"
    if re.search(room_pat, s, flags=re.IGNORECASE):
        return True

    building_pat = r"(实验楼|办公楼|楼宇|大楼|园区|厂房|总厂|分厂|A座|B座|C座|D座|[A-Z]座|\d+栋|[A-Za-z]\d+栋|\d+号楼|\d+楼|负?[一二三四五六七八九十\d]+楼|\d+\s*[Ff层])"
    if re.search(building_pat, s):
        return True

    facility_pat = r"(恒温恒湿|屏蔽室|暗室|洁净室|计量室|校准室|检测室|标准室|无尘室|实验室|库房|仓库|工具房|温湿度|振动|电磁兼容|车间|生产线|厂区|工位)"
    if re.search(facility_pat, s):
        return True

    return False


class LocationSpecificityResult(BaseModel):
    """Structured output contract for location specificity checks."""

    is_specific: bool = False
    reason: str = ""
    signals: List[str] = []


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


# ========== LLM 调用模块 ==========

def llm_is_specific_location(llm_client: Optional[LLMClient], location_text: str) -> Dict[str, Any]:
    """
    大模型审核具体地点是否足够具体
    """
    system_prompt = (
        "你是一名计量/校准质量核验专家。\n"
        "任务：判断给定的“校准地点描述”是否足够具体。\n\n"
        "判定为【足够具体】需要至少满足以下之一：\n"
        "1) 明确到房间/门牌/编号（如203室、A-203、Room 302、9栋204室）\n"
        "2) 明确到楼层/楼栋/座/号楼（如D3栋3楼、A座、9栋）\n"
        "3) 明确到特定功能场所/设施（如恒温恒湿实验室、屏蔽室、暗室、洁净室、计量室、校准室）\n"
        "4) 明确到车间/厂房/生产线/区域（如××车间、D区、厂房1号）\n\n"
        "注意：仅有城市/区县/道路/园区名但缺少以上细节，通常判定为不具体。\n"
        "输出必须是JSON，且只输出JSON，不要输出任何多余文字。"
    )

    user_prompt = (
        f"校准地点描述：{location_text}\n\n"
        "请输出JSON，格式严格为：\n"
        '{{ "is_specific": true/false, "reason": "...", "signals": ["..."] }}\n'
        "signals里放你识别到的具体性线索类别，例如：楼层/房间/实验室/车间/楼栋/区域/编号 等。"
    )

    client = llm_client
    if client is None:
        return {"is_specific": False, "reason": "LLM客户端未初始化", "signals": [], "unavailable": True}

    try:
        result = client.invoke_structured(user_prompt, LocationSpecificityResult, system_prompt)
        payload = _model_dump_compat(result)
    except Exception:
        try:
            resp = client.invoke_text(user_prompt, system_prompt)
            txt = resp.strip()
            txt = re.sub(r"^```json\s*|\s*```$", "", txt, flags=re.IGNORECASE).strip()
            payload = json.loads(txt)
        except Exception as e:
            return {"is_specific": False, "reason": f"LLM调用/解析失败: {e}", "signals": [], "unavailable": True}

    if not isinstance(payload, dict) or "is_specific" not in payload:
        return {"is_specific": False, "reason": "LLM输出JSON结构异常", "signals": [], "unavailable": True}

    signals = payload.get("signals")
    return {
        "is_specific": bool(payload.get("is_specific")),
        "reason": str(payload.get("reason", "")).strip(),
        "signals": [str(item).strip() for item in signals if str(item).strip()] if isinstance(signals, list) else [],
    }


# ========== 检索服务调用 ==========

def search_instruments_by_basis_code(
    cfg: AppConfig,
    basis_or_criterion: str,
    use_where_document: bool = True,
    where_variants: Optional[List[str]] = None,
    embedding_function=None,
) -> Dict[str, Any]:
    """CNAS库检索：按规程找“仪器是否带*”"""
    basis = extract_basis_code(basis_or_criterion)
    if not basis:
        raise ValueError(f"无法从输入中解析规程代号：{basis_or_criterion}")
    basis_norm = norm_code(basis)

    cnas_service = (create_cnas_retrieval_service(cfg, embedding_function=embedding_function)
                    if embedding_function is not None else create_cnas_retrieval_service(cfg))

    query_text = f"{basis} {basis_or_criterion}".strip()

    if where_variants is None:
        where_variants = [basis, basis_norm, basis.replace(" ", "")]

    last_res = None
    used_where = None

    cnas_response = cnas_service.search_calibration_data(
        query_text,
        k=max(getattr(cfg, "topk", 20), 20),
        filter_condition={"file_code": basis_norm},
    )
    if (
        not cnas_response.diagnostic.code.is_system_error
        and not list(cnas_response)
        and cnas_response.diagnostic.code != DiagnosticCode.EMPTY_COLLECTION
    ):
        # 兼容未写入 file_code 字段的历史测试或旧集合：回退到无过滤语义检索后本地过滤
        cnas_response = cnas_service.search_calibration_data(query_text)
    else:
        used_where = {"file_code": basis_norm}

    diag = cnas_response.diagnostic
    if diag.code.is_system_error:
        return {
            "basis": basis,
            "basis_norm": basis_norm,
            "used_where_contains": None,
            "hits_total": 0,
            "instruments": [],
            "_error": True,
            "_error_code": diag.code.value,
            "_error_message": diag.message,
            "_diagnostic_code": diag.code.value,
            "_fallback_used": diag.fallback_used,
            "_db_dir": cnas_response.db_dir,
            "_collection": cnas_response.collection,
        }

    # Phase 2: CNAS 检索非系统异常 → 记录诊断码但不中断流程
    if diag.code == DiagnosticCode.EMPTY_COLLECTION:
        return {
            "basis": basis,
            "basis_norm": basis_norm,
            "used_where_contains": None,
            "hits_total": 0,
            "instruments": [],
            "_error": False,
            "_warning": True,
            "_warning_message": f"CNAS集合存在但为空 [{diag.code.value}]: {diag.message}",
            "_diagnostic_code": diag.code.value,
            "_fallback_used": diag.fallback_used,
            "_db_dir": cnas_response.db_dir,
            "_collection": cnas_response.collection,
            "_warning_not_empty": False,
        }

    if diag.code == DiagnosticCode.METADATA_INCOMPLETE:
        # 元数据不完整：仍然解析现有的 hits，通过下方的 _diag_info 传递警告信息
        pass

    # 记录 CNAS 原始返回总数（用于区分"无同依据"和"库无数据"）
    total_cnas_hits_before_filter = len(cnas_response.hits)

    raw_hits: List[Dict[str, Any]] = []
    for hit in cnas_response:
        metadata = hit.metadata
        fc = metadata.get("file_code") or metadata.get("校准依据") or "未知规程"
        if norm_code(fc) != basis_norm:
            continue
        inst = metadata.get("仪器名称", "N/A")
        raw_hits.append({
            "instrument_name": inst,
            "has_star": has_star_mark(inst),
            "has_cnas_mark": has_any_cnas_restrictive_mark(inst),
            "cnas_marks": get_cnas_restrictive_marks(inst),
            "file_code": metadata.get("校准依据") or fc,
            "distance": hit.metadata.get("distance", 0.0),
            "kb_basis_text": metadata.get("校准依据"),
            # 文档规范 §4.6: 标记来源页和解析证据（由 PDF 解析组写入）
            # 当前 CNAS 数据可能尚未包含 source_page / source_table / source_row，
            # 当这些字段在 metadata 中可用时，会自动传递到报告追溯中。
            "source_page": metadata.get("source_page"),
            "source_table": metadata.get("source_table"),
            "source_row": metadata.get("source_row"),
        })

    # 去重：同名取最小 distance
    best: Dict[str, Dict[str, Any]] = {}
    for h in raw_hits:
        k = h["instrument_name"]
        if k not in best:
            best[k] = h
        else:
            if h["distance"] is not None and (best[k]["distance"] is None or h["distance"] < best[k]["distance"]):
                best[k] = h

    instruments = list(best.values())
    instruments.sort(key=lambda x: (x["distance"] is None, x["distance"]))

    # 规范 §4.3: CNAS 有数据但经依据号过滤后无同依据条目 → NO_SAME_BASIS
    if not instruments and total_cnas_hits_before_filter > 0 and diag.code != DiagnosticCode.NO_SAME_BASIS:
        # CNAS 库有其他依据的数据，但当前依据号在库中无匹配条目
        final_diag_code = DiagnosticCode.NO_SAME_BASIS.value
        _no_same_basis = True
    else:
        final_diag_code = diag.code.value
        _no_same_basis = False

    return {
        "basis": basis,
        "basis_norm": basis_norm,
        "used_where_contains": used_where,
        "hits_total": len(raw_hits),
        "instruments": instruments,
        "_diagnostic_code": final_diag_code,
        "_no_same_basis": _no_same_basis,
        "_fallback_used": diag.fallback_used,
        "_db_dir": cnas_response.db_dir,
        "_collection": cnas_response.collection,
    }


def search_address_in_db(cfg: AppConfig, location_text: str, topk: int = 5, embedding_function=None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """地址库检索，返回 (hits, addr_diagnostic_info)"""
    address_service = (create_address_retrieval_service(cfg, embedding_function=embedding_function)
                       if embedding_function is not None else create_address_retrieval_service(cfg))
    addr_response = address_service.search_addresses(location_text, topk)

    diag = addr_response.diagnostic
    addr_diag = {
        "_diagnostic_code": diag.code.value,
        "_fallback_used": diag.fallback_used,
        "_db_dir": addr_response.db_dir,
        "_collection": addr_response.collection,
    }

    if diag.code.is_system_error:
        return [{"_error": True, "_error_code": diag.code.value, "_error_message": diag.message}], addr_diag

    out = []
    for hit in addr_response:
        metadata = hit.metadata
        out.append({
            "校准地址": metadata.get("校准地址", ""),
            "专业室": metadata.get("专业室", ""),
            "序号": metadata.get("序号", ""),
            "distance": hit.distance,
            "doc": hit.page_content,
        })
    return out, addr_diag


# ========== 核验逻辑 ==========

def verify_calibration_location(
    cfg: AppConfig,
    location_text: str,
    has_star: bool,
    topk: int = 5,
    llm_client: Optional[LLMClient] = None,
    _preloaded_hits: Optional[List[Dict[str, Any]]] = None,
    _addr_diagnostic_code: Optional[str] = None,
) -> Dict[str, Any]:
    """校准地点核验（按*号分流）

    Args:
        cfg: 应用配置。
        location_text: 证书中的校准地点文本。
        has_star: 仪器名称是否携带 CNAS 限制标记（* 等）。
        topk: 地址检索 top K。
        llm_client: LLM 客户端。
        _preloaded_hits: 预加载的地址检索命中列表。
        _addr_diagnostic_code: 地址检索的诊断码（用于非系统异常分支）。
    """
    loc = (location_text or "").strip()
    if not loc:
        return {
            "status": "FAIL",
            "reason": "FAIL/source_field_gap: 校准地点字段为空/缺失，不满足证书基础字段完整性要求",
            "diagnostic_code": "source_field_gap",
            "has_star": has_star,
            "matched_db": False,
            "contains_hit": False,
            "contains_addr": None,
            "best_dist": None,
            "threshold": None,
            "specificity_source": None,
            "specificity_detail": None,
            "db_hits": [],
        }

    if _preloaded_hits is not None:
        hits = _preloaded_hits
    else:
        hits, _ = search_address_in_db(cfg, loc, topk=topk)

    # Phase 2: 地址检索系统异常 → ERROR
    if hits and hits[0].get("_error"):
        return {
            "status": "ERROR",
            "reason": f"地址库检索异常 [{hits[0]['_error_code']}]: {hits[0]['_error_message']}",
            "has_star": has_star,
            "matched_db": False,
            "contains_hit": False,
            "contains_addr": None,
            "best_dist": None,
            "threshold": None,
            "specificity_source": None,
            "specificity_detail": None,
            "db_hits": [],
        }

    # Phase 2: 地址检索非系统异常 → REVIEW（区分原因类型）
    if _addr_diagnostic_code:
        if _addr_diagnostic_code == "METADATA_INCOMPLETE":
            return {
                "status": "REVIEW",
                "reason": f"REVIEW/kb_coverage_gap: 地址库返回的条目关键字段缺失（校准地址/专业室），无法自动判定，需人工复核",
                "diagnostic_code": "METADATA_INCOMPLETE",
                "has_star": has_star,
                "matched_db": False,
                "contains_hit": False,
                "contains_addr": None,
                "best_dist": None,
                "threshold": None,
                "specificity_source": None,
                "specificity_detail": None,
                "db_hits": hits,
            }
        if _addr_diagnostic_code == "EMPTY_COLLECTION":
            return {
                "status": "REVIEW",
                "reason": f"REVIEW/kb_coverage_gap: 地址集合存在但为空，无法进行地址匹配，需人工复核",
                "diagnostic_code": "EMPTY_COLLECTION",
                "has_star": has_star,
                "matched_db": False,
                "contains_hit": False,
                "contains_addr": None,
                "best_dist": None,
                "threshold": None,
                "specificity_source": None,
                "specificity_detail": None,
                "db_hits": hits,
            }
        if _addr_diagnostic_code == "LOW_SIMILARITY" and not has_star:
            # 无星号 + 低相似度 → REVIEW（而不是直接 FAIL）
            return {
                "status": "REVIEW",
                "reason": f"REVIEW/low_similarity: 地址检索未匹配到足够相似的库内地址，建议人工核实校准地点",
                "diagnostic_code": "LOW_SIMILARITY",
                "has_star": has_star,
                "matched_db": False,
                "contains_hit": False,
                "contains_addr": None,
                "best_dist": None,
                "threshold": None,
                "specificity_source": None,
                "specificity_detail": None,
                "db_hits": hits,
            }

    best = hits[0] if hits else None
    best_dist = best["distance"] if best else None

    # 子串命中（更接近“是否一样”的解释）
    contains_hit = False
    contains_addr = None
    for h in hits:
        addr = (h.get("校准地址") or "").strip()
        if addr and (addr in loc or loc in addr):
            contains_hit = True
            contains_addr = addr
            break

    MUST_MATCH_THRESHOLD = getattr(cfg, "must_match_threshold", 0.45)
    OPTIONAL_MATCH_THRESHOLD = getattr(cfg, "optional_match_threshold", 0.45)
    thr = OPTIONAL_MATCH_THRESHOLD

    def matched_db(strict: bool) -> Tuple[bool, float]:
        thr = MUST_MATCH_THRESHOLD if strict else OPTIONAL_MATCH_THRESHOLD
        if contains_hit:
            return True, thr
        if best_dist is None:
            return False, thr
        return (best_dist <= thr), thr

    # ---------- 带* ----------
    if has_star:
        ok, thr = matched_db(strict=False)
        if ok:
            return {
                "status": "PASS",
                "reason": "仪器带*：地点命中地址库或包含库内授权地址",
                "has_star": True,
                "matched_db": True,
                "contains_hit": contains_hit,
                "contains_addr": contains_addr,
                "best_dist": best_dist,
                "threshold": thr,
                "specificity_source": "db",
                "specificity_detail": None,
                "db_hits": hits,
            }

        if cfg.use_llm_location_check:
            llm_judge = llm_is_specific_location(llm_client, loc)
            if not llm_judge.get("unavailable"):
                if llm_judge["is_specific"]:
                    return {
                        "status": "PASS",
                        "reason": "仪器带*：地点未命中地址库，但LLM判定地点描述足够具体",
                        "has_star": True,
                        "matched_db": False,
                        "contains_hit": contains_hit,
                        "contains_addr": contains_addr,
                        "best_dist": best_dist,
                        "threshold": thr,
                        "specificity_source": "llm",
                        "specificity_detail": llm_judge,
                        "db_hits": hits,
                    }
                return {
                    "status": "FAIL",
                    "reason": "仪器带*：地点未命中地址库，且LLM判定描述不够具体（需具体到楼栋/楼层/房间/设施/车间等）",
                    "has_star": True,
                    "matched_db": False,
                    "contains_hit": contains_hit,
                    "contains_addr": contains_addr,
                    "best_dist": best_dist,
                    "threshold": thr,
                    "specificity_source": "llm",
                    "specificity_detail": llm_judge,
                    "db_hits": hits,
                }

        # 不用LLM，走regex
        if is_specific_location(loc):
            return {
                "status": "PASS",
                "reason": "仪器带*：地点未命中地址库，但代码识别到地点描述足够具体",
                "has_star": True,
                "matched_db": False,
                "contains_hit": contains_hit,
                "contains_addr": contains_addr,
                "best_dist": best_dist,
                "threshold": thr,
                "specificity_source": "regex",
                "specificity_detail": None,
                "db_hits": hits,
            }

        return {
            "status": "FAIL",
            "reason": "仪器带*：地点未命中地址库，且代码未识别到楼栋/楼层/房间/设施/车间等",
            "has_star": True,
            "matched_db": False,
            "contains_hit": contains_hit,
            "contains_addr": contains_addr,
            "best_dist": best_dist,
            "threshold": thr,
            "specificity_source": "regex",
            "specificity_detail": None,
            "db_hits": hits,
        }

    # ---------- 不带* ----------
    ok, thr = matched_db(strict=True)
    if ok:
        return {
            "status": "PASS",
            "reason": "仪器不带*：地点命中地址库或包含库内授权地址",
            "has_star": False,
            "matched_db": True,
            "contains_hit": contains_hit,
            "contains_addr": contains_addr,
            "best_dist": best_dist,
            "threshold": thr,
            "specificity_source": "db",
            "specificity_detail": None,
            "db_hits": hits,
        }

    # 文档规范：知识库无匹配时不得判业务FAIL
    # REVIEW/kb_coverage_gap — 知识库覆盖不足，需人工复核
    return {
        "status": "REVIEW",
        "reason": "REVIEW/kb_coverage_gap: 仪器不带*：当前地点未匹配到库内校准地址，地址知识库覆盖不足，需人工复核确认",
        "has_star": False,
        "matched_db": False,
        "contains_hit": contains_hit,
        "contains_addr": contains_addr,
        "best_dist": best_dist,
        "threshold": thr,
        "specificity_source": "db",
        "specificity_detail": None,
        "db_hits": hits,
    }


def _location_region_notice(location_text: str) -> str:
    loc = str(location_text or "").strip()
    if not loc:
        return "> **地域提示：** 校准地点为空，无法判断是否位于广州市。"
    if "广州市" in loc or loc.startswith("广州"):
        return "> **地域提示：** 该校准地点位于广州市。"
    return "> **地域提示：** 该校准地点不在广州市，请用户关注。"


# ========== JSON 解析 ==========

def read_json_props(json_file: str) -> Dict[str, Any]:
    _, props = load_and_normalize_certificate_json(json_file)
    return props


def get_json_inputs_from_props(props: Dict[str, Any]) -> Tuple[str, List[str], str]:
    instrument_name = props.get("仪器名称") or "N/A"
    criteria_list = props.get("校准依据", []) or []
    location_text = props.get("校准地点") or ""

    if isinstance(location_text, (list, dict)):
        location_text = json.dumps(location_text, ensure_ascii=False)

    return str(instrument_name), [str(x) for x in criteria_list], str(location_text)


# ========== 报告渲染 ==========

def render_cnas_instrument_table(basis_details: List[Dict[str, Any]]) -> str:
    """报告渲染：CNAS 仪器明细表"""
    lines: List[str] = []
    lines.append("## CNAS 仪器检索明细（用于*号判定）")

    # Phase 2: 检查 CNAS 检索是否有系统异常
    errors = [out for out in basis_details if out.get("_error")]
    if errors:
        for err in errors:
            lines.append(f"> **ERROR:** CNAS 知识库检索异常 [{err['_error_code']}] — {err['_error_message']}")
        lines.append("- *号最终判定：**False**（CNAS 检索异常，无法判定*号，默认 False）")
        return "\n".join(lines)

    # Phase 2: 检查 CNAS 检索是否有警告（EMPTY_COLLECTION 等）
    warnings = [out for out in basis_details if out.get("_warning")]
    for warn in warnings:
        lines.append(f"> **WARNING:** {warn.get('_warning_message', '')}")

    flat: List[Dict[str, Any]] = []
    for out in basis_details:
        basis = out.get("basis", "N/A")
        used_where = out.get("used_where_contains", None)
        for it in out.get("instruments", []) or []:
            x = dict(it)
            x["_basis"] = basis
            x["_used_where"] = used_where
            flat.append(x)

    if not flat:
        # 区分"库无数据"和"有数据但无同依据"
        no_same_basis_details = [out for out in basis_details if out.get("_no_same_basis")]
        if no_same_basis_details:
            lines.append("> **NO_SAME_BASIS:** CNAS 数据库存在数据，但未检索到与证书依据一致的仪器记录。")
            for detail in no_same_basis_details:
                lines.append(f"> 依据号: {detail.get('basis', 'N/A')}，CNAS 检索诊断码: {detail.get('_diagnostic_code', 'N/A')}")
        else:
            lines.append("> CNAS 仪器库未检索到与证书依据一致的仪器记录（instruments=0）。")
        lines.append("- *号最终判定：**未知**（未检到仪器，需人工复核）")
        return "\n".join(lines)

    lines.append("| 序号 | 依据 | used_where | 仪器名称 | 限制标记 | file_code | distance | 来源追溯 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for i, it in enumerate(flat, 1):
        dist = it.get("distance")
        dist_str = f"{dist:.4f}" if isinstance(dist, (int, float)) else "N/A"
        marks = it.get("cnas_marks", [])
        marks_display = ", ".join(f"{m}({d})" for m, d in marks) if marks else ("*" if it.get("has_star") else "-")
        source_info_parts = []
        src_page = it.get("source_page")
        src_table = it.get("source_table")
        src_row = it.get("source_row")
        if src_page:
            source_info_parts.append(f"p.{src_page}")
        if src_table:
            source_info_parts.append(f"表{src_table}")
        if src_row:
            source_info_parts.append(f"行{src_row}")
        source_display = "; ".join(source_info_parts) if source_info_parts else "—"
        lines.append(
            f"| {i} | {it.get('_basis','')} | {it.get('_used_where','')} | "
            f"{it.get('instrument_name','')} | {marks_display} | "
            f"{it.get('file_code','')} | {dist_str} | {source_display} |"
        )

    is_star = any(x.get("has_star") for x in flat)
    has_any_mark = any(x.get("has_cnas_mark", False) for x in flat)
    lines.append("")
    lines.append(f"- *号判定：**{is_star}**（任意仪器名含*即为True）")
    if has_any_mark:
        all_marks_found = set()
        for x in flat:
            for m, _ in x.get("cnas_marks", []):
                all_marks_found.add(m)
        if all_marks_found:
            lines.append(f"- CNAS标记汇总：{', '.join(sorted(all_marks_found))}")
    return "\n".join(lines)


# ========== 主核验函数 ==========

def check_location(
    json_file: str,
    cfg: Optional[AppConfig] = None,
    stop_event=None,
    embedder_obj=None,
    llm_client: Optional[LLMClient] = None,
) -> str:
    """
    校准地点核验入口（与原始函数完全兼容）

    Args:
        json_file: JSON 文件路径
        cfg: 配置对象

    Returns:
        核验报告（Markdown 格式）
    """
    cfg = get_config(cfg)

    props = read_json_props(json_file)
    instrument_in_json, criteria_list, location_text = get_json_inputs_from_props(props)

    if not criteria_list:
        return "[错误] JSON 中未找到 '校准依据'，无法进行*号判定。"

    basis_details: List[Dict[str, Any]] = []
    for criterion in criteria_list:
        out = search_instruments_by_basis_code(
            cfg=cfg,
            basis_or_criterion=criterion,
            use_where_document=True,
            embedding_function=embedder_obj,
        )
        basis_details.append(out)

    # Phase 2: 判定 CNAS 限制标记（*、△、▽、▼ 等），跳过检索异常的条目
    has_star = any(
        it["has_star"]
        for out in basis_details if not out.get("_error")
        for it in out["instruments"]
    )
    has_cnas_mark = any(
        it.get("has_cnas_mark", False)
        for out in basis_details if not out.get("_error")
        for it in out["instruments"]
    )
    mark_unknown = any(out.get("_error") or not out.get("instruments") for out in basis_details)
    # 汇总所有 CNAS 标记详情用于报告追溯
    all_cnas_marks: list[tuple[str, str, str]] = []  # (instrument, mark, meaning)
    for out in basis_details:
        if out.get("_error"):
            continue
        for it in out.get("instruments", []):
            for mark, meaning in it.get("cnas_marks", []):
                all_cnas_marks.append((it["instrument_name"], mark, meaning))

    client = llm_client
    if client is None and cfg.use_llm_location_check:
        try:
            client = LLMClient(config=cfg)
        except Exception:
            client = None

    # Phase 5: do address retrieval at check_location level for traceability
    addr_hits, addr_diag = search_address_in_db(cfg, location_text, topk=5, embedding_function=embedder_obj)
    loc_res = verify_calibration_location(
        cfg=cfg,
        location_text=location_text,
        has_star=has_star or has_cnas_mark,  # 任何 CNAS 限制标记均触发宽松匹配
        topk=5,
        llm_client=client,
        _preloaded_hits=addr_hits,
        _addr_diagnostic_code=addr_diag.get("_diagnostic_code"),
    )
    if mark_unknown and location_text and not loc_res.get("matched_db") and loc_res.get("status") in {"PASS", "FAIL"}:
        loc_res = {**loc_res, "status": "REVIEW", "reason": "CNAS仪器未完整匹配，限制标记未知；地点结论需人工复核。原判断：" + loc_res.get("reason", "")}

    # ============ 报告输出 ============
    report_header = "## [完成] 校准地点核验报告"
    if loc_res['status'] == 'ERROR':
        report_header = "## [异常] 校准地点核验报告"
    elif loc_res['status'] == 'FAIL':
        report_header = "## [不通过] 校准地点核验报告"
    elif loc_res['status'] == 'REVIEW':
        report_header = "## [待审] 校准地点核验报告"
    report = VerificationReport()
    report.add_section(report_header)
    report.add_section(f"- JSON: {Path(json_file).name}")
    report.add_section(f"- 仪器(证书): {instrument_in_json}")
    report.add_section(f"- 校准地点(证书): {location_text}")
    report.add_section(_location_region_notice(location_text))
    report.add_section(f"- 是否带*(来自CNAS库): {'未知' if mark_unknown else has_star}")
    if all_cnas_marks:
        marks_str = "; ".join(
            f"{inst} 含{mark}({meaning})" for inst, mark, meaning in all_cnas_marks
        )
        report.add_section(f"- **CNAS限制标记(追溯):** {marks_str}")
    report.add_section(f"- **知识库版本:** {cfg.sync_kb_version}")
    report.add_section("")

    report.add_section(render_cnas_instrument_table(basis_details))
    # Phase 5: CNAS 检索追溯信息
    cnas_diag_info = set()
    for bd in basis_details:
        code = bd.get("_diagnostic_code", "N/A")
        fb = bd.get("_fallback_used", False)
        col = bd.get("_collection", "N/A")
        cnas_diag_info.add(f"诊断码={code}, 降级={fb}, 来源={col}")
    for info in cnas_diag_info:
        report.add_section(f"> CNAS 检索: {info}")
    report.add_section("")

    # Phase 5: 地址检索追溯信息
    report.add_section(f"> 地址检索: 诊断码={addr_diag.get('_diagnostic_code', 'N/A')} | "
                       f"降级={addr_diag.get('_fallback_used', False)} | "
                       f"来源={addr_diag.get('_collection', 'N/A')}")
    report.add_section("")

    report.add_section("### 结论")
    report.add_section(f"- 判定: **{loc_res['status']}**")
    report.add_section(f"- 说明: {loc_res['reason']}")

    # ERROR 状态不显示后续明细字段；正式报告只展示业务结论，不展示向量候选和距离。
    if loc_res['status'] != 'ERROR':
        matched_text = "是" if loc_res.get("matched_db") else "否"
        report.add_section(f"- 地址库匹配: **{matched_text}**")
        report.add_section(f"- 地点描述具体性: **{loc_res.get('specificity', 'N/A')}**")
        if loc_res.get("specificity_source") == "llm":
            detail = loc_res.get("specificity_detail") or {}
            report.add_section(
                f"- 具体性说明: {detail.get('reason') or '由语义判断辅助确认'}"
            )

    return report.render()


# ==================== 兼容旧接口 ====================

def location_check_wrapper(json_path: str, config):
    """
    兼容性函数，用于直接调用校准地点核验

    Args:
        json_path: JSON 文件路径
        config: 配置对象（原始 AppConfig）

    Returns:
        核验报告
    """
    return check_location(json_path, config)
