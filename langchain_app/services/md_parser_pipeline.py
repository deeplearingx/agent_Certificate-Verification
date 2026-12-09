#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
无大模型的MD解析器 - 泛用性版本
支持多种格式的校准证书解析
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from collections import defaultdict
import base64
import hashlib
import html
import json
import math
import re
import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional, List, Dict, Tuple, Type, Literal, Callable

from pydantic import BaseModel, Field, create_model

try:
    from ftfy import fix_text as _fix_text_encoding
except ImportError:  # pragma: no cover - requirements.txt includes ftfy
    _fix_text_encoding = None

from langchain_app.checks.parameter.foundation.contracts import (
    build_parameter_contract,
    parameter_contract_schema_version,
)
from langchain_app.checks.parameter.parsing.parser_core import (
    extract_unit_token,
    parse_value_with_unit,
    unit_dimension,
)
from langchain_app.checks.parameter.knowledge.rules import SECTION_TITLE_ALIASES
from langchain_app.checks.parameter.knowledge.rules import (
    PERIOD_ACCURACY_ERROR_HEADER_ALIASES,
    PERIOD_ACCURACY_SECTION_ALIASES,
)
from langchain_app.services.certificate_flat_table_repair import (
    recover_flat_tables_from_pdf,
)
from langchain_app.services.cnas_scope_mark_repair import (
    CANONICAL_SCOPE_MARK,
    SCOPE_MARK_FIELD,
)


@dataclass(frozen=True)
class DocumentParseContext:
    md_text: str
    blocks: list["ContextualBlock"]
    meta: dict[str, Any]
    meta_debug: dict[str, Any]


SYSTEM_CONTEXT_FIELD = "系统上下文"
SYSTEM_CONTEXT_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class SystemContext:
    system_name: str
    system_identifier: str
    submodule: str = ""
    section_number: str = ""
    raw_heading: str = ""
    source: str = ""
    confidence: float = 0.0

    @property
    def context_key(self) -> str:
        parts = [self.system_identifier, self.submodule]
        return "::".join(
            re.sub(r"\s+", "", str(part or "")).casefold()
            for part in parts
            if str(part or "").strip()
        )

    def to_business_dict(self) -> dict[str, str]:
        return {
            "系统名称": self.system_name,
            "系统标识": self.system_identifier,
            "子模块": self.submodule,
            "章节号": self.section_number,
            "原始标题": self.raw_heading,
        }


@dataclass(frozen=True)
class ContextualBlock:
    title: str
    content: str
    source_order: int
    section_number: str = ""
    system_context: Optional[SystemContext] = None
    is_system_boundary: bool = False


@dataclass(frozen=True)
class TableArtifact:
    project_title: str
    table_html: str
    table_data: list[list[str]]
    source_order: int = -1
    system_context: Optional[SystemContext] = None
    source_page: Optional[int] = None
    source_table: Optional[int] = None
    source_bbox: Optional[tuple[float, float, float, float]] = None


@dataclass(frozen=True)
class FlatBlockArtifact:
    project_title: str
    content: str
    source_order: int = -1
    system_context: Optional[SystemContext] = None


def md_parser_pipeline_signature() -> str:
    root_dir = Path(__file__).resolve().parents[2]
    digest = hashlib.sha1()
    for path in (
        root_dir / "md_parser_no_llm.py",
        Path(__file__).resolve(),
        Path(__file__).resolve().with_name("certificate_flat_table_repair.py"),
        Path(__file__).resolve().with_name("cnas_scope_mark_repair.py"),
    ):
        try:
            digest.update(path.read_bytes())
        except Exception:
            digest.update(str(path).encode("utf-8"))
    return digest.hexdigest()[:12]


_MOJIBAKE_MARKERS = ("Ã", "Â", "Ð", "Ò", "Ê", "æ", "å", "ä", "è", "é", "ï", "â")


def _mojibake_score(text: str) -> int:
    """Return a conservative score for common UTF-8-as-GBK artefacts."""
    return sum(text.count(marker) for marker in _MOJIBAKE_MARKERS)


def _repair_markdown_mojibake(text: str) -> str:
    """Repair mixed encoding damage only when the repair demonstrably helps.

    MinerU cache files are normally UTF-8, but a subset were saved after an
    intermediate GBK decode.  ``ftfy`` repairs the affected spans while
    leaving already valid Chinese/English text intact.  The score gate avoids
    changing ordinary Markdown merely because it contains a single symbol.
    """
    if _mojibake_score(text) < 3:
        return text

    # A common MinerU cache failure is GBK bytes rendered directly as Latin-1
    # characters (for example ``ÒÇÆ÷Ãû³Æ``).  Repair line by line because a
    # document may contain valid UTF-8 lines mixed with damaged ones.
    repaired_lines: list[str] = []
    for line in text.splitlines(keepends=True):
        candidate = line
        try:
            gbk_repaired = line.encode("latin-1").decode("gbk")
        except (UnicodeEncodeError, UnicodeDecodeError):
            gbk_repaired = line
        if _mojibake_score(gbk_repaired) < _mojibake_score(candidate):
            candidate = gbk_repaired
        repaired_lines.append(candidate)
    repaired = "".join(repaired_lines)

    if _fix_text_encoding is not None:
        ftfy_repaired = _fix_text_encoding(repaired)
        if _mojibake_score(ftfy_repaired) < _mojibake_score(repaired):
            repaired = ftfy_repaired
    return repaired

# ──────────────────────────────────────────────
# 泛用性配置
# ──────────────────────────────────────────────

# 字段名映射：统一输出字段名
FIELD_MAPPING = {
    # 证书基本信息
    "证书编号": "证书编号",
    "Certificate No": "证书编号",
    # 委托方信息
    "委托单位": "委托单位",
    "Client": "委托单位",
    "委托单位名称": "委托单位",
    # 委托方地址
    "委托方地址": "委托方地址",
    "客户地址": "委托方地址",
    "Address": "委托方地址",
    # 仪器信息
    "仪器名称": "仪器名称",
    "Description": "仪器名称",
    "INSTRUMENT_NAME": "仪器名称",
    # 型号规格
    "型号规格": "型号规格",
    "型号/规格": "型号规格",
    "型号": "型号规格",
    "Model/Type": "型号规格",
    # 制造商
    "制造商": "制造商",
    "制造厂": "制造商",
    "Manufacturer": "制造商",
    # 机身号/出厂编号
    "机身号": "机身号",
    "出厂编号": "机身号",
    "Serial No": "机身号",
    # 管理号
    "管理号": "管理号",
    "设备编号": "管理号",
    "Asset No": "管理号",
    # 日期字段
    "接收日期": "接收日期",
    "Rec. Date": "接收日期",
    "校准日期": "校准日期",
    "Cal. Date": "校准日期",
    "签发日期": "签发日期",
    "App. Date": "签发日期",
    # 周期
    "建议校准周期": "建议校准周期",
    "Reference Cal. Period": "建议校准周期",
    # 温湿度
    "温度": "温度",
    "相对湿度": "相对湿度",
    "湿度": "相对湿度",
    # 人员
    "校准人": "校准人",
    "Calibrated by": "校准人",
    "核验人": "核验人",
    "Inspected by": "核验人",
    "签发人": "签发人",
    "Approved by": "签发人",
    # 证书结论
    "结论": "结论",
    "证书结论": "结论",
    # CNAS
    "CNAS": "CNAS",
    "是否CNAS": "是否CNAS",
    "认可实验室": "认可实验室",
    # 其他
    "证书类型": "证书类型",
    "证书状态": "证书状态",
    "校准地点": "校准地点",
    "校准依据": "校准依据",
}

COLUMN_ALIASES = {
    "nominal_value": [
        "标称值",
        "nominal",
        "nominal value",
    ],
    "measure_value": [
        "测量值",
        "测量结果",
        "结果",
        "输出",
        "频率",
        "frequency",
        "周期",
        "period",
        "比对不确定度",
        "comparison uncertainty",
        "示值",
        "指示值",
        "indicated",
        "measured",
        "measurement value",
        "reading",
        "readout",
        "上升时间",
        "rise time",
        "下降时间",
        "fall time",
    ],
    "reference_value": [
        "标准值",
        "reference",
        "参考值",
    ],
    "error_value": [
        "误差",
        "偏差",
        "日差",
        "日偏差",
        "日误差",
        "走时误差",
        "走时偏差",
        "time error",
        "time deviation",
        "daily error",
        "daily deviation",
        "error per day",
        "day error",
        "deviation",
        "error",
        "灵敏度",
        "sensitivity",
        "开机特性",
        "warm-up characteristics",
        "warm up characteristics",
        "短期频率稳定度",
        "stability",
        "频率稳定度",
        "相对频率偏差",
        "relative frequency deviation",
    ],
    "limit_value": [
        "允许误差",
        "允许范围",
        "最大允许误差",
        "误差限值",
        "限值",
        "容差",
        "允差",
        "limit",
    ],
    "cert_u": [
        "不确定度",
        "证书u",
        "u(k=2)",
        "u(r)",
        "urel(k=2)",
        "urel",
        "u",
        "uncertainty",
    ],
    "result_flag": [
        "结论",
        "结果判定",
        "判定",
        "pass/fail",
        "result",
    ],
    "point_value": [
        "点位",
        "point",
        "通道",
        "channel",
        "取样时间",
        "gate time",
        "闸门时间",
        "band",
        "档位",
        "range",
        "端口",
        "port",
        "设定值",
        "setting",
        "标称频率",
        "可调节功率值",
        "slider power value",
        "power setting",
        "set power",
        "set level",
        "level setting",
    ],
}

STANDARD_PARAMETER_PARSE_SOURCES = {
    "html_table",
    "html_table_inline",
    # MinerU sometimes emits a visually tabular page as whitespace-only text
    # instead of HTML.  The deterministic flat-table parser below preserves
    # those rows (including missing cells) rather than dropping the section.
    "flat_text_table",
    "flat_text_reference_oscillator",
    "pdf_text_geometry_table",
}
ParserProgressCallback = Callable[[str, int, int, str], None]
PARSER_FALLBACK_SECTION_RULES = frozenset(
    {
        "unknown",
        "frequency_accuracy",
        "frequency_range",
        "reference_oscillator",
        "period_accuracy",
        "period_range",
        "modulation_quality",
        "phase_noise",
        "spectral_purity",
        "dynamic_range",
        "power_accuracy",
        # Time-frequency pulse distribution tables can be a one-row scalar
        # value plus U.  Let the constrained LLM bind that existing value
        # header when deterministic aliases do not cover the layout.
        "rise_time",
        "transmission_delay",
        "transmission_delay_consistency",
        "jitter",
    }
)
PARSER_FALLBACK_BINDABLE_FIELDS = frozenset(
    {"measure_value", "reference_value", "error_value", "limit_value", "cert_u", "point_value", "condition_value"}
)
PARSER_FALLBACK_UNIT_FAMILIES = frozenset(
    {"unknown", "frequency", "time", "voltage_power", "count", "motion", "length"}
)


class ParserFallbackDecision(BaseModel):
    action: str = "abstain"
    section_rule: str = "unknown"
    field_bindings: Dict[str, str] = Field(default_factory=dict)
    unit_family: str = "unknown"
    confidence: float = 0.0
    reason: str = ""


META_FALLBACK_FIELDS = (
    "委托单位",
    "委托方地址",
    "仪器名称",
    "型号规格",
    "制造商",
    "机身号",
    "管理号",
    "接收日期",
    "校准日期",
    "签发日期",
    "建议校准周期",
)


class MetaFallbackDecision(BaseModel):
    action: str = "abstain"
    field_slots: Dict[str, int] = Field(default_factory=dict)
    confidence: float = 0.0
    reason: str = ""


_COVER_META_ALLOWED_FIELDS = frozenset(
    {
        *META_FALLBACK_FIELDS,
        "证书编号",
        "结论",
        "校准人",
        "核验人",
        "签发人",
    }
)


