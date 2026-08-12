#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CNAS TXT → Excel 转换脚本

将 CNAS 校准能力 TXT 转为 Excel，可在前端「知识库同步」页面上传重建。

Usage:
    python scripts/cnas_txt_to_excel.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# ── 复用 CNAS TXT 解析器（与 import_cnas_to_sync.py 共享） ──

def _clean(s: Any) -> str:
    if s is None:
        return ""
    return str(s).strip().strip(' \t\n\r"“”')

def _normalize_measured(m: str) -> str:
    if not m:
        return ""
    s = m.strip()
    if s.count("(") > s.count(")"):
        s = s + ")"
    return s.strip(" ,。；;")

def extract_basis_code(criterion: str) -> Optional[str]:
    if not criterion:
        return None
    s = str(criterion)
    m = re.search(
        r"\b(JJ[GF]|GJB)\s*(?:[（(]\s*([^（）)]+?)\s*[）)])?\s*(\d+)(?:\s*-\s*\d{4})?\b",
        s,
        re.IGNORECASE,
    )
    if not m:
        return None
    qualifier = re.sub(r"\s+", "", m.group(2) or "")
    return f"{m.group(1).upper()}{qualifier}{m.group(3)}"

def parse_calibration_txt(txt_path: str) -> List[Dict[str, Any]]:
    raw = Path(txt_path).read_text(encoding="utf-8")
    blocks = re.split(r"\n-{3,}\n|(?:\n\s*\n\s*\n)+", raw)
    results = []

    instr_re = re.compile(
        '关于测量仪器[“”\\"]?(?P<instr>[^“”\\"\\\\n]+?)[“”\\"]?(?:（序号：(?P<idx>\\d+)）)?[,，]?\\s*其校准能力详情如下：',
        flags=re.I | re.S,
    )
    cap_re = re.compile(
        '对于被测量[“”\\"]?(?P<meas>[^“”\\"]+)[“”\\"]?[，,]\\s*'
        '测量范围是[“”\\"]?(?P<range>[^“”\\"]+)[“”\\"]?[，,。;\\s]*'
        '(?:扩展不确定度\\s*\\(k=2\\)\\s*为[“”\\"]?(?P<uncert>[^“”\\"]*)[“”\\"]?[。；;，,]*)?'
        '(?:\\s*特别说明为[“”\\"]?(?P<note>[^“”\\"]*)[“”\\"]?[。；;，,]*)?'
        '(?:\\s*生效日期为[“”\\"]?(?P<effective>[^“”\\"]*)[“”\\"]?[。；;，,]*)?',
        flags=re.S,
    )
    std_re = re.compile(
        '(遵循|依据|标准规范)[的]*主要校准(?:依据|规范)是[“”\\"]?(?P<std>[^“”\\"\\n]+)[“”\\"]?',
        flags=re.I,
    )

    for block in blocks:
        block = block.strip()
        if not block:
            continue
        instr_m = instr_re.search(block)
        instr_name = _clean(instr_m.group("instr")) if instr_m else _clean(block.splitlines()[0] if block.splitlines() else "未知仪器")
        idx = int(instr_m.group("idx")) if instr_m and instr_m.group("idx") and instr_m.group("idx").isdigit() else None
        std_m = std_re.search(block)
        standard = _clean(std_m.group("std")) if std_m else "未知规范"
        basis_code = extract_basis_code(standard)
        file_code = basis_code if basis_code else "未知规程"
        for line in [ln.strip() for ln in block.splitlines() if ln.strip()]:
            if "对于被测量" not in line:
                continue
            m2 = cap_re.search(line)
            if not m2:
                continue
            meas = _normalize_measured(_clean(m2.group("meas") or ""))
            rng = _clean(m2.group("range") or "")
            uncert = _clean(m2.group("uncert") or "")
            note = _clean(m2.group("note") or "")
            effective = _clean(m2.group("effective") or "")
            results.append({
                "仪器名称": instr_name,
                "序号": idx,
                "校准依据": standard,
                "file_code": file_code,
                "被测量": meas,
                "测量范围": rng,
                "不确定度": uncert,
                "特别说明": note,
                "生效日期": effective,
            })
    return results


def build_excel_rows(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """将解析结果转为 Excel 行（含 id、内容列）。"""
    rows = []
    seen_keys = set()
    for i, e in enumerate(entries):
        instr = e.get("仪器名称", "未知")
        meas = e.get("被测量", "")
        seq = e.get("序号", i)
        basis = e.get("校准依据", "")
        standard = e.get("file_code", "")
        rng = e.get("测量范围", "")
        uncert = e.get("不确定度", "")
        note = e.get("特别说明", "")
        effective = e.get("生效日期", "")

        # 去重
        key_raw = f"{seq}|{instr}|{meas}|{rng[:60]}"
        if key_raw in seen_keys:
            continue
        seen_keys.add(key_raw)

        # id 列（唯一标识）
        row_id = f"cnas_{seq}_{i:04d}"

        # 内容列（用于 embedding 搜索的全文）
        content_parts = [
            f"仪器名称：{instr}",
            f"校准依据：{basis}",
            f"规程代号：{standard}",
            f"被测量：{meas}",
            f"测量范围：{rng}",
        ]
        if uncert:
            content_parts.append(f"不确定度：{uncert}")
        if note:
            content_parts.append(f"特别说明：{note}")
        if effective:
            content_parts.append(f"生效日期：{effective}")
        content = "\n".join(content_parts)

        rows.append({
            "id": row_id,
            "内容": content,
            "仪器名称": instr,
            "序号": seq,
            "校准依据": basis,
            "file_code": standard,
            "被测量": meas,
            "测量范围": rng,
            "不确定度": uncert,
            "特别说明": note,
            "生效日期": effective,
        })
    return rows


def main():
    txt_path = _PROJECT_ROOT / "CNAS解析" / "output" / "页面提取自－认可的校准和测量能力范围(中文)-无线电+光学+时间频率(1).txt"
    out_path = _PROJECT_ROOT / "data" / "CNAS校准能力.xlsx"

    if not txt_path.exists():
        print(f"❌ 源文件不存在: {txt_path}")
        return 1

    print(f"📄 解析: {txt_path}")
    entries = parse_calibration_txt(str(txt_path))
    print(f"   → {len(entries)} 条原始条目")

    rows = build_excel_rows(entries)
    print(f"   → {len(rows)} 条去重后记录")

    try:
        import pandas as pd
    except ImportError:
        print("❌ 需要 pandas: pip install pandas openpyxl")
        return 1

    df = pd.DataFrame(rows)
    # 列顺序：id、内容 放最前，其余按字母排
    cols = ["id", "内容"] + [c for c in sorted(df.columns) if c not in ("id", "内容")]
    df = df[cols]

    df.to_excel(out_path, sheet_name="Sheet1", index=False)
    print(f"\n✅ Excel 已生成: {out_path}")
    print(f"   共 {len(df)} 行，{len(df.columns)} 列")
    print(f"   列: {list(df.columns)}")
    print()
    print("使用方式：")
    print("  1. 打开 Streamlit 应用（启动后点左侧「知识库同步」）")
    print("  2. 选择知识库类型 → 「📋 CNAS 校准能力」")
    print("  3. 上传 CNAS校准能力.xlsx")
    print("  4. 勾选「全量重建」 → 点击「开始同步」")
    return 0


if __name__ == "__main__":
    sys.exit(main())
