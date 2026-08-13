#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""输入灵敏度（input_sensitivity）语义目标的可执行规则。

从 parameter.py 抽出，集中承载该语义目标的仪器专属判定：
- 业务 override：输入灵敏度只检查文本是否乱码，正常即 PASS、乱码即 FAIL，跳过依据核验；
- 复合范围：同时核验频率轴与电平/灵敏度幅度范围。

依赖均来自底层模块（parser_core / validator / text_utils），不反向 import parameter.py，
避免循环依赖。parameter.py 主流程通过 import 这些函数调用。
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, List, Optional, Tuple

from ..parsing.parser_core import (
    parse_value_with_unit,
    _extract_value_token,
    _normalize_unit_text,
)
from ..judgment.validator import verify_range_logic
from ..foundation.text_utils import coerce_text as _coerce_text


def _is_input_sensitivity_match_item(match_item: str, range_val: str = "") -> bool:
    semantic_text = " ".join(part for part in [str(match_item or ""), str(range_val or "")] if part).lower()
    keywords = [
        "input_sensitivity",
        "frequency_measurement_range_and_input_sensitivity",
        "period_measurement_range_and_input_sensitivity",
        "频率测量范围及输入灵敏度",
        "周期测量范围及输入灵敏度",
        "输入灵敏度",
        "trigger sensitivity",
        "sensitivity",
    ]
    return any(keyword.lower() in semantic_text for keyword in keywords)


def _looks_like_garbled_text(text: str) -> bool:
    s = str(text or "").strip()
    if not s:
        return True

    mojibake_markers = [
        "锝", "鍔", "鏍", "涓", "鐢", "鍙", "绗", "浠", "鑼", "寮", "璇", "璁", "鏃", "鈿", "馃",
        "鐏", "垫", "晱", "�",
    ]
    if any(marker in s for marker in mojibake_markers):
        return True
    if "?" in s and re.search(r"[^\x00-\x7F]", s):
        return True
    weird_count = sum(s.count(ch) for ch in ["?", "□", "�"])
    return weird_count >= 2


def _is_input_sensitivity_check_param_name(param_name: str) -> bool:
    text = _coerce_text(param_name).lower()
    if not text:
        return False
    return any(
        token in text
        for token in (
            "input sensitivity",
            "trigger sensitivity",
            "frequency measurement and sensitivity",
            "frequency measurement range and sensitivity",
            "frequency measurement range and input sensitivity",
            "period measurement and sensitivity",
            "period measurement range and sensitivity",
            "period measurement range and input sensitivity",
            "输入灵敏度",
            "触发灵敏度",
            "灵敏度",
            "频率测量范围及输入灵敏度",
            "频率测量范围及灵敏度",
            "周期测量范围及输入灵敏度",
            "周期测量范围及灵敏度",
        )
    )


def _should_auto_pass_input_sensitivity_row(
    param_name: str,
    measure_val: str,
    *,
    cert_u: str = "",
    error_val: str = "",
    limit_val: str = "",
) -> bool:
    if not _is_input_sensitivity_check_param_name(param_name):
        return False
    measure_text = str(measure_val or "").strip()
    if not measure_text:
        return False
    return not _looks_like_garbled_text(measure_text)


def _should_fail_input_sensitivity_row_for_garble(
    param_name: str,
    measure_val: str,
    *,
    cert_u: str = "",
    error_val: str = "",
    limit_val: str = "",
) -> bool:
    if not _is_input_sensitivity_check_param_name(param_name):
        return False
    measure_text = str(measure_val or "").strip()
    if not measure_text:
        return True
    return _looks_like_garbled_text(measure_text)


def _resolve_input_sensitivity_business_override(
    *,
    param_name: str,
    selection_result: Any,
    measure_val: str,
    cert_u: str,
    error_val: str,
    limit_val: str,
) -> Optional[Tuple[str, str]]:
    """Apply the project-specific text-integrity rule for input sensitivity."""

    cert_point = getattr(selection_result, "cert_point", None) if selection_result is not None else None
    semantic_target = _coerce_text(getattr(cert_point, "semantic_target", ""))
    if semantic_target != "input_sensitivity" and not _is_input_sensitivity_check_param_name(param_name):
        return None

    if _should_fail_input_sensitivity_row_for_garble(
        param_name,
        measure_val,
        cert_u=cert_u,
        error_val=error_val,
        limit_val=limit_val,
    ):
        return (
            "FAIL",
            "按业务规则：输入灵敏度类参数仅检查文本是否存在乱码；当前检测到乱码或异常文本，跳过依据核验并判定FAIL",
        )

    if _should_auto_pass_input_sensitivity_row(
        param_name,
        measure_val,
        cert_u=cert_u,
        error_val=error_val,
        limit_val=limit_val,
    ):
        return (
            "PASS",
            "按业务规则：输入灵敏度类参数仅检查文本是否存在乱码；当前文本正常，跳过依据核验并判定PASS",
        )

    return None


