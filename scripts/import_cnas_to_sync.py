#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CNAS 校准能力表导入脚本 — 使用蓝绿同步系统。

从 CNAS解析/output/ 的 TXT 文件解析校准能力数据，
通过 run_sync() 写入向量数据库，支持 source_hash、蓝绿切换、增量同步。

Usage:
    python scripts/import_cnas_to_sync.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ── 项目路径 ──────────────────────────────────────────────
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from langchain_app.retrieval.sync.sync_api import run_sync
from langchain_app.utils.config import get_app_config

# ── 默认路径配置 ──────────────────────────────────────────
DEFAULT_TXT_PATH = _PROJECT_ROOT / "CNAS解析" / "output" / "页面提取自－认可的校准和测量能力范围(中文)-无线电+光学+时间频率(1).txt"
DEFAULT_SOURCE_TYPE = "cnas"
DEFAULT_SOURCE_FILE = DEFAULT_TXT_PATH.name


# ═══════════════════════════════════════════════════════════
#  CNAS TXT 解析器
# ═══════════════════════════════════════════════════════════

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


def _split_measure_range_segments(rng: str) -> List[str]:
    if not rng:
        return []
    text = rng.strip()
    segments = []
    buffer = []
    depth = 0
    for ch in text:
        if ch in "（(":
            depth += 1
            buffer.append(ch)
            continue
        if ch in "）)":
            depth = max(0, depth - 1)
            buffer.append(ch)
            continue
        if ch in ",，;；" and depth == 0:
            segment = "".join(buffer).strip().strip(" ,。；;")
            if segment:
                segments.append(segment)
            buffer = []
            continue
        buffer.append(ch)
    tail = "".join(buffer).strip().strip(" ,。；;")
    if tail:
        segments.append(tail)
    return segments


def extract_basis_code(criterion: str) -> Optional[str]:
    """从校准依据字符串中提取规程代号。

    电子、无线电等专业规程可写成 ``JJF(电子)0029``。限定词是
    规程标识的一部分，不能因解析失败降级为“未知规程”。
    """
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
    """从 CNAS TXT 文件解析校准能力记录。

    Returns:
        字典列表，每项含 仪器名称、序号、校准依据、file_code、
        被测量、测量范围、测量范围分段、不确定度、特别说明、生效日期。
    """
    raw = Path(txt_path).read_text(encoding="utf-8")
    blocks = re.split(r"\n-{3,}\n|(?:\n\s*\n\s*\n)+", raw)

    results: List[Dict[str, Any]] = []

    instr_re = re.compile(
        '关于测量仪器[“”\"]?(?P<instr>[^“”\"\\\\n]+?)[“”\"]?(?:（序号：(?P<idx>\\d+)）)?[,，]?\\s*其校准能力详情如下：',
        flags=re.I | re.S,
    )

    cap_re = re.compile(
        '对于被测量[“”\"]?(?P<meas>[^“”\"]+)[“”\"]?[，,]\\s*'
        '测量范围是[“”\"]?(?P<range>[^“”\"]+)[“”\"]?[，,。;\\s]*'
        '(?:扩展不确定度\\s*\\(k=2\\)\\s*为[“”\"]?(?P<uncert>[^“”\"]*)[“”\"]?[。；;，,]*)?'
        '(?:\\s*特别说明为[“”\"]?(?P<note>[^“”\"]*)[“”\"]?[。；;，,]*)?'
        '(?:\\s*生效日期为[“”\"]?(?P<effective>[^“”\"]*)[“”\"]?[。；;，,]*)?',
        flags=re.S,
    )

    std_re = re.compile(
        '(遵循|依据|标准规范)[的]*主要校准(?:依据|规范)是[“”\"]?(?P<std>[^“”\"\\n]+)[“”\"]?',
        flags=re.I,
    )

    for block in blocks:
        block = block.strip()
        if not block:
            continue

        # 仪器名称
        instr_m = instr_re.search(block)
        instr_name = (
            _clean(instr_m.group("instr"))
            if instr_m
            else _clean(block.splitlines()[0] if block.splitlines() else "未知仪器")
        )
        idx = (
            int(instr_m.group("idx"))
            if instr_m and instr_m.group("idx") and instr_m.group("idx").isdigit()
            else None
        )

        # 校准依据
        std_m = std_re.search(block)
        standard = _clean(std_m.group("std")) if std_m else "未知规范"

        basis_code = extract_basis_code(standard)
        file_code = basis_code if basis_code else "未知规程"

        # 能力条目
        for line in [ln.strip() for ln in block.splitlines() if ln.strip()]:
            if "对于被测量" not in line:
                continue
            m2 = cap_re.search(line)
            if not m2:
                continue

            meas = _normalize_measured(_clean(m2.group("meas") or ""))
            rng = _clean(m2.group("range") or "")
            rng_segments = _split_measure_range_segments(rng)
            rng_segments_text = "、".join(rng_segments)
            uncert = _clean(m2.group("uncert") or "")
            note = _clean(m2.group("note") or "")
            effective = _clean(m2.group("effective") or "")

            results.append(
                {
                    "仪器名称": instr_name,
                    "序号": idx,
                    "校准依据": standard,
                    "file_code": file_code,
                    "被测量": meas,
                    "测量范围": rng,
                    "测量范围分段": rng_segments_text,
                    "不确定度": uncert,
                    "特别说明": note,
                    "生效日期": effective,
                }
            )

    print(f"  ✓ 解析完成：提取到 {len(results)} 条校准能力记录")
    return results


# ═══════════════════════════════════════════════════════════
#  构建 source_records
# ═══════════════════════════════════════════════════════════

