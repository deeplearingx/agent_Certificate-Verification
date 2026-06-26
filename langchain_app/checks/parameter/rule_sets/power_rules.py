#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""功率 / 电平（power）语义目标的可执行规则。

从 parameter.py 抽出功率类的叶子谓词：参数名是否功率类、文本是否功率量纲值。

依赖仅来自 text_utils，不反向 import parameter.py。

注：`_derive_power_error_from_point_and_reference` 依赖字段提取层
(`_extract_param_point_value` / `_extract_param_reference_value`)，而后者与
reference_oscillator 簇交叉耦合，待字段提取层独立抽出后再迁入本模块。
"""

from __future__ import annotations

import re

from ..foundation.text_utils import coerce_text as _coerce_text


def _is_power_like_param_name(param_name: str) -> bool:
    text = _coerce_text(param_name).lower()
    if not text:
        return False
    return any(token in text for token in ("功率", "power", "电平", "level"))


def _looks_like_power_value(text: str) -> bool:
    value = _coerce_text(text).lower()
    if not value:
        return False
    return bool(re.search(r"\b(?:dbm|db|w|mw|uv|mv|v)\b", value))