def _extract_sensitivity_token(text: str) -> str:
    s = str(text or "")
    if not s:
        return ""

    patterns = [
        r"(?:灵敏度|Sensitivity|trigger level|threshold)[^:：]*[:：]\s*([^,，;\n]+)",
        r"([-+]?\d*\.?\d+\s*(?:dBmV|dBm|mV|uV|渭V|V|Vrms|Vpp))",
    ]
    for pattern in patterns:
        match = re.search(pattern, s, flags=re.IGNORECASE)
        if not match:
            continue
        token = _extract_value_token(match.group(1))
        if token:
            return token
    return ""


def _convert_sensitivity_token_for_range(token: str, outer_range: str) -> Tuple[str, List[str]]:
    notes: List[str] = []
    if not token:
        return "", notes

    raw = str(token).strip()
    num_match = re.search(r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", raw)
    if not num_match:
        return token, notes

    parsed_value = float(num_match.group(1))
    unit_match = re.search(r"(dBmV|dBm|dB)\b", raw, re.IGNORECASE)
    token_unit = _normalize_unit_text(unit_match.group(1) if unit_match else "")
    token_unit_lower = token_unit.lower()

    if token_unit_lower in {"dbm", "dbmv"}:
        if token_unit_lower == "dbm":
            power_w = 10 ** (parsed_value / 10.0) / 1000.0
            vrms = math.sqrt(power_w * 50.0)
            vpp = vrms * 2.0 * math.sqrt(2.0)
            notes.append(f"单位换算：{token} -> {vpp:.6g} V")
            return f"{vpp:.6g} V", notes

        vrms = (10 ** (parsed_value / 20.0)) * 1e-3
        vpp = vrms * 2.0 * math.sqrt(2.0)
        notes.append(f"单位换算：{token} -> {vpp:.6g} V")
        return f"{vpp:.6g} V", notes

    if token_unit_lower in {"db", "dbc", "dbc/hz"}:
        notes.append(f"保留原值：{token}")
        return token, notes

    return token, notes


def _verify_input_sensitivity_composite_range(
    frequency_val: str,
    sensitivity_val: str,
    range_val: str,
) -> Dict[str, Any]:
    range_text = str(range_val or "")
    outer_range = re.sub(r"\([^)]*\)", "", range_text).strip()
    axis_match = re.search(r"\(([^)]*)\)", range_text)
    axis_range = axis_match.group(1).strip() if axis_match else ""

    axis_payload = None
    amp_payload = None

    if axis_range and frequency_val:
        axis_payload = json.loads(verify_range_logic(frequency_val, axis_range))

    sensitivity_token = _extract_sensitivity_token(sensitivity_val)
    if not sensitivity_token:
        sensitivity_token = _extract_sensitivity_token(frequency_val)
    converted_token, conversion_notes = _convert_sensitivity_token_for_range(sensitivity_token, outer_range)

    if outer_range and converted_token:
        converted_numeric, _ = parse_value_with_unit(converted_token, keep_sign=True)
        outer_parts = [part.strip() for part in re.split(r"[~～,，]", outer_range) if part.strip()]
        if converted_numeric is not None and len(outer_parts) >= 2:
            lower_val, _ = parse_value_with_unit(outer_parts[0], keep_sign=True)
            upper_val, _ = parse_value_with_unit(outer_parts[1], keep_sign=True)
            if lower_val is not None and upper_val is not None:
                lower, upper = (lower_val, upper_val) if lower_val <= upper_val else (upper_val, lower_val)
                # Range comparison is strict project-wide.  Candidate values
                # outside either endpoint must not pass through an implicit
                # percentage margin.
                tolerance = 0.0
                pass_flag = (converted_numeric >= (lower - tolerance)) and (converted_numeric <= (upper + tolerance))
                amp_payload = {
                    "status": "PASS" if pass_flag else "FAIL",
                    "reason": (
                        f"测量值({converted_token})在范围内 [{outer_parts[0]}, {outer_parts[1]}]"
                        if pass_flag
                        else f"测量值({converted_token})不在范围内 [{outer_parts[0]}, {outer_parts[1]}]"
                    ),
                    "calc_type": "range",
                }

        if amp_payload is None:
            amp_payload = json.loads(verify_range_logic(converted_token, outer_range))

    if axis_payload is None and amp_payload is None:
        return {
            "status": "REVIEW",
            "reason": "复合输入灵敏度范围无法完整解析，需要人工复核",
            "calc_type": "range",
        }

    statuses = [p.get("status", "").upper() for p in [axis_payload, amp_payload] if p]
    if "FAIL" in statuses or "ERROR" in statuses:
        status = "FAIL"
    elif "REVIEW" in statuses:
        status = "REVIEW"
    else:
        status = "PASS"

    reason_parts: List[str] = []
    if axis_payload is not None:
        reason_parts.append(f"频率范围核验:{axis_payload.get('status')}({axis_payload.get('reason')})")
    if amp_payload is not None:
        reason_parts.append(f"电平范围核验:{amp_payload.get('status')}({amp_payload.get('reason')})")
    reason_parts.extend(conversion_notes)
    return {
        "status": status,
        "reason": "；".join(reason_parts) if reason_parts else "复合输入灵敏度范围核验完成",
        "calc_type": "range",
    }
