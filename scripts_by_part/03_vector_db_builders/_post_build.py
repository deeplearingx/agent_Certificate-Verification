"""
_post_build.py — 建库后置处理

在向量数据库构建完成后调用，确保数据库兼容主线蓝绿（_a/_b）切换方案：
  1. 若未使用蓝绿槽位名（如 "temperature_data"），自动重命名为 slot_a 形式
  2. 创建 _active_pointer.json 指向该 slot

用法（在构建脚本末尾调用）:
    from _post_build import finalize_db
    finalize_db(db_dir="path/to/db", logical_name="temperature_data")
"""

import json
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# 蓝绿槽位名映射：logical_name → (slot_a, slot_b)
def _resolve_slots(logical_name: str) -> tuple[str, str]:
    return (f"{logical_name}_a", f"{logical_name}_b")


def finalize_db(
    db_dir: str,
    logical_name: str,
    *,
    rename_collection: bool = True,
) -> None:
    """建库后置处理：确保数据库兼容蓝绿切换。

    Args:
        db_dir: Chroma 数据库目录。
        logical_name: 逻辑集合名（如 "temperature_data"、"calibration_data"）。
        rename_collection: 是否将原集合重命名为 slot_a（默认 True）。
    """
    db_path = Path(db_dir)
    if not db_path.exists():
        logger.warning("DB directory %s does not exist — skipping post-build", db_dir)
        return

    slot_a, slot_b = _resolve_slots(logical_name)
    pointer_path = db_path / "_active_pointer.json"

    # 检查 Chroma 中的实际 collection 名
    actual_collections = _list_chroma_collections(db_dir)
    logger.info("Existing collections in %s: %s", db_dir, actual_collections)

    if not actual_collections:
        logger.warning("No Chroma collections found in %s — pointer will point to slot_a", db_dir)

    target_collection = None

    # 情况 1: slot_a 已存在 → 直接使用
    if slot_a in actual_collections:
        target_collection = slot_a
        logger.info("Slot-a collection '%s' already exists", slot_a)

    # 情况 2: slot_b 已存在 → 说明是旧版重建，用 slot_a
    elif slot_b in actual_collections:
        target_collection = slot_b
        logger.info("Only slot-b '%s' found — pointing to it", slot_b)

    # 情况 3: 只有无后缀的旧名称 → 重命名为 slot_a 或创建 slot_a
    elif logical_name in actual_collections and rename_collection:
        _rename_chroma_collection(db_dir, logical_name, slot_a)
        target_collection = slot_a
        logger.info("Renamed '%s' → '%s'", logical_name, slot_a)

    # 情况 4: 什么也没有 → 建库可能失败或空库
    else:
        target_collection = slot_a
        logger.warning(
            "No matching collections found — pointer set to '%s' as default. "
            "If the build script created a different name, set rename_collection=False "
            "and adjust manually.", slot_a
        )

    # 写入 _active_pointer.json
    pointer_data = {
        "active_collection": target_collection,
        "previous_collection": "",
        "updated_at": __import__("datetime").datetime.now().isoformat() + "Z",
        "kb_version": "1.0",
        "schema_version": "1.0",
    }
    try:
        pointer_path.write_text(
            json.dumps(pointer_data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        logger.info("Active pointer written to %s → %s", pointer_path, target_collection)
    except OSError as exc:
        logger.error("Cannot write %s: %s", pointer_path, exc)


def _list_chroma_collections(db_dir: str) -> list[str]:
    """列出 Chroma 数据库中的所有 collection 名。"""
    try:
        import chromadb
        from chromadb.config import Settings as ChromaSettings
        client = chromadb.PersistentClient(
            path=str(db_dir),
            settings=ChromaSettings(anonymized_telemetry=False),
        )
        return [c.name for c in client.list_collections()]
    except Exception as exc:
        logger.warning("Cannot list Chroma collections in %s: %s", db_dir, exc)
        return []


def _rename_chroma_collection(db_dir: str, old_name: str, new_name: str) -> None:
    """重命名 Chroma collection（通过复制后删除原集合实现）。"""
    try:
        import chromadb
        from chromadb.config import Settings as ChromaSettings
        from chromadb.utils import embedding_functions

        client = chromadb.PersistentClient(
            path=str(db_dir),
            settings=ChromaSettings(anonymized_telemetry=False),
        )

        old_coll = client.get_collection(old_name)
        count = old_coll.count()
        logger.info("Copying '%s' (%d records) → '%s'", old_name, count, new_name)

        # 读取所有数据
        data = old_coll.get(include=["documents", "metadatas", "embeddings"])
        ids = data.get("ids", [])
        documents = data.get("documents", [])
        metadatas = data.get("metadatas", [])
        embeddings = data.get("embeddings", [])

        if not ids:
            logger.warning("No data in '%s' — nothing to copy", old_name)
            return

        # 创建新 collection 并写入
        new_coll = client.create_collection(new_name)
        if embeddings and all(e is not None for e in embeddings):
            new_coll.add(ids=ids, documents=documents, metadatas=metadatas, embeddings=embeddings)
        else:
            # 无 embedding 时用原 embedding 函数
            new_coll.add(ids=ids, documents=documents, metadatas=metadatas)

        # 删除旧 collection
        client.delete_collection(old_name)
        logger.info("Successfully renamed '%s' → '%s'", old_name, new_name)

    except Exception as exc:
        logger.error("Cannot rename '%s' → '%s': %s", old_name, new_name, exc)
        raise