def build_cnas_records(
    parsed_entries: List[Dict[str, Any]],
) -> List[Tuple[str, str, Dict[str, Any]]]:
    """将解析后的 CNAS 条目转为 (business_key, text, metadata) 元组列表。

    business_key 使用 `序号_仪器名称_被测量` 保证唯一性。
    text 聚合所有搜索相关字段（仪器名称、被测量、范围、不确定度等）。
    metadata 保留结构化字段，供后续按规程代号等过滤。
    """
    records: List[Tuple[str, str, Dict[str, Any]]] = []
    seen_keys: set = set()

    for i, entry in enumerate(parsed_entries):
        instr = entry.get("仪器名称", "未知")
        meas = entry.get("被测量", "")
        seq = entry.get("序号", i)
        basis = entry.get("校准依据", "")
        standard = entry.get("file_code", "")
        rng = entry.get("测量范围", "")
        rng_segments = entry.get("测量范围分段", "")
        uncert = entry.get("不确定度", "")
        note = entry.get("特别说明", "")
        effective = entry.get("生效日期", "")

        # 生成唯一 business_key（稳定、可重入）
        key_raw = f"{seq}|{instr}|{meas}|{rng[:60]}"
        # 去重（同一仪器同被测量同范围只保留一条）
        if key_raw in seen_keys:
            continue
        seen_keys.add(key_raw)

        # 搜索文本（embedding 时将用于相似度匹配）
        text_parts = [
            f"仪器名称：{instr}",
            f"校准依据：{basis}",
            f"规程代号：{standard}",
            f"被测量：{meas}",
            f"测量范围：{rng}",
        ]
        if rng_segments and rng_segments != rng:
            text_parts.append(f"测量范围分段：{rng_segments}")
        if uncert:
            text_parts.append(f"不确定度：{uncert}")
        if note:
            text_parts.append(f"特别说明：{note}")
        if effective:
            text_parts.append(f"生效日期：{effective}")
        text = "\n".join(text_parts)

        # 业务键（传给 Chroma id，也作为 business_key metadata）
        business_key = f"cnas_{seq}_{i:04d}"

        metadata: Dict[str, Any] = {
            "仪器名称": instr,
            "序号": seq,
            "校准依据": basis,
            "file_code": standard,
            "被测量": meas,
            "测量范围": rng,
            "不确定度": uncert,
            "特别说明": note,
            "生效日期": effective,
        }

        records.append((business_key, text, metadata))

    print(f"  ✓ 构建 {len(records)} 条 source_records（去重后）")
    return records


# ═══════════════════════════════════════════════════════════
#  主入口
# ═══════════════════════════════════════════════════════════

def main():
    print("=" * 60)
    print("CNAS 校准能力表导入 — 使用蓝绿同步系统")
    print("=" * 60)

    # ── 1. 解析 TXT ──
    txt_path = DEFAULT_TXT_PATH
    if not txt_path.exists():
        print(f"  ✗ 源文件不存在: {txt_path}")
        return 1
    print(f"\n📄 源文件: {txt_path}")
    print(f"   大小: {txt_path.stat().st_size / 1024:.1f} KB")

    print("\n⏳ 解析 TXT 文件...")
    entries = parse_calibration_txt(str(txt_path))
    if not entries:
        print("  ✗ 未解析到任何记录")
        return 1

    # ── 2. 构建 source_records ──
    print("\n⏳ 构建 source_records...")
    records = build_cnas_records(entries)
    if not records:
        print("  ✗ 未生成任何记录")
        return 1

    # ── 3. 获取配置 ──
    print("\n⏳ 加载配置...")
    cfg = get_app_config()
    # 用 SimpleNamespace 构建 sync_config，避免 Frozen dataclass 限制
    from types import SimpleNamespace
    sync_config = SimpleNamespace(
        embed_model_path="BAAI/bge-m3",
        sync_kb_version=getattr(cfg, "sync_kb_version", "1.0"),
        sync_max_deletion_ratio=getattr(cfg, "sync_max_deletion_ratio", 0.3),
    )
    print(f"  ✓ Embedding 模型: {sync_config.embed_model_path}")
    print(f"  ✓ CNAS 数据库目录: {cfg.cnas_db_dir}")
    print(f"  ✓ CNAS 集合名: {cfg.cnas_collection}")

    # ── 4. 执行同步（蓝绿切换 + source_hash） ──
    print(f"\n⏳ 执行同步 (force_rebuild=True)...")
    result = run_sync(
        config=sync_config,
        db_dir=str(cfg.cnas_db_dir),
        collection=cfg.cnas_collection,
        source_records=records,
        force_rebuild=True,
        source_type=DEFAULT_SOURCE_TYPE,
        source_file=DEFAULT_SOURCE_FILE,
    )

    # ── 5. 输出结果 ──
    print()
    print("=" * 60)
    if result.success:
        print("✅ 同步成功！")
        print(f"   版本: {result.kb_version}")
        print(f"   总文档数: {result.total_after_sync}")
        print(f"   新增: {result.index_result.added if result.index_result else 0}")
        print(f"   耗时: {result.duration_seconds:.1f}s")
        print(f"   活动集合: {result.active_collection}")
    else:
        print("❌ 同步失败")
        print(f"   错误: {result.error_message}")
        if result.index_result and result.index_result.errors:
            for err in result.index_result.errors[:5]:
                print(f"   - {err}")
        return 1

    # ── 6. 校验 ──
    if result.validation_warnings:
        print(f"\n⚠️  校验警告 ({len(result.validation_warnings)}):")
        for w in result.validation_warnings:
            print(f"   - {w}")

    print()
    print("提示：重启 Streamlit 应用后，CNAS 检索服务将自动使用最新的活动集合。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