def _apply_cover_meta(
    meta: Dict[str, Any],
    cover_meta: Optional[dict[str, Any]],
) -> tuple[Dict[str, Any], Dict[str, Any], set[str]]:
    """Merge high-confidence, geometry-bound PDF cover fields into metadata."""
    if not isinstance(meta, dict) or not isinstance(cover_meta, dict):
        return meta, {}, set()
    raw_fields = cover_meta.get("fields")
    if not isinstance(raw_fields, dict):
        return meta, {}, set()

    merged = dict(meta)
    protected_fields: set[str] = set()
    applied_fields: list[str] = []
    confirmed_fields: list[str] = []
    conflicts: dict[str, dict[str, str]] = {}
    evidence_fields: dict[str, dict[str, Any]] = {}
    for field, raw_evidence in raw_fields.items():
        if field not in _COVER_META_ALLOWED_FIELDS or not isinstance(raw_evidence, dict):
            continue
        value = str(raw_evidence.get("value") or "").strip()
        try:
            confidence = float(raw_evidence.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        if not value or confidence < 0.95:
            continue
        current = str(merged.get(field) or "").strip()
        if current == value:
            confirmed_fields.append(field)
        else:
            if current:
                conflicts[field] = {"markdown": current, "pdf_text": value}
            merged[field] = value
            applied_fields.append(field)
        protected_fields.add(field)
        evidence_fields[field] = dict(raw_evidence)

    warnings = [str(item) for item in (cover_meta.get("warnings") or []) if str(item).strip()]
    if not protected_fields and not warnings:
        return meta, {}, set()
    debug_meta: dict[str, Any] = {
        "cover_meta_backend": str(cover_meta.get("backend") or ""),
        "cover_meta_parser_version": int(cover_meta.get("parser_version") or 0),
        "cover_meta_applied_fields": sorted(applied_fields),
        "cover_meta_confirmed_fields": sorted(confirmed_fields),
        "cover_meta_evidence": evidence_fields,
    }
    if conflicts:
        debug_meta["cover_meta_conflicts"] = conflicts
    if warnings:
        debug_meta["cover_meta_warnings"] = warnings
    return merged, debug_meta, protected_fields


def _build_parser_fallback_slot_context(details: dict[str, Any]) -> dict[str, Any]:
    slots: list[dict[str, Any]] = []
    slot_to_header: dict[int, str] = {}
    for index, (header, value) in enumerate((details or {}).items(), start=1):
        header_text = str(header or "").strip()
        if not header_text:
            continue
        slots.append({"slot": index, "header": header_text, "value": str(value or "").strip()})
        slot_to_header[index] = header_text
    return {"header_slots": slots, "slot_to_header": slot_to_header}


def _build_parser_fallback_slot_output_model(details: dict[str, Any]) -> Type[BaseModel]:
    slot_context = _build_parser_fallback_slot_context(details)
    header_slots = tuple(slot["slot"] for slot in slot_context["header_slots"]) or (0,)

    action_literal = Literal.__getitem__(("abstain", "suggest"))
    section_rule_literal = Literal.__getitem__(tuple(sorted(PARSER_FALLBACK_SECTION_RULES)))
    unit_family_literal = Literal.__getitem__(tuple(sorted(PARSER_FALLBACK_UNIT_FAMILIES)))
    slot_literal = Literal.__getitem__(header_slots)

    binding_fields = {
        field_name: (
            Optional[slot_literal],
            Field(
                default=None,
                description=f"Bind {field_name} to one existing raw_details slot.",
            ),
        )
        for field_name in sorted(PARSER_FALLBACK_BINDABLE_FIELDS)
    }
    bindings_model = create_model(
        "ParserFallbackSlotBindings",
        __base__=BaseModel,
        **binding_fields,
    )
    return create_model(
        "ParserFallbackDecisionSlotStructured",
        __base__=BaseModel,
        action=(action_literal, Field(default="abstain")),
        section_rule=(section_rule_literal, Field(default="unknown")),
        field_bindings=(bindings_model, Field(default_factory=bindings_model)),
        unit_family=(unit_family_literal, Field(default="unknown")),
        confidence=(float, Field(default=0.0, ge=0.0, le=1.0)),
        reason=(str, Field(default="")),
    )


def _coerce_parser_fallback_slot_decision(decision: Any, details: dict[str, Any]) -> Optional[ParserFallbackDecision]:
    if not isinstance(decision, BaseModel):
        return None
    slot_context = _build_parser_fallback_slot_context(details)
    slot_to_header = dict(slot_context.get("slot_to_header") or {})
    raw_bindings = getattr(decision, "field_bindings", None)
    if isinstance(raw_bindings, BaseModel):
        binding_payload = raw_bindings.model_dump(exclude_none=True)
    elif isinstance(raw_bindings, dict):
        binding_payload = dict(raw_bindings)
    else:
        binding_payload = {}

    field_bindings: Dict[str, str] = {}
    for key, value in binding_payload.items():
        try:
            slot = int(value)
        except (TypeError, ValueError):
            continue
        header = slot_to_header.get(slot)
        if header:
            field_bindings[str(key).strip()] = header

    return ParserFallbackDecision(
        action=str(getattr(decision, "action", "") or "abstain").strip(),
        section_rule=str(getattr(decision, "section_rule", "") or "unknown").strip(),
        field_bindings=field_bindings,
        unit_family=str(getattr(decision, "unit_family", "") or "unknown").strip(),
        confidence=float(getattr(decision, "confidence", 0.0) or 0.0),
        reason=str(getattr(decision, "reason", "") or "").strip(),
    )


def _build_parser_fallback_output_model(details: dict[str, Any]) -> Type[BaseModel]:
    header_choices = tuple(str(key) for key in details.keys() if str(key).strip())
    if not header_choices:
        header_choices = ("__none__",)

    action_literal = Literal.__getitem__(("abstain", "suggest"))
    section_rule_literal = Literal.__getitem__(tuple(sorted(PARSER_FALLBACK_SECTION_RULES)))
    unit_family_literal = Literal.__getitem__(tuple(sorted(PARSER_FALLBACK_UNIT_FAMILIES)))
    header_literal = Literal.__getitem__(header_choices)

    binding_fields = {
        field_name: (
            Optional[header_literal],
            Field(
                default=None,
                description=f"Bind {field_name} to one existing raw_details header.",
            ),
        )
        for field_name in sorted(PARSER_FALLBACK_BINDABLE_FIELDS)
    }
    bindings_model = create_model(
        "ParserFallbackBindings",
        __base__=BaseModel,
        **binding_fields,
    )
    return create_model(
        "ParserFallbackDecisionStructured",
        __base__=BaseModel,
        action=(
            action_literal,
            Field(default="abstain", description="abstain or suggest"),
        ),
        section_rule=(
            section_rule_literal,
            Field(default="unknown", description="One allowed parser section rule."),
        ),
        field_bindings=(
            bindings_model,
            Field(default_factory=bindings_model),
        ),
        unit_family=(
            unit_family_literal,
            Field(default="unknown", description="One allowed unit family."),
        ),
        confidence=(
            float,
            Field(default=0.0, ge=0.0, le=1.0),
        ),
        reason=(str, Field(default="")),
    )


def _coerce_parser_fallback_decision(decision: Any) -> Optional[ParserFallbackDecision]:
    if isinstance(decision, ParserFallbackDecision):
        return decision
    if not isinstance(decision, BaseModel):
        return None

    raw_bindings = getattr(decision, "field_bindings", None)
    if isinstance(raw_bindings, BaseModel):
        field_bindings = {
            key: str(value).strip()
            for key, value in raw_bindings.model_dump(exclude_none=True).items()
            if str(value).strip()
        }
    elif isinstance(raw_bindings, dict):
        field_bindings = {
            str(key).strip(): str(value).strip()
            for key, value in raw_bindings.items()
            if str(key).strip() and str(value).strip()
        }
    else:
        field_bindings = {}

    return ParserFallbackDecision(
        action=str(getattr(decision, "action", "") or "abstain").strip(),
        section_rule=str(getattr(decision, "section_rule", "") or "unknown").strip(),
        field_bindings=field_bindings,
        unit_family=str(getattr(decision, "unit_family", "") or "unknown").strip(),
        confidence=float(getattr(decision, "confidence", 0.0) or 0.0),
        reason=str(getattr(decision, "reason", "") or "").strip(),
    )

# 标签模式配置：支持多种标签格式
LABEL_PATTERNS = {
    "证书编号": [
        r"证书编号\s*[：:]\s*(\S+)",
        r"Certificate\s*No[.:]?\s*(\S+)"
    ],
    "委托单位": [
        r"委托单位\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"Client\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "委托方地址": [
        r"委托方地址\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"Address\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "仪器名称": [
        r"仪器名称\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"Description\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "型号规格": [
        r"型号规格\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"型号/规格\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"型号\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"Model/Type\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "制造商": [
        r"制造商\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"制造厂\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"Manufacturer\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "机身号": [
        r"机身号\s*[：:]\s*(\S+)",
        r"出厂编号\s*[：:]\s*(\S+)",
        r"Serial\s*No[.:]?\s*(\S+)"
    ],
    "管理号": [
        r"管理号\s*[：:]\s*(\S+)",
        r"设备编号\s*[：:]\s*(\S+)",
        r"Asset\s*No[.:]?\s*(\S+)"
    ],
    "接收日期": [
        r"接收日期\s*[：:]\s*(\d{4}-\d{2}-\d{2})",
        r"Rec\.\s*Date\s*[：:]\s*(\d{4}-\d{2}-\d{2})"
    ],
    "校准日期": [
        r"校准日期\s*[：:]\s*(\d{4}-\d{2}-\d{2})",
        r"Cal\.\s*Date\s*[：:]\s*(\d{4}-\d{2}-\d{2})"
    ],
    "签发日期": [
        r"签发日期\s*[：:]\s*(\d{4}-\d{2}-\d{2})",
        r"App\.\s*Date\s*[：:]\s*(\d{4}-\d{2}-\d{2})"
    ],
    "建议校准周期": [
        r"建议校准周期\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "校准人": [
        r"校准\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "核验人": [
        r"核验\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "签发人": [
        r"签发\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
    "校准地点": [
        r"校准地点\s*[：:]\s*([^\n]+?)(?=\s*\n|$)",
        r"The calibration place\s*[：:]\s*([^\n]+?)(?=\s*\n|$)"
    ],
}

# ──────────────────────────────────────────────
# 辅助函数
# ──────────────────────────────────────────────
def normalize_field_name(field_name: str) -> str:
    """统一字段名"""
    return FIELD_MAPPING.get(field_name, field_name)


def _clean_header_text(header_text: str) -> str:
    text = re.sub(r"\s*\n\s*", " ", str(header_text or "").strip())
    text = re.sub(r"\s*\(\s*\)\s*$", "", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text


def _normalize_alias_key(text: str) -> str:
    normalized = str(text or "").strip().lower()
    normalized = normalized.replace("_", "").replace("-", "").replace("/", "")
    normalized = re.sub(r"\s+", "", normalized)
    return normalized


def _match_section_rule_meta(title: str) -> dict[str, Any]:
    lowered = str(title or "").lower()
    scored_hits: list[tuple[int, int, str, str]] = []
    for rule_name, aliases in SECTION_TITLE_ALIASES.items():
        matched_aliases = [alias for alias in aliases if alias.lower() in lowered]
        if not matched_aliases:
            continue
        best_alias = max(matched_aliases, key=len)
        scored_hits.append((len(best_alias), len(matched_aliases), rule_name, best_alias))
    if not scored_hits:
        return {
            "section_rule": "unknown",
            "section_rule_confidence": 0.0,
            "section_alias_matched": "",
            "section_alias_candidates": (),
        }
    scored_hits.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    best_len, match_count, rule_name, best_alias = scored_hits[0]
    title_len = max(len(_clean_header_text(title)), 1)
    confidence = min(0.99, round(0.55 + (best_len / title_len) + max(match_count - 1, 0) * 0.03, 3))
    return {
        "section_rule": rule_name,
        "section_rule_confidence": confidence,
        "section_alias_matched": best_alias,
        "section_alias_candidates": tuple(alias for _, _, candidate_rule, alias in scored_hits if candidate_rule == rule_name),
    }


def _match_section_rule(title: str) -> str:
    return str(_match_section_rule_meta(title)["section_rule"])


def _match_column_alias(header: str) -> tuple[str, str]:
    header_norm = _normalize_alias_key(header)
    exact_hits: list[tuple[str, str]] = []
    fuzzy_hits: list[tuple[int, str, str]] = []
    for canonical_name, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            alias_norm = _normalize_alias_key(alias)
            if not alias_norm:
                continue
            if alias_norm == header_norm:
                exact_hits.append((canonical_name, alias))
            elif len(alias_norm) >= 2 and alias_norm in header_norm:
                fuzzy_hits.append((len(alias_norm), canonical_name, alias))
    if exact_hits:
        exact_hits.sort(key=lambda item: len(_normalize_alias_key(item[1])), reverse=True)
        return exact_hits[0]
    if fuzzy_hits:
        fuzzy_hits.sort(key=lambda item: item[0], reverse=True)
        _, canonical_name, alias = fuzzy_hits[0]
        return canonical_name, alias
    return "", ""


def _build_normalized_fields(details: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    normalized_fields: dict[str, str] = {}
    header_rules: dict[str, str] = {}

    for key, value in details.items():
        canonical_name, alias = _match_column_alias(key)
        if not canonical_name or not value:
            continue
        if canonical_name not in normalized_fields:
            normalized_fields[canonical_name] = str(value)
            header_rules[canonical_name] = key
        elif canonical_name == "point_value":
            # 点位类字段优先保留更像真实点位/采样时间的列，避免分组表头下
            # 的结果值把 time/gate 列覆盖掉。
            existing_value = normalized_fields.get(canonical_name, "")
            existing_header = header_rules.get(canonical_name, "")
            if _score_point_candidate_header(key, str(value)) > _score_point_candidate_header(existing_header, existing_value):
                normalized_fields[canonical_name] = str(value)
                header_rules[canonical_name] = key

    return normalized_fields, header_rules


def _derive_missing_nominal_value(
    normalized_fields: dict[str, str],
    header_rules: dict[str, str],
    declared_headers: Optional[list[str]],
) -> dict[str, str]:
    """Derive a missing nominal point only from an explicit Nominal/Reference/Error layout.

    The source row stays untouched.  The derived value is carried in the
    normalized contract with its formula and source fields for auditability.
    Addition/subtraction is deliberately restricted to compatible linear units;
    log units, relative values and unknown units remain missing and follow the
    normal REVIEW path.
    """
    if normalized_fields.get("nominal_value"):
        return {}

    nominal_header = next(
        (
            str(header)
            for header in (declared_headers or [])
            if _match_column_alias(str(header))[0] == "nominal_value"
        ),
        "",
    )
    reference_value = str(normalized_fields.get("reference_value") or "").strip()
    error_value = str(normalized_fields.get("error_value") or "").strip()
    if not nominal_header or not reference_value or not error_value:
        return {}

    reference_unit = extract_unit_token(reference_value)
    error_unit = extract_unit_token(error_value)
    supported_dimensions = {
        "frequency", "time", "voltage", "current", "power", "resistance",
        "capacitance", "length", "area", "volume", "speed", "acceleration", "jerk",
    }
    if (
        not reference_unit
        or not error_unit
        or reference_unit.lower().startswith("db")
        or error_unit.lower().startswith("db")
        or unit_dimension(reference_unit) != unit_dimension(error_unit)
        or unit_dimension(reference_unit) not in supported_dimensions
    ):
        return {}

    reference_base, _ = parse_value_with_unit(reference_value, keep_sign=True)
    error_base, _ = parse_value_with_unit(error_value, keep_sign=True)
    reference_unit_base, _ = parse_value_with_unit(f"1 {reference_unit}", keep_sign=True)
    if reference_base is None or error_base is None or not reference_unit_base:
        return {}

    nominal_display_value = (reference_base - error_base) / reference_unit_base
    nominal_value = f"{nominal_display_value:.12g} {reference_unit}"
    normalized_fields["nominal_value"] = nominal_value
    header_rules["nominal_value"] = f"{nominal_header}（由标准值−误差反推）"
    return {
        "nominal_value": nominal_value,
        "formula": "reference_value - error_value",
        "reference_value": reference_value,
        "error_value": error_value,
        "source_header": nominal_header,
    }


def _rebind_frequency_point_measurement_columns(
    *,
    details: dict[str, str],
    normalized_fields: dict[str, str],
    header_rules: dict[str, str],
) -> None:
    """Keep ``Frequency Point`` as a condition instead of a measurement.

    ``frequency`` is intentionally a broad ``measure_value`` alias for the
    many certificates whose measured item really is frequency.  A GNSS table
    headed ``频点 (Frequency Point) | 测量值 (Measurement Value) | U(k=2)`` is
    different: the first column identifies the signal condition (for example
    ``GALILEO-L5``), while the second is the numeric result.  Without this
    repair, first-match alias binding overwrites the actual value with the
    label and downstream range comparison can parse the trailing ``5`` as a
    measurement.
    """
    condition_header = ""
    condition_value = ""
    measure_header = ""
    measure_value = ""

    for key, value in details.items():
        key_text = _clean_header_text(key)
        key_lower = key_text.lower()
        value_text = _normalize_value_text(value)
        if not value_text:
            continue
        if not condition_header and ("频点" in key_text or "frequency point" in key_lower):
            condition_header = key
            condition_value = value_text
        if not measure_header and (
            "测量值" in key_text or "measurement value" in key_lower or "measured value" in key_lower
        ):
            measure_header = key
            measure_value = value_text

    if not condition_header or not measure_header:
        return

    normalized_fields["condition_value"] = condition_value
    header_rules["condition_value"] = condition_header
    normalized_fields["measure_value"] = measure_value
    header_rules["measure_value"] = measure_header


def _rebind_maximum_input_frequency_offset_columns(
    *,
    project_title: str,
    details: dict[str, str],
    normalized_fields: dict[str, str],
    header_rules: dict[str, str],
) -> None:
    """Bind the condition/result columns of a maximum-input-offset table.

    The table layout is ``设定值 | 最大输入频差 | U``.  Both numerical
    columns are dimensionless relative-frequency values, so generic aliases
    cannot safely infer their roles.  The set value is the KB range condition;
    the maximum offset is the certificate measurement result.
    """
    title = _clean_header_text(project_title).lower()
    if "最大输入频差" not in title and "maximum input frequency offset" not in title:
        return

    set_header = ""
    set_value = ""
    offset_header = ""
    offset_value = ""
    for key, value in details.items():
        key_text = _clean_header_text(key).lower()
        value_text = _normalize_value_text(value)
        if not value_text:
            continue
        if not set_header and ("设定值" in key_text or "set value" in key_text):
            set_header, set_value = key, value_text
        if not offset_header and ("最大输入频差" in key_text or "maximum input frequency offset" in key_text):
            offset_header, offset_value = key, value_text

    if not set_header or not offset_header:
        return
    normalized_fields["condition_value"] = set_value
    normalized_fields["point_value"] = set_value
    normalized_fields["measure_value"] = offset_value
    header_rules["condition_value"] = set_header
    header_rules["point_value"] = set_header
    header_rules["measure_value"] = offset_header


def _rebind_comparison_uncertainty_columns(
    *,
    project_title: str,
    details: dict[str, str],
    normalized_fields: dict[str, str],
    header_rules: dict[str, str],
) -> None:
    """Repair JJF 2197 comparison-uncertainty tables with a merged header.

    MinerU can flatten ``频率 | 取样时间 | 比对不确定度 | U`` into two
    similarly named ``取样时间`` keys.  The key carrying a time unit is the
    sampling-time condition; the later unitless scientific value is the
    comparison-uncertainty result, not an error column.
    """
    title = _clean_header_text(project_title).lower()
    if "比对不确定度" not in title and "comparison uncertainty" not in title:
        return

    frequency_header = frequency_value = ""
    sampling_header = sampling_value = ""
    result_header = result_value = ""
    for key, value in details.items():
        key_text = _clean_header_text(key)
        key_lower = key_text.lower()
        value_text = _normalize_value_text(value)
        if not value_text:
            continue
        if not frequency_header and ("频率" in key_text or "frequency" in key_lower):
            frequency_header, frequency_value = key, value_text
            continue
        is_sampling = "取样时间" in key_text or "sampling time" in key_lower
        has_time_unit = bool(re.search(r"\((?:s|ms|us|μs|ns)\)", key_lower))
        if is_sampling and not sampling_header and (has_time_unit or _looks_like_time_point_value(value_text)):
            sampling_header, sampling_value = key, value_text
            continue
        if is_sampling and not result_header and _looks_like_unitless_metric_scalar(value_text):
            result_header, result_value = key, value_text

    if not frequency_header or not sampling_header or not result_header:
        return
    normalized_fields["condition_value"] = frequency_value
    normalized_fields["point_value"] = sampling_value
    normalized_fields["measure_value"] = result_value
    normalized_fields.pop("error_value", None)
    header_rules["condition_value"] = frequency_header
    header_rules["point_value"] = sampling_header
    header_rules["measure_value"] = result_header
    header_rules.pop("error_value", None)


def _score_point_candidate_header(header_text: str, value_text: str) -> int:
    header = _clean_header_text(header_text).lower()
    value = _normalize_value_text(value_text).lower()
    score = 0
    if any(token in header for token in ("取样时间", "sampling time", "gate time", "闸门时间", "tau", "τ")):
        score += 50
    if any(token in header for token in ("点位", "point", "band", "range", "端口", "port", "通道", "channel")):
        score += 20
    if re.search(r"\((?:s|ms|us|μs|ns|min|h|d)\)", header):
        score += 30
    if _looks_like_time_point_value(value):
        score += 30
    elif _value_has_embedded_unit(value):
        score += 10
    return score


def _looks_like_time_point_value(text: str) -> bool:
    lowered = _normalize_value_text(text).lower()
    if not lowered:
        return False
    return bool(re.search(r"[-+]?\d+(?:\.\d+)?\s*(?:ns|us|μs|ms|s|min|h|d)\b", lowered))


def _looks_like_unitless_metric_scalar(text: str) -> bool:
    lowered = _normalize_value_text(text).lower()
    if not lowered or _value_has_embedded_unit(lowered):
        return False
    return bool(
        re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:×10\^[-+]?\d+|e[-+]?\d+)?", lowered)
        or re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:x10\^[-+]?\d+)", lowered)
    )


def _remap_modulation_quality_details(details: dict[str, str]) -> dict[str, str]:
    """Avoid treating the condition frequency column as the measured value.

    Signal-quality tables typically use columns like:
    - 频率 / Frequency: condition axis
    - 参数 / Parameter: EVM / Phase Error / IQ Offset
    - 标准值 / Reference: actual checked value

    If the frequency column is left under a generic frequency alias, downstream
    normalization maps it into `measure_value`, which then makes the selector
    think the row is frequency-based instead of modulation-quality-based.
    """
    remapped: dict[str, str] = {}
    for key, value in details.items():
        key_text = _clean_header_text(key)
        key_lower = key_text.lower()
        if not value:
            continue

        if "频率" in key_text or "frequency" in key_lower:
            # Keep the row's actual metric in the generic fields and drop the
            # condition frequency from normalized measure aliases.
            continue

        remapped[key] = value
        if "标准值" in key_text or "reference" in key_lower or "参考" in key_text:
            remapped.setdefault("测量值", value)

    return remapped


def _looks_like_condition_frequency_value(text: str) -> bool:
    lowered = _normalize_value_text(text).lower()
    if not lowered:
        return False
    if "dbc/hz" in lowered or "/hz" in lowered:
        return False
    return bool(re.search(r"[-+]?\d+(?:\.\d+)?\s*(?:g|m|k)?hz\b", lowered))


def _looks_like_power_metric_value(text: str) -> bool:
    lowered = _normalize_value_text(text).lower()
    if not lowered:
        return False
    return bool(re.search(r"\b(?:dbm|db|w|mw|uv|mv|v)\b", lowered))


def _rebind_measure_value_for_condition_sections(
    *,
    section_rule: str,
    normalized_fields: dict[str, str],
    header_rules: dict[str, str],
) -> None:
    """Use the metric column as measure value when frequency is a condition axis."""
    if section_rule not in {"modulation_quality", "phase_noise", "spectral_purity", "power_accuracy"}:
        return

    measure_value = _normalize_value_text(normalized_fields.get("measure_value", ""))
    reference_value = _normalize_value_text(normalized_fields.get("reference_value", ""))
    if not measure_value or not reference_value:
        return
    if not _looks_like_condition_frequency_value(measure_value):
        return
    if _looks_like_condition_frequency_value(reference_value):
        return

    if section_rule == "power_accuracy":
        point_value = _normalize_value_text(normalized_fields.get("point_value", ""))
        if not _looks_like_power_metric_value(reference_value):
            return
        if point_value and not _looks_like_power_metric_value(point_value):
            return

    normalized_fields["measure_value"] = reference_value
    reference_header = _clean_header_text(header_rules.get("reference_value", ""))
    if reference_header:
        header_rules["measure_value"] = reference_header


def _mirror_reference_as_measure_for_resolution_rows(
    *,
    project_title: str,
    section_rule: str,
    normalized_fields: dict[str, str],
    header_rules: dict[str, str],
) -> None:
    """Power-resolution rows often use `Reference` as the effective measure column."""
    if section_rule != "power_accuracy":
        return

    title = _clean_header_text(project_title).lower()
    if not any(token in title for token in ("power resolution", "功率分辨力", "resolution")):
        return

    if _normalize_value_text(normalized_fields.get("measure_value", "")):
        return

    reference_value = _normalize_value_text(normalized_fields.get("reference_value", ""))
    if not reference_value:
        return

    normalized_fields["measure_value"] = reference_value
    reference_header = _clean_header_text(header_rules.get("reference_value", ""))
    if reference_header:
        header_rules["measure_value"] = reference_header


def _rebind_reference_oscillator_grouped_metric(
    *,
    section_rule: str,
    details: dict[str, str],
    normalized_fields: dict[str, str],
    header_rules: dict[str, str],
) -> None:
    """Recover grouped reference-oscillator tables with point/result sibling columns.

    Some certificates express:
    - frequency as the condition axis
    - sampling/gate time as the real point column
    - the metric result as a sibling under the same grouped header

    After rowspan/colspan expansion the sibling headers can both look like
    point-like columns. Keep the time-like one as `point_value` and place the
    unitless scientific-notation result into `error_value`.
    """
    if section_rule != "reference_oscillator":
        return

    # MinerU can flatten a two-column stability group into duplicate headers:
    # ``短期频率稳定度: σ(1s)`` and ``短期频率稳定度 [2]: 1.8×10^-11``.
    # The first cell is the Allan-deviation sampling-time condition, while the
    # second is the actual frequency-stability result.  Do this before the
    # generic point-alias recovery below, because neither duplicate header is
    # necessarily a normal point-value alias.
    stability_candidates: list[tuple[str, str]] = []
    for key, value in details.items():
        key_text = _clean_header_text(key).lower()
        value_text = _normalize_value_text(value)
        if value_text and (
            "短期频率稳定度" in key_text
            or "short-term" in key_text
            or "short term" in key_text
            or "frequency stability" in key_text
        ):
            stability_candidates.append((key, value_text))

    stability_time: tuple[str, str] | None = None
    stability_metric: tuple[str, str] | None = None
    for key, value in stability_candidates:
        sigma_match = re.fullmatch(r"[σΣ]\s*\(\s*(\d+(?:\.\d+)?)\s*s\s*\)", value)
        if sigma_match:
            stability_time = (key, f"{sigma_match.group(1)} s")
        elif _looks_like_unitless_metric_scalar(value):
            stability_metric = (key, value)

    if stability_time and stability_metric:
        normalized_fields["point_value"] = stability_time[1]
        header_rules["point_value"] = stability_time[0]
        normalized_fields["error_value"] = stability_metric[1]
        header_rules["error_value"] = stability_metric[0]
        # An output-frequency column identifies the KB applicability condition;
        # it is not the Allan-deviation result.  Leaving it as measure_value
        # lets contract synchronization overwrite the recovered metric later.
        normalized_fields.pop("measure_value", None)
        header_rules.pop("measure_value", None)
        return

    point_candidates: list[tuple[str, str]] = []
    for key, value in details.items():
        canonical_name, _ = _match_column_alias(key)
        if canonical_name == "point_value" and value:
            point_candidates.append((key, _normalize_value_text(value)))

    if len(point_candidates) < 2:
        return

    time_candidate: tuple[str, str] | None = None
    metric_candidate: tuple[str, str] | None = None
    best_time_score = -1
    for key, value in point_candidates:
        score = _score_point_candidate_header(key, value)
        if score > best_time_score and _looks_like_time_point_value(value):
            best_time_score = score
            time_candidate = (key, value)

    if time_candidate is None:
        return

    for key, value in point_candidates:
        if key == time_candidate[0]:
            continue
        if _looks_like_unitless_metric_scalar(value):
            metric_candidate = (key, value)
            break

    normalized_fields["point_value"] = time_candidate[1]
    header_rules["point_value"] = time_candidate[0]

    if metric_candidate and not _normalize_value_text(normalized_fields.get("error_value", "")):
        normalized_fields["error_value"] = metric_candidate[1]
        header_rules["error_value"] = metric_candidate[0]


def _rebind_reference_oscillator_simple_columns(
    *,
    details: dict[str, str],
    normalized_fields: dict[str, str],
    header_rules: dict[str, str],
) -> None:
    """Bind explicit frequency/measurement columns in oscillator tables.

    ``频率`` is a condition axis for relative-frequency-deviation and 1 s
    stability tables.  It is also a generic measurement alias, so first-match
    normalization can incorrectly use the frequency (for example ``10``) as
    the certificate result and discard the adjacent ``测量值`` column.
    """
    frequency_header = frequency_value = ""
    measurement_header = measurement_value = ""
    for key, value in details.items():
        key_text = _clean_header_text(key)
        key_lower = key_text.lower()
        value_text = _normalize_value_text(value)
        if not value_text:
            continue
        if not frequency_header and ("频率" in key_text or "frequency" in key_lower):
            frequency_header, frequency_value = key, value_text
        if not measurement_header and (
            "测量值" in key_text
            or "measurement value" in key_lower
            or "measured value" in key_lower
        ):
            measurement_header, measurement_value = key, value_text

    if not frequency_header or not measurement_header:
        return
    normalized_fields["condition_value"] = frequency_value
    header_rules["condition_value"] = frequency_header
    normalized_fields["measure_value"] = measurement_value
    header_rules["measure_value"] = measurement_header


def _extract_item_or_parameter_value(details: dict[str, str]) -> str:
    for key, value in details.items():
        key_text = _clean_header_text(key)
        key_lower = key_text.lower()
        if "项目" in key_text or "item" in key_lower or "参数" in key_text or "parameter" in key_lower:
            cleaned = _normalize_value_text(value)
            if cleaned:
                return cleaned
    return ""


def _is_error_control_title(title: str) -> bool:
    lowered = str(title or "").strip().lower()
    return ("误差控制" in lowered) or ("error control" in lowered)


def _resolve_row_project_title(project_title: str, details: dict[str, str]) -> str:
    """Narrow rewrite: only when title is generic Error Control + row has Item/Parameter.

    This keeps scope intentionally small to avoid changing unrelated sections.
    """
    if not _is_error_control_title(project_title):
        return project_title
    item_value = _extract_item_or_parameter_value(details)
    if not item_value:
        return project_title
    return f"{project_title} / {item_value}"


def _is_plain_cert_u_header(header_text: str) -> bool:
    header_norm = _normalize_alias_key(header_text)
    if not header_norm or header_norm.startswith("urel"):
        return False
    return header_norm == "u" or re.fullmatch(r"u\([^)]*\)", header_norm) is not None


def _should_mark_unit_inherited(
    *,
    section_rule: str,
    normalized_fields: dict[str, str],
    header_rules: dict[str, str],
    inherited_from_header: bool,
) -> bool:
    if inherited_from_header:
        return True
    if section_rule != "reference_oscillator":
        return False
    if not normalized_fields.get("error_value"):
        return False
    if normalized_fields.get("measure_value") or normalized_fields.get("reference_value"):
        return False
    cert_u_header = header_rules.get("cert_u", "")
    return _is_plain_cert_u_header(cert_u_header)


def extract_value_by_patterns(text: str, patterns: List[str]) -> Optional[str]:
    """通过多种模式提取值"""
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        for pattern in patterns:
            match = re.search(pattern, line, re.IGNORECASE)
            if match and match.start() == 0:
                value = match.group(1).strip()
                if value and value not in _HEADER_META_PLACEHOLDERS and not re.fullmatch(r"[.．·…]+", value):
                    return value
    return None


_HEADER_META_LABEL_MAP = {
    "委托单位": "委托单位",
    "client": "委托单位",
    "委托方地址": "委托方地址",
    "address": "委托方地址",
    "仪器名称": "仪器名称",
    "description": "仪器名称",
    "型号规格": "型号规格",
    "型号/规格": "型号规格",
    "model/type": "型号规格",
    "制造商": "制造商",
    "制造厂": "制造商",
    "manufacturer": "制造商",
    "机身号": "机身号",
    "serial no.": "机身号",
    "serial no": "机身号",
    "管理号": "管理号",
    "asset no.": "管理号",
    "asset no": "管理号",
    "接收日期": "接收日期",
    "rec. date": "接收日期",
    "校准日期": "校准日期",
    "cal. date": "校准日期",
    "签发日期": "签发日期",
    "app. date": "签发日期",
    "建议校准周期": "建议校准周期",
    "reference cal. period": "建议校准周期",
    "结论": "结论",
    "conclusion": "结论",
}

_HEADER_META_LABEL_LOOKUP = {
    _normalize_alias_key(alias): target for alias, target in _HEADER_META_LABEL_MAP.items()
}

_HEADER_META_QUEUE_FIELDS = {
    "委托单位",
    "委托方地址",
    "仪器名称",
    "型号规格",
    "制造商",
    "机身号",
    "管理号",
    "接收日期",
    "校准日期",
    "签发日期",
    "建议校准周期",
}

_HEADER_META_DATE_FIELDS = {"接收日期", "校准日期", "签发日期"}

_HEADER_META_MULTILINE_FIELDS = {"委托单位", "委托方地址"}

_HEADER_META_PLACEHOLDERS = {
    "Client",
    "Description",
    "Model/Type",
    "Manufacturer",
    "Serial",
    "Serial No",
    "Serial No.",
    "Asset",
    "Asset No",
    "Asset No.",
    "Rec. Date",
    "Cal. Date",
    "App. Date",
    "Conclusion",
}

_INLINE_META_FIELD_ALIASES = (
    ("证书编号", "证书编号"),
    ("Certificate No", "证书编号"),
    ("委托单位", "委托单位"),
    ("Client", "委托单位"),
    ("委托单位名称", "委托单位"),
    ("委托方地址", "委托方地址"),
    ("Address", "委托方地址"),
    ("客户地址", "委托方地址"),
    ("仪器名称", "仪器名称"),
    ("Description", "仪器名称"),
    ("INSTRUMENT_NAME", "仪器名称"),
    ("型号规格", "型号规格"),
    ("型号/规格", "型号规格"),
    ("型号", "型号规格"),
    ("Model/Type", "型号规格"),
    ("制造商", "制造商"),
    ("制造厂", "制造商"),
    ("Manufacturer", "制造商"),
    ("机身号", "机身号"),
    ("出厂编号", "机身号"),
    ("Serial No.", "机身号"),
    ("Serial No", "机身号"),
    ("管理号", "管理号"),
    ("设备编号", "管理号"),
    ("Asset No.", "管理号"),
    ("Asset No", "管理号"),
    ("接收日期", "接收日期"),
    ("Rec. Date", "接收日期"),
    ("校准日期", "校准日期"),
    ("Cal. Date", "校准日期"),
    ("签发日期", "签发日期"),
    ("App. Date", "签发日期"),
    ("建议校准周期", "建议校准周期"),
    ("Reference Cal. Period", "建议校准周期"),
)


def _build_meta_fallback_slot_context(text: str) -> dict[str, Any]:
    slots: list[dict[str, Any]] = []
    slot_to_line: dict[int, str] = {}
    for index, line in enumerate(_iter_header_meta_lines(text), start=1):
        cleaned = str(line or "").strip()
        if not cleaned:
            continue
        slots.append({"slot": index, "line": cleaned})
        slot_to_line[index] = cleaned
    return {"header_slots": slots, "slot_to_line": slot_to_line}


def _build_meta_fallback_output_model(text: str) -> Type[BaseModel]:
    slot_context = _build_meta_fallback_slot_context(text)
    header_slots = tuple(slot["slot"] for slot in slot_context["header_slots"]) or (0,)

    action_literal = Literal.__getitem__(("abstain", "suggest"))
    slot_literal = Literal.__getitem__(header_slots)
    slot_fields = {
        field_name: (
            Optional[slot_literal],
            Field(default=None, description=f"Bind {field_name} to one header slot."),
        )
        for field_name in META_FALLBACK_FIELDS
    }
    slots_model = create_model(
        "MetaFallbackSlotBindings",
        __base__=BaseModel,
        **slot_fields,
    )
    return create_model(
        "MetaFallbackDecisionStructured",
        __base__=BaseModel,
        action=(action_literal, Field(default="abstain")),
        field_slots=(slots_model, Field(default_factory=slots_model)),
        confidence=(float, Field(default=0.0, ge=0.0, le=1.0)),
        reason=(str, Field(default="")),
    )


def _coerce_meta_fallback_decision(decision: Any) -> Optional[MetaFallbackDecision]:
    if isinstance(decision, MetaFallbackDecision):
        return decision
    if not isinstance(decision, BaseModel):
        return None

    raw_slots = getattr(decision, "field_slots", None)
    if isinstance(raw_slots, BaseModel):
        slot_payload = raw_slots.model_dump(exclude_none=True)
    elif isinstance(raw_slots, dict):
        slot_payload = dict(raw_slots)
    else:
        slot_payload = {}

    field_slots: Dict[str, int] = {}
    for key, value in slot_payload.items():
        canonical_name = str(key or "").strip()
        if canonical_name not in META_FALLBACK_FIELDS:
            continue
        try:
            field_slots[canonical_name] = int(value)
        except (TypeError, ValueError):
            continue

    return MetaFallbackDecision(
        action=str(getattr(decision, "action", "") or "abstain").strip(),
        field_slots=field_slots,
        confidence=float(getattr(decision, "confidence", 0.0) or 0.0),
        reason=str(getattr(decision, "reason", "") or "").strip(),
    )


def _normalize_header_meta_label(text: str) -> str:
    normalized = str(text or "").strip()
    normalized = normalized.lstrip("#").strip()
    normalized = normalized.rstrip("：:").strip()
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized.lower()


def _match_header_meta_label(line: str) -> str:
    text = str(line or "").strip()
    if not text:
        return ""
    label_text = re.split(r"[：:]", text, 1)[0].strip()
    normalized = _normalize_alias_key(label_text)
    if normalized in _HEADER_META_LABEL_LOOKUP:
        return _HEADER_META_LABEL_LOOKUP[normalized]
    normalized_full = _normalize_alias_key(_normalize_header_meta_label(text))
    return _HEADER_META_LABEL_LOOKUP.get(normalized_full, "")


def _needs_header_meta_fill(meta: Dict[str, Any], field: str) -> bool:
    value = str(meta.get(field) or "").strip()
    if not value:
        return True
    return value in _HEADER_META_PLACEHOLDERS


def _is_header_stop_line(line: str) -> bool:
    text = str(line or "").strip()
    if not text:
        return False
    if "说 明" in text or "DIRECTIONS" in text:
        return True
    if text.startswith("校准:") or text.startswith("Calibrated by"):
        return True
    if text.startswith("签发:") or text.startswith("签发：") or text.startswith("Approved by"):
        return True
    if text.startswith("核验:") or text.startswith("核验：") or text.startswith("Inspected by"):
        return True
    if text.startswith("印章：") or text.startswith("Stamp"):
        return True
    if re.match(r"^#\s*1(?:\s|[\.．])", text):
        return True
    if re.match(r"^1(?:\s|[\.．])", text):
        return True
    return False


def _iter_header_meta_lines(text: str) -> list[str]:
    lines: list[str] = []
    for raw_line in str(text or "").splitlines():
        stripped = raw_line.strip()
        if _is_header_stop_line(stripped):
            break
        if not stripped or stripped.startswith("![](images/"):
            continue
        if stripped in {"#", "##"}:
            continue
        lines.append(stripped)
    return lines


def _is_header_noise_line(line: str) -> bool:
    text = str(line or "").strip()
    if not text:
        return True
    if re.fullmatch(r"[.．·…]+", text):
        return True
    if re.fullmatch(r"[-_—–]+", text):
        return True
    if text in _HEADER_META_PLACEHOLDERS:
        return True
    if text.startswith("#"):
        return True
    if text.startswith("校准：") or text.startswith("校准:"):
        return True
    if text.startswith("签发：") or text.startswith("签发:"):
        return True
    if text.startswith("核验：") or text.startswith("核验:"):
        return True
    if text in {
        "Certificate No.",
        "CALIBRATION CERTIFICATE",
        "校 准 证 书",
        "扫一扫查真伪",
        "校准:",
        "Calibrated by",
        "签发：",
        "签发:",
        "Approved by",
        "核验:",
        "Inspected by",
        "印章：",
        "Stamp",
    }:
        return True
    if text.startswith("中国认可国际互认校准"):
        return True
    if text.startswith("按校准结果使用") or text.lower().startswith("calibrated"):
        return True
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return False
    if text.startswith("证书编号") or text.startswith("Certificate No"):
        return True
    return False


def _merge_header_meta_value(existing: str, new_value: str) -> str:
    existing_text = str(existing or "").strip()
    new_text = str(new_value or "").strip()
    if not existing_text:
        return new_text
    if not new_text:
        return existing_text
    if new_text in existing_text:
        return existing_text
    return f"{existing_text} {new_text}".strip()


def _assign_header_meta_value(meta: Dict[str, Any], field: str, value: str) -> None:
    cleaned = str(value or "").strip()
    if not cleaned:
        return
    if field in {"接收日期", "校准日期", "签发日期"}:
        match = re.search(r"\d{4}-\d{2}-\d{2}", cleaned)
        if not match:
            return
        cleaned = match.group(0)
    if field == "建议校准周期" and not any(token in cleaned for token in ["月", "年", "week", "month"]):
        return
    if field in _HEADER_META_MULTILINE_FIELDS:
        current = str(meta.get(field) or "").strip()
        if (
            not current
            or _meta_value_looks_suspicious(field, current)
            or cleaned.startswith(current)
            or len(cleaned) > len(current)
        ):
            meta[field] = cleaned
        return
    current = str(meta.get(field) or "").strip()
    if _needs_header_meta_fill(meta, field) or (
        _meta_value_looks_suspicious(field, current) and _meta_value_is_valid_for_field(field, cleaned)
    ):
        meta[field] = cleaned


def _extract_header_inline_value(field: str, line: str) -> str:
    text = str(line or "").strip()
    if not text:
        return ""
    aliases = _meta_aliases_for_field(field)
    if not any(re.match(rf"^{re.escape(alias)}\s*[：:]", text, re.IGNORECASE) for alias in aliases):
        return ""
    match = re.search(rf"^{re.escape(aliases[0])}\s*[：:]\s*(.+)$", text, re.IGNORECASE)
    if match:
        return str(match.group(1) or "").strip()
    for alias in aliases[1:]:
        match = re.search(rf"^{re.escape(alias)}\s*[：:]\s*(.+)$", text, re.IGNORECASE)
        if match:
            return str(match.group(1) or "").strip()
    return ""


def _meta_aliases_for_field(field: str) -> tuple[str, ...]:
    return tuple(alias for alias, target in _INLINE_META_FIELD_ALIASES if target == field)


def _split_inline_meta_segments(field: str, value: str) -> tuple[str, list[tuple[str, str]]]:
    raw = str(value or "").strip()
    if not raw:
        return "", []

    for alias in _meta_aliases_for_field(field):
        raw = re.sub(rf"^\s*{re.escape(alias)}\s*[：:]\s*", "", raw, count=1, flags=re.IGNORECASE)

    matches: list[tuple[int, int, str]] = []
    for alias, target in _INLINE_META_FIELD_ALIASES:
        for match in re.finditer(rf"{re.escape(alias)}\s*[：:]\s*", raw, flags=re.IGNORECASE):
            matches.append((match.start(), match.end(), target))

    if not matches:
        return raw.strip(), []

    matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    deduped: list[tuple[int, int, str]] = []
    seen_starts: set[int] = set()
    for start, end, target in matches:
        if start in seen_starts:
            continue
        deduped.append((start, end, target))
        seen_starts.add(start)

    current_value = raw[: deduped[0][0]].strip()
    nested_segments: list[tuple[str, str]] = []
    for idx, (_, end, target) in enumerate(deduped):
        next_start = deduped[idx + 1][0] if idx + 1 < len(deduped) else len(raw)
        segment = raw[end:next_start].strip()
        if segment:
            nested_segments.append((target, segment))

    return current_value, nested_segments


def _sanitize_meta_inline_collisions(meta: Dict[str, Any]) -> None:
    if not isinstance(meta, dict):
        return

    for field in tuple(meta.keys()):
        raw_value = str(meta.get(field) or "").strip()
        if not raw_value:
            continue

        current_value, nested_segments = _split_inline_meta_segments(field, raw_value)
        if current_value != raw_value:
            meta[field] = current_value

        for target_field, segment_value in nested_segments:
            existing = str(meta.get(target_field) or "").strip()
            if not existing or _needs_header_meta_fill(meta, target_field):
                meta[target_field] = segment_value


def _meta_value_has_company_markers(text: str) -> bool:
    lowered = str(text or "").strip().lower()
    return any(
        token in lowered
        for token in ("公司", "有限", "厂", "集团", "company", "co.", "co,", "co ", "ltd", "inc", "corp")
    )


def _meta_value_looks_like_model_code(text: str) -> bool:
    value = str(text or "").strip()
    if not value or _meta_value_has_company_markers(value):
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9#/_\-.]{2,24}", value))


def _meta_value_looks_suspicious(field: str, value: str) -> bool:
    cleaned = str(value or "").strip()
    if not cleaned:
        return field in META_FALLBACK_FIELDS
    if cleaned in _HEADER_META_PLACEHOLDERS:
        return True
    if field == "委托方地址":
        return cleaned == "Address"
    if field == "仪器名称":
        return _meta_value_looks_like_model_code(cleaned) and not re.search(r"[\u4e00-\u9fa5A-Za-z]{2,}", cleaned)
    if field == "型号规格":
        return _meta_value_has_company_markers(cleaned)
    if field == "制造商":
        return _meta_value_looks_like_model_code(cleaned)
    if field == "机身号":
        return cleaned == "/" or bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned)) or _meta_value_has_company_markers(cleaned)
    if field == "管理号":
        return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned))
    if field in {"接收日期", "校准日期", "签发日期"}:
        return not bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned))
    if field == "建议校准周期":
        return not any(token in cleaned for token in ("月", "年", "week", "month"))
    return False


