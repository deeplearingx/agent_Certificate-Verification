#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
参数语义分析模块 - 负责参数语义识别和校准依据匹配

从 param_check.py 和 core/semantic_basis_selector.py 迁移
"""

import re
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Protocol

# 本地导入
from langchain_app.utils import get_app_config, AppConfig
from langchain_app.retrieval import CnasRetrievalService, create_cnas_retrieval_service


def get_config(cfg: Optional[AppConfig] = None):
    """获取配置对象"""
    return cfg or get_app_config()


@dataclass(frozen=True)
class ParamSemantic:
    task_intent: str
    primary_quantity: str
    unit_family: str
    condition_axis: Optional[str]
    uncertainty_kind: str
    features: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class KbCapability:
    measured: str
    capability_target: str
    primary_quantity: str
    result_quantity: str
    condition_axis: Optional[str]
    uncertainty_kind: str
    source: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SelectionAudit:
    task_goal: str
    primary_quantity: str
    unit_family: str
    condition_axis: Optional[str]
    uncertainty_kind: str
    prefiltered_candidates: List[str]
    selected_measured: List[str]
    rejected_measured: List[str]
    rationale: str


@dataclass(frozen=True)
class SelectionResult:
    selected: List[KbCapability]
    audit: SelectionAudit


class SemanticDecider(Protocol):
    def decide(self, param: ParamSemantic, candidates: List[KbCapability]) -> Dict[str, Any]:
        ...


FREQ_UNITS = re.compile(r"\b(?:hz|khz|mhz|ghz)\b", re.IGNORECASE)
TIME_UNITS = re.compile(r"\b(?:s|ms|us|ns|ps)\b", re.IGNORECASE)
VOLT_POWER_UNITS = re.compile(r"\b(?:v|mv|uv|dbm|db|vpp|vrms)\b", re.IGNORECASE)

REFERENCE_OSCILLATOR_OBJECT_TOKENS = [
    "internal timebase",
    "internal time base",
    "timebase oscillator",
    "time base oscillator",
    "internal crystal",
    "crystal",
    "晶振",
    "内时基",
    "时基振荡器",
    "内部晶振",
    "内晶振",
    "内时基振荡器",
    "internal timebase oscillator",
]

REFERENCE_OSCILLATOR_METRIC_TOKENS = [
    "relative frequency deviation",
    "warm-up",
    "warm up",
    "frequency stability",
    "aging",
    "ageing",
    "reproducibility",
    "相对频率偏差",
    "开机特性",
    "频率稳定度",
    "日老化率",
    "频率复现性",
    "1s频率稳定度",
]


def _contains_any(text: str, tokens: List[str]) -> bool:
    lowered = (text or "").lower()
    return any(token in lowered for token in tokens)


def infer_uncertainty_kind(cert_u: str) -> str:
    text = (cert_u or "").strip().lower()
    if "urel" in text:
        return "UREL"
    if text:
        return "U"
    return "UNKNOWN"


def norm_code(s: str) -> str:
    """规范化代码"""
    s = (s or "").strip()
    m = re.search(r"\b(JJ[GF]|GJB)\s*(\d+)", s, re.IGNORECASE)
    if m:
        return f"{m.group(1).upper()}{m.group(2)}"
    return re.sub(r"\s+", "", s).upper()


def extract_basis_code(criterion: str) -> Optional[str]:
    """提取依据代码"""
    if not criterion:
        return None
    s = str(criterion)
    m = re.search(r"\b(JJ[GF]|GJB)\s*(\d+)(?:\s*-\s*\d{4})?\b", s, re.IGNORECASE)
    if m:
        return f"{m.group(1).upper()} {m.group(2)}"
    return None


def infer_param_semantics(param_name: str, point_text: str, cert_u: str = "") -> ParamSemantic:
    """
    推断参数语义（与原始 semantic_basis_selector.py 完全一致）
    """
    text = f"{param_name} | {point_text} | {cert_u}".lower()
    has_reference = "reference" in text or "标准值" in text or "鏍囧噯鍊?" in text
    has_indicated = "indicated" in text or "指示值" in text or "鎸囩ず鍊?" in text
    has_error = "error" in text or "误差" in text or "璇樊" in text
    has_limit = "limit" in text or "允许误差" in text or "鍏佽璇樊" in text
    has_sensitivity = _contains_any(text, ["sensitivity", "trigger", "灵敏度", "触发", "鐏垫晱搴?", "瑙﹀彂"])

    unit_family = "unknown"
    if FREQ_UNITS.search(text):
        unit_family = "frequency"
    elif TIME_UNITS.search(text):
        unit_family = "time"
    elif VOLT_POWER_UNITS.search(text):
        unit_family = "voltage_power"

    condition_axis = None
    if has_sensitivity:
        if FREQ_UNITS.search(text):
            condition_axis = "frequency_band"
        elif TIME_UNITS.search(text):
            condition_axis = "period_band"

    if _contains_any(text, REFERENCE_OSCILLATOR_OBJECT_TOKENS) and _contains_any(text, REFERENCE_OSCILLATOR_METRIC_TOKENS):
        return ParamSemantic(
            task_intent="reference_check",
            primary_quantity="relative_frequency",
            unit_family="frequency",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(cert_u),
            features={
                "has_reference": has_reference,
                "has_indicated": has_indicated,
                "has_error": has_error,
                "has_limit": has_limit,
                "reference_oscillator_context": True,
            },
        )

    if _contains_any(text, ["relative frequency deviation", "相对频率偏差", "crystal", "晶振", "鏅舵尟"]):
        return ParamSemantic(
            task_intent="reference_check",
            primary_quantity="relative_frequency",
            unit_family="frequency",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(cert_u),
            features={
                "has_reference": has_reference,
                "has_indicated": has_indicated,
                "has_error": has_error,
                "has_limit": has_limit,
            },
        )

    if _contains_any(text, ["phase noise", "相位噪声", "鐩镐綅鍣０"]):
        return ParamSemantic(
            task_intent="noise_check",
            primary_quantity="phase_noise",
            unit_family="voltage_power",
            condition_axis="offset_frequency" if FREQ_UNITS.search(text) else None,
            uncertainty_kind=infer_uncertainty_kind(cert_u),
            features={
                "has_reference": has_reference,
                "has_indicated": has_indicated,
                "has_error": has_error,
                "has_limit": has_limit,
            },
        )

    if _contains_any(text, ["evm", "error vector magnitude", "误差矢量幅度", "璇樊鐭㈤噺骞呭害"]):
        return ParamSemantic(
            task_intent="quality_check",
            primary_quantity="modulation_quality",
            unit_family="voltage_power",
            condition_axis="carrier_frequency" if FREQ_UNITS.search(text) else None,
            uncertainty_kind=infer_uncertainty_kind(cert_u),
            features={
                "has_reference": has_reference,
                "has_indicated": has_indicated,
                "has_error": has_error,
                "has_limit": has_limit,
            },
        )

    if _contains_any(text, ["dynamic range", "动态范围", "鍔ㄦ€佽寖鍥?"]):
        return ParamSemantic(
            task_intent="range_check",
            primary_quantity="dynamic_range",
            unit_family="voltage_power",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(cert_u),
            features={
                "has_reference": has_reference,
                "has_indicated": has_indicated,
                "has_error": has_error,
                "has_limit": has_limit,
            },
        )

    if _contains_any(text, ["power accuracy", "power deviation", "功率准确度", "功率偏差", "鍔熺巼鍑嗙‘搴?", "鍔熺巼鍋忓樊"]):
        return ParamSemantic(
            task_intent="accuracy_check",
            primary_quantity="power",
            unit_family="voltage_power",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(cert_u),
            features={
                "has_reference": has_reference,
                "has_indicated": has_indicated,
                "has_error": has_error,
                "has_limit": has_limit,
            },
        )

    if has_sensitivity:
        return ParamSemantic(
            task_intent="sensitivity_check",
            primary_quantity="input_sensitivity",
            unit_family="voltage_power",
            condition_axis=condition_axis,
            uncertainty_kind=infer_uncertainty_kind(cert_u),
            features={
                "has_reference": has_reference,
                "has_indicated": has_indicated,
                "has_error": has_error,
                "has_limit": has_limit,
            },
        )

    if has_reference and has_indicated and has_error and has_limit and unit_family == "frequency":
        return ParamSemantic(
            task_intent="accuracy_check",
            primary_quantity="frequency",
            unit_family="frequency",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(cert_u),
            features={
                "has_reference": has_reference,
                "has_indicated": has_indicated,
                "has_error": has_error,
                "has_limit": has_limit,
            },
        )

    if has_reference and has_indicated and has_error and has_limit and unit_family == "time":
        return ParamSemantic(
            task_intent="accuracy_check",
            primary_quantity="period",
            unit_family="time",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(cert_u),
            features={
                "has_reference": has_reference,
                "has_indicated": has_indicated,
                "has_error": has_error,
                "has_limit": has_limit,
            },
        )

    has_time_interval = (
        "时间间隔" in text
        or "time interval" in text
        or "电秒表" in text
        or "秒表功能" in text
        or "电秒表功能" in text
    )
    if has_time_interval and unit_family == "time":
        return ParamSemantic(
            task_intent="accuracy_check",
            primary_quantity="period",
            unit_family="time",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(cert_u),
            features={
                "has_reference": has_reference,
                "has_indicated": has_indicated,
                "has_error": has_error,
                "has_limit": has_limit,
            },
        )

    return ParamSemantic(
        task_intent="unknown",
        primary_quantity="unknown",
        unit_family=unit_family,
        condition_axis=condition_axis,
        uncertainty_kind=infer_uncertainty_kind(cert_u),
        features={
            "has_reference": has_reference,
            "has_indicated": has_indicated,
            "has_error": has_error,
            "has_limit": has_limit,
        },
    )


def infer_kb_capability(entry: Dict[str, Any]) -> KbCapability:
    """推断知识库能力"""
    measured = str(entry.get("measured", "")).strip()
    measure_range_text = str(entry.get("measure_range_text", "")).lower()
    u_text = str(entry.get("u_text", "") or entry.get("kb_u", "")).strip()
    measured_lower = measured.lower()
    is_reference_oscillator_metric = _contains_any(measure_range_text, REFERENCE_OSCILLATOR_METRIC_TOKENS)

    if measured_lower in {
        "crystal",
        "crystal frequency",
        "internal crystal output frequency",
        "internal crystal frequency",
        "晶振",
        "晶振频率",
        "内晶振输出频率",
        "内部晶振频率",
    }:
        return KbCapability(
            measured=measured,
            capability_target="reference_oscillator",
            primary_quantity="relative_frequency",
            result_quantity="relative_frequency",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(u_text),
            source=entry,
        )

    if measured_lower in {"frequency", "频率", "棰戠巼"} and is_reference_oscillator_metric:
        return KbCapability(
            measured=measured,
            capability_target="reference_oscillator",
            primary_quantity="relative_frequency",
            result_quantity="relative_frequency",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(u_text),
            source=entry,
        )

    if measured_lower in {"frequency", "频率", "棰戠巼"}:
        return KbCapability(
            measured=measured,
            capability_target="frequency_accuracy",
            primary_quantity="frequency",
            result_quantity="frequency_error_or_value",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(u_text),
            source=entry,
        )

    if measured_lower in {"period", "周期", "鍛ㄦ湡"} or "时间间隔" in measured_lower or "time interval" in measured_lower:
        return KbCapability(
            measured=measured,
            capability_target="period_accuracy",
            primary_quantity="period",
            result_quantity="period_error_or_value",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(u_text),
            source=entry,
        )

    if measured_lower in {"power_range", "功率范围", "鍔熺巼鑼冨洿"}:
        return KbCapability(
            measured=measured,
            capability_target="power_accuracy",
            primary_quantity="power",
            result_quantity="power_value",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(u_text),
            source=entry,
        )

    if measured_lower in {"power_deviation", "功率偏差", "鍔熺巼鍋忓樊"}:
        return KbCapability(
            measured=measured,
            capability_target="power_accuracy",
            primary_quantity="power",
            result_quantity="power_error",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(u_text),
            source=entry,
        )

    if measured_lower in {"phase_noise", "相位噪声", "鐩镐綅鍣０"}:
        return KbCapability(
            measured=measured,
            capability_target="phase_noise",
            primary_quantity="phase_noise",
            result_quantity="phase_noise_level",
            condition_axis="offset_frequency" if FREQ_UNITS.search(measure_range_text) else None,
            uncertainty_kind=infer_uncertainty_kind(u_text),
            source=entry,
        )

    if measured_lower in {"error_vector_magnitude", "误差矢量幅度", "璇樊鐭㈤噺骞呭害", "evm"}:
        return KbCapability(
            measured=measured,
            capability_target="modulation_quality",
            primary_quantity="modulation_quality",
            result_quantity="evm",
            condition_axis="carrier_frequency" if FREQ_UNITS.search(measure_range_text) else None,
            uncertainty_kind=infer_uncertainty_kind(u_text),
            source=entry,
        )

    if measured_lower in {"power_dynamic_range", "功率动态范围", "鍔熺巼鍔ㄦ€佽寖鍥?"}:
        return KbCapability(
            measured=measured,
            capability_target="dynamic_range",
            primary_quantity="dynamic_range",
            result_quantity="dynamic_range",
            condition_axis=None,
            uncertainty_kind=infer_uncertainty_kind(u_text),
            source=entry,
        )

    if measured_lower in {
        "frequency_measurement_range_and_input_sensitivity",
        "频率测量范围及输入灵敏度",
        "棰戠巼娴嬮噺鑼冨洿鍙婅緭鍏ョ伒鏁忓害",
    }:
        return KbCapability(
            measured=measured,
            capability_target="input_sensitivity",
            primary_quantity="input_sensitivity",
            result_quantity="input_threshold",
            condition_axis="frequency_band",
            uncertainty_kind=infer_uncertainty_kind(u_text),
            source=entry,
        )

    if measured_lower in {
        "period_measurement_range_and_input_sensitivity",
        "周期测量范围及输入灵敏度",
        "鍛ㄦ湡娴嬮噺鑼冨洿鍙婅緭鍏ョ伒鏁忓害",
    }:
        return KbCapability(
            measured=measured,
            capability_target="input_sensitivity",
            primary_quantity="input_sensitivity",
            result_quantity="input_threshold",
            condition_axis="period_band",
            uncertainty_kind=infer_uncertainty_kind(u_text),
            source=entry,
        )

    return KbCapability(
        measured=measured,
        capability_target="unknown",
        primary_quantity="unknown",
        result_quantity="unknown",
        condition_axis=None,
        uncertainty_kind=infer_uncertainty_kind(u_text),
        source=entry,
    )


def structured_prefilter(param: ParamSemantic, kb_entries: List[Dict[str, Any]]) -> List[KbCapability]:
    """结构化预过滤"""
    wanted_targets = {
        ("reference_check", "relative_frequency"): {"reference_oscillator"},
        ("sensitivity_check", "input_sensitivity"): {"input_sensitivity"},
        ("accuracy_check", "frequency"): {"frequency_accuracy"},
        ("accuracy_check", "period"): {"period_accuracy"},
        ("accuracy_check", "power"): {"power_accuracy"},
        ("noise_check", "phase_noise"): {"phase_noise"},
        ("quality_check", "modulation_quality"): {"modulation_quality"},
        ("range_check", "dynamic_range"): {"dynamic_range"},
    }.get((param.task_intent, param.primary_quantity), set())

    candidates: List[KbCapability] = []
    for entry in kb_entries:
        cap = infer_kb_capability(entry)
        if cap.capability_target not in wanted_targets:
            continue
        if param.condition_axis and cap.condition_axis and param.condition_axis != cap.condition_axis:
            continue
        candidates.append(cap)
    return candidates


class FirstCandidateDecider:
    """第一个候选者决定器"""
    def decide(self, param: ParamSemantic, candidates: List[KbCapability]) -> Dict[str, Any]:
        if not candidates:
            return {"selected_measured": [], "rationale": "No compatible candidates after structured prefilter."}
        return {
            "selected_measured": [candidates[0].measured],
            "rationale": "Selected the first compatible candidate after structured prefilter.",
        }


def select_basis_with_audit(
    param_name: str,
    point_text: str,
    cert_u: str,
    kb_entries: List[Dict[str, Any]],
    decider: SemanticDecider,
) -> SelectionResult:
    """
    根据语义分析选择最佳校准依据（与原始 semantic_basis_selector.py 完全一致）
    """
    param = infer_param_semantics(param_name, point_text, cert_u)
    prefiltered = structured_prefilter(param, kb_entries)
    decision = decider.decide(param, prefiltered)
    selected_measured = list(decision.get("selected_measured", []))

    selected = [cap for cap in prefiltered if cap.measured in selected_measured]
    rejected = [cap.measured for cap in prefiltered if cap.measured not in selected_measured]

    audit = SelectionAudit(
        task_goal=f"{param.task_intent}:{param.primary_quantity}",
        primary_quantity=param.primary_quantity,
        unit_family=param.unit_family,
        condition_axis=param.condition_axis,
        uncertainty_kind=param.uncertainty_kind,
        prefiltered_candidates=[cap.measured for cap in prefiltered],
        selected_measured=selected_measured,
        rejected_measured=rejected,
        rationale=str(decision.get("rationale", "")),
    )
    return SelectionResult(selected=selected, audit=audit)


def semantic_filter_basis_entries(
    basis_entries: List[Dict],
    param_semantics: ParamSemantic,
    criterion_list: List[str],
    top_k: int = 5,
) -> List[Dict]:
    """
    根据语义分析过滤基础依据条目
    """
    if not basis_entries:
        return []

    # 第一阶段：精确匹配
    exact_matches = []
    exact_code_matches = []

    for entry in basis_entries:
        entry_code = extract_basis_code(entry.get("依据编号", entry.get("校准依据", "")))
        entry_name = entry.get("依据名称", entry.get("FILE_NAME", ""))

        # 精确匹配
        for criterion in criterion_list:
            criterion_code = extract_basis_code(criterion)
            if entry_code and criterion_code and norm_code(entry_code) == norm_code(criterion_code):
                exact_code_matches.append(entry)
                continue

            if str(entry_name).lower() in str(criterion).lower():
                exact_matches.append(entry)
                continue

    if exact_code_matches:
        return exact_code_matches[:top_k]

    if exact_matches:
        return exact_matches[:top_k]

    # 第二阶段：语义匹配
    candidate_scores = []

    for entry in basis_entries:
        score = 0.0
        entry_category = entry.get("category", "unknown")

        # 语义权重
        if hasattr(param_semantics, "unit_family") and param_semantics.unit_family == entry_category:
            score += 0.5

        entry_name = entry.get("依据名称", entry.get("FILE_NAME", "")).lower()
        if "电压" in entry_name and param_semantics.unit_family == "voltage_power":
            score += 0.2
        if "电流" in entry_name and param_semantics.unit_family == "voltage_power":
            score += 0.2
        if "频率" in entry_name and param_semantics.unit_family == "frequency":
            score += 0.2
        if "功率" in entry_name and param_semantics.unit_family == "voltage_power":
            score += 0.2

        candidate_scores.append((score, entry))

    candidate_scores.sort(key=lambda x: x[0], reverse=True)
    return [entry for score, entry in candidate_scores[:top_k]]
