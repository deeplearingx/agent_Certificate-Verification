#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
参数解析器模块 - 负责值解析、单位转换和正则表达式匹配

包含 param_check.py 中的核心解析功能
"""

import re
from typing import Any, Dict, List, Optional, Tuple, Union
import math


# ===================== 配置 =====================

# 支持 6.6×10⁻⁹ 这类科学计数法的解析
SUPERSCRIPT_MAP = {
    '⁰': '0', '¹': '1', '²': '2', '³': '3', '⁴': '4',
    '⁵': '5', '⁶': '6', '⁷': '7', '⁸': '8', '⁹': '9',
    '⁻': '-', '⁺': '+',
}

# ✅ 长度单位白名单：为了可读性，保留 nm/um/mm/pm 作为原单位，不按前缀换算成 m
ATOMIC_LENGTH_UNITS = {
    "pm", "nm", "um", "μm", "mm", "cm"  # 你需要哪些就留哪些
}

CANONICAL_UNIT_MAP = {
    "thz": "THz",
    "ghz": "GHz",
    "mhz": "MHz",
    "khz": "kHz",
    "hz": "Hz",
    "kv": "kV",
    "mv": "mV",
    "uv": "uV",
    "v": "V",
    "ma": "mA",
    "ua": "uA",
    "a": "A",
    "ms": "ms",
    "us": "us",
    "ns": "ns",
    "ps": "ps",
    "s": "s",
    "pm": "pm",
    "nm": "nm",
    "um": "um",
    "mm": "mm",
    "cm": "cm",
    "m": "m",
    "m2": "m2",
    "m3": "m3",
    "m/s": "m/s",
    "m/s2": "m/s2",
    "m/s3": "m/s3",
    "db": "dB",
    "dbc": "dBc",
    "dbc/hz": "dBc/Hz",
    "dbm": "dBm",
    "dbmv": "dBmV",
    "deg": "deg",
    "°": "°",
}

UNIT_MULTIPLIERS = {
    'T': 1e12, 'G': 1e9, 'M': 1e6, 'k': 1e3, 'K': 1e3,  # 频率/电阻等
    'm': 1e-3, 'u': 1e-6, 'μ': 1e-6, 'n': 1e-9, 'p': 1e-12  # 电压/时间等
}

EXACT_UNIT_MULTIPLIERS = {
    "THz": 1e12,
    "GHz": 1e9,
    "MHz": 1e6,
    "kHz": 1e3,
    "Hz": 1.0,
    "kV": 1e3,
    "V": 1.0,
    "mV": 1e-3,
    "uV": 1e-6,
    "A": 1.0,
    "mA": 1e-3,
    "uA": 1e-6,
    "s": 1.0,
    "ms": 1e-3,
    "us": 1e-6,
    "ns": 1e-9,
    "ps": 1e-12,
    "m": 1.0,
    "cm": 1e-2,
    "mm": 1e-3,
    "um": 1e-6,
    "nm": 1e-9,
    "pm": 1e-12,
    "m2": 1.0,
    "m3": 1.0,
    "m/s": 1.0,
    "m/s2": 1.0,
    "m/s3": 1.0,
    "dB": 1.0,
    "dBc": 1.0,
    "dBc/Hz": 1.0,
    "dBm": 1.0,
    "dBmV": 1.0,
    "deg": 1.0,
    "°": 1.0,
}

VALUE_TOKEN_PATTERN = re.compile(
    r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*"
    r"(dBc/Hz|dBc|dBmV|dBm|dB|%|°|deg|THz|GHz|MHz|kHz|Hz|"
    r"kV|mV|uV|μV|µV|V|mA|uA|μA|µA|A|"
    r"m/s(?:\^?[23]|[²³虏鲁])?|pm|nm|um|μm|µm|mm|cm|ms|us|μs|µs|ns|ps|s|"
    r"m(?:\^?[23]|[²³虏鲁])?)?",
    flags=re.IGNORECASE,
)

PREFERRED_RANGE_VALUE_PATTERNS = [
    r"标准值\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"标准值[:：]\s*([^,，;；<\n]+)",
    r"Reference\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"Reference[:：]\s*([^,，;；<\n]+)",
    r"测量值\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"测量值[:：]\s*([^,，;；<\n]+)",
    r"指示值\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"指示值[:：]\s*([^,，;；<\n]+)",
    r"示值\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"示值[:：]\s*([^,，;；<\n]+)",
    r"读数(?:\s*\([^)]*\))?\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"读数(?:\s*\([^)]*\))?\s*[:：]\s*([^,，;；<\n]+)",
    r"\bEVM\b\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"\bEVM\b\s*[:：]\s*([^,，;；<\n]+)",
    r"\bPhase Error\b\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"\bPhase Error\b\s*[:：]\s*([^,，;；<\n]+)",
    r"\bIQ Offset\b\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"\bIQ Offset\b\s*[:：]\s*([^,，;；<\n]+)",
    r"二次谐波\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"二次谐波\s*[:：]\s*([^,，;；<\n]+)",
    r"杂波抑制\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"杂波抑制\s*[:：]\s*([^,，;；<\n]+)",
]

RANGE_TOOL_VALUE_PATTERNS_SAFE = [
    r"(?:标称值|Nominal)[^:：=]*[:：=]\s*([^,，;；<\n]+)",
    r"\bEVM\b\s*[:：=]\s*([^,，;；<\n]+)",
    r"\bPhase Error\b\s*[:：=]\s*([^,，;；<\n]+)",
    r"\bIQ Offset\b\s*[:：=]\s*([^,，;；<\n]+)",
    r"(?:二次谐波|杂波抑制)\s*[:：=]\s*([^,，;；<\n]+)",
    r"(?:测量值|指示值|示值|读数(?:\s*\([^)]*\))?)[^:：=]*[:：=]\s*([^,，;；<\n]+)",
    r"(?:标准值|Reference)[^:：=]*[:：=]\s*([^,，;；<\n]+)",
]

RANGE_TOOL_VALUE_PATTERNS = [
    r"标称值\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"标称值[^:：=]*[:：=]\s*([^,，;；<\n]+)",
    r"Nominal\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"Nominal[^:：=]*[:：=]\s*([^,，;；<\n]+)",
    r"\bEVM\b\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"\bEVM\b\s*[:：=]\s*([^,，;；<\n]+)",
    r"\bPhase Error\b\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"\bPhase Error\b\s*[:：=]\s*([^,，;；<\n]+)",
    r"\bIQ Offset\b\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"\bIQ Offset\b\s*[:：=]\s*([^,，;；<\n]+)",
    r"二次谐波\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"二次谐波\s*[:：=]\s*([^,，;；<\n]+)",
    r"杂波抑制\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"杂波抑制\s*[:：=]\s*([^,，;；<\n]+)",
    r"测量值\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"测量值[^:：=]*[:：=]\s*([^,，;；<\n]+)",
    r"指示值\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"指示值[^:：=]*[:：=]\s*([^,，;；<\n]+)",
    r"示值\s*(\d+\.?\d*)\s*(mV|V|Hz|kHz|MHz|GHz|ms|μs|us|s|pm|nm|um|mm|cm|m)",
    r"示值[^:：=]*[:：=]\s*([^,，;；<\n]+)",
]


# ===================== 工具函数 =====================

def _normalize_unit_text(unit: str) -> str:
    """统一单位书写规范"""
    if not unit:
        return ""
    s = str(unit).strip()
    # 统一µ/μ/u
    s = s.replace("µ", "u").replace("μ", "u")
    # 统一^2/²
    s = s.replace("²", "^2").replace("³", "^3")
    return s.lower()


def _unit_multiplier_from_text(unit: str) -> float:
    """从给定的“带前缀单位文本”解析出相应的放大倍数"""
    unit = _normalize_unit_text(unit)
    if not unit:
        return 1.0

    # 专门处理原子长度单位，保持原样
    if unit in ATOMIC_LENGTH_UNITS:
        return 1.0

    prefix = None
    for p in ["T", "G", "M", "k", "m", "u", "n", "p"]:
        if unit.startswith(p):
            prefix = p
            break

    if prefix:
        return EXACT_UNIT_MULTIPLIERS.get(prefix, 1.0)
    return 1.0


def extract_value_token(text: str) -> Optional[str]:
    """
    从任意文本中尽可能精确地提取单个带单位的数值标记。
    """
    if not text:
        return None
    # 先尝试完全匹配模式
    match = VALUE_TOKEN_PATTERN.search(text)
    if match:
        value = match.group(1)
        unit = match.group(2)
        return f"{value} {unit}" if unit else value
    return None


# 保留对旧接口的兼容
def _extract_value_token(text: str) -> Optional[str]:
    """
    从任意文本中尽可能精确地提取单个带单位的数值标记。
    """
    return extract_value_token(text)


def _normalize_formula_unit(unit: str) -> str:
    """
    将各种公式形式的单位转化为标准格式
    例如：m^2 → m2
    """
    unit = _normalize_unit_text(unit)
    # 统一 m^2 → m2
    unit = unit.replace("m^2", "m2")
    unit = unit.replace("m^3", "m3")
    # 统一 ㎡/m² → m2
    unit = unit.replace("㎡", "m2").replace("m²", "m2")
    unit = unit.replace("m³", "m3").replace("m³", "m3")
    return unit


def _parse_extracted_token(token: str, keep_sign: bool = False) -> Tuple[Optional[float], Optional[str]]:
    """
    解析用 _extract_value_token 提取出的字符串，返回 (数值, 单位) 对。
    对于没有单位的字符串返回 None。
    """
    match = VALUE_TOKEN_PATTERN.fullmatch(token.strip())
    if not match:
        return None, None

    value_str = match.group(1)
    unit_str = match.group(2)

    try:
        val = float(value_str)
    except (TypeError, ValueError):
        return None, None

    if not unit_str:
        return None, None

    # 归一化单位
    normalized = _normalize_formula_unit(unit_str)

    if not keep_sign and val < 0:
        val = abs(val)

    return val, normalized


def _extract_preferred_measure_token(measure_val: str) -> Optional[str]:
    """
    从 measure_val 中提取预期的测量值。
    先尝试安全模式，实在不行再走 fallback 模式。
    """
    if not measure_val:
        return None

    for pattern in RANGE_TOOL_VALUE_PATTERNS:
        m = re.search(pattern, measure_val, flags=re.IGNORECASE)
        if m:
            token = _extract_value_token(m.group(1))
            if token:
                return token

    return _extract_value_token(measure_val)


def norm_code(s: str) -> str:
    """将带空格和不带空格的编码统一化"""
    return re.sub(r"[^a-zA-Z0-9]", "", s).upper()


def extract_basis_code(criterion: str) -> Optional[str]:
    """
    从校准依据文本中提取关键编码（如 JJF 1587）
    """
    if not criterion:
        return None

    patterns = [
        r"JJ[GF]?\s*(\d+)",
        r"GB/T\s*(\d+)",
        r"GB\s*(\d+)",
        r"JJF\s*(\d+)",
        r"JJS\s*(\d+)",
    ]

    for pat in patterns:
        m = re.search(pat, criterion)
        if m:
            return m.group(0)

    return None


def parse_unicode_sci_number(s: str) -> Optional[float]:
    """
    解析 6.6×10⁻⁹ 这类用 Unicode 上标表示的科学计数法
    """
    if "×" not in s:
        return None
    base_part, exp_part = s.split("×", 1)
    exp_text = []
    i = 0
    while i < len(exp_part):
        c = exp_part[i]
        if c == "1" and i + 1 < len(exp_part) and exp_part[i + 1] == "0":
            # 处理 10 这个基数
            exp_text.append("10")
            i += 2
            continue
        if c in SUPERSCRIPT_MAP:
            exp_text.append(SUPERSCRIPT_MAP[c])
            i += 1
            continue
        i += 1

    try:
        return float(base_part) * (10 ** float("".join(exp_text)))
    except Exception:
        return None


def parse_value_with_unit(val_str, base_val=None, keep_sign: bool = False):
    """
    数值解析与单位折算工具（修复了 +/- 和 ± 格式的解析问题）
    - 支持 Unicode 科学计数法：6.6×10⁻⁹
    - 支持单位前缀：k/M/G/m/u/μ/n/p
    - 支持相对不确定度
    - 修复了 +/- 和 ± 格式的单位解析问题
    """
    if val_str is None:
        return None, "missing"

    s = str(val_str).strip()
    s = re.sub(r"\bMV\b", "mV", s)
    s = re.sub(r"\bUV\b", "uV", s)
    s = re.sub(r"\bKV\b", "kV", s)

    s = re.sub(r"\b(mhz|MHZ)\b", "MHz", s)
    s = re.sub(r"\b(ghz|GHZ)\b", "GHz", s)
    s = re.sub(r"\b(khz|KHZ)\b", "kHz", s)
    s = re.sub(r"\b(hz|HZ)\b",   "Hz",  s)

    if s == "" or s in ["-", "/", "N/A", "n/a", "None", "none"]:
        return None, "missing"

    s_lower = s.lower()
    has_percent = "%" in s_lower
    is_rel_keyword = ("urel" in s_lower) or ("u rel" in s_lower) or ("rel" in s_lower)

    num = None
    sci_val = parse_unicode_sci_number(s)
    if sci_val is not None:
        num = sci_val
    else:
        # 修复 +/- 和 ± 格式的解析：先检测并处理前缀
        has_special_prefix = "+/-" in s or "±" in s
        if has_special_prefix:
            # 去除 +/- 或 ± 前缀，保留数字和单位
            cleaned_str = s.replace("+/-", "").replace("±", "").strip()
            m = re.search(r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", cleaned_str)
        else:
            m = re.search(r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", s)

        if m:
            num = float(m.group(1))

    if num is None:
        return None, "missing"

    multiplier = 1.0
    if not has_percent:
        # 对于 +/- 和 ± 格式，在提取 unit_part 时也要先去除前缀
        has_special_prefix = "+/-" in s or "±" in s
        if has_special_prefix:
            unit_source_str = s.replace("+/-", "").replace("±", "").strip()
        else:
            unit_source_str = s
        unit_part = re.sub(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", "", unit_source_str).strip()

        if unit_part:
            unit_part_norm = _normalize_unit_text(unit_part)
            if unit_part_norm in ATOMIC_LENGTH_UNITS:
                multiplier = 1.0
            else:
                multiplier = _unit_multiplier_from_text(unit_part_norm)

    signed_val = num * multiplier
    abs_or_signed = signed_val if keep_sign else abs(signed_val)

    if base_val is not None:
        if has_percent:
            v = base_val * (num / 100.0)
            return (v if keep_sign else abs(v)), "rel_percent_converted"
        if is_rel_keyword:
            v = base_val * num
            return (v if keep_sign else abs(v)), "rel_coef_converted"

    if base_val is None and has_percent:
        v = num / 100.0
        return (v if keep_sign else abs(v)), "percent_fraction"

    # 处理单位转换（修复了 +/- 和 ± 格式的解析问题）
    # 对于 mV、kHz、GHz 等单位，需要进行数值转换
    has_special_prefix = "+/-" in s or "±" in s
    if has_special_prefix:
        unit_source_str = s.replace("+/-", "").replace("±", "").strip()
    else:
        unit_source_str = s
    unit_part = re.sub(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", "", unit_source_str).strip()
    unit_part_norm = _normalize_unit_text(unit_part)

    # 检查是否需要进行单位转换
    if unit_part:
        # 电压单位
        if unit_part_norm in ["mv", "millivolt"]:
            abs_or_signed /= 1000.0
        elif unit_part_norm in ["kv", "kilovolt"]:
            abs_or_signed *= 1000.0
        # 电流单位
        elif unit_part_norm in ["ma", "milliamps"]:
            abs_or_signed /= 1000.0
        elif unit_part_norm in ["ua", "microamps", "μa"]:
            abs_or_signed /= 1000000.0
        # 电阻单位
        elif unit_part_norm in ["kω", "kohm"]:
            abs_or_signed *= 1000.0
        elif unit_part_norm in ["mω", "megohm"]:
            abs_or_signed *= 1000000.0
        # 频率单位
        elif unit_part_norm in ["khz", "kilohertz"]:
            abs_or_signed *= 1000.0
        elif unit_part_norm in ["mhz", "megahertz"]:
            abs_or_signed *= 1000000.0
        elif unit_part_norm in ["ghz", "gigahertz"]:
            abs_or_signed *= 1000000000.0

    return abs_or_signed, "abs"


def to_plain_decimal(x: Optional[float], max_digits: int = 12) -> str:
    """
    将浮点数转换为更简洁的形式，自动在科学计数法和小数之间切换。
    """
    if x is None:
        return "-"

    if abs(x) == 0:
        return "0.0"

    # 对于极小或极大的数，使用科学计数法
    if abs(x) < 1e-3 or abs(x) >= 1e6:
        fmt_str = f"{{:.{max_digits}g}}"
        return fmt_str.format(x)

    # 对于 1e-3 到 1e6 之间的数，使用小数形式
    sig_digits = str(x)
    # 尝试最多保留 6 位有效数字
    if len(sig_digits) > 10:
        return f"{x:.6g}"
    return sig_digits


def parse_single_sided_limit(limit_str: str):
    """
    解析单侧限，返回 (op, thr) 元组或 None
    与原始 param_check.py 完全一致
    """
    limit_str = str(limit_str).strip()
    # 先处理比较符号
    for op in [">=", ">", "<=", "<"]:
        if limit_str.startswith(op):
            val_str = limit_str[len(op):].strip()
            val, _ = parse_value_with_unit(val_str, keep_sign=True)
            if val is not None:
                return (op, val)
    # 处理中文符号
    if limit_str.startswith("≥"):
        val_str = limit_str[1:].strip()
        val, _ = parse_value_with_unit(val_str, keep_sign=True)
        if val is not None:
            return (">=", val)
    if limit_str.startswith("≤"):
        val_str = limit_str[1:].strip()
        val, _ = parse_value_with_unit(val_str, keep_sign=True)
        if val is not None:
            return ("<=", val)
    return None


def parse_range_limit(limit_str: str):
    """
    解析范围限制字符串（如 10~15mV 或 10mV~15mV）
    与原始 param_check.py 完全一致
    返回: (lower, upper) 或 None
    """
    if not limit_str:
        return None
    s = str(limit_str).strip()
    s = s.replace("（", "(").replace("）", ")")
    s = s.replace("[", "").replace("]", "")
    s = s.replace("（", "").replace("）", "")
    s = s.replace("(", "").replace(")", "")
    s = s.replace("～", "~")
    s = s.replace("＋", "+").replace("﹢", "+")
    s = s.replace("—", "-").replace("−", "-")

    prefix_op = None
    prefix_match = re.match(r"(<=|>=|<|>)\s*", s)
    if prefix_match:
        prefix_op = prefix_match.group(1)
        s = s[prefix_match.end():].strip()

    if "~" in s:
        parts = [p.strip() for p in s.split("~") if p.strip()]
    elif re.search(r"[，,]", s):
        parts = [p.strip() for p in re.split(r"[，,]", s) if p.strip()]
    else:
        return None

    if len(parts) < 2:
        return None

    a, _ = parse_value_with_unit(parts[0], keep_sign=True)
    b, _ = parse_value_with_unit(parts[1], keep_sign=True)
    if a is None or b is None:
        return None

    lower, upper = min(a, b), max(a, b)

    if prefix_op and len(parts) == 2:
        if prefix_op in [">", ">="]:
            lower = a if prefix_op == ">" else a
            upper = b
        elif prefix_op in ["<", "<="]:
            lower = a
            upper = b if prefix_op == "<" else b

    return lower, upper


def convert_time_unit(value: float, from_unit: str, to_unit: str) -> float:
    """时间单位转换（基础单位秒）"""
    from_unit = _normalize_unit_text(from_unit)
    to_unit = _normalize_unit_text(to_unit)

    from_multiplier = EXACT_UNIT_MULTIPLIERS.get(from_unit, 1.0)
    to_multiplier = EXACT_UNIT_MULTIPLIERS.get(to_unit, 1.0)

    return value * (from_multiplier / to_multiplier)


def parse_symmetric_limit(limit_str: str):
    """
    解析对称容差，例如: "±0.1", "+/-0.1", "0.1"
    特殊格式理解："±(a~b)" - 表示对称容差范围
    修复了 +/- 格式的单位解析问题
    返回: ("range", lower, upper) 或 ("limit", val) 或 None
    """
    if not limit_str:
        return None
    s = str(limit_str).strip()
    s = s.replace("≤", "<=").replace("≥", ">=")
    s = s.replace("＋", "+").replace("﹢", "+")
    s = s.replace("—", "-").replace("−", "-")
    s = s.replace("～", "~")

    has_symmetric_marker = any(mark in s for mark in ["±", "+/-", "＋/－"])
    if not has_symmetric_marker:
        return None

    # ±(a~b) / +/- (a~b) 表示对称容差范围，接受任意顺序
    if has_symmetric_marker:
        range_part = s
        for mark in ["±", "+/-", "＋/－"]:
            range_part = range_part.replace(mark, "")
        range_part = range_part.strip().strip("()")
        parsed = parse_range_limit(range_part)
        if parsed is not None:
            lower, upper = parsed

            abs_lower = abs(lower)
            abs_upper = abs(upper)

            if abs_lower > abs_upper:
                abs_lower, abs_upper = abs_upper, abs_lower

            return ("range", abs_lower, abs_upper)

    # 现在 parse_value_with_unit 已经能正确处理 +/- 格式了
    val, unit_type = parse_value_with_unit(s, keep_sign=True)
    if val is None:
        return None
    return ("limit", abs(val))


def _is_power_unit(unit: str) -> bool:
    """判断是否为功率相关单位"""
    unit = _normalize_unit_text(unit)
    return "W" in unit or "dBm" in unit


def _is_voltage_unit(unit: str) -> bool:
    """判断是否为电压相关单位"""
    unit = _normalize_unit_text(unit)
    return "V" in unit


def _parse_frequency_to_hz(freq_str: str) -> Optional[float]:
    """
    解析频率字符串并将其转换为 Hz 为单位。
    支持的格式：数字、数字带单位、范围、列表。
    """
    if not freq_str:
        return None

    s = str(freq_str).strip()
    value, unit = parse_value_with_unit(s)
    if value is not None:
        unit = _normalize_unit_text(unit)
        multiplier = EXACT_UNIT_MULTIPLIERS.get(unit, 1.0)
        return value * multiplier

    return None


def _parse_frequency_range(range_str: str) -> Optional[Tuple[Optional[float], Optional[float]]]:
    """
    解析频率范围字符串为 Hz 单位的上下限
    """
    lower, upper, unit = parse_range_limit(range_str)
    if lower is not None and upper is not None:
        multiplier = EXACT_UNIT_MULTIPLIERS.get(_normalize_unit_text(unit or ""), 1.0)
        return lower * multiplier, upper * multiplier
    return None, None


def _parse_frequency_point_list(range_str: str) -> List[float]:
    """
    解析频率点列表字符串为 Hz 单位的数组
    """
    points = []
    # 使用常见的分隔符分割
    separators = r"[,，;；\n]"
    tokens = re.split(separators, str(range_str))
    for t in tokens:
        t = t.strip()
        if not t:
            continue
        parsed = _parse_frequency_to_hz(t)
        if parsed is not None:
            points.append(parsed)
    return points


def _extract_frequency_from_measurement(measurement: Dict[str, Any]) -> Optional[float]:
    """从单个测量点中提取频率（Hz）"""
    freq_fields = ["测试频率", "频率", "Test Frequency", "Frequency"]
    for key in freq_fields:
        val = measurement.get(key)
        if val:
            parsed = _parse_frequency_to_hz(str(val))
            if parsed is not None:
                return parsed

    return None


def _filter_kb_entries_by_frequency(kb_entries: List[Dict[str, Any]], batch_params: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    根据频率范围过滤 KB 条目
    """
    filtered = []
    freq_hints = set()
    # 收集此批次中明确提到的频率
    for p in batch_params:
        f = _extract_frequency_from_measurement(p)
        if f is not None:
            freq_hints.add(f)
    if not freq_hints:
        return kb_entries

    for entry in kb_entries:
        entry_freq = entry.get("频率", None)
        if entry_freq:
            entry_range = None
            if isinstance(entry_freq, str):
                range_val = _parse_frequency_range(entry_freq)
                if range_val[0] is not None and range_val[1] is not None:
                    entry_range = range_val
                else:
                    single_val = _parse_frequency_to_hz(entry_freq)
                    if single_val is not None:
                        entry_range = (single_val - 1, single_val + 1)
            elif isinstance(entry_freq, (int, float)):
                entry_range = (entry_freq - 1, entry_freq + 1)

            if entry_range:
                match = False
                for f in freq_hints:
                    if entry_range[0] <= f <= entry_range[1]:
                        match = True
                        break
                if not match:
                    continue

        filtered.append(entry)
    return filtered