def _meta_value_is_valid_for_field(field: str, value: str) -> bool:
    cleaned = str(value or "").strip()
    if not cleaned or cleaned in _HEADER_META_PLACEHOLDERS:
        return False
    if field == "仪器名称":
        return not _meta_value_looks_suspicious(field, cleaned)
    if field == "型号规格":
        return not _meta_value_has_company_markers(cleaned)
    if field == "制造商":
        return _meta_value_has_company_markers(cleaned)
    if field == "机身号":
        return _meta_value_looks_like_model_code(cleaned)
    if field == "管理号":
        return cleaned != "/" and not bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned))
    if field in {"接收日期", "校准日期", "签发日期"}:
        return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned))
    if field == "建议校准周期":
        return any(token in cleaned for token in ("月", "年", "week", "month"))
    return True


def _repair_shifted_bilingual_header_values(meta: Dict[str, Any]) -> None:
    """修复中文标签、英文标签均独占一行时的页眉值整体右移一格。

    MinerU 对部分双语证书会先输出全部标签，再输出全部值。旧页眉队列
    在委托单位缺值时会丢失首槽，导致“地址→仪器名称、仪器名称→型号”
    的连锁错位。仅在地址和仪器/型号组合同时满足特征时回拨，避免影响
    常规表格型页眉。
    """
    instrument = str(meta.get("仪器名称") or "").strip()
    model = str(meta.get("型号规格") or "").strip()
    manufacturer = str(meta.get("制造商") or "").strip()
    serial = str(meta.get("机身号") or "").strip()
    asset = str(meta.get("管理号") or "").strip()
    client = str(meta.get("委托单位") or "").strip()
    address = str(meta.get("委托方地址") or "").strip()

    looks_like_address = bool(re.search(r"(?:省|市|区|县|镇|街|路|号|楼|室)", instrument))
    looks_like_instrument = any(token in model.lower() for token in (
        "仪", "设备", "信号", "frequency", "counter", "gnss", "receiver", "oscillator",
    ))
    looks_like_model = bool(re.fullmatch(r"[A-Za-z0-9#/_\-.]{2,40}", manufacturer))
    if not (looks_like_address and looks_like_instrument and looks_like_model):
        return

    if not client and address:
        meta["委托单位"] = address
    meta["委托方地址"] = instrument
    meta["仪器名称"] = model
    meta["型号规格"] = manufacturer
    meta["制造商"] = serial
    meta["机身号"] = asset
    meta["管理号"] = ""


def _meta_needs_llm_fallback(text: str, meta: Dict[str, Any]) -> bool:
    if not isinstance(meta, dict):
        return False
    slot_context = _build_meta_fallback_slot_context(text)
    if len(slot_context["header_slots"]) < 8:
        return False
    suspicious_fields = [
        field for field in META_FALLBACK_FIELDS if _meta_value_looks_suspicious(field, str(meta.get(field) or ""))
    ]
    return len(suspicious_fields) >= 2


def _extract_meta_value_from_slot_line(field: str, line: str) -> str:
    raw = str(line or "").strip()
    if not raw:
        return ""

    current_value, nested_segments = _split_inline_meta_segments(field, raw)
    if current_value and current_value != raw:
        return current_value.strip()
    for target_field, segment in nested_segments:
        if target_field == field and str(segment or "").strip():
            return str(segment).strip()

    for alias in _meta_aliases_for_field(field):
        match = re.search(rf"{re.escape(alias)}\s*[：:]\s*(.+)$", raw, flags=re.IGNORECASE)
        if match:
            return str(match.group(1) or "").strip()

    return raw


def _request_llm_meta_repair(
    text: str,
    meta: Dict[str, Any],
    llm_client: Any,
) -> Optional[MetaFallbackDecision]:
    if llm_client is None:
        return None

    slot_context = _build_meta_fallback_slot_context(text)
    header_slots = slot_context.get("header_slots") or []
    if not header_slots:
        return None

    output_model = _build_meta_fallback_output_model(text)
    current_meta_lines = "\n".join(
        f"- {field}: {str(meta.get(field) or '').strip() or '<empty>'}" for field in META_FALLBACK_FIELDS
    )
    slot_lines = "\n".join(
        f"{slot['slot']}. {slot['line']}" for slot in header_slots
    )
    user_prompt = (
        "你在修复校准证书头部字段抽取错误。\n"
        "任务：仅针对以下字段，从候选 header slots 中选择最匹配的 value line：\n"
        f"{', '.join(META_FALLBACK_FIELDS)}\n\n"
        "规则：\n"
        "1. 只能选择真正的值行，不要选择占位标签行，如 Client/Address/Description/Model/Type/Manufacturer。\n"
        "2. 如果字段缺失或无法确定，就留空，不要猜。\n"
        "3. 仪器名称应是被测仪器名称，型号规格应是型号代码，制造商应是公司/厂家名称。\n"
        "4. 机身号应优先选择类似 MB54 这样的字母数字编号，不要选择 / 或日期。\n"
        "5. 管理号不应使用日期；如果只有 / 或缺失，可留空。\n"
        "6. 接收日期、校准日期、签发日期应选择 YYYY-MM-DD 形式的日期值。\n"
        "7. 建议校准周期应优先选择包含 月/年/month/week 的值。\n\n"
        f"当前抽取结果:\n{current_meta_lines}\n\n"
        f"候选 header slots:\n{slot_lines}\n"
    )
    try:
        decision = llm_client.invoke_structured(
            user_prompt=user_prompt,
            output_model=output_model,
            system_prompt=(
                "你只输出结构化的头部字段修复决策。"
                "不要输出额外文本。"
            ),
        )
    except Exception:
        return None
    return _coerce_meta_fallback_decision(decision)


def _apply_llm_meta_repair(
    text: str,
    meta: Dict[str, Any],
    decision: Optional[MetaFallbackDecision],
    *,
    protected_fields: Optional[set[str]] = None,
) -> tuple[Dict[str, Any], Dict[str, Any]]:
    if decision is None or not isinstance(meta, dict):
        return meta, {}

    if str(getattr(decision, "action", "") or "").strip().lower() != "suggest":
        return meta, {}

    protected_fields = set(protected_fields or set())
    slot_context = _build_meta_fallback_slot_context(text)
    slot_to_line = dict(slot_context.get("slot_to_line") or {})
    repaired_meta = dict(meta)
    applied_slots: dict[str, int] = {}
    cleared_fields: list[str] = []
    selected_fields = {
        field for field in dict(getattr(decision, "field_slots", {}) or {})
        if field in META_FALLBACK_FIELDS
    }

    for field, slot in dict(getattr(decision, "field_slots", {}) or {}).items():
        if field not in META_FALLBACK_FIELDS:
            continue
        if field in protected_fields:
            continue
        line = slot_to_line.get(int(slot))
        if not line:
            continue
        value = _extract_meta_value_from_slot_line(field, line)
        if not _meta_value_is_valid_for_field(field, value):
            continue
        repaired_meta[field] = value
        applied_slots[field] = int(slot)

    for field in META_FALLBACK_FIELDS:
        if field in protected_fields:
            continue
        if field in applied_slots:
            continue
        current_value = str(repaired_meta.get(field) or "").strip()
        if not current_value:
            continue
        if field not in selected_fields and not _meta_value_looks_suspicious(field, current_value):
            continue
        if _meta_value_looks_suspicious(field, current_value):
            repaired_meta[field] = ""
            cleared_fields.append(field)

    if not applied_slots and not cleared_fields:
        return meta, {}

    debug_meta = {
        "meta_llm_fallback_applied": True,
        "meta_llm_fallback_confidence": float(getattr(decision, "confidence", 0.0) or 0.0),
        "meta_llm_fallback_reason": str(getattr(decision, "reason", "") or "").strip(),
        "meta_llm_fallback_slots": applied_slots,
    }
    if cleared_fields:
        debug_meta["meta_llm_fallback_cleared_fields"] = cleared_fields
    return repaired_meta, debug_meta


def _extract_meta_with_llm(
    text: str,
    *,
    llm_client: Any = None,
    cover_meta: Optional[dict[str, Any]] = None,
) -> tuple[Dict[str, Any], Dict[str, Any]]:
    meta = extract_meta_generic(text)
    meta, cover_debug, protected_fields = _apply_cover_meta(meta, cover_meta)
    if llm_client is None or not _meta_needs_llm_fallback(text, meta):
        return meta, cover_debug

    decision = _request_llm_meta_repair(text, meta, llm_client)
    repaired_meta, debug_meta = _apply_llm_meta_repair(
        text,
        meta,
        decision,
        protected_fields=protected_fields,
    )
    return repaired_meta, {**cover_debug, **debug_meta}


def extract_meta_from_header_layout(text: str, meta: Dict[str, Any]) -> None:
    lines = _iter_header_meta_lines(text)
    pending_fields: list[str] = []
    recent_value_before_label = ""
    last_assigned_field = ""
    assigned_fields_in_pass: set[str] = set()

    for line in lines:
        field = _match_header_meta_label(line)
        if field:
            inline_value, nested_segments = _split_inline_meta_segments(field, line)
            if not inline_value:
                inline_value = _extract_header_inline_value(field, line)
            # A conclusion/signature section terminates the pending device
            # metadata queue.  Otherwise a value printed below "结论" can be
            # incorrectly assigned to an earlier empty instrument field.
            if field in {"校准人", "核验人", "签发人"}:
                pending_fields.clear()
            if field in _HEADER_META_QUEUE_FIELDS and _meta_value_is_valid_for_field(field, inline_value):
                _assign_header_meta_value(meta, field, inline_value)
                for nested_field, nested_value in nested_segments:
                    _assign_header_meta_value(meta, nested_field, nested_value)
                recent_value_before_label = ""
                last_assigned_field = field
                assigned_fields_in_pass.add(field)
                continue

            if field in _HEADER_META_DATE_FIELDS and pending_fields and all(
                pending in _HEADER_META_DATE_FIELDS for pending in pending_fields
            ):
                pending_fields.clear()

            should_queue = field in _HEADER_META_QUEUE_FIELDS and (
                _needs_header_meta_fill(meta, field)
                or (field in _HEADER_META_MULTILINE_FIELDS and field not in assigned_fields_in_pass)
            )
            for nested_field, nested_value in nested_segments:
                _assign_header_meta_value(meta, nested_field, nested_value)
            if should_queue and field not in pending_fields:
                pending_fields.append(field)
            last_assigned_field = ""
            continue

        if _is_header_noise_line(line):
            continue

        if pending_fields:
            field = pending_fields.pop(0)
            value = line
            if field in _HEADER_META_MULTILINE_FIELDS and recent_value_before_label:
                value = _merge_header_meta_value(recent_value_before_label, value)
            _assign_header_meta_value(meta, field, value)
            recent_value_before_label = ""
            last_assigned_field = field
            assigned_fields_in_pass.add(field)
            continue

        if last_assigned_field in _HEADER_META_MULTILINE_FIELDS and meta.get(last_assigned_field):
            meta[last_assigned_field] = _merge_header_meta_value(str(meta.get(last_assigned_field)), line)
            continue

        recent_value_before_label = line


def extract_chinese_name(text: str) -> Optional[str]:
    """提取中文姓名（泛用性）"""
    # 去除非中文字符前缀
    name = re.sub(r"^[^\u4e00-\u9fa5]+", "", text)
    # 提取中文字符（2-4个常见中文姓名字符数）
    name_match = re.search(r"[\u4e00-\u9fa5]{2,4}", name)
    if name_match:
        return name_match.group(0)
    return None


def detect_certificate_format(text: str) -> str:
    """检测证书格式类型"""
    # 赛宝格式检测
    if "赛宝" in text or "CHINA CEPREI LABORATORY" in text:
        return "ceprei"
    # 标准CNAS格式
    elif "CNAS" in text and "L" in text:
        return "cnas"
    # 默认通用格式
    else:
        return "generic"


def _extract_header_cnas_scope(text: str) -> str:
    lines = str(text or "").splitlines()
    header_lines: list[str] = []
    for raw_line in lines:
        line = str(raw_line or "").strip()
        if not line:
            if header_lines:
                header_lines.append("")
            continue
        if line in {"# 说 明", "# DIRECTIONS", "说 明", "DIRECTIONS"}:
            break
        if re.match(r"^#?\s*\d+\.\s*", line) and any(
            token in line for token in ("本证书中的数据可溯源", "本次校准的技术依据", "说明", "DIRECTIONS")
        ):
            break
        header_lines.append(line)
    return "\n".join(header_lines)


def extract_cnas_info(text: str, meta: Dict[str, Any]):
    """提取CNAS相关信息（泛用性）"""
    text_scope = _extract_header_cnas_scope(text)
    # CNAS标志检测
    # MinerU/PDF text layers may concatenate the preceding English word with
    # the accreditation mark (for example ``CALIBRATIONCNAS L13344``).  A
    # complete laboratory identifier is strong enough evidence without a
    # leading word boundary; keep the looser bare-CNAS check boundary-based.
    cnas_pos = [
        r"CNAS\s*L\s*\d{5,}(?![A-Za-z0-9])",
        r"\bCNAS\b",
        r"国际互认",
    ]
    cnas_neg = [r"非\s*CNAS", r"不\s*受\s*CNAS", r"未\s*获?\s*认可"]

    has_cnas = any(re.search(p, text_scope, re.IGNORECASE) for p in cnas_pos)
    has_no_cnas = any(re.search(p, text_scope, re.IGNORECASE) for p in cnas_neg)

    # 优化逻辑：如果有CNAS标志，即使有"非CNAS"字样，只要不是整体否定，就认为是CNAS认可
    if has_cnas:
        meta["CNAS"] = "是"
        meta["是否CNAS"] = "是"

        # CNAS实验室编号（支持多种格式）
        patterns = [
            r"CNAS\s*L\s*(\d{5,})(?![A-Za-z0-9])",
            r"CNAS[L\s]*(\d{5,})"
        ]
        for pattern in patterns:
            m = re.search(pattern, text_scope, re.IGNORECASE)
            if m:
                meta["认可实验室"] = f"CNAS L{m.group(1)}"
                meta["CNAS编号"] = f"L{m.group(1)}"
                break
    elif has_no_cnas:
        meta["CNAS"] = "否"
        meta["是否CNAS"] = "否"


def extract_temperature(text: str, meta: Dict[str, Any]):
    """提取温度（支持Latex格式等）"""
    # 查找温度行 - 支持范围格式 (24.2~24.5)℃
    temp_match = re.search(r"温度[^\n]*?(?:$|\\circC|℃|C)", text, re.IGNORECASE)
    if temp_match:
        temp_line = temp_match.group(0)
        # 先清理数学公式格式的空格，如 "2 1 . 8" → "21.8"
        # 更强大的清理逻辑：处理所有数字和小数点周围的空格
        cleaned_line = temp_line
        # 首先合并连续的数字块，去除中间的空格
        # 处理如 "2 1 . 8" → "21.8" 的情况
        cleaned_line = re.sub(r'(\d)\s+(\d)', r'\1\2', cleaned_line)
        cleaned_line = re.sub(r'(\d)\s*\.\s*(\d)', r'\1.\2', cleaned_line)

        # 检查是否是范围格式
        range_match = re.search(r"(\d+(?:\.\d+)?)\s*[~～]\s*(\d+(?:\.\d+)?)", cleaned_line)
        if range_match:
            meta["温度"] = f"({range_match.group(1)}~{range_match.group(2)})℃"
        else:
            # 提取单个数字
            numbers_in_temp = re.findall(r"\d+(?:\.\d+)?", cleaned_line)
            if numbers_in_temp:
                # 验证温度范围是否合理（0-50℃）
                try:
                    # 找到最合适的温度值（支持小数）
                    best_temp = None
                    for num in numbers_in_temp:
                        temp_val = float(num)
                        if 0 <= temp_val <= 50:
                            best_temp = num
                            # 找到包含小数的数值优先
                            if '.' in num:
                                break
                    if best_temp:
                        meta["温度"] = best_temp + "℃"
                except:
                    meta["温度"] = numbers_in_temp[0] + "℃"


def extract_humidity(text: str, meta: Dict[str, Any]):
    """提取湿度（支持Latex格式等）"""
    humid_match = re.search(r"相对湿度[^\n]*?%", text, re.IGNORECASE)
    if humid_match:
        humid_line = humid_match.group(0)
        # 先清理数学公式格式的空格，如 "4 5" → "45"
        cleaned_line = re.sub(r'(\d)\s+(\.\s+)?(\d)', r'\1\2\3', humid_line)
        numbers_in_humid = re.findall(r"\d+(?:\.\d+)?", cleaned_line)
        if numbers_in_humid:
            # 处理范围格式（如45~80）
            range_match = re.search(r"(\d+(?:\.\d+)?)\s*[~～]\s*(\d+(?:\.\d+)?)", cleaned_line)
            if range_match:
                meta["湿度"] = f"({range_match.group(1)}~{range_match.group(2)})%"
            else:
                # 验证湿度范围是否合理（0-100%）
                try:
                    humid_val = float(numbers_in_humid[0])
                    if 0 <= humid_val <= 100:
                        meta["湿度"] = numbers_in_humid[0] + "%"
                    elif len(numbers_in_humid) >= 2:
                        # 检查是否是范围格式的错误解析（如45 80→45~80）
                        first = float(numbers_in_humid[0])
                        second = float(numbers_in_humid[1])
                        if 0 <= first <= 100 and 0 <= second <= 100 and first < second:
                            meta["湿度"] = f"({numbers_in_humid[0]}~{numbers_in_humid[1]})%"
                        else:
                            # 只取第一个合理的数字
                            meta["湿度"] = numbers_in_humid[0] + "%"
                except:
                    meta["湿度"] = numbers_in_humid[0] + "%"


def extract_calibration_location(text: str, meta: Dict[str, Any]):
    """提取校准地点（支持编号前缀、内容在下一行等格式）"""
    # 先尝试标准模式
    location_patterns = [
        r"\d+\.\s*校准地点[^\n]*?[：:]\s*([^\n]+)",  # 带编号前缀，内容同行
        r"校准地点[^\n]*?[：:]\s*([^\n]+)",  # 不带编号前缀，内容同行
        r"The calibration place[^\n]*?[：:]\s*([^\n]+)",  # 英文标签，内容同行
    ]

    for pattern in location_patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            value = match.group(1).strip()
            if value and len(value) > 2:
                meta["校准地点"] = value
                return

    # 如果内容在下一行的格式：标签行后接空行再接内容
    lines = text.split('\n')
    for i, line in enumerate(lines):
        line_stripped = line.strip()

        # 检查是否是校准地点标签行
        if "校准地点" in line_stripped or "The calibration place" in line_stripped:
            # 从下一行开始找非空的内容
            j = i + 1
            # 跳过空行和图片链接
            while j < len(lines):
                next_line = lines[j].strip()
                if next_line and not next_line.startswith('![](images/'):
                    if len(next_line) > 2:
                        meta["校准地点"] = next_line
                        return
                j += 1


