#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""共享文本工具。

放在参数核验包的低层，供 parameter.py 主流程与 rule_sets/ 下的仪器/语义规则模块
共用，避免规则模块反向 import parameter.py 造成循环依赖。
"""

from __future__ import annotations

from typing import Any


def coerce_text(value: Any, default: str = "") -> str:
    """把任意值规整为去空白的字符串；None / 空串回落到 default。"""
    if value is None:
        return default
    if isinstance(value, str):
        text = value.strip()
        return text or default
    if isinstance(value, (int, float)):
        return str(value)
    return str(value)