def _parse_value_to_base_unit(value_str: str, unit_type: str) -> Optional[float]:
    """
    将字符串值转换为其基础单位的数值
    """
    val, unit = parse_value_with_unit(value_str)
    if val is None:
        return None

    unit = _normalize_unit_text(unit)
    multiplier = EXACT_UNIT_MULTIPLIERS.get(unit, 1.0)
    return val * multiplier


def _parse_range_to_base_units(range_str: str, unit_type: str) -> Optional[Tuple[Optional[float], Optional[float]]]:
    """
    将范围字符串转换为基础单位的数值
    """
    lower, upper, unit = parse_range_limit(range_str)
    if lower is None or upper is None:
        return None, None

    multiplier = EXACT_UNIT_MULTIPLIERS.get(_normalize_unit_text(unit), 1.0)
    return lower * multiplier, upper * multiplier


def _extract_value_from_measurement(measurement: Dict[str, Any], unit_type: str) -> Optional[float]:
    """
    从测量字典中提取值并转换为基础单位
    """
    if not measurement:
        return None

    value_fields = ["测量值", "指示值", "测试结果", "结果"]
    for key in value_fields:
        val = measurement.get(key)
        if val:
            parsed = _parse_value_to_base_unit(str(val), unit_type)
            if parsed is not None:
                return parsed

    return None