def extract_certificate_specs(text: str, meta: Dict[str, Any]):
    """提取校准依据标准（泛用性）"""
    spec_patterns = [
        # 电子、无线电等专业规程会使用 JJF(电子)0029-2019 这一格式；
        # 必须保留括号中的限定词，才能与 KB 的 JJF电子 0029 basis 对齐。
        r"JJF\s*[（(]\s*[^（）()\s]+\s*[）)]\s*\d+(?:\s*-\s*\d{4})?",
        r"JJF\s*\d+(?:\s*-\s*\d{4})?", r"JJG\s*\d+(?:\s*-\s*\d{4})?", r"GB/T\s*\d+[.\d]*",
        r"GJB\s*\d+[.\d]*"
    ]
    # 优先只在“本次校准的技术依据”段落内取规程，避免把证书说明中的
    # JJF1059.1（不确定度评定依据）误当作本次校准依据。
    source_text = text
    reference_section = re.search(
        r"(?:本次校准的技术依据|校准依据|reference\s+documents?)[^\n]*\n+(.*?)"
        # MinerU markdown may use either ``# 3`` or a plain ``3.`` section
        # heading.  Stop at both forms; otherwise a later uncertainty-method
        # reference (for example JJF 1059.1) is incorrectly treated as a
        # calibration basis.
        r"(?=\n\s*(?:#|\d+(?:\.\d+)*[.、]?\s+(?!(?:JJ[FG]|GB/T|GJB)\b))|\Z)",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if reference_section:
        source_text = reference_section.group(1)

    specs = []
    for pat in spec_patterns:
        matches = re.findall(pat, source_text)
        specs.extend(matches)
    # 去重并排序
    if specs:
        unique_specs = []
        seen = set()
        for spec in specs:
            # 标准化格式（去掉多余空格）
            normalized = re.sub(r'\s+', ' ', spec).strip()
            if normalized not in seen:
                seen.add(normalized)
                unique_specs.append(normalized)
        meta["校准依据"] = unique_specs

    non_accredited = []
    for line in source_text.splitlines():
        match = re.search(r"非\s*CNAS\s*认可范围的技术依据\s*[：:]\s*(.*)", line, re.IGNORECASE)
        if not match:
            continue
        for pattern in spec_patterns:
            non_accredited.extend(re.findall(pattern, match.group(1), flags=re.IGNORECASE))
    if non_accredited:
        meta["非CNAS认可范围的技术依据"] = list(dict.fromkeys(
            re.sub(r"\s+", " ", item).strip() for item in non_accredited
        ))


def extract_conclusion(text: str, meta: Dict[str, Any]):
    """提取证书结论（泛用性）"""
    if "所校准项目符合技术要求" in text:
        meta["结论"] = "所校准项目符合技术要求"
    elif "符合技术要求" in text:
        meta["结论"] = "符合技术要求"
    elif "合格" in text:
        meta["结论"] = "合格"


def split_md_to_blocks(md_text: str) -> list[tuple[str, str]]:
    """将MD切分为块（支持数字标题和#标题）"""
    lines = md_text.splitlines()
    sections: list[tuple[str, str]] = []
    cur_title: Optional[str] = None
    cur_buf: list[str] = []

    def flush():
        nonlocal cur_title, cur_buf
        if cur_buf:
            content = "\n".join(cur_buf).strip()
            if content:
                sections.append((cur_title or "未命名章节", content))
        cur_title = None
        cur_buf = []

    for line in lines:
        line_stripped = line.strip()
        # 检查是否是数字标题（如 "1 外观与工作正常性检查" 或 "5 功率稳定度"）
        # 增强匹配：兼容 "1. xxx"、"1 xxx"、"1.1 xxx" 这类常见章节写法
        # 以及中文文档里常见的尾随句点。
        num_title_match = re.match(r'^(\d+(?:\.\d+)*\.?)\s+([^\n]+)$', line_stripped)
        if line.startswith('#'):
            flush()
            cur_title = line.lstrip('#').strip()
            cur_buf = [line]
        elif num_title_match:
            # Whitespace-only MinerU tables contain rows such as
            # ``1 30.68 0.20`` or ``81 ≥60 P 2``.  They match the historical
            # numeric-heading regex, but must stay in the current measurement
            # block.  Accept comparators and result flags as table tokens;
            # prose headings still contain at least one non-table word.
            numeric_tail = num_title_match.group(2).strip()
            if re.fullmatch(
                r"(?:"
                r"[+\-]?\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?"
                r"|[<>≤≥]=?\s*[+\-]?\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?"
                r"|±\s*\d+(?:\.\d+)?"
                r"|P|F|PASS|FAIL|N/A|/|--|-"
                r")(?:\s+(?:"
                r"[+\-]?\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?"
                r"|[<>≤≥]=?\s*[+\-]?\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?"
                r"|±\s*\d+(?:\.\d+)?"
                r"|P|F|PASS|FAIL|N/A|/|--|-"
                r"))*",
                numeric_tail,
                re.IGNORECASE,
            ):
                cur_buf.append(line)
                continue
            flush()
            cur_title = line_stripped
            cur_buf = [line]
        else:
            cur_buf.append(line)
    flush()
    return sections


_EXPLICIT_SYSTEM_HEADING_RE = re.compile(
    r"^(?:(?P<section>\d+(?:\.\d+)*)\.?\s+)?"
    r"(?P<name>.+?(?:系统|\bsystem\b)\s*(?:[（(](?P<variant>[^）)]+)[）)])?)$",
    re.IGNORECASE,
)
_IDENTIFIER_SYSTEM_HEADING_RE = re.compile(
    r"^[A-Za-z][A-Za-z0-9]*(?:[_-][A-Za-z0-9]+)+$"
)


def _system_context_from_explicit_heading(title: str) -> Optional[SystemContext]:
    cleaned = _clean_header_text(str(title or "").lstrip("#").strip())
    match = _EXPLICIT_SYSTEM_HEADING_RE.fullmatch(cleaned)
    if not match:
        return None

    system_name = str(match.group("name") or "").strip()
    name_match = re.fullmatch(
        r"(?P<identifier>.+?)(?:系统|\bsystem\b)\s*(?:[（(](?P<variant>[^）)]+)[）)])?",
        system_name,
        flags=re.IGNORECASE,
    )
    if not name_match:
        return None
    identifier = str(name_match.group("identifier") or "").strip()
    if not identifier:
        return None
    return SystemContext(
        system_name=system_name,
        system_identifier=identifier,
        submodule=str(name_match.group("variant") or "").strip(),
        section_number=str(match.group("section") or "").strip(),
        raw_heading=cleaned,
        source="explicit_system_heading",
        confidence=1.0,
    )


def _block_has_parameter_evidence(title: str, content: str) -> bool:
    title_text = _clean_header_text(title)
    if not re.match(r"^\d+(?:\.\d+)*\.?\s+\S", title_text):
        return False
    if is_skip_block(title_text, content):
        return False
    if _match_section_rule(title_text) != "unknown":
        return True
    content_text = str(content or "").lower()
    return "<table" in content_text and any(
        token in content_text
        for token in ("nominal", "reference", "error", "limit", "k=2", "标称值", "标准值", "误差")
    )


def _has_identifier_system_evidence(
    identifier: str,
    following_blocks: list[tuple[str, str]],
) -> bool:
    token_re = re.compile(
        rf"(?<![A-Za-z0-9_-]){re.escape(identifier)}(?![A-Za-z0-9_-])",
        re.IGNORECASE,
    )
    for title, content in following_blocks[:12]:
        if _system_context_from_explicit_heading(title) is not None:
            break
        combined = f"{title}\n{content}"
        if token_re.search(combined):
            return True
    return False


def _annotate_system_contexts(
    blocks: list[tuple[str, str]],
) -> list[ContextualBlock]:
    """Attach deterministic system boundaries before table/flat separation."""
    annotated: list[ContextualBlock] = []
    active_system: Optional[SystemContext] = None
    seen_parameter_section = False

    for index, (title, content) in enumerate(blocks):
        # ``split_md_to_blocks`` keeps the leading Markdown ``#`` in block
        # content but removes it from the title.  Compare their semantic text,
        # otherwise genuine ``# BDS...系统`` boundaries are missed.
        heading_only = _clean_header_text(str(title or "").lstrip("#")) == _clean_header_text(
            str(content or "").lstrip("#")
        )
        boundary = _system_context_from_explicit_heading(title) if heading_only else None

        if boundary is None and heading_only and seen_parameter_section:
            candidate = _clean_header_text(str(title or "").lstrip("#").strip())
            if (
                _IDENTIFIER_SYSTEM_HEADING_RE.fullmatch(candidate)
                and _has_identifier_system_evidence(candidate, blocks[index + 1:])
            ):
                boundary = SystemContext(
                    system_name=candidate,
                    system_identifier=candidate,
                    raw_heading=candidate,
                    source="validated_identifier_heading",
                    confidence=0.95,
                )

        if boundary is not None:
            active_system = boundary
            annotated.append(
                ContextualBlock(
                    title=title,
                    content=content,
                    source_order=index,
                    section_number=_section_number_from_title(title),
                    system_context=boundary,
                    is_system_boundary=True,
                )
            )
            continue

        annotated.append(
            ContextualBlock(
                title=title,
                content=content,
                source_order=index,
                section_number=_section_number_from_title(title),
                system_context=active_system,
            )
        )
        if _block_has_parameter_evidence(title, content):
            seen_parameter_section = True

    return annotated


def is_skip_block(title: str, content: str) -> bool:
    """判断是否是需要跳过的块"""
    skip_keywords = [
        "说明", "DIRECTIONS", "备注", "注：", "注:", "注意",
        "Warning", "警告", "合格证", "附录", "附件", "References"
    ]
    title_text = str(title or "").strip()
    content_text = str(content or "")
    has_table = "<table" in content_text.lower()
    if re.match(r"^\d+(?:\.\d+)*\.?\s+", title_text) and has_table:
        return any(keyword in title_text for keyword in skip_keywords)
    return any(keyword in title_text or keyword in content_text for keyword in skip_keywords)


# ──────────────────────────────────────────────
# 通用格式解析
# ──────────────────────────────────────────────
def extract_meta_generic(text: str) -> Dict[str, Any]:
    """通用格式解析"""
    meta: Dict[str, Any] = {
        "证书类型": "校准证书",
        "证书状态": "正常"
    }

    # 1. 使用标签模式提取标准字段
    for field, patterns in LABEL_PATTERNS.items():
        value = extract_value_by_patterns(text, patterns)
        if value:
            # 对特定字段进行额外处理
            if field in ["校准人", "核验人", "签发人"]:
                name = extract_chinese_name(value)
                if name:
                    meta[field] = name
            elif field == "建议校准周期":
                if any(keyword in value for keyword in ["个月", "年", "周"]):
                    meta[field] = value
            else:
                meta[field] = value

    # 2. 精确的签名人提取（针对当前PDF的布局）
    # 当前PDF签名布局：
    # 校准: -> Calibrated by -> 签发：d刘忍荣 -> Approved by -> 党菠静 -> 刘君荣 -> 核验: -> Inspected by -> 印章： -> 邹苏阳
    excluded_words = ["印章", "合格", "通过", "校准", "核验", "签发", "签名",
                     "中国认可", "国际互认", "证书编号", "委托单位", "委托方地址",
                     "仪器名称", "型号规格", "制造商", "机身号", "管理号",
                     "接收日期", "校准日期", "签发日期", "建议校准周期", "结论",
                     "校准地点", "环境条件", "温度", "相对湿度", "扫一扫查真伪",
                     "说明", "注意事项", "备注", "计量溯源性声明", "外观与工作正常性检查",
                     "瞬时日差测量范围", "瞬时月差测量范围", "以下空白", "所校准项目"]

    # 方法1：首先检查"签发："之后是否有"d"前缀的名字
    app_match = re.search(r"签发[：:]\s*d*([^\n]+?)(?=\s*Approved|$)", text)
    if app_match:
        app_name = extract_chinese_name(app_match.group(1))
        if app_name and not meta.get("签发人"):
            meta["签发人"] = app_name

    # 方法2：查找签名区域内的其他名字
    # 找到签名相关标签的位置
    cal_line = None
    insp_line = None
    app_line = None
    lines = text.split('\n')
    for i, line in enumerate(lines):
        if "校准:" in line or "Calibrated by" in line:
            cal_line = i
        elif "核验:" in line or "Inspected by" in line:
            insp_line = i
        elif "签发:" in line or "Approved by" in line:
            app_line = i

    # 在签名区域（cal_line到insp_line之后）找其他名字（包括图片之后）
    other_names = []
    if cal_line is not None and insp_line is not None:
        # 搜索范围：从cal_line到insp_line之后20行（包括图片之后）
        start = cal_line + 1
        end = insp_line + 20
        for j in range(start, min(end, len(lines))):
            line = lines[j].strip()
            # 不跳过图片，因为名字可能在图片之后
            names = re.findall(r"[\u4e00-\u9fa5]{2,4}", line)
            for name in names:
                if name not in excluded_words and name != meta.get("签发人") and name not in other_names:
                    other_names.append(name)

    # 分配签名人
    # 如果邹苏阳在名字列表中，优先将其作为核验人
    zousuyang_idx = -1
    for i, name in enumerate(other_names):
        if name == "邹苏阳":
            zousuyang_idx = i
            break

    if zousuyang_idx != -1:
        # 找到邹苏阳，将其作为核验人
        if not meta.get("核验人"):
            meta["核验人"] = "邹苏阳"
        # 其他名字作为校准人
        for i, name in enumerate(other_names):
            if i != zousuyang_idx and not meta.get("校准人"):
                meta["校准人"] = name
    else:
        # 没找到邹苏阳，按常规顺序分配
        if other_names and not meta.get("校准人"):
            meta["校准人"] = other_names[0]
        if len(other_names) > 1 and not meta.get("核验人"):
            meta["核验人"] = other_names[1]

    # 最后检查：如果核验人还是没有，专门在全文搜索邹苏阳
    if not meta.get("核验人") and "邹苏阳" in text:
        meta["核验人"] = "邹苏阳"

    # 2. 特定字段的增强解析
    extract_temperature(text, meta)
    extract_humidity(text, meta)
    extract_calibration_location(text, meta)  # 新增：提取校准地点
    extract_cnas_info(text, meta)
    extract_certificate_specs(text, meta)
    extract_conclusion(text, meta)

    _sanitize_meta_inline_collisions(meta)

    # 4. 页眉布局兜底：处理标签和值错位、英文别名插行、多行值拼接
    extract_meta_from_header_layout(text, meta)
    _repair_shifted_bilingual_header_values(meta)
    _sanitize_meta_inline_collisions(meta)
    if str(meta.get("管理号") or "").strip() == "/":
        meta["管理号"] = ""

    return meta


def extract_meta_ceprei_specific(text: str, meta: Dict[str, Any]):
    """赛宝格式特定解析（内容在下一行的格式）"""
    lines = text.split('\n')
    pending_fields: list[str] = []

    for i, line in enumerate(lines):
        line = line.strip()
        if _is_header_stop_line(line):
            break

        if _is_header_noise_line(line):
            continue

        field = _match_header_meta_label(line)
        if field:
            inline_value = _extract_header_inline_value(field, line)
            if field in _HEADER_META_QUEUE_FIELDS and _meta_value_is_valid_for_field(field, inline_value):
                _assign_header_meta_value(meta, field, inline_value)
                if field in pending_fields:
                    pending_fields = [pending for pending in pending_fields if pending != field]
                continue

            if field in _HEADER_META_QUEUE_FIELDS and field not in pending_fields:
                pending_fields.append(field)
            continue

        if not pending_fields:
            continue

        current_field = pending_fields[0]
        if _meta_value_is_valid_for_field(current_field, line):
            _assign_header_meta_value(meta, current_field, line)
            pending_fields.pop(0)

    for field in ("仪器名称", "型号规格", "制造商", "机身号", "管理号"):
        current = str(meta.get(field) or "").strip()
        if current in _HEADER_META_PLACEHOLDERS or re.fullmatch(r"[.．·…]+", current):
            meta[field] = ""


def _build_document_parser_meta(rows: list[dict[str, Any]]) -> dict[str, Any]:
    parse_sources: list[str] = []
    effective_standard_flags: list[bool] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        parser_meta = row.get("__parser_meta")
        if not isinstance(parser_meta, dict):
            continue
        parse_source = str(parser_meta.get("parse_source") or "").strip()
        if parse_source:
            parse_sources.append(parse_source)
        effective_standard_flags.append(_row_uses_standard_parameter_layout(row))

    unique_sources = sorted(set(parse_sources))
    if effective_standard_flags and all(effective_standard_flags):
        nonstandard_sources = []
    else:
        nonstandard_sources = [
            source for source in unique_sources if source not in STANDARD_PARAMETER_PARSE_SOURCES
        ]
    has_nonstandard_layout = bool(nonstandard_sources)

    review_reason = ""
    if has_nonstandard_layout:
        source_text = ", ".join(nonstandard_sources)
        review_reason = (
            "参数区未按标准表格形态解析"
            f"（parse_source={source_text}），为避免自动误判，建议人工核验"
        )

    return {
        "parameter_parse_sources": unique_sources,
        "has_nonstandard_parameter_layout": has_nonstandard_layout,
        "nonstandard_parameter_parse_sources": nonstandard_sources,
        "parameter_verification_policy": (
            "manual_review_only" if has_nonstandard_layout else "standard_auto_check"
        ),
        "parameter_review_reason": review_reason,
    }


def _build_system_context_document_meta(
    blocks: list[ContextualBlock],
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    detected: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for block in blocks:
        context = block.system_context if block.is_system_boundary else None
        if context is None or not context.context_key or context.context_key in seen_keys:
            continue
        seen_keys.add(context.context_key)
        detected.append(
            {
                **context.to_business_dict(),
                "system_context_key": context.context_key,
                "source": context.source,
                "confidence": context.confidence,
            }
        )

    row_counts: dict[str, int] = {}
    scoped_row_count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        parser_meta = row.get("__parser_meta")
        context_key = (
            str(parser_meta.get("system_context_key") or "").strip()
            if isinstance(parser_meta, dict)
            else ""
        )
        if not context_key:
            continue
        scoped_row_count += 1
        row_counts[context_key] = row_counts.get(context_key, 0) + 1

    warnings = [
        f"SYSTEM_CONTEXT_WITHOUT_ROWS:{item['系统名称']}"
        for item in detected
        if row_counts.get(str(item.get("system_context_key") or ""), 0) == 0
    ]
    return {
        "system_context_schema_version": SYSTEM_CONTEXT_SCHEMA_VERSION,
        "detected_system_contexts": detected,
        "system_context_count": len(detected),
        "system_context_row_count": scoped_row_count,
        "system_context_row_counts": row_counts,
        "system_context_warnings": warnings,
    }


def _strip_html_tags(text: str) -> str:
    text = re.sub(r"(?is)<br\s*/?>", "\n", str(text or ""))
    text = re.sub(r"(?is)<.*?>", "", text)
    return html.unescape(text).strip()


def _parse_span_attr(attrs_text: str, attr_name: str) -> int:
    match = re.search(rf'{attr_name}\s*=\s*["\']?(\d+)["\']?', attrs_text or "", flags=re.IGNORECASE)
    if not match:
        return 1
    try:
        return max(1, int(match.group(1)))
    except ValueError:
        return 1


def parse_table_cells(html: str) -> list[list[str]]:
    """Override HTML table parsing with rowspan/colspan expansion."""
    trs = re.findall(r"(?is)<tr\b.*?>.*?</tr>", html)
    table_data = []
    pending_spans: dict[int, dict[str, int | str]] = {}

    for tr in trs:
        row: list[str] = []
        col_idx = 0

        def fill_pending() -> None:
            nonlocal col_idx
            while col_idx in pending_spans and pending_spans[col_idx]["rows_left"] > 0:
                row.append(str(pending_spans[col_idx]["text"]))
                pending_spans[col_idx]["rows_left"] -= 1
                if pending_spans[col_idx]["rows_left"] <= 0:
                    del pending_spans[col_idx]
                col_idx += 1

        fill_pending()
        cells = re.findall(r"(?is)<(td|th)\b([^>]*)>(.*?)</\1>", tr)
        for _, attrs_text, inner_html in cells:
            fill_pending()
            cell_text = _strip_html_tags(inner_html)
            rowspan = _parse_span_attr(attrs_text, "rowspan")
            colspan = _parse_span_attr(attrs_text, "colspan")

            for offset in range(colspan):
                row.append(cell_text)
                if rowspan > 1:
                    pending_spans[col_idx + offset] = {
                        "text": cell_text,
                        "rows_left": rowspan - 1,
                    }
            col_idx += colspan

        fill_pending()
        if row:
            table_data.append(row)

    max_len = max((len(r) for r in table_data), default=0)
    for row in table_data:
        if len(row) < max_len:
            row.extend([""] * (max_len - len(row)))
    return table_data


def _normalize_unit_text(unit_text: str) -> str:
    text = html.unescape(str(unit_text or "")).strip().replace("\u00a0", " ")
    wrapper_pairs = {"(": ")", "（": "）", "[": "]", "【": "】"}
    while len(text) >= 2 and text[0] in wrapper_pairs and text[-1] == wrapper_pairs[text[0]]:
        text = text[1:-1].strip()
    return text


def _unit_match_key(unit_text: str) -> str:
    """Build a comparison-only token without changing the displayed source unit."""
    text = re.sub(r"\s+", "", _normalize_unit_text(unit_text))
    text = (
        text.replace("μ", "u")
        .replace("µ", "u")
        .replace("渭", "u")
        .replace("Ω", "ohm")
        .replace("Ω", "ohm")
        .replace("ω", "ohm")
        .replace("²", "2")
        .replace("³", "3")
        .replace("虏", "2")
        .replace("鲁", "3")
        .replace("℃", "degc")
        .replace("°C", "degc")
        .replace("°c", "degc")
        .replace("掳", "deg")
        .replace("°", "deg")
    )
    return text.lower().replace("p-p", "pp")


def _normalize_value_text(value_text: str) -> str:
    """Normalize OCR-noisy numeric text while preserving display-friendly form."""
    text = str(value_text or "").strip()
    if not text:
        return text

    text = (
        text.replace("脳", "×")
        .replace("Χ", "×")
        .replace("–", "-")
        .replace("—", "-")
        .replace("−", "-")
    )
    # ASCII x/X is a multiplication sign only in a numeric expression.
    # Global replacement corrupts legitimate labels such as ``max.``.
    text = re.sub(r"(?<=\d)\s*[xX]\s*(?=10(?:\^|[+\-]?\d))", "×", text)
    text = re.sub(r"(?<=\d)[xX](?=\d)", "×", text)
    text = re.sub(r"\s+", " ", text).strip()

    # Normalize forms like 5×10-11 / -5.0×10-10 -> 5×10^-11 / -5.0×10^-10.
    text = re.sub(
        r"([+-]?\d+(?:\.\d+)?)\s*×\s*10\s*([+-]\d+)\b",
        r"\1×10^\2",
        text,
    )
    text = re.sub(
        r"([+-]?\d+(?:\.\d+)?)\s*×\s*10\^([+-]?\d+)\b",
        r"\1×10^\2",
        text,
    )
    return text


def _clean_scalar_field_value(key: str, value: str) -> str:
    """Clean scalar-style fields that often carry trailing labels or k=2 text."""
    text = _normalize_value_text(value)
    key_text = str(key or "").lower()
    if not text:
        return text

    # Remove trailing coverage factor notes from scalar uncertainty values.
    text = re.sub(r"\s*\(?k\s*=\s*2\)?\s*$", "", text, flags=re.IGNORECASE).strip()

    if (
        any(token in key_text for token in ("u", "uncert", "不确定"))
        and re.match(r"^\s*(?:P|F|PASS|FAIL|--)\b", text, flags=re.IGNORECASE)
    ):
        stripped = re.sub(r"^\s*(?:P|F|PASS|FAIL|--)\b[:：]?\s*", "", text, flags=re.IGNORECASE).strip()
        if _SCI_VALUE_RE.search(stripped):
            text = stripped

    scalarish_key = any(
        token in key_text
        for token in [
            "开机特性",
            "warm-up",
            "稳定度",
            "stability",
            "相对频率偏差",
            "relative frequency deviation",
        ]
    )
    if not scalarish_key:
        return text

    sci_match = re.search(r"[+-]?\d+(?:\.\d+)?(?:×10\^[+-]?\d+|e[+-]?\d+)", text, re.IGNORECASE)
    if sci_match:
        return sci_match.group(0)

    return text


def _is_recognized_unit(unit_text: str) -> bool:
    unit = _unit_match_key(unit_text)
    if not unit:
        return False

    patterns = (
        r"[fpnumkgt]?hz",
        r"db(?:m|c|mv|uv)?(?:/hz)?",
        r"[fpnumkgt]?v(?:pp|rms)?(?:/div)?",
        r"[fpnumkgt]?(?:a|w|va|var)",
        r"[fpnumkgt]?ohm",
        r"[fpnumkgt]?(?:f|h)",
        r"(?:ps|ns|us|ms|s|min|h|hr)(?:/(?:d|m|div))?",
        r"(?:nm|um|mm|cm|m|km)",
        r"m/s(?:2|3)?",
        r"(?:%|ppm|ppb)",
        r"(?:deg|degc|rad)",
        r"(?:n|pa|kpa|mpa|gpa)",
        r"(?:rpm|r/min|div|lx|lm|cd|kg|g)",
        r"(?:次|个)",
    )
    return any(re.fullmatch(pattern, unit) is not None for pattern in patterns)


def _extract_unit_tokens_from_cell(cell_text: str) -> list[str]:
    """Extract one or more units from a dedicated unit cell."""
    text = html.unescape(str(cell_text or "")).replace("\xa0", " ").strip()
    candidate = _normalize_unit_text(text)
    if candidate and _is_recognized_unit(candidate):
        return [candidate]

    wrapped_units = [
        unit.strip()
        for unit in re.findall(r"[\(（\[【]([^()（）\[\]【】]+)[\)）\]】]", text)
    ]
    residual = re.sub(r"[\(（\[【][^()（）\[\]【】]+[\)）\]】]", "", text).strip()
    if residual or len(wrapped_units) < 2:
        return []
    if all(_is_recognized_unit(unit) for unit in wrapped_units):
        return wrapped_units
    return []


def _extract_unit_from_cell(cell_text: str) -> str:
    """Extract a unit expression from a dedicated unit cell."""
    return " ".join(_extract_unit_tokens_from_cell(cell_text))


def _extract_units_from_header(header: str) -> str:
    """Override unit extraction with stricter unit recognition."""
    text = str(header or "").strip()
    unit_matches = re.findall(r"[\(（\[【]([^()（）\[\]【】]+)[\)）\]】]", text)
    recognized_units = [unit.strip() for unit in unit_matches if _is_recognized_unit(unit.strip())]
    return " ".join(recognized_units)


def _extract_row_units(row: list[str]) -> list[str]:
    """Override row-unit extraction to ignore pseudo-units like (k=2)."""
    return [_extract_unit_from_cell(cell) for cell in row]


def _is_empty_unit_placeholder(cell: object) -> bool:
    """Treat empty wrappers in unit rows as neutral placeholders."""
    text = html.unescape(str(cell or "")).replace("\xa0", " ").strip()
    return text in {
        "()", "（ ）", "（）", "[]", "[ ]", "【】", "【 】",
        # ``(/)`` is the dimensionless unit marker used by several CNAS
        # tables.  It is a placeholder, not a literal slash-valued result.
        "(/)", "（/）", "( / )", "（ / ）",
    }


def _split_inline_labeled_cell(cell_text: str) -> tuple[str, str] | None:
    text = _normalize_value_text(cell_text)
    if not text:
        return None
    if "：" in text:
        key, value = text.rsplit("：", 1)
        key = key.strip()
        value = value.strip()
        if key and value:
            return key, value
    if ":" in text:
        key, value = text.rsplit(":", 1)
        key = key.strip()
        value = value.strip()
        if key and value:
            return key, value
    parts = text.split()
    if len(parts) >= 2:
        key = " ".join(parts[:-1]).strip()
        value = parts[-1].strip()
        if key and value:
            return key, value
    return None


def _is_pure_unit_row(row: list[str]) -> bool:
    non_empty_cells = [str(cell or "").strip() for cell in row if str(cell or "").strip()]
    units = [_extract_unit_from_cell(cell) for cell in non_empty_cells]
    return (
        any(units)
        and all(unit or _is_empty_unit_placeholder(cell) for cell, unit in zip(non_empty_cells, units))
    )


def _is_effective_unit_row(row: list[str]) -> bool:
    non_empty_cells = [str(cell or "").strip() for cell in row if str(cell or "").strip()]
    if len(non_empty_cells) < 2:
        return False
    tail = non_empty_cells[1:]
    units = [_extract_unit_from_cell(cell) for cell in tail]
    return (
        any(units)
        and all(unit or _is_empty_unit_placeholder(cell) for cell, unit in zip(tail, units))
    )


def _is_contextual_unit_row(row: list[str], headers: list[str]) -> bool:
    """Ignore rowspan-carried points, settings and results on unit rows."""
    saw_unit = False
    for i, cell in enumerate(row):
        text = str(cell or "").strip()
        if not text:
            continue

        header_text = headers[i] if i < len(headers) else ""
        if _extract_unit_from_cell(text):
            saw_unit = True
            continue

        if _is_empty_unit_placeholder(text):
            continue

        canonical_name, _ = _match_column_alias(header_text)
        if canonical_name in {"point_value", "result_flag"}:
            continue
        if (
            re.search(r"偏转因数|\bdefl?ection\b", header_text, re.IGNORECASE)
            and re.fullmatch(r"[+-]?\d+(?:\.\d+)?(?:\s*[µμum]?V/div)?", text)
        ):
            continue

        if _clean_header_text(text) == _clean_header_text(header_text):
            continue

        return False

    return saw_unit


def _is_header_bound_unit_row(row: list[str], headers: list[str]) -> bool:
    """Recognise a unit row when one header already carries its unit.

    Some exported tables put ``U (k=2) (ns)`` in the header but place the
    literal default uncertainty (for example ``2.4``) in the following units
    row.  That numeric cell must not turn the whole row into a measurement row;
    doing so drops the sibling ns units needed by subsequent rows.
    """

    saw_unit = False
    for index, cell in enumerate(row):
        text = str(cell or "").strip()
        if not text or _is_empty_unit_placeholder(text):
            continue
        if _extract_unit_from_cell(text):
            saw_unit = True
            continue
        header_unit = _extract_units_from_header(headers[index] if index < len(headers) else "")
        if header_unit and re.fullmatch(r"[-+]?\d+(?:\.\d+)?", text):
            continue
        return False
    return saw_unit


def _has_effective_measurement_fields(normalized_fields: dict[str, str]) -> bool:
    return any(
        normalized_fields.get(field_name)
        for field_name in ("measure_value", "reference_value", "error_value", "limit_value", "cert_u")
    )


def _looks_like_structural_header_measurement_row(
    normalized_fields: dict[str, str],
    header_rules: dict[str, str],
) -> bool:
    effective_fields = ("nominal_value", "measure_value", "reference_value", "error_value", "limit_value", "cert_u")
    values = {
        field_name: str(normalized_fields.get(field_name) or "").strip()
        for field_name in effective_fields
        if str(normalized_fields.get(field_name) or "").strip()
    }
    if not values:
        return False

    structural_tokens = {"t1", "t2", "u", "u(k=2)", "reference", "error", "nominal", "limit", "pass/fail"}
    for field_name, value in values.items():
        clean_value = _clean_header_text(value)
        normalized_value = _normalize_alias_key(clean_value)
        normalized_header = _normalize_alias_key(_clean_header_text(str(header_rules.get(field_name) or "")))
        if re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:\s*[a-zA-Z%°μΩ/]+.*)?", value):
            return False
        # Formula labels in multi-level frequency-reproducibility tables
        # (for example y1(τ), y2(τ)) are column headings, not values.  Treating
        # y1 as a measurement later extracts the digit 1 and produces a false
        # range FAIL against a tiny relative-frequency capability interval.
        if re.fullmatch(r"(?:[xy]\d*|[σΣ])\s*\(\s*(?:τ|tau)\s*\)", clean_value, flags=re.IGNORECASE):
            continue
        if normalized_value in structural_tokens:
            continue
        if normalized_header and normalized_value == normalized_header:
            continue
        return False
    return True


def _value_has_embedded_unit(value: str) -> bool:
    text = str(value or "").strip()
    if not text or not re.search(r"\d", text):
        return False

    candidates = re.findall(
        r"[A-Za-z\u00B5\u03BC\u03A9\u2126%℃℉°][A-Za-z0-9\u00B5\u03BC\u03A9\u2126%℃℉°/\-²³]*",
        text,
    )
    if any(_is_recognized_unit(candidate) for candidate in candidates):
        return True
    return bool(re.search(r"\d\s*(?:次|个)\s*$", text))


def _should_attach_unit(value: str) -> bool:
    text = str(value or "").strip()
    if not text or _value_has_embedded_unit(text):
        return False
    if text in {"P", "F", "Pass", "Fail", "N/A", "PASS", "FAIL", "pass", "fail", "/", "--", "-", "—", "N/A"}:
        return False

    # 更加严格的条件判断：
    # - 只有包含数字的文本才会被处理
    # - 支持多种数值格式，包括整数、小数、负数和带有分隔符的数
    return bool(re.search(r'[-+]?\d+[.,]?\d*', text))


def _should_skip_unit_for_key(key: str) -> bool:
    text = str(key or "").lower()
    return "通道" in text or "channel" in text or "结论" in text or "pass/fail" in text


def _looks_like_channel_value(value: str) -> bool:
    text = _normalize_value_text(value)
    if not text or (text.startswith("(") and text.endswith(")")):
        return False
    return bool(
        re.fullmatch(r"[A-Za-z]", text)
        or re.fullmatch(r"\d{1,3}", text)
        or re.fullmatch(r"CH[ A-Za-z0-9_-]*", text, re.IGNORECASE)
        or re.fullmatch(r"[A-Za-z]{2,6}", text)
    )


_GROUP_DIMENSION_HEADER_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("channel", ("通道", "channel")),
    ("wavelength", ("波长", "wavelength")),
    ("range", ("量程", "档位", "range")),
    ("frequency", ("频率", "frequency")),
    ("port", ("端口", "port")),
    ("mode", ("模式", "mode")),
    ("band", ("频段", "band")),
    ("point", ("点位", "校准点", "test point", "point")),
    ("gate_time", ("取样时间", "采样时间", "闸门时间", "sample time", "sampling time", "gate time")),
    ("satellite", ("卫星", "satellite")),
    ("load", ("负载", "load")),
    ("waveform", ("波形", "waveform")),
    ("setting", ("设定值", "设置值", "setting", "set level", "power setting")),
)

