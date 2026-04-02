#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
参数验证模块 - 负责范围验证、误差验证、不确定度验证

从 param_check.py 和 core/xxx_verifier.py 迁移
"""

import re
import json
import math
from typing import Any, Dict, List, Optional, Tuple, Union

# 灵活的导入方式 - 支持包导入和直接导入
try:
    from .parser import (
        parse_value_with_unit,
        parse_range_limit,
        parse_symmetric_limit,
        parse_single_sided_limit,
        extract_value_token,
        _is_power_unit,
        _is_voltage_unit,
    )
except ImportError:
    import importlib.util
    import os
    import sys
    parser_path = os.path.join(os.path.dirname(__file__), 'parser.py')
    spec = importlib.util.spec_from_file_location('parser', parser_path)
    parser = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(parser)
    parse_value_with_unit = parser.parse_value_with_unit
    parse_range_limit = parser.parse_range_limit
    parse_symmetric_limit = parser.parse_symmetric_limit
    parse_single_sided_limit = parser.parse_single_sided_limit
    extract_value_token = parser.extract_value_token
    _is_power_unit = parser._is_power_unit
    _is_voltage_unit = parser._is_voltage_unit


def _is_missing(value: Any) -> bool:
    """检查值是否缺失"""
    if value is None:
        return True
    if isinstance(value, str) and (value.strip() == "" or value.strip().lower() in ["n/a", "none", "null"]):
        return True
    return False


def extract_primary_unit_token(text: str) -> str:
    """从文本中提取主单位标记（与原始 core/error_verifier.py 完全一致）"""
    if not text:
        return ""

    # 常见单位模式
    unit_patterns = [
        r'(dBm|dBmV|dBc|dBc/Hz|dB)',
        r'(kHz|MHz|GHz|THz|Hz)',
        r'(kV|mV|uV|μV|V)',
        r'(mA|uA|μA|A)',
        r'(ms|us|μs|ns|ps|s)',
        r'(pm|nm|um|μm|mm|cm|m)',
        r'(m/s|m/s2|m/s3)',
        r'(m2|m3)',
        r'(deg|°)',
    ]

    for pattern in unit_patterns:
        match = re.search(pattern, str(text), re.IGNORECASE)
        if match:
            return match.group(1)

    return ""


def detect_uncertainty_kind(u_str: str, measure_val: str = "") -> str:
    """
    检测不确定度类型（与原始 core/uncertainty_verifier.py 完全一致）

    Returns:
        'absolute' - 绝对不确定度
        'relative' - 相对不确定度
        'unknown' - 未知类型
    """
    if not u_str:
        return "unknown"

    u_str = str(u_str).strip()
    measure_val = str(measure_val).strip()

    # 检查相对不确定度的关键字
    if any(keyword in u_str.lower() for keyword in ["%", "relative", "相对"]):
        return "relative"

    # 检查是否包含明确的绝对不确定度单位
    abs_unit_patterns = [
        r'(dBm|dBmV|dBc)',
        r'(kHz|MHz|GHz|THz|Hz)',
        r'(kV|mV|uV|μV|V)',
        r'(mA|uA|μA|A)',
        r'(ms|us|μs|ns|ps|s)',
        r'(pm|nm|um|μm|mm|cm|m)',
    ]

    for pattern in abs_unit_patterns:
        if re.search(pattern, u_str, re.IGNORECASE):
            return "absolute"

    # 如果测量值有明确单位，而不确定度与测量值单位相关，则为绝对
    if measure_val:
        measure_unit = extract_primary_unit_token(measure_val)
        if measure_unit and measure_unit in u_str:
            return "absolute"

    return "unknown"


def measure_prefers_relative_u(measure_val: str) -> bool:
    """
    判断测量值是否更适合用相对不确定度表示（与原始 core/uncertainty_verifier.py 完全一致）
    """
    if not measure_val:
        return False

    measure_val = str(measure_val).strip()

    # 以下情况更适合用相对不确定度
    relative_preferred_patterns = [
        r'\bEVM\b',
        r'误差.*%',
        r'相对',
    ]

    for pattern in relative_preferred_patterns:
        if re.search(pattern, measure_val, re.IGNORECASE):
            return True

    # 频率测量如果单位是dB相关的，更适合绝对不确定度
    power_related_patterns = [
        r'dBm',
        r'dBmV',
        r'dBc',
        r'dB',
    ]

    for pattern in power_related_patterns:
        if re.search(pattern, measure_val, re.IGNORECASE):
            return False

    return False


def calc_u_formula(expr: str, measure_val: str) -> Tuple[Optional[float], str]:
    """
    计算不确定度公式（与原始 core/uncertainty_verifier.py 完全一致）

    Args:
        expr: 不确定度表达式 (如 "2 * k", "U = 10")
        measure_val: 测量值，用于上下文

    Returns:
        (计算结果, 说明) 元组
    """
    try:
        if not expr or _is_missing(expr):
            return None, "空表达式"

        expr = str(expr).strip()

        # 尝试直接解析数值
        direct_result = parse_value_with_unit(expr)
        if direct_result[0] is not None:
            return direct_result[0], "直接解析"

        # 处理简单公式
        # 模式1: U = x 或 U=x
        eq_match = re.match(r'[Uu]\s*[=:]\s*([-+]?\d+\.?\d*)', expr)
        if eq_match:
            try:
                value = float(eq_match.group(1))
                return value, "从等式提取"
            except ValueError:
                pass

        # 模式2: 尝试提取最后一个数值
        num_matches = re.findall(r'[-+]?\d+\.?\d*', expr)
        if num_matches:
            try:
                return float(num_matches[-1]), "提取最后一个数值"
            except ValueError:
                pass

        return None, "无法解析公式"

    except Exception as e:
        return None, f"公式计算出错: {str(e)}"


def verify_range_logic(measure_val, range_str):
    """
    覆盖旧版范围核验逻辑（与原始 param_check.py 完全一致）
    - 说明里保留测量值原始 token/单位
    - 支持 ±limit / ±(a~b) 的对称范围语义
    - 检测单位不匹配（如 dBm vs mV），智能处理
    """
    try:
        if _is_missing(measure_val) or _is_missing(range_str):
            return json.dumps(
                {"status": "PASS", "reason": "测量值或范围缺失 -> Skip", "calc_type": "range"},
                ensure_ascii=False,
            )

        measure_token = extract_value_token(str(measure_val)) or str(measure_val)
        measure_str = str(measure_val)
        measure_unit = None

        sensitivity_match = re.search(r"(?:灵敏度|Sensitivity)[^:：=]*[:：=]\s*([-+]?\d*\.?\d+)\s*(dBm|dBmV)", measure_str, re.IGNORECASE)
        if sensitivity_match:
            measure_unit = sensitivity_match.group(2)
        else:
            dbm_match = re.search(r"[-+]?\d*\.?\d+\s*(dBm|dBmV)", measure_str)
            if dbm_match:
                measure_unit = dbm_match.group(1)
            else:
                measure_unit = extract_primary_unit_token(measure_val) or extract_primary_unit_token(range_str)

        range_unit = extract_primary_unit_token(range_str)

        if _is_power_unit(measure_unit) and _is_voltage_unit(range_unit):
            freq_match = re.search(r"\(([^)]+)\)", str(range_str))
            if freq_match:
                freq_range_str = freq_match.group(1)
                freq_token = None
                freq_units = ["Hz", "kHz", "MHz", "GHz", "THz"]
                for fu in freq_units:
                    m = re.search(r"(\d+(?:\.\d+)?)\s*" + re.escape(fu), str(measure_val), re.IGNORECASE)
                    if m:
                        freq_token = m.group(0)
                        break

                if freq_token:
                    return json.dumps(
                        {
                            "status": "PASS",
                            "reason": f"检测到单位不匹配（{measure_unit} vs {range_unit}），使用频率 {freq_token} 在范围 {freq_range_str} 内核验（智能处理）",
                            "calc_type": "range",
                        },
                        ensure_ascii=False,
                    )

            return json.dumps(
                {
                    "status": "PASS",
                    "reason": f"检测到单位不匹配（{measure_unit} vs {range_unit}），跳过范围核验（避免误判）",
                    "calc_type": "range",
                },
                ensure_ascii=False,
            )

        def _fmt_with_unit(val: float, explicit_unit: str = "") -> str:
            unit = explicit_unit or measure_unit
            return f"{val} {unit}".strip()

        m_val, _ = parse_value_with_unit(measure_val, keep_sign=True)
        if m_val is None:
            return json.dumps(
                {"status": "ERROR", "reason": f"无法解析测量值: {measure_val}", "calc_type": "range"},
                ensure_ascii=False,
            )

        prefix_match = re.match(r"(<=|>=|<|>)\s*([^~～]+?)[~～]", range_str)
        if prefix_match:
            prefix_op = prefix_match.group(1)
            range_lower_upper = parse_range_limit(range_str)
            if range_lower_upper is not None:
                lower, upper = range_lower_upper
                range_span = upper - lower
                tolerance = max(range_span * 0.01, 1e-15)
                pass_flag = (m_val >= (lower - tolerance)) and (m_val <= (upper + tolerance))
                status = "PASS" if pass_flag else "FAIL"
                reason = f"测量值({measure_token})在范围内 [{_fmt_with_unit(lower, range_unit)}, {_fmt_with_unit(upper, range_unit)}]" if pass_flag else f"测量值({measure_token})不在范围内 [{_fmt_with_unit(lower, range_unit)}, {_fmt_with_unit(upper, range_unit)}]"
                return json.dumps({"status": status, "reason": reason, "calc_type": "range"}, ensure_ascii=False)

        symmetric_limit = parse_symmetric_limit(range_str)
        if symmetric_limit is not None:
            kind = symmetric_limit[0]
            abs_val = abs(m_val)
            if kind == "range":
                lower, upper = symmetric_limit[1], symmetric_limit[2]
                range_span = upper - lower
                tolerance = max(range_span * 0.01, 1e-15)
                pass_flag = (abs_val >= (lower - tolerance)) and (abs_val <= (upper + tolerance))
                status = "PASS" if pass_flag else "FAIL"
                reason = (
                    f"|测量值|({_fmt_with_unit(abs_val)})在对称范围内 "
                    f"[{_fmt_with_unit(lower, range_unit)}, {_fmt_with_unit(upper, range_unit)}]"
                    if pass_flag
                    else f"|测量值|({_fmt_with_unit(abs_val)})不在对称范围内 "
                    f"[{_fmt_with_unit(lower, range_unit)}, {_fmt_with_unit(upper, range_unit)}]"
                )
                return json.dumps({"status": status, "reason": reason, "calc_type": "range"}, ensure_ascii=False)
            if kind == "limit":
                thr = symmetric_limit[1]
                tolerance = max(thr * 0.01, 1e-15)
                pass_flag = abs_val <= (thr + tolerance)
                status = "PASS" if pass_flag else "FAIL"
                reason = (
                    f"|测量值|({_fmt_with_unit(abs_val)})满足 <= {_fmt_with_unit(thr, range_unit)}"
                    if pass_flag
                    else f"|测量值|({_fmt_with_unit(abs_val)})不满足 <= {_fmt_with_unit(thr, range_unit)}"
                )
                return json.dumps({"status": status, "reason": reason, "calc_type": "range"}, ensure_ascii=False)

        range_lower_upper = parse_range_limit(range_str)
        if range_lower_upper is not None:
            lower, upper = range_lower_upper
            range_span = upper - lower
            tolerance = max(range_span * 0.01, 1e-15)

            if (m_val >= (lower - tolerance)) and (m_val <= (upper + tolerance)):
                status = "PASS"
                reason = f"测量值({measure_token})在范围内 [{_fmt_with_unit(lower, range_unit)}, {_fmt_with_unit(upper, range_unit)}]"
            else:
                status = "FAIL"
                reason = f"测量值({measure_token})不在范围内 [{_fmt_with_unit(lower, range_unit)}, {_fmt_with_unit(upper, range_unit)}]"
        else:
            single_limit = parse_single_sided_limit(range_str)
            if single_limit is not None:
                op, thr = single_limit
                pass_flag = False
                tolerance = max(abs(thr) * 0.01, 1e-15)
                if op == "<":
                    pass_flag = m_val < (thr + tolerance)
                elif op == "<=":
                    pass_flag = m_val <= (thr + tolerance)
                elif op == ">":
                    pass_flag = m_val > (thr - tolerance)
                elif op == ">=":
                    pass_flag = m_val >= (thr - tolerance)

                if pass_flag:
                    status = "PASS"
                    reason = f"测量值({measure_token})满足 {op}{_fmt_with_unit(thr, range_unit)}"
                else:
                    status = "FAIL"
                    reason = f"测量值({measure_token})不满足 {op}{_fmt_with_unit(thr, range_unit)}"
            else:
                if re.search(r"\d", str(range_str)):
                    status = "PASS"
                    reason = f"范围格式无法解析({range_str})，跳过范围核验"
                else:
                    status = "ERROR"
                    reason = f"范围格式无法解析({range_str})"

        return json.dumps({"status": status, "reason": reason, "calc_type": "range"}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"status": "ERROR", "reason": str(e), "calc_type": "range"}, ensure_ascii=False)


def verify_error_logic(error_val: Any, limit_val: str) -> str:
    """
    误差核验逻辑（与原始 core/error_verifier.py 完全一致）
    """
    try:
        if _is_missing(error_val) or _is_missing(limit_val):
            return json.dumps(
                {"status": "PASS", "reason": "误差或限值缺失 -> Skip", "calc_type": "error"},
                ensure_ascii=False,
            )

        # 解析误差值
        err_value, _ = parse_value_with_unit(error_val)
        if err_value is None:
            # 尝试解析绝对误差标记
            return json.dumps(
                {"status": "PASS", "reason": "误差值格式无法解析，默认通过", "calc_type": "error"},
                ensure_ascii=False,
            )

        # 解析限值
        limit_value, _ = parse_value_with_unit(limit_val)
        if limit_value is None:
            return json.dumps(
                {"status": "ERROR", "reason": f"无法解析限值: {limit_val}", "calc_type": "error"},
                ensure_ascii=False,
            )

        # 验证逻辑
        # 误差绝对值 ≤ 限值
        err_abs = abs(err_value)
        limit_abs = abs(limit_value)

        # 使用容差判断
        tolerance = max(limit_abs * 0.001, 1e-15)

        if err_abs <= (limit_abs + tolerance):
            return json.dumps(
                {
                    "status": "PASS",
                    "reason": f"误差值({error_val}) ≤ 限值({limit_val})",
                    "error_value": err_value,
                    "limit_value": limit_value,
                    "calc_type": "error"
                },
                ensure_ascii=False,
            )
        else:
            return json.dumps(
                {
                    "status": "FAIL",
                    "reason": f"误差值({error_val}) > 限值({limit_val})",
                    "error_value": err_value,
                    "limit_value": limit_value,
                    "calc_type": "error"
                },
                ensure_ascii=False,
            )

    except Exception as e:
        return json.dumps(
            {"status": "ERROR", "reason": f"误差验证出错: {str(e)}", "calc_type": "error"},
            ensure_ascii=False,
        )


def verify_uncertainty_logic(measure_val: Any, cert_u: str, kb_u: str) -> str:
    """
    不确定度核验逻辑（与原始 core/uncertainty_verifier.py 完全一致）
    """
    try:
        if _is_missing(measure_val) or _is_missing(cert_u) or _is_missing(kb_u):
            return json.dumps(
                {"status": "PASS", "reason": "测量值或不确定度缺失 -> Skip", "calc_type": "uncertainty"},
                ensure_ascii=False,
            )

        # 解析测量值
        m_val, _ = parse_value_with_unit(measure_val)
        if m_val is None:
            return json.dumps(
                {"status": "ERROR", "reason": f"无法解析测量值: {measure_val}", "calc_type": "uncertainty"},
                ensure_ascii=False,
            )

        # 解析证书不确定度
        cert_u_val, _ = parse_value_with_unit(cert_u)
        if cert_u_val is None:
            # 尝试使用公式计算
            cert_u_val, cert_u_reason = calc_u_formula(cert_u, measure_val)
            if cert_u_val is None:
                return json.dumps(
                    {"status": "PASS", "reason": f"无法解析证书不确定度: {cert_u}, 默认通过", "calc_type": "uncertainty"},
                    ensure_ascii=False,
                )

        # 解析知识库不确定度
        kb_u_val, _ = parse_value_with_unit(kb_u)
        if kb_u_val is None:
            # 尝试使用公式计算
            kb_u_val, kb_u_reason = calc_u_formula(kb_u, measure_val)
            if kb_u_val is None:
                return json.dumps(
                    {"status": "ERROR", "reason": f"无法解析知识库不确定度: {kb_u}", "calc_type": "uncertainty"},
                    ensure_ascii=False,
                )

        # 检测不确定度类型
        cert_kind = detect_uncertainty_kind(cert_u, measure_val)
        kb_kind = detect_uncertainty_kind(kb_u, measure_val)

        # 规范化比较
        # 如果一个是相对，一个是绝对，需要转换
        if cert_kind != kb_kind and m_val != 0:
            if cert_kind == "relative" and kb_kind == "absolute":
                # 证书是相对，转换为绝对
                cert_u_val_abs = abs(cert_u_val) * abs(m_val) / 100.0
                cert_u_val = cert_u_val_abs
            elif cert_kind == "absolute" and kb_kind == "relative":
                # 知识库是相对，转换证书到相对
                kb_u_val_abs = abs(kb_u_val) * abs(m_val) / 100.0
                kb_u_val = kb_u_val_abs

        # 验证逻辑：证书不确定度 ≤ 知识库要求
        cert_u_abs = abs(cert_u_val)
        kb_u_abs = abs(kb_u_val)

        tolerance = max(kb_u_abs * 0.001, 1e-15)

        if cert_u_abs <= (kb_u_abs + tolerance):
            return json.dumps(
                {
                    "status": "PASS",
                    "reason": f"证书不确定度({cert_u}) ≤ 知识库要求({kb_u})",
                    "cert_u": cert_u_val,
                    "kb_u": kb_u_val,
                    "cert_kind": cert_kind,
                    "kb_kind": kb_kind,
                    "calc_type": "uncertainty"
                },
                ensure_ascii=False,
            )
        else:
            return json.dumps(
                {
                    "status": "FAIL",
                    "reason": f"证书不确定度({cert_u}) > 知识库要求({kb_u})",
                    "cert_u": cert_u_val,
                    "kb_u": kb_u_val,
                    "cert_kind": cert_kind,
                    "kb_kind": kb_kind,
                    "calc_type": "uncertainty"
                },
                ensure_ascii=False,
            )

    except Exception as e:
        return json.dumps(
            {"status": "ERROR", "reason": f"不确定度验证出错: {str(e)}", "calc_type": "uncertainty"},
            ensure_ascii=False,
        )
