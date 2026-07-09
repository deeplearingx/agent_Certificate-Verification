#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""KB 候选源解析 / 选择 / 展示适配层。

从 parameter.py 抽出对知识库候选（KB source dict 与 selector candidate 对象）的解释与格式化：
- 频点是否落在 KB 频率轴、KB 误差限/不确定度文本解析、KB measured 展示名；
- 无同依据候选时的 fallback 评分选择；
- candidate 轴归一化值、频段摘要、轴标签、证书轴对照展示。

依赖均来自低层模块与已抽出层（text_utils / param_access / semantic / parser_domain /
rules / selector），不反向 import parameter.py，避免循环依赖。
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from . import selector as _selector_module
from ..foundation.text_utils import coerce_text as _coerce_text
from ..foundation.param_access import _normalize_key_for_match
from .semantic import _extract_frequency_hz_from_text
from ..parsing.parser_domain import _parse_frequency_range, _parse_frequency_point_list
from .rules import FALLBACK_SCORE_RULES


def _candidate_matches_frequency_point(point_text: str, kb_source: Dict[str, Any]) -> bool:
    point_freq_hz = _extract_frequency_hz_from_text(point_text)
    if point_freq_hz is None:
        return True
    if not isinstance(kb_source, dict):
        return False

    segment_values = kb_source.get("measure_range_segments")
    if isinstance(segment_values, str):
        try:
            loaded_segments = json.loads(segment_values)
            if isinstance(loaded_segments, list):
                segment_values = loaded_segments
        except Exception:
            segment_values = [part.strip() for part in re.split(r"[；;]", segment_values) if part.strip()]
    elif isinstance(segment_values, tuple):
        segment_values = list(segment_values)

    candidate_texts = [
        *([_coerce_text(seg) for seg in segment_values] if isinstance(segment_values, list) else []),
        _coerce_text(kb_source.get("measure_range_segments_text")),
        _coerce_text(kb_source.get("measure_range_text")),
        _coerce_text(kb_source.get("measure_range")),
        _coerce_text(kb_source.get("range")),
        _coerce_text(kb_source.get("raw")),
        _coerce_text(kb_source.get("raw_block")),
    ]
    saw_explicit_frequency_axis = False
    for text in candidate_texts:
        if not text:
            continue
        try:
            freq_range = _parse_frequency_range(text)
        except Exception:
            freq_range = None
        if freq_range and freq_range[0] is not None and freq_range[1] is not None:
            saw_explicit_frequency_axis = True
            if freq_range[0] <= point_freq_hz <= freq_range[1]:
                return True
        points = _parse_frequency_point_list(text)
        if points:
            saw_explicit_frequency_axis = True
            for candidate_freq in points:
                if abs(point_freq_hz - candidate_freq) <= max(1.0, abs(candidate_freq) * 1e-12):
                    return True
    if not saw_explicit_frequency_axis:
        return True
    return False


def _format_kb_measured_display(kb_measured: str, kb_range: str, capability_target: str = "") -> str:
    kb_measured = _coerce_text(kb_measured, "N/A") or "N/A"
    kb_range = _coerce_text(kb_range, "N/A") or "N/A"
    if capability_target == "input_sensitivity" and kb_range != "N/A":
        if any(token in kb_range.lower() for token in ("hz", "khz", "mhz", "ghz")):
            return "频率测量范围及输入灵敏度"
        if any(token in kb_range.lower() for token in ("ps", "ns", "us", "ms", "s")):
            return "周期测量范围及输入灵敏度"
    if kb_measured == "频率" and kb_range != "N/A":
        return f"{kb_measured}（{kb_range}）"
    return kb_measured