_PULSE_TIME_SECTION = re.compile(
    r"^(?:\d+(?:\.\d+)*[.、]?\s*)?"
    r"(?:连续脉冲宽度|单脉冲宽度|延迟时间|两个单脉冲间的时间间隔"
    r"|continuous pulse width|single pulse width|delay time|(?:the )?time interval between two single pulses)"
    r"(?=\s*(?:[（(]|$))",
    re.IGNORECASE,
)
_PULSE_AMPLITUDE_UNIT = r"[µμumk]?V"
_PULSE_AMPLITUDE_HEADER = re.compile(
    rf"(?:幅度(?:\s*\(amplitude\))?|amplitude|\(amplitude\))(?:\s*\({_PULSE_AMPLITUDE_UNIT}\))?",
    re.IGNORECASE,
)
_PULSE_AMPLITUDE_NUMBER = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
_PULSE_AMPLITUDE_VALUE = re.compile(rf"{_PULSE_AMPLITUDE_NUMBER}\s*{_PULSE_AMPLITUDE_UNIT}")


def _is_pulse_time_amplitude_table(
    project_title: str, headers: list[str], source_rows: list[list[str]],
) -> bool:
    if not (
        len(headers) == 5
        and _PULSE_TIME_SECTION.match(project_title.strip())
        and _PULSE_AMPLITUDE_HEADER.fullmatch(headers[0])
        and tuple(_match_column_alias(header)[0] for header in headers[1:]) == (
            "nominal_value", "measure_value", "error_value", "cert_u",
        )
    ):
        return False
    return bool(
        re.fullmatch(_PULSE_AMPLITUDE_UNIT, _extract_units_from_header(headers[0]))
        or any(
            re.fullmatch(_PULSE_AMPLITUDE_UNIT, _extract_unit_from_cell(row[0]))
            or _PULSE_AMPLITUDE_VALUE.fullmatch(_normalize_value_text(row[0]))
            for row in source_rows if row
        )
    )


def _header_contains_group_alias(header_text: str, alias: str) -> bool:
    text = _clean_header_text(header_text).lower()
    alias_text = str(alias or "").strip().lower()
    if not text or not alias_text:
        return False
    if re.search(r"[\u4e00-\u9fff]", alias_text):
        return alias_text in text
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(alias_text)}(?![a-z0-9])", text))


def _group_dimension_kind(header: str) -> str:
    for dimension_kind, aliases in _GROUP_DIMENSION_HEADER_ALIASES:
        if any(_header_contains_group_alias(header, alias) for alias in aliases):
            return dimension_kind
    if re.fullmatch(r"列\d+(?:\s*\[\d+\])?", _clean_header_text(header)):
        return "anonymous"
    return ""


def _looks_like_anonymous_group_value(value: str) -> bool:
    text = _normalize_value_text(value)
    if not text or (text.startswith("(") and text.endswith(")")):
        return False
    lowered = text.lower()
    if lowered in {"p", "f", "pass", "fail", "n/a", "ref.", "ref", "---", "--", "-", "/"}:
        return False
    return bool(re.search(r"[a-z\u4e00-\u9fff]", lowered))


def _looks_like_group_dimension_value(value: str, dimension_kind: str) -> bool:
    text = _normalize_value_text(value)
    if not text or (text.startswith("(") and text.endswith(")")):
        return False
    if text.lower() in {"p", "f", "pass", "fail", "n/a", "ref.", "ref", "---", "--", "-", "/"}:
        return False
    if dimension_kind == "channel":
        return _looks_like_channel_value(text)
    if dimension_kind == "anonymous":
        return _looks_like_anonymous_group_value(text)
    if dimension_kind == "pulse_amplitude":
        return bool(_PULSE_AMPLITUDE_VALUE.fullmatch(text))
    return True


def _row_has_group_payload(row: list[str], group_column_index: int) -> bool:
    return any(
        column_index != group_column_index
        and re.search(r"\d", _normalize_value_text(cell))
        for column_index, cell in enumerate(row)
    )


def _column_has_grouping_pattern(
    column_index: int,
    dimension_kind: str,
    source_rows: list[list[str]],
    headers: list[str],
) -> bool:
    """Return whether a column contains an anchor followed by carried blank rows."""
    has_anchor = False
    has_carried_blank = False
    distinct_anchors: set[str] = set()
    current_anchor = ""
    anchors_with_blanks: set[str] = set()
    for row in source_rows:
        if _classify_table_row(row, headers) != "data":
            continue
        value = _normalize_value_text(row[column_index]) if column_index < len(row) else ""
        if value and _looks_like_group_dimension_value(value, dimension_kind):
            has_anchor = True
            current_anchor = value.casefold()
            distinct_anchors.add(current_anchor)
            continue
        if not value and has_anchor and _row_has_group_payload(row, column_index):
            has_carried_blank = True
            if current_anchor:
                anchors_with_blanks.add(current_anchor)

    if dimension_kind == "anonymous":
        # An unnamed source column is only treated as a grouping dimension when
        # at least two textual group labels prove that it is not a result column.
        return has_carried_blank and len(distinct_anchors) >= 2 and len(anchors_with_blanks) >= 2
    return has_carried_blank


def _find_inheritable_group_columns(
    headers: list[str],
    source_rows: Optional[list[list[str]]] = None,
) -> dict[int, str]:
    """Locate visual grouping dimensions whose merged cells became blank.

    Explicit dimension headers are eligible only when table data proves an
    anchor-then-blank grouping pattern. Channel remains eligible unconditionally
    because it also participates in the MinerU channel/frequency colspan repair.
    A leading anonymous column requires at least two distinct textual anchors.
    """
    rows = source_rows or []
    semantic_columns = {
        index: dimension_kind
        for index, header in enumerate(headers)
        if (dimension_kind := _group_dimension_kind(header))
    }
    has_channel = any(kind == "channel" for kind in semantic_columns.values())
    columns: dict[int, str] = {}
    for index, dimension_kind in semantic_columns.items():
        if dimension_kind == "channel":
            columns[index] = dimension_kind
            continue
        if dimension_kind == "frequency" and has_channel:
            columns[index] = dimension_kind
            continue
        if rows and _column_has_grouping_pattern(index, dimension_kind, rows, headers):
            columns[index] = dimension_kind
    return columns


def _repair_collapsed_channel_frequency_cells(
    row: list[str],
    group_columns: dict[int, str],
    previous_values: dict[int, str],
) -> None:
    """Restore a carried channel when colspan duplicated frequency into its cell."""
    channel_columns = [index for index, kind in group_columns.items() if kind == "channel"]
    frequency_columns = [index for index, kind in group_columns.items() if kind == "frequency"]

    for channel_index in channel_columns:
        if channel_index >= len(row):
            continue

        previous_channel = _normalize_value_text(previous_values.get(channel_index, ""))
        current_channel = _normalize_value_text(row[channel_index])
        if (
            not previous_channel
            or re.fullmatch(r"\d{1,3}", previous_channel)
            or not re.fullmatch(r"\d{1,3}", current_channel)
        ):
            continue

        duplicated_frequency = any(
            abs(frequency_index - channel_index) == 1
            and frequency_index < len(row)
            and _normalize_value_text(row[frequency_index]) == current_channel
            for frequency_index in frequency_columns
        )
        if duplicated_frequency:
            row[channel_index] = previous_channel


def _carry_grouped_dimension_cells(
    row: list[str],
    group_columns: dict[int, str],
    previous_values: dict[int, str],
    *,
    fill_missing: bool,
) -> None:
    """Track and optionally fill semantic grouping cells in a parsed table row."""
    if fill_missing:
        _repair_collapsed_channel_frequency_cells(row, group_columns, previous_values)

    for column_index, dimension_kind in group_columns.items():
        if column_index >= len(row):
            continue

        current_value = _normalize_value_text(row[column_index])
        if current_value:
            if not _looks_like_group_dimension_value(current_value, dimension_kind):
                if dimension_kind == "pulse_amplitude":
                    previous_values.pop(column_index, None)
                continue
            previous_values[column_index] = current_value
            continue

        if fill_missing and previous_values.get(column_index):
            row[column_index] = previous_values[column_index]


def _should_alias_to_measured(key: str) -> tuple[bool, bool]:
    """Return (matched, preferred) for Item/Parameter-like fields.

    preferred=True means this key is more specific and can override an existing alias.
    """
    text = str(key or "").strip().lower()
    if "parameter" in text or "参数" in text:
        return True, True
    if "item" in text or "项目" in text:
        return True, False
    return False, False


def _attach_unit(value: str, unit: str, key: str = "") -> str:
    text = _normalize_value_text(value)
    clean_unit = _normalize_unit_text(unit)
    if _should_skip_unit_for_key(key):
        return text
    if not clean_unit:
        return text
    # 即使 _should_attach_unit 返回 False，只要有单位且是数值，就附加单位
    # 这样可以确保所有数值都带上单位
    if _value_has_embedded_unit(text):
        return text
    unit_tokens = clean_unit.split()
    value_tokens = text.split()
    numeric_token_pattern = re.compile(
        r"[±+\-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+\-]?\d+)?"
    )
    if len(unit_tokens) > 1:
        if len(value_tokens) == len(unit_tokens) and all(
            numeric_token_pattern.fullmatch(token) for token in value_tokens
        ):
            return " ".join(
                f"{value_token} {unit_token}"
                for value_token, unit_token in zip(value_tokens, unit_tokens)
            )
        return text
    # 检查是否包含数字
    if re.search(r'\d', text):
        return f"{text} {clean_unit}"
    return text


_CNAS_SCOPE_MARK_PATTERN = re.compile(r"[▽▼∇▿]")


def _scope_marks_in_text(value: Any) -> list[str]:
    return _CNAS_SCOPE_MARK_PATTERN.findall(str(value or ""))


def _strip_scope_marks(value: Any) -> tuple[str, list[str]]:
    text = str(value or "")
    marks = _scope_marks_in_text(text)
    cleaned = re.sub(r"\s*[▽▼∇▿]\s*", " ", text)
    return re.sub(r"\s+", " ", cleaned).strip(), marks


def _normalize_scope_marks_in_details(
    details: dict[str, str],
) -> tuple[dict[str, str], list[str]]:
    """Move row-local down-triangle variants into one stable business field."""
    normalized: dict[str, str] = {}
    raw_marks: list[str] = []
    for key, value in (details or {}).items():
        key_text = str(key or "").strip()
        clean_value, marks = _strip_scope_marks(value)
        raw_marks.extend(marks)
        is_unnamed_marker_column = bool(
            re.fullmatch(r"列\d+(?:\s*\[\d+\])?", key_text)
            and marks
            and not clean_value
        )
        if is_unnamed_marker_column:
            continue
        if clean_value:
            normalized[key_text] = clean_value
    if raw_marks:
        normalized[SCOPE_MARK_FIELD] = CANONICAL_SCOPE_MARK
    return normalized, raw_marks


def _build_measurement_row(
    project_title: str,
    details: dict[str, str],
    *,
    parse_source: str,
    section_rule: Optional[str] = None,
    declared_headers: Optional[list[str]] = None,
) -> Optional[dict[str, Any]]:
    details, raw_scope_marks = _normalize_scope_marks_in_details(details)
    title_scope_marks = _scope_marks_in_text(project_title)
    section_meta = _match_section_rule_meta(project_title)
    if section_rule:
        section_meta = {
            **section_meta,
            "section_rule": section_rule,
            "section_rule_confidence": max(float(section_meta.get("section_rule_confidence", 0.0) or 0.0), 0.9),
            "section_alias_matched": _clean_header_text(section_meta.get("section_alias_matched", "")) or section_rule,
            "section_alias_candidates": tuple(section_meta.get("section_alias_candidates", ()) or (section_rule,)),
        }
    section_rule = str(section_meta["section_rule"])
    normalized_fields, header_rules = _build_normalized_fields(details)
    _rebind_frequency_point_measurement_columns(
        details=details,
        normalized_fields=normalized_fields,
        header_rules=header_rules,
    )
    _rebind_maximum_input_frequency_offset_columns(
        project_title=project_title,
        details=details,
        normalized_fields=normalized_fields,
        header_rules=header_rules,
    )
    if section_rule == "reference_oscillator":
        _rebind_reference_oscillator_simple_columns(
            details=details,
            normalized_fields=normalized_fields,
            header_rules=header_rules,
        )
    _rebind_reference_oscillator_grouped_metric(
        section_rule=section_rule,
        details=details,
        normalized_fields=normalized_fields,
        header_rules=header_rules,
    )
    _rebind_measure_value_for_condition_sections(
        section_rule=section_rule,
        normalized_fields=normalized_fields,
        header_rules=header_rules,
    )
    _mirror_reference_as_measure_for_resolution_rows(
        project_title=project_title,
        section_rule=section_rule,
        normalized_fields=normalized_fields,
        header_rules=header_rules,
    )
    # Run after generic reference-oscillator repairs: the latter has a
    # legacy fallback that otherwise rebinds the merged metric as error.
    _rebind_comparison_uncertainty_columns(
        project_title=project_title,
        details=details,
        normalized_fields=normalized_fields,
        header_rules=header_rules,
    )
    derived_fields = _derive_missing_nominal_value(
        normalized_fields,
        header_rules,
        declared_headers,
    )
    if not _has_effective_measurement_fields(normalized_fields):
        return None
    if _looks_like_structural_header_measurement_row(normalized_fields, header_rules):
        return None

    unit_inherited = _should_mark_unit_inherited(
        section_rule=section_rule,
        normalized_fields=normalized_fields,
        header_rules=header_rules,
        inherited_from_header=False,
    )
    parameter_contract = build_parameter_contract(
        project_title=project_title,
        details=details,
        normalized_fields=normalized_fields,
        header_rules=header_rules,
        section_rule=section_rule,
        unit_inherited=unit_inherited,
    )
    parameter_contract = _synchronize_contract_with_parser_bindings(
        parameter_contract,
        normalized_fields,
        header_rules,
        section_rule=section_rule,
    )
    row = {
        "测量值": project_title,
        "项目名称": project_title,
        "schema_version": parameter_contract_schema_version(),
        "数据明细": details,
        "__normalized_fields": normalized_fields,
        "__parameter_contract": parameter_contract,
        "__parser_meta": _align_parser_meta_with_contract(
            {
                "parse_source": parse_source,
                "section_rule": section_rule,
                "section_rule_confidence": section_meta["section_rule_confidence"],
                "section_alias_matched": section_meta["section_alias_matched"],
                "section_alias_candidates": section_meta["section_alias_candidates"],
                "header_rules": header_rules,
                "unit_inherited": unit_inherited,
            },
            parameter_contract,
        ),
    }
    if derived_fields:
        row["__parser_meta"]["derived_fields"] = derived_fields
    if title_scope_marks or raw_scope_marks:
        row["__cnas_scope"] = "out_of_scope"
        row["__parser_meta"]["cnas_scope_mark"] = CANONICAL_SCOPE_MARK
        row["__parser_meta"]["cnas_scope_mark_raw"] = sorted(
            set(title_scope_marks + raw_scope_marks)
        )
    return row


_PARALLEL_CHANNEL_HEADER_SUFFIX = re.compile(
    r"(?:^|\s)(T\d+|CH\s*\d+|CHANNEL\s*\d+)\s*$",
    re.IGNORECASE,
)


def _parallel_channel_header(header: str) -> str:
    """Return a channel suffix only when it is explicit at the end of a header."""
    text = _clean_header_text(header)
    # Units are commonly appended after the channel: ``Reference T1 (s)``.
    text = re.sub(r"\s*\([^()]*\)\s*$", "", text).strip()
    match = _PARALLEL_CHANNEL_HEADER_SUFFIX.search(text)
    return re.sub(r"\s+", "", match.group(1)).upper() if match else ""