def _filter_kb_entries_by_range(kb_entries: List[Dict[str, Any]], batch_params: List[Dict[str, Any]], unit_type: str):
    """
    根据范围过滤 KB 条目
    """
    if not batch_params:
        return kb_entries

    filtered = []
    for entry in kb_entries:
        ranges = []
        range_fields = ["范围", "Range", "range"]
        for key in range_fields:
            range_str = entry.get(key)
            if range_str:
                parsed = _parse_range_to_base_units(str(range_str), unit_type)
                if parsed[0] is not None and parsed[1] is not None:
                    ranges.append(parsed)

        if ranges:
            match = False
            for param in batch_params:
                val = _extract_value_from_measurement(param, unit_type)
                if val is None:
                    continue
                for lower, upper in ranges:
                    if lower <= val <= upper:
                        match = True
                        break
                if match:
                    break
        else:
            match = True

        if match:
            filtered.append(entry)

    return filtered


def _filter_kb_entries_by_voltage(kb_entries: List[Dict[str, Any]], batch_params: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """电压范围过滤"""
    return _filter_kb_entries_by_range(kb_entries, batch_params, "voltage")


def _filter_kb_entries_by_current(kb_entries: List[Dict[str, Any]], batch_params: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """电流范围过滤"""
    return _filter_kb_entries_by_range(kb_entries, batch_params, "current")


def _filter_kb_entries_by_power(kb_entries: List[Dict[str, Any]], batch_params: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """功率范围过滤"""
    return _filter_kb_entries_by_range(kb_entries, batch_params, "power")


def _filter_kb_entries_multidimensional(kb_entries: List[Dict[str, Any]], batch_params: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """多维过滤"""
    filtered = kb_entries
    # 首先按频率过滤
    filtered = _filter_kb_entries_by_frequency(filtered, batch_params)
    # 然后尝试按其他维度过滤
    filtered = _filter_kb_entries_by_range(filtered, batch_params, "general")
    return filtered
