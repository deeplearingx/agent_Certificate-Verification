#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
华为周期知识库导入脚本 — 使用蓝绿同步系统。

从 data/华为建议校准周期.xlsx 读取华为专用校准周期数据，
通过 run_sync() 写入向量数据库，支持 source_hash、蓝绿切换、增量同步。

Usage:
    python scripts/import_huawei_cycle_to_sync.py
    python scripts/import_huawei_cycle_to_sync.py --force-rebuild
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pandas as pd

from langchain_app.retrieval.sync.sync_api import run_sync
from langchain_app.utils.config import get_app_config

DEFAULT_EXCEL_PATH = _PROJECT_ROOT / "data" / "华为建议校准周期.xlsx"
DB_DIR = _PROJECT_ROOT / "vector_db" / "huawei_cycle"
COLLECTION = "huawei_cycle_data"
SOURCE_TYPE = "huawei_cycle"
SOURCE_FILE = "华为建议校准周期.xlsx"


def _clean(v: Any) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    return "" if s.lower() == "nan" else s


def build_records(
    excel_path: str,
) -> List[Tuple[str, str, Dict[str, Any]]]:
    """读取华为周期 Excel 并转为 (business_key, text, metadata) 元组列表。"""
    df = pd.read_excel(excel_path, dtype=str)
    # 只取有意义的列
    cols = {c: c for c in df.columns if not c.startswith("Unnamed:")}
    records: List[Tuple[str, str, Dict[str, Any]]] = []

    for _, row in df.iterrows():
        seq = _clean(row.get("序号"))
        instrument = _clean(row.get("仪器名称"))
        model = _clean(row.get("型号规格"))
        manufacturer = _clean(row.get("制造商"))
        basis = _clean(row.get("依据"))
        period = _clean(row.get("建议校准周期"))
        note = _clean(row.get("备注"))

        if not instrument and not basis:
            continue

        business_key = f"cycle_h_{seq}_{instrument}" if seq else f"cycle_h_{instrument[:20]}"

        text_parts = [
            f"仪器名称 {instrument}",
            f"型号规格 {model}",
            f"制造商 {manufacturer}",
            f"依据 {basis}",
            f"建议校准周期 {period}",
        ]
        text = "，".join(p for p in text_parts if p)

        metadata: Dict[str, Any] = {
            "仪器名称": instrument,
            "型号规格": model,
            "制造商": manufacturer,
            "依据": basis,
            "建议校准周期": period,
        }
        if note:
            metadata["备注"] = note
        metadata["来源"] = "华为周期库"

        records.append((business_key, text, metadata))

    print(f"  ✓ 解析到 {len(records)} 条华为周期记录")
    return records


def main():
    print("=" * 60)
    print("华为周期知识库导入 — 使用蓝绿同步系统")
    print("=" * 60)

    excel_path = DEFAULT_EXCEL_PATH
    if not excel_path.exists():
        print(f"  ✗ 源文件不存在: {excel_path}")
        return 1
    print(f"\n📄 源文件: {excel_path}")

    force_rebuild = "--force-rebuild" in sys.argv

    print("\n⏳ 解析 Excel 并构建记录...")
    records = build_records(str(excel_path))
    if not records:
        print("  ✗ 未生成任何记录")
        return 1

    print(f"\n⏳ 加载配置...")
    cfg = get_app_config()
    from types import SimpleNamespace

    sync_config = SimpleNamespace(
        embed_model_path="BAAI/bge-m3",
        sync_kb_version="1.0",
        sync_max_deletion_ratio=0.3,
    )

    print(f"  ✓ 数据库目录: {DB_DIR}")
    print(f"  ✓ 集合: {COLLECTION}")
    print(f"  ✓ force_rebuild={force_rebuild}")

    print(f"\n⏳ 执行同步...")
    result = run_sync(
        config=sync_config,
        db_dir=str(DB_DIR),
        collection=COLLECTION,
        source_records=records,
        force_rebuild=force_rebuild,
        source_type=SOURCE_TYPE,
        source_file=SOURCE_FILE,
    )

    print()
    print("=" * 60)
    if result.success:
        print("✅ 同步成功！")
        print(f"   版本: {result.kb_version}")
        print(f"   总文档数: {result.total_after_sync}")
        print(f"   新增: {len(result.changes.adds) if result.changes else 0}")
        print(f"   耗时: {result.duration_seconds:.1f}s")
    else:
        print("❌ 同步失败")
        print(f"   错误: {result.error_message}")
        if result.index_result and result.index_result.errors:
            for err in result.index_result.errors[:5]:
                print(f"   - {err}")
        return 1

    if result.validation_warnings:
        print(f"\n⚠️  校验警告 ({len(result.validation_warnings)}):")
        for w in result.validation_warnings:
            print(f"   - {w}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