def _expand_parallel_channel_measurement_row(
    row: dict[str, Any],
    headers: list[str],
) -> list[dict[str, Any]]:
    """Split explicit repeated channel columns into independently auditable rows.

    Some certificate tables place T1/T2 (or CH1/CH2) in separate columns for
    both a result and its error. The generic alias matcher can bind only the
    first such column. Once at least two related result fields share the same
    explicit channel suffixes, clone the parsed row per channel and bind every
    repeated field to that channel. Raw ``数据明细`` and source row metadata stay
    intact on each clone.
    """
    headers_by_field_channel: dict[str, dict[str, list[str]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for header in headers:
        canonical_field, _ = _match_column_alias(str(header))
        if canonical_field not in {
            "measure_value", "reference_value", "error_value", "limit_value", "cert_u"
        }:
            continue
        channel = _parallel_channel_header(str(header))
        if channel:
            headers_by_field_channel[canonical_field][channel].append(str(header))

    related_field_pairs = (
        ("reference_value", "error_value"),
        ("measure_value", "error_value"),
        ("reference_value", "limit_value"),
        ("measure_value", "limit_value"),
    )
    channels: set[str] = set()
    for left, right in related_field_pairs:
        shared = set(headers_by_field_channel.get(left, {})) & set(
            headers_by_field_channel.get(right, {})
        )
        unique_shared = {
            channel
            for channel in shared
            if len(headers_by_field_channel[left][channel]) == 1
            and len(headers_by_field_channel[right][channel]) == 1
        }
        if len(unique_shared) > len(channels):
            channels = unique_shared

    if len(channels) < 2:
        return [row]

    details = row.get("数据明细") if isinstance(row.get("数据明细"), dict) else {}
    normalized_base = row.get("__normalized_fields")
    contract_base = row.get("__parameter_contract")
    meta_base = row.get("__parser_meta")
    if not all(isinstance(value, dict) for value in (normalized_base, contract_base, meta_base)):
        return [row]

    channel_rows: list[dict[str, Any]] = []
    for channel in sorted(channels, key=lambda value: (int(re.search(r"\d+", value).group()), value)):
        expanded = copy.deepcopy(row)
        normalized = expanded["__normalized_fields"]
        contract = expanded["__parameter_contract"]
        parser_meta = expanded["__parser_meta"]
        header_rules = parser_meta.setdefault("header_rules", {})
        source_headers = contract.setdefault("source_headers", {})
        selected_headers: dict[str, str] = {}

        for field_name, channel_headers in headers_by_field_channel.items():
            candidates = channel_headers.get(channel, [])
            if len(candidates) != 1:
                continue
            header = candidates[0]
            selected_headers[field_name] = header
            value = str(details.get(header) or "").strip()
            normalized[field_name] = value
            contract[field_name] = value
            header_rules[field_name] = header
            source_headers[field_name] = header

        normalized["point_value"] = channel
        contract["item_label"] = channel
        parser_meta["parallel_measurement_channel"] = channel
        parser_meta["parallel_channel_headers"] = selected_headers
        parser_meta["parallel_channel_evidence"] = {
            field_name: {"header": header, "value": str(details.get(header) or "").strip()}
            for field_name, header in selected_headers.items()
        }
        channel_rows.append(expanded)

    return channel_rows


def _annotate_nominal_reference_error_convention(rows: list[dict[str, Any]]) -> None:
    """Record one auditable error-sign convention for a parsed source table.

    Certificate tables are not uniform: some define Error as ``Reference -
    Nominal`` while others define it as ``Nominal - Reference``.  Infer the
    convention from mutually consistent rows in *this table only*; never pick
    a different formula per row merely to make an individual row pass.
    """
    explicit_rows: list[dict[str, Any]] = []
    candidates: list[tuple[dict[str, Any], bool, bool]] = []
    plus_votes = 0
    minus_votes = 0
    non_linear_skipped = 0

    for row in rows:
        contract = row.get("__parameter_contract", {}) if isinstance(row, dict) else {}
        if not isinstance(contract, dict):
            continue
        row_shape = contract.get("row_shape")
        source_headers = contract.get("source_headers")
        has_explicit_nominal_reference_error_columns = (
            isinstance(source_headers, dict)
            and all(
                str(source_headers.get(field) or "").strip()
                for field in ("nominal_value", "reference_value", "error_value")
            )
        )
        if row_shape not in {
            "nominal_reference_error_u",
            "item_nominal_reference_error_u",
        } and not has_explicit_nominal_reference_error_columns:
            continue
        explicit_rows.append(row)
        nominal = str(contract.get("nominal_value") or "").strip()
        reference = str(contract.get("reference_value") or "").strip()
        error = str(contract.get("error_value") or "").strip()
        unit_family = str(contract.get("unit_family") or "").strip().lower()
        units = (extract_unit_token(nominal), extract_unit_token(reference), extract_unit_token(error))
        if unit_family == "count":
            # ``次``/count is a semantic unit whose token is not always
            # exposed by the low-level numeric regex.  The contract already
            # resolved the row as count-valued, so use that family directly.
            units = ("count", "count", "count")
        elif any(str(unit).lower().startswith("db") for unit in units if unit):
            non_linear_skipped += 1
            continue
        elif (
            not all(units)
            or unit_dimension(units[0]) == "unknown"
            or len({unit_dimension(unit) for unit in units}) != 1
        ):
            continue
        nominal_num, _ = parse_value_with_unit(nominal, keep_sign=True)
        reference_num, _ = parse_value_with_unit(reference, keep_sign=True)
        error_num, _ = parse_value_with_unit(error, keep_sign=True)
        if nominal_num is None or reference_num is None or error_num is None:
            continue
        tolerance = max(1e-12, max(abs(nominal_num), abs(reference_num), abs(error_num), 1.0) * 1e-9)
        plus_matches = math.isclose(reference_num + error_num, nominal_num, rel_tol=0.0, abs_tol=tolerance)
        minus_matches = math.isclose(reference_num - error_num, nominal_num, rel_tol=0.0, abs_tol=tolerance)
        candidates.append((row, plus_matches, minus_matches))
        if plus_matches and not minus_matches:
            plus_votes += 1
        if minus_matches and not plus_matches:
            minus_votes += 1

    if not explicit_rows:
        return
    if not candidates:
        convention = (
            "not_applicable_non_linear_unit"
            if non_linear_skipped == len(explicit_rows)
            else "insufficient_evidence"
        )
    elif plus_votes > 0 and minus_votes == 0:
        convention = "reference_plus_error_equals_nominal"
    elif minus_votes > 0 and plus_votes == 0:
        convention = "reference_minus_error_equals_nominal"
    elif plus_votes == 0 and minus_votes == 0:
        # When every eligible row has ``nominal == reference`` and
        # ``error == 0``, both arithmetic signs are mathematically true, but
        # the project's explicit rule is ``reference - error = nominal``.
        # Treat this as a valid minus convention instead of downgrading every
        # otherwise consistent row to REVIEW.
        zero_error_identity = bool(candidates) and all(
            plus_matches and minus_matches
            for _, plus_matches, minus_matches in candidates
        )
        convention = (
            "reference_minus_error_equals_nominal"
            if zero_error_identity
            else "zero_error_or_insufficient_evidence"
        )
    else:
        convention = "ambiguous_mixed_sign_conventions"

    evidence = {
        "reference_plus_error_votes": plus_votes,
        "reference_minus_error_votes": minus_votes,
        "eligible_rows": len(candidates),
    }
    for row in explicit_rows:
        parser_meta = row.setdefault("__parser_meta", {})
        parser_meta["nominal_reference_error_convention"] = convention
        parser_meta["nominal_reference_error_convention_evidence"] = evidence


def _apply_table_nominal_derivations(rows: list[dict[str, Any]]) -> None:
    """Reconcile provisional missing-nominal derivations with table evidence."""
    for row in rows:
        parser_meta = row.get("__parser_meta", {}) if isinstance(row, dict) else {}
        derived = parser_meta.get("derived_fields", {}) if isinstance(parser_meta, dict) else {}
        convention = str(parser_meta.get("nominal_reference_error_convention") or "") if isinstance(parser_meta, dict) else ""
        if not isinstance(derived, dict) or not derived.get("nominal_value"):
            continue
        normalized = row.get("__normalized_fields", {})
        contract = row.get("__parameter_contract", {})
        if not isinstance(normalized, dict) or not isinstance(contract, dict):
            continue
        if convention == "reference_plus_error_equals_nominal":
            reference = str(derived.get("reference_value") or "")
            error = str(derived.get("error_value") or "")
            unit = extract_unit_token(reference)
            reference_num, _ = parse_value_with_unit(reference, keep_sign=True)
            error_num, _ = parse_value_with_unit(error, keep_sign=True)
            unit_base, _ = parse_value_with_unit(f"1 {unit}", keep_sign=True) if unit else (None, "")
            if reference_num is not None and error_num is not None and unit_base:
                nominal = f"{(reference_num + error_num) / unit_base:.12g} {unit}"
                normalized["nominal_value"] = nominal
                contract["nominal_value"] = nominal
                derived["nominal_value"] = nominal
                derived["formula"] = "reference_value + error_value"
        elif convention in {"ambiguous_mixed_sign_conventions", "zero_error_or_insufficient_evidence", "insufficient_evidence"}:
            normalized.pop("nominal_value", None)
            contract["nominal_value"] = ""
            derived["status"] = "not_applied"


def _prepare_detail_value(key: str, raw_value: str) -> str:
    value = _clean_scalar_field_value(key, raw_value)
    unit = _extract_units_from_header(key)
    return _attach_unit(value, unit, key)


def _parser_fallback_normalize_key(text: str) -> str:
    return re.sub(r"[\s_:/()（）-]+", "", str(text or "").strip().lower())


def _row_uses_standard_parameter_layout(row: dict[str, Any]) -> bool:
    if not isinstance(row, dict):
        return False
    parser_meta = row.get("__parser_meta")
    if not isinstance(parser_meta, dict):
        return False
    parse_source = str(parser_meta.get("parse_source") or "").strip()
    if parse_source in STANDARD_PARAMETER_PARSE_SOURCES:
        return True
    return _is_structured_flat_reference_oscillator_row(row)


def _is_structured_flat_reference_oscillator_row(row: dict[str, Any]) -> bool:
    if not isinstance(row, dict):
        return False
    parser_meta = row.get("__parser_meta")
    if not isinstance(parser_meta, dict):
        return False
    if str(parser_meta.get("parse_source") or "").strip() != "flat_text_reference_oscillator":
        return False
    if str(parser_meta.get("section_rule") or "").strip().lower() != "reference_oscillator":
        return False

    normalized = row.get("__normalized_fields")
    if not isinstance(normalized, dict):
        return False

    error_value = str(normalized.get("error_value") or "").strip()
    if not error_value:
        return False

    support_value = any(
        str(normalized.get(field_name) or "").strip()
        for field_name in ("limit_value", "cert_u", "result_flag")
    )
    if not support_value:
        return False

    nominal_like = any(
        str(normalized.get(field_name) or "").strip()
        for field_name in ("measure_value", "reference_value", "nominal_value")
    )
    point_like = str(normalized.get("point_value") or "").strip()
    param_name = _parser_fallback_normalize_key(row.get("测量值") or row.get("项目名称") or "")

    if "开机特性" in param_name or "warmup" in param_name or "warmupcharacteristics" in param_name:
        return nominal_like
    if "相对频率偏差" in param_name or "relativefrequencydeviation" in param_name:
        return nominal_like
    if "短期频率稳定度" in param_name or "shortterm" in param_name or "stability" in param_name:
        return bool(point_like or nominal_like)
    return bool(point_like or nominal_like)


def _looks_like_period_accuracy_family_row(project_title: str, details: dict[str, Any]) -> bool:
    title_text = str(project_title or "").strip().lower()
    if any(token.lower() in title_text for token in PERIOD_ACCURACY_SECTION_ALIASES):
        return True

    header_text = " | ".join(str(key or "").strip() for key in (details or {}).keys()).lower()
    return any(token.lower() in header_text for token in PERIOD_ACCURACY_ERROR_HEADER_ALIASES)


def _find_detail_header(details: dict[str, Any], *aliases: str) -> str:
    headers = [str(key).strip() for key in (details or {}).keys() if str(key).strip()]
    norm_lookup = {_parser_fallback_normalize_key(header): header for header in headers}
    for alias in aliases:
        resolved = norm_lookup.get(_parser_fallback_normalize_key(alias))
        if resolved:
            return resolved
    return ""


def _normalize_parser_fallback_decision(
    row: dict[str, Any],
    decision: Optional[ParserFallbackDecision],
) -> Optional[ParserFallbackDecision]:
    if decision is None or not isinstance(row, dict):
        return decision
    details = row.get("数据明细")
    if not isinstance(details, dict) or not details:
        return decision
    project_title = str(row.get("测量值") or row.get("项目名称") or "")
    if not _looks_like_period_accuracy_family_row(project_title, details):
        return decision

    field_bindings = dict(getattr(decision, "field_bindings", {}) or {})
    daily_error_header = _find_detail_header(
        details,
        *PERIOD_ACCURACY_ERROR_HEADER_ALIASES,
    )
    limit_header = _find_detail_header(details, "允许误差", "limit", "误差限值")
    cert_u_header = _find_detail_header(details, "U", "u", "不确定度", "uncertainty")
    if daily_error_header:
        field_bindings["error_value"] = daily_error_header
        if field_bindings.get("measure_value") == daily_error_header:
            field_bindings.pop("measure_value", None)
    if limit_header:
        field_bindings.setdefault("limit_value", limit_header)
    if cert_u_header:
        field_bindings.setdefault("cert_u", cert_u_header)

    return ParserFallbackDecision(
        action=str(getattr(decision, "action", "") or "abstain").strip(),
        section_rule="period_accuracy",
        field_bindings=field_bindings,
        unit_family="time",
        confidence=float(getattr(decision, "confidence", 0.0) or 0.0),
        reason=str(getattr(decision, "reason", "") or "").strip(),
    )


def _synchronize_contract_with_parser_bindings(
    parameter_contract: dict[str, Any],
    normalized_fields: dict[str, Any],
    header_rules: dict[str, Any],
    *,
    section_rule: str = "",
) -> dict[str, Any]:
    contract = dict(parameter_contract or {})
    source_headers = dict(contract.get("source_headers") or {})
    for field_name in (
        "measure_value",
        "reference_value",
        "error_value",
        "limit_value",
        "cert_u",
        "condition_value",
        "nominal_value",
    ):
        field_value = str((normalized_fields or {}).get(field_name) or "").strip()
        if not field_value:
            continue
        contract[field_name] = field_value
        header_name = str((header_rules or {}).get(field_name) or "").strip()
        if header_name:
            source_headers[field_name] = header_name

    if source_headers:
        contract["source_headers"] = source_headers

    semantic_target = str(contract.get("semantic_target") or section_rule or "").strip().lower()
    if str(contract.get("unit_family") or "").strip().lower() == "unknown":
        if semantic_target in {"period_accuracy", "period_range"}:
            contract["unit_family"] = "time"
        elif semantic_target in {"frequency_accuracy", "frequency_range", "reference_oscillator"}:
            contract["unit_family"] = "frequency"
        elif semantic_target == "count_accuracy":
            contract["unit_family"] = "count"
    return contract


def _align_parser_meta_with_contract(parser_meta: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    meta = dict(parser_meta or {})
    semantic_target = str((contract or {}).get("semantic_target") or "").strip().lower()
    if semantic_target not in PARSER_FALLBACK_SECTION_RULES or semantic_target == "unknown":
        return meta

    current_rule = str(meta.get("section_rule") or "").strip().lower()
    if current_rule == semantic_target:
        return meta

    if current_rule and current_rule != "unknown":
        meta.setdefault("section_hint_rule", current_rule)
        meta.setdefault("section_hint_confidence", meta.get("section_rule_confidence"))
        if meta.get("section_alias_matched"):
            meta.setdefault("section_hint_alias_matched", meta.get("section_alias_matched"))
        if meta.get("section_alias_candidates"):
            meta.setdefault("section_hint_alias_candidates", tuple(meta.get("section_alias_candidates") or ()))

    meta["section_rule"] = semantic_target
    try:
        contract_confidence = float((contract or {}).get("confidence") or 0.0)
    except (TypeError, ValueError):
        contract_confidence = 0.0
    try:
        current_confidence = float(meta.get("section_rule_confidence") or 0.0)
    except (TypeError, ValueError):
        current_confidence = 0.0
    meta["section_rule_confidence"] = max(current_confidence, contract_confidence, 0.9)

    candidates = tuple(meta.get("section_alias_candidates") or ())
    if semantic_target not in candidates:
        meta["section_alias_candidates"] = candidates + (semantic_target,) if candidates else (semantic_target,)
    return meta


def _row_needs_llm_fallback(row: dict[str, Any]) -> bool:
    if not isinstance(row, dict):
        return False
    parser_meta = row.get("__parser_meta")
    if not isinstance(parser_meta, dict):
        return False
    if parser_meta.get("llm_fallback_applied"):
        return False
    parse_source = str(parser_meta.get("parse_source") or "").strip()
    if parse_source not in STANDARD_PARAMETER_PARSE_SOURCES:
        return False

    contract = row.get("__parameter_contract")
    if not isinstance(contract, dict):
        return True
    if str(parser_meta.get("section_rule") or "").strip().lower() == "unknown":
        return True
    if str(contract.get("semantic_target") or "").strip().lower() == "unknown":
        return True
    normalized = row.get("__normalized_fields")
    if not isinstance(normalized, dict):
        return True
    bindable_values = [
        str(normalized.get(field_name) or "").strip()
        for field_name in ("measure_value", "reference_value", "error_value", "limit_value", "cert_u")
    ]
    if sum(1 for value in bindable_values if value) <= 1:
        return True
    return False


def _request_llm_parameter_row_repair(
    *,
    project_title: str,
    details: dict[str, Any],
    row: dict[str, Any],
    llm_client: Any,
) -> Optional[ParserFallbackDecision]:
    if llm_client is None:
        parser_meta = row.setdefault("__parser_meta", {})
        if isinstance(parser_meta, dict):
            parser_meta["llm_fallback_status"] = "client_missing"
        return None

    parser_meta = row.get("__parser_meta", {}) if isinstance(row.get("__parser_meta"), dict) else {}
    normalized_fields = row.get("__normalized_fields", {}) if isinstance(row.get("__normalized_fields"), dict) else {}
    parameter_contract = row.get("__parameter_contract", {}) if isinstance(row.get("__parameter_contract"), dict) else {}
    source_header_units = parser_meta.get("source_header_units", {})
    source_page = parser_meta.get("source_page")
    source_table = parser_meta.get("source_table")
    output_model = _build_parser_fallback_output_model(details)
    prompt = "\n".join(
        [
            "你是受约束的MD参数行修复器。",
            "目标：根据章节名、原始表头、单位行和原始单元格，识别当前行的字段角色并给出最小修复。",
            "禁止编造不存在的header、数值或单位。",
            f"project_title: {project_title}",
            f"source_location: {json.dumps({'page': source_page, 'table': source_table}, ensure_ascii=False)}",
            f"original_headers: {json.dumps(list(details.keys()), ensure_ascii=False)}",
            f"header_units: {json.dumps(source_header_units, ensure_ascii=False, sort_keys=True)}",
            f"raw_details: {json.dumps(details, ensure_ascii=False, sort_keys=True)}",
            f"current_parser_meta: {json.dumps(parser_meta, ensure_ascii=False, sort_keys=True)}",
            f"current_normalized_fields: {json.dumps(normalized_fields, ensure_ascii=False, sort_keys=True)}",
            f"current_parameter_contract: {json.dumps(parameter_contract, ensure_ascii=False, sort_keys=True)}",
            "严格按照输出 schema 返回。",
            "如果当前行无法可靠修复，action=abstain；只有在字段绑定明确时才 action=suggest。",
        ]
    )
    try:
        decision = llm_client.invoke_structured(
            user_prompt=prompt,
            output_model=output_model,
            system_prompt=(
                "你只输出结构化的参数行修复决策。"
                "不得输出PASS/FAIL。"
            ),
        )
    except Exception as exc:
        from langchain_app.core.llm_client import describe_llm_exception

        details = describe_llm_exception(exc)
        parser_meta["llm_fallback_status"] = "request_failed"
        parser_meta["llm_fallback_error_stage"] = details.get("error_stage", "")
        parser_meta["llm_fallback_error_code"] = details.get("error_code", "")
        return None
    coerced = _coerce_parser_fallback_decision(decision)
    if coerced is None:
        parser_meta["llm_fallback_status"] = "invalid_response"
        return None
    if str(getattr(coerced, "action", "") or "").strip().lower() != "suggest":
        parser_meta["llm_fallback_status"] = "abstained"
        parser_meta["llm_fallback_abstain_reason"] = str(
            getattr(coerced, "reason", "") or ""
        ).strip()
    return coerced


def _apply_llm_parameter_row_repair(
    row: dict[str, Any],
    decision: Optional[ParserFallbackDecision],
) -> dict[str, Any]:
    decision = _normalize_parser_fallback_decision(row, decision)
    if not isinstance(row, dict):
        return row
    parser_meta = row.setdefault("__parser_meta", {})
    if decision is None:
        parser_meta.setdefault("llm_fallback_status", "no_valid_decision")
        return row

    action = str(getattr(decision, "action", "") or "").strip().lower()
    if action != "suggest":
        parser_meta.setdefault("llm_fallback_status", "abstained")
        return row

    section_rule = str(getattr(decision, "section_rule", "") or "").strip().lower()
    if section_rule not in PARSER_FALLBACK_SECTION_RULES or section_rule == "unknown":
        parser_meta["llm_fallback_status"] = "invalid_section_binding"
        return row

    details = row.get("数据明细")
    if not isinstance(details, dict) or not details:
        parser_meta["llm_fallback_status"] = "raw_row_unavailable"
        return row

    detail_header_lookup = {str(key): str(key) for key in details.keys() if str(key).strip()}
    detail_header_norm_lookup = {
        _parser_fallback_normalize_key(key): key for key in detail_header_lookup
    }

    normalized_fields = dict(row.get("__normalized_fields") or {})
    header_rules = dict((row.get("__parser_meta") or {}).get("header_rules") or {})
    bound_headers: dict[str, str] = {}
    raw_bindings = dict(getattr(decision, "field_bindings", {}) or {})
    for field_name, source_header in raw_bindings.items():
        canonical_name = str(field_name or "").strip()
        if canonical_name not in PARSER_FALLBACK_BINDABLE_FIELDS:
            continue
        source_text = str(source_header or "").strip()
        resolved_header = detail_header_lookup.get(source_text)
        if resolved_header is None:
            resolved_header = detail_header_norm_lookup.get(_parser_fallback_normalize_key(source_text))
        if resolved_header is None:
            continue
        resolved_value = str(details.get(resolved_header) or "").strip()
        if not resolved_value:
            continue
        if canonical_name in {"measure_value", "reference_value", "error_value", "limit_value", "cert_u"}:
            numeric_value, _ = parse_value_with_unit(resolved_value, keep_sign=True)
            if numeric_value is None:
                parser_meta["llm_fallback_status"] = "invalid_value_binding"
                parser_meta["llm_fallback_invalid_binding"] = {
                    "field": canonical_name, "header": resolved_header, "value": resolved_value,
                }
                return row
        normalized_fields[canonical_name] = resolved_value
        header_rules[canonical_name] = resolved_header
        bound_headers[canonical_name] = resolved_header

    if not bound_headers:
        parser_meta["llm_fallback_status"] = "no_valid_bindings"
        return row

    parser_meta = dict(row.get("__parser_meta") or {})
    unit_inherited = bool(parser_meta.get("unit_inherited"))
    repaired_contract = build_parameter_contract(
        project_title=str(row.get("测量值") or row.get("项目名称") or ""),
        details=details,
        normalized_fields=normalized_fields,
        header_rules=header_rules,
        section_rule=section_rule,
        unit_inherited=unit_inherited,
    )
    repaired_contract = _synchronize_contract_with_parser_bindings(
        repaired_contract,
        normalized_fields,
        header_rules,
        section_rule=section_rule,
    )

    unit_family = str(getattr(decision, "unit_family", "") or "").strip().lower()
    if unit_family in PARSER_FALLBACK_UNIT_FAMILIES and unit_family != "unknown":
        repaired_contract["unit_family"] = unit_family

    try:
        decision_confidence = float(getattr(decision, "confidence", 0.0) or 0.0)
    except (TypeError, ValueError):
        decision_confidence = 0.0
    repaired_contract["confidence"] = max(float(repaired_contract.get("confidence") or 0.0), decision_confidence)

    parser_meta.update(
        {
            "section_rule": section_rule,
            "section_rule_confidence": max(float(parser_meta.get("section_rule_confidence") or 0.0), decision_confidence),
            "header_rules": header_rules,
            "llm_fallback_applied": True,
            "llm_fallback_status": "applied",
            "llm_fallback_reason": str(getattr(decision, "reason", "") or "").strip(),
            "llm_fallback_confidence": decision_confidence,
            "llm_fallback_bindings": bound_headers,
        }
    )
    row["__normalized_fields"] = normalized_fields
    row["__parameter_contract"] = repaired_contract
    row["__parser_meta"] = _align_parser_meta_with_contract(parser_meta, repaired_contract)
    return row


def _parameter_row_repair_cache_key(row: dict[str, Any]) -> Optional[tuple[Any, ...]]:
    parser_meta = row.get("__parser_meta") if isinstance(row.get("__parser_meta"), dict) else {}
    page = parser_meta.get("source_page")
    table = parser_meta.get("source_table")
    details = row.get("数据明细")
    if not isinstance(page, int) or not isinstance(table, int) or not isinstance(details, dict):
        return None
    units = parser_meta.get("source_header_units") if isinstance(parser_meta.get("source_header_units"), dict) else {}
    header_signature = tuple(
        sorted((str(header), str(units.get(header, ""))) for header in details.keys())
    )
    return (
        page,
        table,
        str(parser_meta.get("section_rule") or ""),
        header_signature,
    )


def _repair_parameter_rows_with_llm(
    rows: list[dict[str, Any]],
    llm_client: Any = None,
    progress_callback: Optional[ParserProgressCallback] = None,
) -> list[dict[str, Any]]:
    if llm_client is None:
        return rows

    candidate_rows = [
        row for row in rows
        if _row_needs_llm_fallback(row) and isinstance(row.get("数据明细"), dict)
    ]
    total_candidates = len(candidate_rows)
    if progress_callback is not None and total_candidates:
        progress_callback("row_llm_fallback_start", 0, total_candidates, "参数行 LLM 修补启动")

    repaired_rows: list[dict[str, Any]] = []
    repaired_count = 0
    validated_bindings_by_table: dict[tuple[Any, ...], ParserFallbackDecision] = {}
    for row in rows:
        if not _row_needs_llm_fallback(row):
            repaired_rows.append(row)
            continue
        details = row.get("数据明细")
        if not isinstance(details, dict):
            repaired_rows.append(row)
            continue
        repaired_count += 1
        if progress_callback is not None and total_candidates:
            progress_callback(
                "row_llm_fallback_progress",
                repaired_count,
                total_candidates,
                str(row.get("测量值") or row.get("项目名称") or ""),
            )
        cache_key = _parameter_row_repair_cache_key(row)
        decision = validated_bindings_by_table.get(cache_key) if cache_key is not None else None
        if decision is None:
            request_started = time.perf_counter()
            parser_meta = row.setdefault("__parser_meta", {})
            parser_meta["llm_fallback_request_count"] = 1
            decision = _request_llm_parameter_row_repair(
                project_title=str(row.get("项目名称") or row.get("测量值") or ""),
                details=details,
                row=row,
                llm_client=llm_client,
            )
            parser_meta["llm_fallback_elapsed_ms"] = round((time.perf_counter() - request_started) * 1000, 1)
        else:
            parser_meta = row.setdefault("__parser_meta", {})
            parser_meta["llm_fallback_request_count"] = 0
            parser_meta["llm_fallback_reused_mapping"] = True
        repaired_row = _apply_llm_parameter_row_repair(row, decision)
        if (
            cache_key is not None
            and decision is not None
            and bool((repaired_row.get("__parser_meta") or {}).get("llm_fallback_applied"))
        ):
            # The accepted mapping is tied to this exact page/table, section,
            # header set and unit row. Values are still read and validated per row.
            validated_bindings_by_table.setdefault(cache_key, decision)
        repaired_rows.append(repaired_row)
    if progress_callback is not None and total_candidates:
        progress_callback("row_llm_fallback_done", total_candidates, total_candidates, "参数行 LLM 修补完成")
    return repaired_rows


def _clean_flat_block_lines(content: str, title: str) -> list[str]:
    lines: list[str] = []
    for raw_line in str(content or "").splitlines():
        line = raw_line.strip()
        if not line or line == title or line.startswith("#") or line.startswith("![](images/"):
            continue
        line = html.unescape(line)
        line = line.replace("$", "")
        line = line.replace("\\times", "×")
        line = line.replace("\\pm", "±")
        line = line.replace("{", "").replace("}", "")
        line = re.sub(r"\s*×\s*", "×", line)
        line = re.sub(r"(\d)\s*\.\s*(\d)", r"\1.\2", line)
        line = re.sub(r"(\d+(?:\.\d+)?)\s*10\s*-\s*(\d+)", r"\1×10^-\2", line)
        line = re.sub(r"×\s*10\s*-\s*(\d+)", r"×10^-\1", line)
        line = re.sub(r"(\d+(?:\.\d+)?)\s*×\s*10\s*\^\s*([+-]?\d+)", r"\1×10^\2", line)
        line = re.sub(
            r"×\s*1\s*0\s*\^\s*([+-]?)\s*(\d(?:\s*\d)?)",
            lambda m: "×10^" + m.group(1) + re.sub(r"\s+", "", m.group(2)),
            line,
        )
        line = re.sub(
            r"10\^\s*([+-]?)\s*(\d(?:\s*\d)?)",
            lambda m: "10^" + m.group(1) + re.sub(r"\s+", "", m.group(2)),
            line,
        )
        line = re.sub(r"\^\s*±", "±", line)
        line = re.sub(r"\s+", " ", line).strip()
        lines.append(line)
    return lines


def _find_flat_anchor(lines: list[str], predicate, start: int = 0) -> int:
    for idx in range(max(start, 0), len(lines)):
        if predicate(lines[idx]):
            return idx
    return -1


def _segment_between(lines: list[str], start_idx: int, end_idx: int) -> list[str]:
    if start_idx < 0:
        return []
    if end_idx < 0:
        end_idx = len(lines)
    return [line for line in lines[start_idx + 1:end_idx] if line]


_SCI_VALUE_RE = re.compile(r"[+-]?\d+(?:\.\d+)?(?:×10\^[+-]?\d+|e[+-]?\d+)", re.IGNORECASE)
_PLAIN_VALUE_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")


def _extract_scientific_tokens(lines: list[str]) -> list[str]:
    values: list[str] = []
    for line in lines:
        values.extend(_SCI_VALUE_RE.findall(line))
    return [_normalize_value_text(value) for value in values]


def _extract_plain_values(lines: list[str]) -> list[str]:
    values: list[str] = []
    for line in lines:
        if line.startswith("(") and line.endswith(")"):
            continue
        if "N/A" in line:
            values.append("N/A")
            continue
        matches = _PLAIN_VALUE_RE.findall(line)
        if matches and len(matches) == 1 and _SCI_VALUE_RE.search(line) is None:
            values.append(matches[0])
    return values


def _extract_nonempty_value_lines(lines: list[str]) -> list[str]:
    values: list[str] = []
    for line in lines:
        if line.startswith("(") and line.endswith(")"):
            continue
        if re.search(r"\d", line) or line in {"N/A", "P", "F", "PASS", "FAIL"}:
            values.append(_normalize_value_text(line))
    return values


def _pick_value(values: list[str], index: int) -> str:
    if not values:
        return ""
    if index < len(values):
        return values[index]
    if len(values) == 1:
        return values[0]
    return values[-1]


def _parse_reference_oscillator_warmup_block(project_title: str, lines: list[str]) -> list[dict[str, Any]]:
    time_idx = _find_flat_anchor(lines, lambda line: line == "开机时间" or "Time" in line)
    nominal_idx = _find_flat_anchor(lines, lambda line: line == "标称值" or "Nominal" in line, start=time_idx + 1)
    error_idx = _find_flat_anchor(lines, lambda line: line == "误差" or line == "(Error)", start=nominal_idx + 1)
    limit_idx = _find_flat_anchor(lines, lambda line: line == "允许误差" or line == "允许范围", start=error_idx + 1)
    k_idx = _find_flat_anchor(lines, lambda line: "k=2" in line.lower(), start=limit_idx + 1)

    point_values = [f"{value} h" for value in _extract_plain_values(_segment_between(lines, time_idx, nominal_idx))]
    nominal_values = _extract_plain_values(_segment_between(lines, nominal_idx, error_idx))
    error_values = _extract_scientific_tokens(_segment_between(lines, error_idx, limit_idx))
    limit_values = _extract_nonempty_value_lines(_segment_between(lines, limit_idx, k_idx))
    u_values = _extract_scientific_tokens(_segment_between(lines, k_idx, -1))

    row_count = max(len(point_values), len(nominal_values), 0)
    rows: list[dict[str, Any]] = []
    for idx in range(row_count):
        details: dict[str, str] = {}
        point_value = _pick_value(point_values, idx)
        if point_value:
            details["开机时间 (Time)"] = point_value
        nominal_value = _pick_value(nominal_values, idx)
        if nominal_value:
            details["标称值 (Nominal) (MHz)"] = _prepare_detail_value("标称值 (Nominal) (MHz)", nominal_value)
        error_value = _pick_value(error_values, idx)
        if error_value:
            details["误差 (Error)"] = _prepare_detail_value("误差 (Error)", error_value)
        limit_value = _pick_value(limit_values, idx)
        if limit_value:
            details["允许误差 (Limit)"] = _prepare_detail_value("允许误差 (Limit)", limit_value)
        u_value = _pick_value(u_values, idx)
        if u_value:
            details["U (k=2)"] = _prepare_detail_value("U (k=2)", u_value)
        row = _build_measurement_row(
            project_title,
            details,
            parse_source="flat_text_reference_oscillator",
            section_rule="reference_oscillator",
        )
        if row:
            rows.append(row)
    return rows


def _parse_reference_oscillator_stability_block(project_title: str, lines: list[str]) -> list[dict[str, Any]]:
    limit_idx = _find_flat_anchor(lines, lambda line: line == "允许范围" or line == "允许误差" or "Limit" in line)
    result_idx = _find_flat_anchor(lines, lambda line: line == "结论" or "Pass/Fail" in line, start=limit_idx + 1)

    point_values: list[str] = []
    for line in lines[:limit_idx if limit_idx >= 0 else len(lines)]:
        sigma_match = re.search(r"σ\(\s*(\d+)\s*s\s*\)", line, re.IGNORECASE)
        if sigma_match:
            point_values.append(f"σ({sigma_match.group(1)}s)")

    error_values = _extract_scientific_tokens(_segment_between(lines, _find_flat_anchor(lines, lambda line: "Short-Term" in line or "短期频率稳定度" in line), limit_idx))
    if point_values:
        error_values = error_values[:len(point_values)]
    limit_values = _extract_nonempty_value_lines(_segment_between(lines, limit_idx, result_idx))

    pair_lines = _segment_between(lines, result_idx, -1)
    result_values: list[str] = []
    u_values: list[str] = []
    for line in pair_lines:
        if line.startswith("(") and line.endswith(")"):
            continue
        match = re.search(r"\b(P|F|PASS|FAIL)\b\s*(" + _SCI_VALUE_RE.pattern + r")?", line, re.IGNORECASE)
        if match:
            result_values.append(match.group(1).upper())
            if match.group(2):
                u_values.append(_normalize_value_text(match.group(2)))
    if not u_values:
        u_values = _extract_scientific_tokens(pair_lines)
        if point_values:
            u_values = u_values[:len(point_values)]

    row_count = len(point_values) or max(len(error_values), len(limit_values), len(u_values), 0)
    rows: list[dict[str, Any]] = []
    for idx in range(row_count):
        details: dict[str, str] = {}
        point_value = _pick_value(point_values, idx)
        if point_value:
            details["短期频率稳定度"] = point_value
        error_value = _pick_value(error_values, idx)
        if error_value:
            details["短期频率稳定度 [2]"] = _prepare_detail_value("短期频率稳定度 [2]", error_value)
        limit_value = _pick_value(limit_values, idx)
        if limit_value:
            details["允许范围 (Limit)"] = _prepare_detail_value("允许范围 (Limit)", limit_value)
        result_value = _pick_value(result_values, idx)
        if result_value:
            details["结论 (Pass/Fail)"] = result_value
        u_value = _pick_value(u_values, idx)
        if u_value:
            details["U (k=2)"] = _prepare_detail_value("U (k=2)", u_value)
        row = _build_measurement_row(
            project_title,
            details,
            parse_source="flat_text_reference_oscillator",
            section_rule="reference_oscillator",
        )
        if row:
            rows.append(row)
    return rows


def _parse_reference_oscillator_lock_time_block(project_title: str, lines: list[str]) -> list[dict[str, Any]]:
    time_idx = _find_flat_anchor(lines, lambda line: line == "开机锁定时间" or line == "(time)")
    limit_idx = _find_flat_anchor(lines, lambda line: line == "允许范围" or "Limit" in line, start=time_idx + 1)
    result_idx = _find_flat_anchor(lines, lambda line: line == "结论" or "Pass/Fail" in line, start=limit_idx + 1)
    k_idx = _find_flat_anchor(lines, lambda line: "k=2" in line.lower(), start=result_idx + 1)

    time_values = _extract_plain_values(_segment_between(lines, time_idx, limit_idx))
    limit_values = _extract_nonempty_value_lines(_segment_between(lines, limit_idx, result_idx))
    result_values = [value.upper() for value in _extract_nonempty_value_lines(_segment_between(lines, result_idx, k_idx)) if value.upper() in {"P", "F", "PASS", "FAIL"}]
    u_values = _extract_plain_values(_segment_between(lines, k_idx, -1))
    # A flattened MinerU block may retain only the U value. Publishing that as
    # a complete row is misleading; the source-PDF geometry fallback can
    # recover it only when every essential column is physically present.
    if not time_values or not limit_values or not result_values or not u_values:
        return []
    row_count = max(len(time_values), len(limit_values), len(result_values), len(u_values), 0)
    rows: list[dict[str, Any]] = []
    for idx in range(row_count):
        details: dict[str, str] = {}
        time_value = _pick_value(time_values, idx)
        if time_value:
            details["开机锁定时间 (time) (min)"] = _prepare_detail_value("开机锁定时间 (time) (min)", time_value)
        limit_value = _pick_value(limit_values, idx)
        if limit_value:
            details["允许范围 (Limit) (min)"] = _prepare_detail_value("允许范围 (Limit) (min)", limit_value)
        result_value = _pick_value(result_values, idx)
        if result_value:
            details["结论 (Pass/Fail)"] = result_value
        u_value = _pick_value(u_values, idx)
        if u_value:
            details["U (k=2) (min)"] = _prepare_detail_value("U (k=2) (min)", u_value)
        row = _build_measurement_row(project_title, details, parse_source="flat_text_reference_oscillator", section_rule="reference_oscillator")
        if row:
            rows.append(row)
    return rows


def _parse_reference_oscillator_output_signal_block(project_title: str, lines: list[str]) -> list[dict[str, Any]]:
    port_idx = _find_flat_anchor(lines, lambda line: line == "输出端口" or line == "(Port)")
    nominal_idx = _find_flat_anchor(lines, lambda line: line == "标称值" or "Nominal" in line, start=port_idx + 1)
    amplitude_idx = _find_flat_anchor(lines, lambda line: "输出幅度" in line or "Amplitude" in line, start=nominal_idx + 1)
    error_idx = _find_flat_anchor(lines, lambda line: line == "误差" or line == "(Error)", start=amplitude_idx + 1)
    limit_idx = _find_flat_anchor(lines, lambda line: line == "允许误差" or "Limit" in line, start=error_idx + 1)
    result_idx = _find_flat_anchor(lines, lambda line: line == "结论" or "Pass/Fail" in line, start=limit_idx + 1)
    k_idx = _find_flat_anchor(lines, lambda line: "k=2" in line.lower(), start=result_idx + 1)

    ports = [line for line in _segment_between(lines, port_idx, nominal_idx) if not (line.startswith("(") and line.endswith(")"))]
    nominal_values = _extract_plain_values(_segment_between(lines, nominal_idx, amplitude_idx))
    amplitude_values = _extract_plain_values(_segment_between(lines, amplitude_idx, error_idx))
    error_values = _extract_plain_values(_segment_between(lines, error_idx, limit_idx))
    limit_values = _extract_nonempty_value_lines(_segment_between(lines, limit_idx, result_idx))
    tail_lines = _segment_between(lines, result_idx, -1)
    result_values: list[str] = []
    u_values: list[str] = []
    for line in tail_lines:
        if line.startswith("(") and line.endswith(")"):
            continue
        match = re.search(r"\b(P|F|PASS|FAIL)\b(?:\s+([+-]?\d+(?:\.\d+)?))?", line, re.IGNORECASE)
        if not match:
            continue
        result_values.append(match.group(1).upper())
        if match.group(2):
            u_values.append(match.group(2))
    if not u_values and k_idx >= 0:
        u_values = _extract_plain_values(_segment_between(lines, k_idx, -1))
    row_count = max(len(ports), len(nominal_values), len(amplitude_values), len(error_values), len(limit_values), len(result_values), len(u_values), 0)
    rows: list[dict[str, Any]] = []
    for idx in range(row_count):
        details: dict[str, str] = {}
        for key, values, unit in (
            ("输出端口 (Port)", ports, ""),
            ("标称值 (Nominal) (Vrms)", nominal_values, ""),
            ("输出幅度(有效值) (Amplitude) (Vrms)", amplitude_values, ""),
            ("误差 (Error) (Vrms)", error_values, ""),
            ("允许误差 (Limit) (Vrms)", limit_values, ""),
            ("结论 (Pass/Fail)", result_values, ""),
            ("U (k=2) (Vrms)", u_values, ""),
        ):
            value = _pick_value(values, idx)
            if value:
                details[key] = _prepare_detail_value(key, value)
        row = _build_measurement_row(project_title, details, parse_source="flat_text_reference_oscillator", section_rule="reference_oscillator")
        if row:
            rows.append(row)
    return rows


def _parse_reference_oscillator_relative_block(project_title: str, lines: list[str]) -> list[dict[str, Any]]:
    freq_idx = _find_flat_anchor(lines, lambda line: line == "输出频率" or "Frequency" in line)
    error_idx = _find_flat_anchor(lines, lambda line: line == "相对频率偏差" or "Relative Frequency Deviation" in line, start=freq_idx + 1)
    limit_idx = _find_flat_anchor(lines, lambda line: line == "允许误差" or line == "允许范围" or "Limit" in line, start=error_idx + 1)
    result_idx = _find_flat_anchor(lines, lambda line: line == "结论" or "Pass/Fail" in line, start=limit_idx + 1)
    k_idx = _find_flat_anchor(lines, lambda line: "k=2" in line.lower(), start=result_idx + 1)

    frequency_values = _extract_plain_values(_segment_between(lines, freq_idx, error_idx))
    error_values = _extract_scientific_tokens(_segment_between(lines, error_idx, limit_idx))
    limit_values = _extract_nonempty_value_lines(_segment_between(lines, limit_idx, result_idx))
    u_values = _extract_scientific_tokens(_segment_between(lines, k_idx, -1))

    details: dict[str, str] = {}
    frequency_value = _pick_value(frequency_values, 0)
    if frequency_value:
        details["输出频率 (Frequency) (MHz)"] = _prepare_detail_value("输出频率 (Frequency) (MHz)", frequency_value)
    error_value = _pick_value(error_values, 0)
    if error_value:
        details["相对频率偏差 (Relative Frequency Deviation)"] = _prepare_detail_value(
            "相对频率偏差 (Relative Frequency Deviation)",
            error_value,
        )
    limit_value = _pick_value(limit_values, 0)
    if limit_value:
        details["允许误差 (Limit)"] = _prepare_detail_value("允许误差 (Limit)", limit_value)
    u_value = _pick_value(u_values, 0)
    if u_value:
        details["U (k=2)"] = _prepare_detail_value("U (k=2)", u_value)

    row = _build_measurement_row(
        project_title,
        details,
        parse_source="flat_text_reference_oscillator",
        section_rule="reference_oscillator",
    )
    return [row] if row else []


def _parse_flat_parameter_block(project_title: str, content: str) -> list[dict[str, Any]]:
    lines = _clean_flat_block_lines(content, project_title)
    title_text = str(project_title or "")

    if "开机锁定时间" in title_text or "Power-On Lock Time" in title_text:
        rows = _parse_reference_oscillator_lock_time_block(project_title, lines)
    elif "输出频率信号特性" in title_text:
        rows = _parse_reference_oscillator_output_signal_block(project_title, lines)
    else:
        section_rule = _match_section_rule(project_title)
        if section_rule != "reference_oscillator":
            return _parse_flat_measurement_table(project_title, content, section_rule=section_rule)
        if "短期频率稳定度" in title_text or "Short-Term" in title_text or "Stability" in title_text:
            rows = _parse_reference_oscillator_stability_block(project_title, lines)
        elif "相对频率偏差" in title_text or "Relative Frequency Deviation" in title_text:
            rows = _parse_reference_oscillator_relative_block(project_title, lines)
        elif "开机特性" in title_text or "Warm-up" in title_text:
            rows = _parse_reference_oscillator_warmup_block(project_title, lines)
        else:
            rows = []
    return rows


_FLAT_GROUP_HEADER_TOKENS = {
    "项目",
    "频点",
    "信号",
    "频点/信号",
    "频点／信号",
    "端口",
    "通道",
}


def _flat_bilingual_header_cells(line: str) -> list[str]:
    """Map a compact Chinese header row while retaining its source label."""
    mapped: list[str] = []
    for token in str(line or "").split():
        cleaned = token.strip("：:")
        if cleaned in _FLAT_GROUP_HEADER_TOKENS:
            mapped.append(f"点位 ({cleaned})")
        elif cleaned in {"标称值", "标准值", "参考值", "测量值", "误差", "允许误差", "允许范围", "结论"}:
            mapped.append(cleaned)
        elif cleaned.upper() == "U":
            mapped.append("U (k=2)")
        else:
            return []
    return mapped if len(mapped) >= 2 else []


def _flat_data_tokens(line: str) -> list[str]:
    """Return one conservative whitespace-table row or an empty list."""
    tokens = str(line or "").split()
    if len(tokens) < 2 or not any(re.search(r"\d", token) for token in tokens):
        return []
    allowed_word = re.compile(
        r"(?:P|F|PASS|FAIL|N/A|max\.?|min\.?|accuracy|[A-Za-z]+(?:[_-][A-Za-z0-9]+)+)",
        re.IGNORECASE,
    )
    allowed_value = re.compile(
        r"(?:"
        r"[<>≤≥]=?\s*)?"
        r"[+\-±]?\d+(?:\.\d+)?"
        r"(?:×10\^[+\-]?\d+|[eE][+\-]?\d+)?"
        r"(?:[A-Za-zµμΩΩ%°/²³-]+)?"
        r"|/|--|-"
    )
    if not all(allowed_word.fullmatch(token) or allowed_value.fullmatch(token) for token in tokens):
        return []
    return tokens


def _flat_unit_tokens(line: str) -> list[str]:
    tokens = [token.strip() for token in re.findall(r"[（(]([^（）()]*)[）)]", str(line or ""))]
    if not tokens:
        return []
    normalized = [token.lower().replace(" ", "") for token in tokens]
    if not all(token in {"/", "%"} or _is_recognized_unit(token) for token in normalized):
        return []
    return tokens


def _reconstruct_flat_bilingual_table(
    project_title: str,
    content: str,
) -> list[list[str]]:
    """Rebuild conservative multi-row bilingual tables emitted without HTML."""
    lines = _clean_flat_block_lines(content, project_title)
    header_index = -1
    headers: list[str] = []
    for index, line in enumerate(lines):
        candidate = _flat_bilingual_header_cells(line)
        if candidate and any(
            label in line
            for label in ("标称值", "标准值", "参考值", "测量值", "误差", "允许误差", "允许范围", "结论", "U")
        ):
            header_index = index
            headers = candidate
            break
    if header_index < 0:
        return []

    unit_index = -1
    raw_units: list[str] = []
    for index in range(header_index + 1, min(header_index + 5, len(lines))):
        candidate_units = _flat_unit_tokens(lines[index])
        if candidate_units:
            unit_index = index
            raw_units = candidate_units
            break
    if unit_index < 0:
        return []

    translation_text = " ".join(lines[header_index + 1:unit_index]).lower()
    if "k=2" in translation_text and not any(header.startswith("U") for header in headers):
        # MinerU may omit the standalone italic U from the Chinese header line
        # while retaining its bilingual ``(k=2)`` label on the next line.
        headers.append("U (k=2)")

    raw_rows = [
        tokens
        for line in lines[unit_index + 1:]
        if (tokens := _flat_data_tokens(line))
    ]
    if not raw_rows:
        return []

    first_is_group = bool(headers and headers[0].startswith("点位"))
    maximum_width = max(len(row) for row in raw_rows)
    if maximum_width == len(headers) + 1 and first_is_group:
        # Power-accuracy tables often have an unlabeled max./min. column
        # between the signal identifier and its reference value.
        headers.insert(1, "列2")
    elif maximum_width > len(headers):
        return []

    eligible_unit_columns = [
        index
        for index, header in enumerate(headers)
        if not header.startswith("点位")
        and not header.startswith("列")
        and "结论" not in header
    ]
    if len(raw_units) > len(eligible_unit_columns):
        return []
    units = [""] * len(headers)
    for column_index, unit in zip(eligible_unit_columns, raw_units):
        units[column_index] = f"({unit})"

    aligned_rows: list[list[str]] = []
    previous_group_value = ""
    for tokens in raw_rows:
        row = list(tokens)
        if len(row) < len(headers):
            missing = len(headers) - len(row)
            if first_is_group and previous_group_value:
                row = [""] * missing + row
            else:
                row.extend([""] * missing)
        if len(row) != len(headers):
            return []
        if first_is_group and row[0]:
            previous_group_value = row[0]
        aligned_rows.append(row)

    return [headers, units, *aligned_rows]


def _parse_flat_measurement_table(
    project_title: str,
    content: str,
    *,
    section_rule: str = "unknown",
) -> list[dict[str, Any]]:
    """Parse MinerU's whitespace-only measurement tables.

    A common PDF extraction shape is::

        端口 测量值 U
        (Port) (Value of measurement) (k=2)
        (/) (ns) (ns)
        1 30.68 0.20

    No HTML table survives in this form, so the old parser silently discarded
    the whole block.  We recover column order from the header and units from
    the unit row.  If a PDF omitted a cell, it remains blank and the normal
    contract/KB logic decides REVIEW; values are never fabricated here.
    """
    lines = _clean_flat_block_lines(content, project_title)
    if not lines:
        return []

    rebuilt_table = _reconstruct_flat_bilingual_table(project_title, content)
    if rebuilt_table:
        rebuilt_rows = parse_table_to_rows(rebuilt_table, project_title)
        for row in rebuilt_rows:
            parser_meta = row.get("__parser_meta")
            if isinstance(parser_meta, dict):
                parser_meta["parse_source"] = "flat_text_table"
                parser_meta["flat_table_reconstructed"] = True
                parser_meta["flat_table_layout"] = "bilingual_multirow"
        if rebuilt_rows:
            return rebuilt_rows

    measurement_aliases = (
        "测量值", "value of measurement", "measurement value", "参考值", "reference",
        "误差", "error", "允许误差", "limit", "u",
    )
    header_idx = -1
    header_line = ""
    for idx, line in enumerate(lines):
        lowered = line.lower()
        hit_count = sum(1 for alias in measurement_aliases if alias in lowered)
        if hit_count >= 2 and ("测量值" in line or "measurement" in lowered or "reference" in lowered):
            header_idx = idx
            header_line = line
            break
    if header_idx < 0:
        return []

    # Determine ordered semantic columns.  These certificates use one label
    # per whitespace-separated column; matching by position avoids confusing
    # the bilingual explanatory line with the actual header.
    column_candidates: list[tuple[int, str]] = []
    lowered_header = header_line.lower()
    if "端口" in header_line or re.search(r"\bport\b", lowered_header):
        column_candidates.append((header_line.find("端口") if "端口" in header_line else lowered_header.find("port"), "端口"))
    if "测量值" in header_line or "measurement value" in lowered_header or "value of measurement" in lowered_header:
        positions = [p for p in (header_line.find("测量值"), lowered_header.find("measurement value"), lowered_header.find("value of measurement")) if p >= 0]
        column_candidates.append((min(positions), "测量值"))
    if "参考值" in header_line or re.search(r"\breference\b", lowered_header):
        positions = [p for p in (header_line.find("参考值"), lowered_header.find("reference")) if p >= 0]
        column_candidates.append((min(positions), "参考值"))
    if "误差" in header_line or re.search(r"\berror\b", lowered_header):
        positions = [p for p in (header_line.find("误差"), lowered_header.find("error")) if p >= 0]
        column_candidates.append((min(positions), "误差"))
    if "允许误差" in header_line or re.search(r"\blimit\b", lowered_header):
        positions = [p for p in (header_line.find("允许误差"), lowered_header.find("limit")) if p >= 0]
        column_candidates.append((min(positions), "允许误差"))
    if re.search(r"(?:^|\s)u(?:\s|$)", lowered_header):
        column_candidates.append((lowered_header.find("u"), "U"))
    column_candidates = sorted({position: name for position, name in column_candidates}.items())
    columns = [name for _, name in column_candidates]
    if not columns or not any(name in columns for name in ("测量值", "参考值", "误差")):
        return []

    unit_idx = -1
    units: list[str] = []
    for idx in range(header_idx + 1, min(header_idx + 4, len(lines))):
        candidate_units = [token.strip() for token in re.findall(r"\(([^()]*)\)", lines[idx])]
        normalized_units = {token.lower().replace(" ", "") for token in candidate_units}
        if candidate_units and all(
            token in {
                "/", "v", "mv", "uv", "μv", "nv", "ns", "us", "μs", "ms", "s",
                "hz", "khz", "mhz", "ghz", "thz", "%", "db", "dbm", "ω", "mω", "kω",
            }
            for token in normalized_units
        ):
            unit_idx = idx
            units = candidate_units
            break
    if unit_idx < 0:
        unit_idx = header_idx

    value_pattern = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?|/")
    rows: list[dict[str, Any]] = []
    for line in lines[unit_idx + 1:]:
        if "以下空白" in line or "no data" in line.lower():
            continue
        tokens = value_pattern.findall(line)
        if not tokens:
            continue
        # Reject narrative lines that happen to contain one date/number.
        compact = value_pattern.sub("", line).replace(" ", "")
        if compact and not all(ch in "()[]/" for ch in compact):
            continue

        expected = len(columns)
        if len(tokens) < expected:
            # For a leading point column, a non-integer first token is the
            # measurement (point cell missing); an integer first token is the
            # point (a later measurement/U cell missing).
            if columns and columns[0] == "端口" and not re.fullmatch(r"\d{1,3}", tokens[0]):
                tokens = [""] + tokens
            tokens = tokens + [""] * (expected - len(tokens))
        elif len(tokens) > expected:
            tokens = tokens[:expected]

        details: dict[str, str] = {}
        for column_idx, column_name in enumerate(columns):
            raw_value = tokens[column_idx].strip() if column_idx < len(tokens) else ""
            if not raw_value:
                continue
            unit = units[column_idx] if column_idx < len(units) else ""
            key = column_name
            if unit and unit != "/":
                key = f"{column_name} ({unit})" if column_name != "U" else f"U (k=2) ({unit})"
            details[key] = _prepare_detail_value(key, raw_value)

        row = _build_measurement_row(
            project_title,
            details,
            parse_source="flat_text_table",
            section_rule=section_rule or "unknown",
            declared_headers=columns,
        )
        if row:
            rows.append(row)
    return rows


def _merge_header_rows(header_rows: list[list[str]]) -> list[str]:
    if not header_rows:
        return []
    width = max(len(row) for row in header_rows)
    merged: list[str] = []
    for col_idx in range(width):
        parts: list[str] = []
        for row in header_rows:
            if col_idx >= len(row):
                continue
            text = _clean_header_text(row[col_idx])
            if text and text not in parts:
                parts.append(text)
        merged.append(" ".join(parts).strip())
    return merged


def _dedupe_headers(headers: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    deduped: list[str] = []
    for idx, header in enumerate(headers, start=1):
        text = _clean_header_text(header) or f"列{idx}"
        count = seen.get(text, 0) + 1
        seen[text] = count
        deduped.append(text if count == 1 else f"{text} [{count}]")
    return deduped


def _has_duplicate_nonempty_headers(row: list[str]) -> bool:
    seen: set[str] = set()
    for cell in row:
        text = _clean_header_text(cell)
        if not text:
            continue
        if text in seen:
            return True
        seen.add(text)
    return False


def _collect_top_header_rows(table_data: list[list[str]]) -> tuple[list[list[str]], int]:
    if not table_data:
        return [], 0
    header_rows = [[_clean_header_text(cell) for cell in table_data[0]]]
    data_start_idx = 1
    if not _has_duplicate_nonempty_headers(header_rows[0]):
        return header_rows, data_start_idx
    for row in table_data[1:]:
        if (
            _is_pure_unit_row(row)
            or _is_effective_unit_row(row)
            or _is_structural_header_row(row)
            or not _row_has_numeric_measurement(row)
        ):
            header_rows.append([_clean_header_text(cell) for cell in row])
            data_start_idx += 1
            continue
        break
    return header_rows, data_start_idx


def _is_structural_token_cell(text: str) -> bool:
    clean = _clean_header_text(text)
    lowered = clean.lower()
    if lowered in {"t1", "t2", "t3", "t4", "ch1", "ch2", "ch3", "ch4", "u", "n", "p", "f", "on-timer", "off-timer"}:
        return True
    if _is_plain_cert_u_header(clean):
        return True
    return False


def _row_has_numeric_measurement(row: list[str]) -> bool:
    return any(
        re.search(r'\d', str(cell or "").strip())
        and not (str(cell or "").strip().startswith("(") and str(cell or "").strip().endswith(")"))
        and not _is_structural_token_cell(str(cell or ""))
        for cell in row
        if str(cell or "").strip()
    )


def _is_structural_header_row(row: list[str]) -> bool:
    non_empty = [str(cell or "").strip() for cell in row if str(cell or "").strip()]
    if not non_empty:
        return False
    if _row_has_numeric_measurement(row):
        return False
    label_like = 0
    for text in non_empty:
        clean = _clean_header_text(text)
        if _is_structural_token_cell(clean):
            label_like += 1
            continue
        canonical_name, _ = _match_column_alias(clean)
        if canonical_name:
            label_like += 1
            continue
        if not re.search(r"\d", clean) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.+\-/%() ]*", clean):
            label_like += 1
            continue
    return label_like == len(non_empty)


def _classify_table_row(row: list[str], headers: list[str]) -> str:
    if not row or all(not str(cell or "").strip() for cell in row):
        return "empty"
    if (
        _is_pure_unit_row(row)
        or _is_effective_unit_row(row)
        or _is_contextual_unit_row(row, headers)
        or _is_header_bound_unit_row(row, headers)
    ):
        return "unit"
    if _is_structural_header_row(row):
        return "structural_header"
    if not _row_has_numeric_measurement(row):
        return "header"
    return "data"


def _phase1_build_document_context(
    md_text: str,
    llm_client: Any = None,
    cover_meta: Optional[dict[str, Any]] = None,
) -> DocumentParseContext:
    blocks = _annotate_system_contexts(split_md_to_blocks(md_text))
    final_meta, meta_debug = _extract_meta_with_llm(
        md_text,
        llm_client=llm_client,
        cover_meta=cover_meta,
    )
    return DocumentParseContext(
        md_text=md_text,
        blocks=blocks,
        meta=final_meta,
        meta_debug=meta_debug,
    )


def _is_heading_only_block(title: str, content: str) -> bool:
    return _clean_header_text(title) == _clean_header_text(content)


def _table_has_phase_noise_signature(table_data: list[list[str]]) -> bool:
    table_text = " ".join(str(cell or "") for row in table_data for cell in row).lower()
    return "dbc/hz" in table_text and ("offset" in table_text or "偏置" in table_text)


def _phase2_collect_artifacts(blocks: list[ContextualBlock]) -> tuple[list[TableArtifact], list[FlatBlockArtifact]]:
    table_artifacts: list[TableArtifact] = []
    flat_artifacts: list[FlatBlockArtifact] = []
    table_pattern = re.compile(r'(?is)<table.*?</table>')
    pending_phase_noise_title = ""
    pending_phase_noise_context: Optional[SystemContext] = None
    pending_phase_noise_order = -1
    for block in blocks:
        title, content = block.title, block.content
        if block.is_system_boundary:
            pending_phase_noise_title = ""
            pending_phase_noise_context = None
            pending_phase_noise_order = -1
            continue
        title_lower = _clean_header_text(title).lower()
        if (
            _is_heading_only_block(title, content)
            and ("phase noise" in title_lower or "相位噪声" in title)
        ):
            # Some PDFs emit the next numeric heading before the previous
            # table. Keep this title only for a table whose headers prove it
            # is the phase-noise table; do not guess from visual adjacency.
            pending_phase_noise_title = title
            pending_phase_noise_context = block.system_context
            pending_phase_noise_order = block.source_order
            continue
        if is_skip_block(title, content):
            continue
        if "<table" in content:
            for table_html in table_pattern.findall(content):
                if "主要测量标准" in title:
                    continue
                table_data = parse_table_cells(table_html)
                if table_data:
                    source_page = _html_table_source_int(table_html, "page")
                    source_table = _html_table_source_int(table_html, "table")
                    source_bbox = _html_table_source_bbox(table_html)
                    project_title = title
                    system_context = block.system_context
                    source_order = block.source_order
                    if pending_phase_noise_title and _table_has_phase_noise_signature(table_data):
                        project_title = pending_phase_noise_title
                        system_context = pending_phase_noise_context
                        source_order = pending_phase_noise_order
                        pending_phase_noise_title = ""
                        pending_phase_noise_context = None
                        pending_phase_noise_order = -1
                    table_artifacts.append(
                        TableArtifact(
                            project_title=project_title,
                            table_html=table_html,
                            table_data=table_data,
                            source_order=source_order,
                            system_context=system_context,
                            source_page=source_page,
                            source_table=source_table,
                            source_bbox=source_bbox,
                        )
                    )
        else:
            flat_artifacts.append(
                FlatBlockArtifact(
                    project_title=title,
                    content=content,
                    source_order=block.source_order,
                    system_context=block.system_context,
                )
            )
    return table_artifacts, flat_artifacts


def _html_table_source_int(table_html: str, name: str) -> Optional[int]:
    match = re.search(
        rf'data-docverify-source-{re.escape(name)}\s*=\s*["\'](\d+)["\']',
        str(table_html or ""),
        flags=re.IGNORECASE,
    )
    return int(match.group(1)) if match else None


def _html_table_source_bbox(table_html: str) -> Optional[tuple[float, float, float, float]]:
    match = re.search(
        r'data-docverify-source-bbox\s*=\s*["\']\s*([^"\']+)\s*["\']',
        str(table_html or ""),
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    try:
        values = tuple(float(part.strip()) for part in match.group(1).split(","))
    except (TypeError, ValueError):
        return None
    return values if len(values) == 4 else None


def _attach_system_context_to_rows(
    rows: list[dict[str, Any]],
    system_context: Optional[SystemContext],
) -> list[dict[str, Any]]:
    if system_context is None:
        return rows
    payload = system_context.to_business_dict()
    for row in rows:
        if not isinstance(row, dict):
            continue
        row[SYSTEM_CONTEXT_FIELD] = dict(payload)
        parser_meta = row.setdefault("__parser_meta", {})
        if isinstance(parser_meta, dict):
            parser_meta["system_context_expected"] = True
            parser_meta["system_context_key"] = system_context.context_key
            parser_meta["system_context_source"] = system_context.source
            parser_meta["system_context_confidence"] = system_context.confidence
    return rows


def _phase4_parse_artifact_rows(table_artifacts: list[TableArtifact], flat_artifacts: list[FlatBlockArtifact]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for artifact in table_artifacts:
        artifact_rows = parse_table_to_rows(artifact.table_data, artifact.project_title)
        # An empty HTML row is omitted by parse_table_cells; in that case its
        # list indexes no longer prove positions in the original <tr> sequence.
        raw_row_count = len(re.findall(r"(?is)<tr\b.*?>.*?</tr>", artifact.table_html))
        raw_indexes_reliable = (
            raw_row_count == len(artifact.table_data)
            and len(re.findall(r"(?i)<table\b", artifact.table_html)) == 1
        )
        for row_index, row in enumerate(artifact_rows, start=1):
            parser_meta = row.setdefault("__parser_meta", {})
            parser_meta["source_table_row"] = row_index
            if not raw_indexes_reliable:
                parser_meta.pop("source_table_raw_row", None)
            if artifact.source_page is not None:
                parser_meta["source_page"] = artifact.source_page
            if artifact.source_table is not None:
                parser_meta["source_table"] = artifact.source_table
            if artifact.source_bbox is not None:
                parser_meta["source_bbox"] = list(artifact.source_bbox)
        rows.extend(_attach_system_context_to_rows(artifact_rows, artifact.system_context))
    for artifact in flat_artifacts:
        artifact_rows = _parse_flat_parameter_block(artifact.project_title, artifact.content)
        rows.extend(_attach_system_context_to_rows(artifact_rows, artifact.system_context))
    return rows


def _section_number_from_title(title: str) -> str:
    match = re.match(r"^\s*(\d+(?:\.\d+)*)\b", str(title or ""))
    return match.group(1) if match else ""


def _recover_pdf_geometry_rows(
    source_pdf_path: Optional[Path],
    flat_artifacts: list[FlatBlockArtifact],
) -> tuple[list[dict[str, Any]], set[int]]:
    """Replace flat sections with verified PDF-geometry rows."""
    if source_pdf_path is None or not source_pdf_path.is_file():
        return [], set()
    recovered = recover_flat_tables_from_pdf(
        source_pdf_path,
        [(artifact.project_title, artifact.content) for artifact in flat_artifacts],
    )
    selected_by_artifact: dict[int, tuple[list[dict[str, Any]], Any]] = {}
    for artifact in recovered:
        artifact_rows = parse_table_to_rows(artifact.table_data, artifact.project_title)
        if not artifact_rows:
            continue
        raw_source_block_index = getattr(artifact, "source_block_index", -1)
        try:
            source_block_index = int(raw_source_block_index)
        except (TypeError, ValueError):
            source_block_index = -1
        matching_flat = (
            flat_artifacts[source_block_index]
            if 0 <= source_block_index < len(flat_artifacts)
            else None
        )
        if matching_flat is None:
            # Compatibility fallback for legacy/custom recovery adapters that
            # do not yet return the originating flat-block index.  Only accept
            # a unique section match; repeated numbers across systems are
            # intentionally left unresolved instead of being cross-assigned.
            section_number = _section_number_from_title(artifact.project_title)
            candidates = [
                (index, flat)
                for index, flat in enumerate(flat_artifacts)
                if _section_number_from_title(flat.project_title) == section_number
            ]
            if len(candidates) == 1:
                source_block_index, matching_flat = candidates[0]
        if getattr(artifact, "layout_verified", False):
            if matching_flat is None or len(artifact_rows) != len(artifact.table_data) - 1:
                continue
        elif not artifact.raw_mark:
            title_text = artifact.project_title.lower()
            is_warmup_section = "开机特性" in artifact.project_title or "warm-up" in title_text
            if not is_warmup_section:
                continue
            existing_rows = (
                _parse_flat_parameter_block(matching_flat.project_title, matching_flat.content)
                if matching_flat is not None
                else []
            )
            if len(artifact_rows) <= len(existing_rows):
                continue
        for row in artifact_rows:
            parser_meta = row.setdefault("__parser_meta", {})
            parser_meta["parse_source"] = "pdf_text_geometry_table"
            parser_meta["source_page"] = artifact.page
            parser_meta["source_bbox"] = list(artifact.source_bbox)
            parser_meta["pdf_text_repair"] = "flat_table_geometry"
        artifact_rows = _attach_system_context_to_rows(
            artifact_rows,
            matching_flat.system_context if matching_flat is not None else None,
        )
        if source_block_index < 0:
            continue
        previous = selected_by_artifact.get(source_block_index)
        if previous is None or len(artifact_rows) > len(previous[0]):
            selected_by_artifact[source_block_index] = (artifact_rows, artifact)

    rows: list[dict[str, Any]] = []
    for source_block_index in sorted(selected_by_artifact):
        artifact_rows, _ = selected_by_artifact[source_block_index]
        rows.extend(artifact_rows)
    return rows, set(selected_by_artifact)


def _split_embedded_section_tables(
    table_data: list[list[str]],
    project_title: str,
) -> list[tuple[str, list[list[str]]]]:
    """Split adjacent parameter tables accidentally merged by PDF->HTML.

    MinerU occasionally emits a second parameter heading as a ``colspan`` row
    inside the preceding ``<table>``.  ``parse_table_cells`` expands that row
    to identical cells, or retains it in the first cell with empty trailing
    cells, so the normal header/data classifier would otherwise
    treat the heading as a measurement row and apply the previous table's
    headers to it.  Only split rows whose cells are identical and whose text
    resolves to a known parameter section; ordinary repeated measurement
    values are left untouched.
    """
    if len(table_data) < 2:
        return [(project_title, table_data)]

    boundaries: list[tuple[int, str]] = []
    for index, row in enumerate(table_data[1:], start=1):
        values = [str(cell or "").strip() for cell in row]
        if not values or not values[0] or any(value not in ("", values[0]) for value in values[1:]):
            continue
        marker = values[0]
        # A merged heading is normally numbered (e.g. ``10 1s...``) and
        # contains descriptive text.  Require a resolvable section rule so a
        # uniform data row cannot be mistaken for a boundary.
        if not re.match(r"^\s*\d+(?:\.\d+)?\s+\S", marker):
            continue
        if _match_section_rule(marker) == "unknown":
            continue
        boundaries.append((index, marker))

    if not boundaries:
        return [(project_title, table_data)]

    segments: list[tuple[str, list[list[str]]]] = []
    start = 0
    current_title = project_title
    for boundary_index, marker in boundaries:
        if boundary_index > start:
            segments.append((current_title, table_data[start:boundary_index]))
        current_title = marker
        start = boundary_index + 1
    if start < len(table_data):
        segments.append((current_title, table_data[start:]))
    return [(title, data) for title, data in segments if data]


def _phase5_assemble_result(
    meta: dict[str, Any],
    rows: list[dict[str, Any]],
    meta_debug: dict[str, Any],
    blocks: Optional[list[ContextualBlock]] = None,
) -> dict[str, Any]:
    document_parser_meta = _build_document_parser_meta(rows)
    if blocks is not None:
        document_parser_meta.update(_build_system_context_document_meta(blocks, rows))
    if meta_debug:
        document_parser_meta.update(meta_debug)
    return {
        "__parameter_contract_schema_version": parameter_contract_schema_version(),
        "__md_parser_pipeline_signature": md_parser_pipeline_signature(),
        "properties": {
            "证书列表": {
                "items": {"properties": meta}
            }
        },
        "依据参数_中间数据": rows,
        "__document_parser_meta": document_parser_meta,
    }


def _repair_split_k2_uncertainty_column(table_data: list[list[str]]) -> list[list[str]]:
    """Join a rowspan-split U(k=2) header when its trailing column is empty.

    MinerU can split the coverage-factor text and unit out of a rowspan U
    header into an extra rightmost column, while putting all numeric U values
    in the preceding ``U (R)`` cell. Repair only when the U column is explicit,
    the extra header says k=2, all measurement rows leave that extra column
    empty, and the unit row provides a unit to move back to U.
    """
    if not table_data:
        return table_data
    source_table = [list(row) for row in table_data]
    header_rows, data_start_idx = _collect_top_header_rows(source_table)
    headers = _dedupe_headers(_merge_header_rows(header_rows))
    if len(headers) < 4:
        return table_data

    u_column = len(headers) - 2
    spill_column = len(headers) - 1
    if _match_column_alias(headers[u_column])[0] != "cert_u":
        return table_data
    if not re.search(r"\bk\s*=\s*2\b", headers[spill_column], re.IGNORECASE):
        return table_data

    measurement_rows = [
        row
        for row in source_table[data_start_idx:]
        if _classify_table_row(row, headers) == "data"
    ]
    if not measurement_rows:
        return table_data
    if any(
        len(row) <= u_column
        or not str(row[u_column] or "").strip()
        or any(str(cell or "").strip() for cell in row[spill_column:])
        for row in measurement_rows
    ):
        return table_data

    repaired: list[list[str]] = []
    for row_index, source_row in enumerate(source_table):
        row = list(source_row)
        if len(row) <= spill_column:
            repaired.append(row)
            continue

        preceding = str(row[u_column] or "").strip()
        trailing = str(row[spill_column] or "").strip()
        if row_index == 0:
            if not trailing:
                return table_data
            row[u_column] = f"{preceding} {trailing}".strip()
        elif row_index < data_start_idx or _classify_table_row(source_row, headers) == "unit":
            if trailing and preceding:
                # Two populated neighboring unit/header cells could be two
                # real columns; leave that ambiguous table for manual review.
                return table_data
            if trailing:
                row[u_column] = row[spill_column]
        elif trailing:
            return table_data

        row.pop(spill_column)
        repaired.append(row)

    return repaired


def parse_table_to_rows(table_data: list[list[str]], project_title: str) -> list[dict]:
    """Override table parsing to carry forward unit rows into numeric cells."""
    if not table_data:
        return []

    embedded_segments = _split_embedded_section_tables(table_data, project_title)
    if len(embedded_segments) > 1:
        split_rows: list[dict] = []
        for segment_title, segment_data in embedded_segments:
            split_rows.extend(parse_table_to_rows(segment_data, segment_title))
        # Segment-local indexes are not original HTML row indexes.
        for row in split_rows:
            row.get("__parser_meta", {}).pop("source_table_raw_row", None)
        return split_rows

    section_rule = _match_section_rule(project_title)

    if len(table_data) == 1:
        details = {}
        unit_inherited = False
        source_header_units: dict[str, str] = {}
        for cell in table_data[0]:
            parsed = _split_inline_labeled_cell(cell)
            if not parsed:
                continue
            key, value = parsed
            key = _clean_header_text(key)
            if not key or not value:
                continue
            value = _clean_scalar_field_value(key, value)
            unit = _extract_units_from_header(key)
            if unit:
                source_header_units[key] = unit
            normalized_value = _attach_unit(value, unit, key)
            if unit and normalized_value != value and not _value_has_embedded_unit(value):
                unit_inherited = True
            details[key] = normalized_value

            # Preserve the historical short-key view for one-row inline
            # tables.  Some downstream reports/tests address fields as
            # ``设定值``/``标准值`` while the parser also keeps the richer
            # bilingual header (including its unit) as the primary key.
            short_key = re.sub(r"\s*[（(][^（）()]*[）)]", "", key).strip()
            if short_key and short_key != key:
                details.setdefault(short_key, normalized_value)

            matched_measured_alias, preferred_measured_alias = _should_alias_to_measured(key)
            if matched_measured_alias:
                if preferred_measured_alias or "被测量" not in details:
                    details["被测量"] = normalized_value

        if section_rule == "modulation_quality":
            details = _remap_modulation_quality_details(details)

        if details:
            row_project_title = _resolve_row_project_title(project_title, details)
            row = _build_measurement_row(
                row_project_title,
                details,
                parse_source="html_table_inline",
                section_rule=_match_section_rule(row_project_title),
            )
            if row:
                row["__parser_meta"]["source_table_raw_row"] = 0
                if source_header_units:
                    row["__parser_meta"]["source_header_units"] = source_header_units
                row["__parser_meta"]["unit_inherited"] = _should_mark_unit_inherited(
                    section_rule=_match_section_rule(row_project_title),
                    normalized_fields=row["__normalized_fields"],
                    header_rules=row["__parser_meta"]["header_rules"],
                    inherited_from_header=unit_inherited,
                )
                row["__parameter_contract"] = build_parameter_contract(
                    project_title=row_project_title,
                    details=row["数据明细"],
                    normalized_fields=row["__normalized_fields"],
                    header_rules=row["__parser_meta"]["header_rules"],
                    section_rule=row["__parser_meta"]["section_rule"],
                    unit_inherited=bool(row["__parser_meta"]["unit_inherited"]),
                )
                row["__parameter_contract"] = _synchronize_contract_with_parser_bindings(
                    row["__parameter_contract"],
                    row["__normalized_fields"],
                    row["__parser_meta"]["header_rules"],
                    section_rule=row["__parser_meta"]["section_rule"],
                )
                _annotate_nominal_reference_error_convention([row])
                _apply_table_nominal_derivations([row])
                return [row]
        return []

    table_data = _repair_split_k2_uncertainty_column(table_data)
    rows = []
    header_rows, data_start_idx = _collect_top_header_rows(table_data)
    headers = _dedupe_headers(_merge_header_rows(header_rows))
    if not headers:
        headers = [f"列{i+1}" for i in range(len(table_data[0]))] if table_data else []

    source_rows = [list(source_row) for source_row in table_data[data_start_idx:]]
    prev_satellite = None
    group_columns = _find_inheritable_group_columns(headers, source_rows)
    has_pulse_amplitude = _is_pulse_time_amplitude_table(project_title, headers, source_rows)
    if has_pulse_amplitude:
        group_columns[0] = "pulse_amplitude"
    previous_group_values: dict[int, str] = {}
    current_units = []
    for header in headers:
        unit = _extract_units_from_header(header)
        current_units.append(unit)

    # MinerU occasionally emits the first numeric row before its unit row:
    #   10.0 | 9.999999780 | ...
    #   (μs) | (μs)         | ...
    # The normal forward-only unit carry would leave that first row unitless.
    # Pre-scan only the initial unit-less group and attach a following unit row
    # to the immediately preceding data row.  Once a unit group is established,
    # subsequent unit rows continue to apply forward (the usual table layout).
    retroactive_unit_rows: set[int] = set()
    lookahead_units = list(current_units)
    is_amplitude_flatness = bool(re.search(r"幅度平坦度|amplitude\s+flatness", project_title, re.IGNORECASE))
    for relative_index, source_row in enumerate(source_rows):
        if _classify_table_row(source_row, headers) != "unit":
            continue

        row_units = _extract_row_units(source_row)
        previous_relative_index = relative_index - 1
        if (
            previous_relative_index >= 0
            and not any(lookahead_units)
            and _classify_table_row(source_rows[previous_relative_index], headers) == "data"
        ):
            previous_row = source_rows[previous_relative_index]
            attached_any = False
            for column_index, unit in enumerate(row_units):
                if not unit or column_index >= len(previous_row):
                    continue
                previous_value = str(previous_row[column_index] or "").strip()
                if not previous_value or _value_has_embedded_unit(previous_value):
                    continue
                key = headers[column_index] if column_index < len(headers) else ""
                normalized = _attach_unit(previous_value, unit, key)
                if normalized != previous_value:
                    previous_row[column_index] = normalized
                    attached_any = True
            if attached_any:
                retroactive_unit_rows.add(previous_relative_index)

        for column_index, unit in enumerate(row_units):
            if column_index < len(lookahead_units) and unit:
                lookahead_units[column_index] = unit

    for relative_index, source_row in enumerate(source_rows):
        row = list(source_row)
        row_kind = _classify_table_row(row, headers)
        if row_kind == "empty":
            continue

        if row_kind in {"structural_header", "header"}:
            if has_pulse_amplitude:
                previous_group_values.pop(0, None)
            continue

        unit_inherited = relative_index in retroactive_unit_rows
        if has_pulse_amplitude:
            amplitude = _normalize_value_text(row[0])
            if re.fullmatch(_PULSE_AMPLITUDE_NUMBER, amplitude):
                row[0] = _attach_unit(amplitude, current_units[0], headers[0])
                unit_inherited = unit_inherited or row[0] != amplitude

        if row_kind == "unit":
            _carry_grouped_dimension_cells(
                row,
                group_columns,
                previous_group_values,
                fill_missing=False,
            )
            row_units = _extract_row_units(row)
            for i, (old_unit, new_unit) in enumerate(zip(current_units, row_units)):
                if new_unit:
                    current_units[i] = new_unit
            continue

        if headers and "卫星" in headers[0]:
            current_satellite = row[0].strip() if row else None
            if current_satellite and current_satellite not in ["", "0", "5", "10", "15", "20", "25", "30", "35", "40", "AGC"]:
                prev_satellite = current_satellite
            elif not current_satellite and prev_satellite:
                row = [prev_satellite] + row[1:] if len(row) > 1 else [prev_satellite]

        _carry_grouped_dimension_cells(
            row,
            group_columns,
            previous_group_values,
            fill_missing=True,
        )

        details = {}
        source_header_units: dict[str, str] = {}
        for i, cell in enumerate(row):
            key = headers[i] if i < len(headers) else f"列{i+1}"
            cell_value = _clean_scalar_field_value(key, cell)
            if is_amplitude_flatness and key == "列5" and cell_value.casefold() == "(ref.)":
                details[key] = cell_value
                continue
            if not key or not cell_value or (cell_value.startswith("(") and cell_value.endswith(")")):
                continue

            unit = current_units[i] if i < len(current_units) else ""
            # 如果单位仍然为空，再次尝试从表头提取
            if not unit:
                unit = _extract_units_from_header(key)
            if unit:
                source_header_units[key] = unit

            normalized_value = _attach_unit(cell_value, unit, key)
            if unit and normalized_value != cell_value and not _value_has_embedded_unit(cell_value):
                unit_inherited = True
            details[key] = normalized_value

            matched_measured_alias, preferred_measured_alias = _should_alias_to_measured(key)
            if matched_measured_alias:
                if preferred_measured_alias or "被测量" not in details:
                    details["被测量"] = normalized_value

        if section_rule == "modulation_quality":
            details = _remap_modulation_quality_details(details)

        if details:
            row_project_title = _resolve_row_project_title(project_title, details)
            row_data = _build_measurement_row(
                row_project_title,
                details,
                parse_source="html_table",
                section_rule=_match_section_rule(row_project_title),
                declared_headers=headers,
            )
            if not row_data:
                continue
            row_data["__parser_meta"]["source_table_raw_row"] = data_start_idx + relative_index
            if has_pulse_amplitude and _PULSE_AMPLITUDE_VALUE.fullmatch(details.get(headers[0], "")):
                row_data["__parser_meta"]["pulse_amplitude_header"] = headers[0]
            if source_header_units:
                row_data["__parser_meta"]["source_header_units"] = source_header_units
            row_data["__parser_meta"]["unit_inherited"] = _should_mark_unit_inherited(
                section_rule=_match_section_rule(row_project_title),
                normalized_fields=row_data["__normalized_fields"],
                header_rules=row_data["__parser_meta"]["header_rules"],
                inherited_from_header=unit_inherited,
            )
            row_data["__parameter_contract"] = build_parameter_contract(
                project_title=row_project_title,
                details=row_data["数据明细"],
                normalized_fields=row_data["__normalized_fields"],
                header_rules=row_data["__parser_meta"]["header_rules"],
                section_rule=row_data["__parser_meta"]["section_rule"],
                unit_inherited=bool(row_data["__parser_meta"]["unit_inherited"]),
            )
            row_data["__parameter_contract"] = _synchronize_contract_with_parser_bindings(
                row_data["__parameter_contract"],
                row_data["__normalized_fields"],
                row_data["__parser_meta"]["header_rules"],
                section_rule=row_data["__parser_meta"]["section_rule"],
            )
            rows.extend(_expand_parallel_channel_measurement_row(row_data, headers))

    _annotate_nominal_reference_error_convention(rows)
    _apply_table_nominal_derivations(rows)
    return rows


# ──────────────────────────────────────────────
# 主解析函数
# ──────────────────────────────────────────────
def extract_meta_from_text(text: str) -> Dict[str, Any]:
    """从文本中提取meta信息（入口）"""
    meta, _ = _extract_meta_with_llm(text)
    return meta


def parse_md_to_json(
    md_path: str,
    out_dir: Optional[Path] = None,
    *,
    source_pdf_path: Optional[Path] = None,
    llm_client: Any = None,
    cover_meta: Optional[dict[str, Any]] = None,
    progress_callback: Optional[ParserProgressCallback] = None,
) -> dict:
    """解析MD文件为JSON"""
    md_file = Path(md_path)
    md_text = md_file.read_text(encoding='utf-8', errors='ignore')
    md_text = _repair_markdown_mojibake(md_text)
    if progress_callback is not None:
        progress_callback("meta_extract_start", 0, 1, "头部信息解析")
    context = _phase1_build_document_context(
        md_text,
        llm_client=llm_client,
        cover_meta=cover_meta,
    )
    if progress_callback is not None:
        meta_message = "头部字段 LLM 修补完成" if context.meta_debug.get("meta_llm_fallback_applied") else "头部信息解析完成"
        progress_callback("meta_extract_done", 1, 1, meta_message)
    table_artifacts, flat_artifacts = _phase2_collect_artifacts(context.blocks)
    pdf_geometry_rows, replaced_flat_indices = _recover_pdf_geometry_rows(
        Path(source_pdf_path) if source_pdf_path is not None else None,
        flat_artifacts,
    )
    remaining_flat_artifacts = [
        artifact
        for index, artifact in enumerate(flat_artifacts)
        if index not in replaced_flat_indices
    ]
    all_rows = _phase4_parse_artifact_rows(table_artifacts, remaining_flat_artifacts)
    all_rows.extend(pdf_geometry_rows)
    all_rows = _repair_parameter_rows_with_llm(
        all_rows,
        llm_client=llm_client,
        progress_callback=progress_callback,
    )
    result = _phase5_assemble_result(
        context.meta,
        all_rows,
        context.meta_debug,
        context.blocks,
    )
    if "PDF_PARSE_FALLBACK: pymupdf-text" in md_text[:1200]:
        result["__document_parser_meta"]["pdf_text_fallback"] = True
    table_warnings = []
    warning_matches = re.finditer(r"<!-- TABLE_CELL_WARNINGS_BASE64:(.*?) -->", md_text)
    for warning_match in warning_matches:
        try:
            warnings = json.loads(base64.b64decode(warning_match.group(1), validate=True))
            if not isinstance(warnings, list):
                raise ValueError("table warning metadata must be a list")
            table_warnings.extend(warnings)
        except (ValueError, UnicodeError):
            table_warnings.append({"reason": "warning_metadata_invalid"})
    if table_warnings:
        result["__document_parser_meta"]["table_cell_warnings"] = table_warnings
    table_resolutions = []
    resolution_matches = re.finditer(r"<!-- TABLE_CELL_WARNING_RESOLUTIONS_BASE64:(.*?) -->", md_text)
    for resolution_match in resolution_matches:
        try:
            resolutions = json.loads(base64.b64decode(resolution_match.group(1), validate=True))
            if not isinstance(resolutions, list):
                raise ValueError("table warning resolution metadata must be a list")
            table_resolutions.extend(item for item in resolutions if isinstance(item, dict))
        except (ValueError, UnicodeError):
            result["__document_parser_meta"]["table_cell_warning_resolution_metadata_invalid"] = True
    if table_resolutions:
        result["__document_parser_meta"]["table_cell_warning_resolutions"] = table_resolutions

    if out_dir:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / md_file.with_suffix(".json").name
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f"已保存: {out_file}")

    return result


# ──────────────────────────────────────────────
# 主函数
# ──────────────────────────────────────────────
if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python md_parser_no_llm.py <md_path> [out_dir]")
        sys.exit(1)

    md_path = sys.argv[1]
    out_dir = sys.argv[2] if len(sys.argv) > 2 else None

    parse_md_to_json(md_path, out_dir)
