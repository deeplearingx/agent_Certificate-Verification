#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
温度条件知识库导入脚本 — 使用蓝绿同步系统。

从 data/温度要求.xlsx 读取温度条件数据，
通过 run_sync() 写入向量数据库，支持 source_hash、蓝绿切换、增量同步。

Usage:
    python scripts/import_temperature_to_sync.py
    python scripts/import_temperature_to_sync.py --force-rebuild
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pandas as pd

from langchain_app.retrieval.sync.excel_layouts import EXCEL_LAYOUTS, build_temperature_records, parse_temperature_rows
from langchain_app.retrieval.sync.sync_api import run_sync
from langchain_app.utils.config import get_app_config

SOURCE_TYPE = "temperature"
SOURCE_FILE = EXCEL_LAYOUTS[SOURCE_TYPE].source_file
DEFAULT_EXCEL_PATH = _PROJECT_ROOT / "data" / SOURCE_FILE
DB_DIR = _PROJECT_ROOT / "vector_db" / "temperature"
COLLECTION = "temperature_data"


def parse_temperature_excel(excel_path: str) -> List[Dict[str, str]]:
    entries = parse_temperature_rows(pd.read_excel(excel_path, dtype=str))
    print(f"  ✓ 解析到 {len(entries)} 条温度记录")
    return entries


def build_records(entries: List[Dict[str, str]]) -> List[Tuple[str, str, Dict[str, Any]]]:
    records = build_temperature_records(entries)
    print(f"  ✓ 构建 {len(records)} 条 source_records")
    return records


def main():
    print("=" * 60)
    print("温度条件知识库导入 — 使用蓝绿同步系统")
    print("=" * 60)

    excel_path = DEFAULT_EXCEL_PATH
    if not excel_path.exists():
        print(f"  ✗ 源文件不存在: {excel_path}")
        return 1
    print(f"\n📄 源文件: {excel_path}")

    force_rebuild = "--force-rebuild" in sys.argv

    print("\n⏳ 解析 Excel...")
    entries = parse_temperature_excel(str(excel_path))
    if not entries:
        print("  ✗ 未解析到任何记录")
        return 1

    records = build_records(entries)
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