def _fallback_select_kb_entry(
    param_name: str,
    measure_val: str,
    error_val: str,
    cert_u: str,
    kb_items: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    query_parts = [
        _coerce_text(param_name),
        _coerce_text(measure_val),
        _coerce_text(error_val),
        _coerce_text(cert_u),
    ]
    query_norm = _normalize_key_for_match(" ".join(part for part in query_parts if part))
    if not query_norm or not kb_items:
        return None

    best_item = None
    best_score = 0.0
    for item in kb_items:
        candidate_parts = [
            _coerce_text(item.get("measured")),
            _coerce_text(item.get("standard_name")),
            _coerce_text(item.get("file_code")),
            _coerce_text(item.get("measure_range_segments_text")),
            _coerce_text(item.get("measure_range_text")),
            _coerce_text(item.get("error_limit_text")),
            _format_uncertainty_text(item.get("uncertainty")),
            _coerce_text(item.get("raw")),
        ]
        candidate_norm = _normalize_key_for_match(" ".join(part for part in candidate_parts if part))
        if not candidate_norm:
            continue

        score = 0.0
        if query_norm in candidate_norm or candidate_norm in query_norm:
            score += 5.0
        query_tokens = set(re.findall(r"[a-z0-9\u4e00-\u9fff]+", query_norm))
        candidate_tokens = set(re.findall(r"[a-z0-9\u4e00-\u9fff]+", candidate_norm))
        score += float(len(query_tokens & candidate_tokens))

        if any(token in query_norm for token in ["frequencymeasurement", "频率测量", "frequency measurement"]):
            if any(token in candidate_norm for token in ["periodmeasurement", "周期测量", "period measurement", "period_range", "周期"]):
                score += FALLBACK_SCORE_RULES["frequency_measurement"]["period_penalty"]
            if any(token in candidate_norm for token in ["frequency_range", "frequency", "频率"]):
                score += FALLBACK_SCORE_RULES["frequency_measurement"]["frequency_bonus"]
        if any(token in query_norm for token in ["periodmeasurement", "周期测量", "period measurement"]):
            if any(token in candidate_norm for token in ["frequencymeasurement", "频率测量", "frequency measurement", "frequency_range", "频率"]):
                score += FALLBACK_SCORE_RULES["period_measurement"]["frequency_penalty"]
            if any(token in candidate_norm for token in ["period_range", "period", "周期"]):
                score += FALLBACK_SCORE_RULES["period_measurement"]["period_bonus"]

        if any(token in query_norm for token in ["frequencymeasurementrange", "频率测量范围", "frequency range", "频率范围"]):
            if any(token in candidate_norm for token in ["input_sensitivity", "sensitivity", "灵敏度", "触发"]):
                score += FALLBACK_SCORE_RULES["frequency_measurement_range"]["sensitivity_penalty"]
            if any(token in candidate_norm for token in ["frequency_range", "frequency", "频率"]):
                score += FALLBACK_SCORE_RULES["frequency_measurement_range"]["frequency_bonus"]
        if any(token in query_norm for token in ["periodmeasurementrange", "周期测量范围", "period range", "周期范围"]):
            if any(token in candidate_norm for token in ["input_sensitivity", "sensitivity", "灵敏度", "触发"]):
                score += FALLBACK_SCORE_RULES["period_measurement_range"]["sensitivity_penalty"]
            if any(token in candidate_norm for token in ["period_range", "period", "周期"]):
                score += FALLBACK_SCORE_RULES["period_measurement_range"]["period_bonus"]
        if any(token in query_norm for token in ["sensitivity", "灵敏度", "trigger", "触发"]):
            if any(token in candidate_norm for token in ["input_sensitivity", "sensitivity", "灵敏度", "触发"]):
                score += FALLBACK_SCORE_RULES["sensitivity"]["sensitivity_bonus"]
            if any(token in candidate_norm for token in ["frequency_range", "frequency", "频率", "period_range", "period", "周期"]):
                score += FALLBACK_SCORE_RULES["sensitivity"]["non_sensitivity_penalty"]
        if score > best_score:
            best_score = score
            best_item = item

    return best_item if best_score > 0 else None


def _extract_kb_error_limit(source: Dict[str, Any], *, strict_keys_only: bool = False) -> str:
    if not isinstance(source, dict):
        return "N/A"

    for key in (
        "error_limit_text",
        "limit_text",
        "允许误差",
        "允许范围",
        "限值",
        "最大允许误差",
        "误差限值",
        "limit",
        "Limit",
    ):
        text = _coerce_text(source.get(key))
        if text:
            return text

    meta = source.get("meta") or source.get("metadata") or {}
    if isinstance(meta, dict):
        for key in (
            "error_limit_text",
            "limit_text",
            "允许误差",
            "允许范围",
            "限值",
            "最大允许误差",
            "误差限值",
            "limit",
            "Limit",
        ):
            text = _coerce_text(meta.get(key))
            if text:
                return text

    if strict_keys_only:
        return "N/A"

    raw = _coerce_text(source.get("raw"))
    if raw:
        patterns = [
            r"(?:最大允许误差|允许误差|误差限值|限值|limit)[：:\s]*([^。\n;；]+)",
            r"(?:误差|偏差)[：:\s]*([^。\n;；]+)",
        ]
        for pattern in patterns:
            match = re.search(pattern, raw, re.IGNORECASE)
            if match:
                return match.group(1).strip()

        keyword_lines = []
        for line in raw.splitlines():
            line_text = _coerce_text(line)
            if not line_text:
                continue
            lowered = line_text.lower()
            if any(token in lowered for token in ("允许误差", "误差限值", "最大允许误差", "限值", "容差", "允差", "limit", "偏差")):
                keyword_lines.append(line_text)
        for line_text in keyword_lines:
            match = re.search(r"[：:]\s*([^。\n;；]+)", line_text)
            if match:
                candidate = match.group(1).strip()
                if candidate and not re.search(r"^\s*(n/?a|na|无|未知)\s*$", candidate, re.IGNORECASE):
                    return candidate
            if re.search(r"[≤≥<>]=?\s*[-+]?\d", line_text):
                return line_text.strip()

    return "N/A"


def _format_uncertainty_text(value: Any) -> str:
    if isinstance(value, dict):
        display = _coerce_text(value.get("value_display"))
        if display:
            return display
        raw = _coerce_text(value.get("value") or value.get("text") or value.get("raw"))
        if raw:
            return raw
        u_type = _coerce_text(value.get("type")).lower()
        if u_type in {"rel", "urel", "relative"}:
            prefix = "Urel="
        elif u_type in {"u", "absolute"}:
            prefix = "U="
        else:
            prefix = ""
        fallback = _coerce_text(value.get("expr") or value.get("formula"))
        if fallback:
            return f"{prefix}{fallback}" if prefix and not fallback.startswith(prefix) else fallback
    return _coerce_text(value, "N/A") or "N/A"


def _format_normalized_axis_value(value: Optional[float], axis_family: Optional[str]) -> str:
    if value is None:
        return "N/A"
    if axis_family == "frequency_band":
        return f"{value:.12g} Hz"
    if axis_family == "period_band":
        return f"{value:.12g} s"
    return f"{value:.12g}"


def _format_candidate_band_summary(candidate: Any) -> str:
    if candidate is None:
        return "N/A"
    axis_family = getattr(candidate, "condition_axis", None)
    band_kind = getattr(candidate, "band_kind", "none")
    if band_kind == "discrete":
        points = getattr(candidate, "discrete_points", ()) or ()
        display = ", ".join(_format_normalized_axis_value(point, axis_family) for point in points[:8])
        if len(points) > 8:
            display += ", ..."
        return display or "N/A"
    if band_kind == "range":
        lower = getattr(candidate, "band_lower", None)
        upper = getattr(candidate, "band_upper", None)
        return f"[{_format_normalized_axis_value(lower, axis_family)}, {_format_normalized_axis_value(upper, axis_family)}]"
    return "N/A"


def _audit_axis_labels_for_candidate(candidate: Any) -> Tuple[str, str]:
    if candidate is None:
        return "`测量点归一化` ", "`KB范围归一化` "

    capability_target = getattr(candidate, "capability_target", "")
    result_quantity = getattr(candidate, "result_quantity", "")
    axis_family = getattr(candidate, "condition_axis", None)

    if capability_target == "power_accuracy" and result_quantity in {"power_value", "power_error"}:
        if axis_family == "frequency_band":
            return "`频率轴归一化` ", "`候选频段归一化` "
        if axis_family == "period_band":
            return "`时间轴归一化` ", "`候选区间归一化` "

    return "`测量点归一化` ", "`KB范围归一化` "


def _format_cert_axis_for_candidate(
    candidate: Any,
    measure_value: str,
    reference_value: str,
    point_value: str,
    point_text: str,
) -> str:
    if candidate is None:
        return "N/A"
    axis_family = getattr(candidate, "condition_axis", None)
    capability_target = getattr(candidate, "capability_target", "")
    raw_inputs = (measure_value, reference_value, point_value, point_text)
    if capability_target in {"reference_oscillator", "period_range"}:
        raw_inputs = (reference_value, measure_value, point_value, point_text)
    for raw in raw_inputs:
        text = _coerce_text(raw)
        if not text or text == "N/A":
            continue
        if axis_family == "frequency_band":
            parsed = _extract_frequency_hz_from_text(text)
            if parsed is not None:
                return _format_normalized_axis_value(parsed, axis_family)
        elif axis_family == "period_band":
            parsed = _selector_module._extract_time_axis_from_text(text)
            if parsed is not None:
                return _format_normalized_axis_value(parsed, axis_family)
    return "N/A"
