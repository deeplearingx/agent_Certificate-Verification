#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
知识库同步 — Streamlit 页面

支持选择知识库类型、上传 Excel 文件并执行增量同步。
"""

import os
import sys
import time
from pathlib import Path

import streamlit as st

project_root = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(project_root))

from langchain_app.utils.config import get_app_config
from langchain_app.retrieval.sync.sync_api import build_from_excel, run_sync
from langchain_app.retrieval.sync import VersionManager

# ── 知识库类型配置 ──────────────────────────────────────

KB_TYPES = {
    "temperature": {
        "label": "🌡️ 温度条件",
        "db_dir_env": "TEMPERATURE_DB_DIR",
        "db_dir_default": "vector_db/temperature",
        "collection": "temperature_data",
        "id_column": "id",
        "text_column": "内容",
        "description": "仪器温度/湿度要求数据",
    },
    "address": {
        "label": "📍 校准地点",
        "db_dir_env": "ADDRESS_DB_DIR",
        "db_dir_default": "vector_db/address",
        "collection": "calibration_address",
        "id_column": "id",
        "text_column": "内容",
        "description": "校准机构地址数据",
    },
    "general_cycle": {
        "label": "🔄 通用周期",
        "db_dir_env": "GENERAL_CYCLE_DB_DIR",
        "db_dir_default": "vector_db/general_cycle",
        "collection": "general_cycle_data",
        "id_column": "id",
        "text_column": "内容",
        "description": "通用校准周期数据",
    },
    "huawei_cycle": {
        "label": "🔁 华为周期",
        "db_dir_env": "HUAWEI_CYCLE_DB_DIR",
        "db_dir_default": "vector_db/huawei_cycle",
        "collection": "huawei_cycle_data",
        "id_column": "id",
        "text_column": "内容",
        "description": "华为专用校准周期数据",
    },
    "cnas": {
        "label": "📋 CNAS 校准能力",
        "db_dir_env": "CNAS_DB_DIR",
        "db_dir_default": "vector_db/cnas_calibration",
        "collection": "calibration_data",
        "id_column": "id",
        "text_column": "内容",
        "description": "CNAS 校准能力表数据",
    },
}


# ── 页面 ────────────────────────────────────────────────

st.set_page_config(
    page_title="知识库同步管理",
    page_icon="🗄️",
    layout="wide",
)

st.title("🗄️ 知识库同步管理")
st.markdown("上传 Excel 文件，增量更新向量知识库。")

config = get_app_config()

# ── 侧边栏 ──────────────────────────────────────────────

with st.sidebar:
    embed_model_path = st.text_input(
        "Embedding Model Path",
        value=st.session_state.get("embed_model_path", ""),
        placeholder="BAAI/bge-m3 或本地路径",
        help="模型名称（如 BAAI/bge-m3）或本地绝对路径",
    )
    if embed_model_path:
        st.session_state.embed_model_path = embed_model_path
    else:
        st.session_state.pop("embed_model_path", None)
    final_model = embed_model_path or "BAAI/bge-m3"

    st.divider()

    kb_key = st.selectbox(
        "选择知识库类型",
        options=list(KB_TYPES.keys()),
        format_func=lambda k: KB_TYPES[k]["label"],
        key="kb_type",
    )

    kb_info = KB_TYPES[kb_key]
    st.info(
        f"**{kb_info['label']}**  \n"
        f"{kb_info['description']}  \n"
        f"集合: `{kb_info['collection']}`"
    )

    with st.expander("⛭ 高级选项", expanded=False):
        kb_version = st.text_input("知识库版本号", value="", placeholder="留空自动使用默认")
        sheet_name = st.text_input("Excel 工作表名", value="Sheet1")
        id_column = st.text_input("ID 列名", value=kb_info["id_column"])
        text_column = st.text_input("内容列名", value=kb_info["text_column"])
        batch_size = st.number_input("批量写入大小", min_value=10, max_value=500, value=100)


# ── 知识库状态 ──────────────────────────────────────────

db_dir = os.getenv(
    kb_info["db_dir_env"],
    str(config.root_dir / kb_info["db_dir_default"]),
)

st.subheader("当前知识库状态")
try:
    from langchain_app.core import VectorDatabase
    from langchain_app.retrieval.sync.version_manager import read_active_pointer
    from langchain_app.retrieval.sync.sync_api import _resolve_blue_green

    slot_a, _ = _resolve_blue_green(kb_info["collection"])
    actual_collection = read_active_pointer(db_dir, slot_a)

    db = VectorDatabase(
        collection_name=actual_collection,
        persist_directory=db_dir,
        embedding_model=final_model,
    )
    count = db.count()
    st.metric("文档数", count if count >= 0 else "未知")
    st.caption(f"集合: `{actual_collection}`  目录: `{db_dir}`")

    version_mgr = VersionManager(db, db_dir, kb_info["collection"])
    history = version_mgr.get_sync_history(limit=5)
    if history:
        with st.expander("同步历史"):
            for record in history[:5]:
                icon = "✅" if record.success else "❌"
                st.caption(
                    f"{icon} v{record.kb_version} "
                    f"+{record.changes_added}/~{record.changes_updated}/-{record.changes_deleted} "
                    f"({record.total_after_sync} 条)"
                )
except Exception as e:
    st.warning("⚠️ 无法读取知识库状态")
    st.caption(str(e)[:120])
    st.code(db_dir)


# ── 文件上传与预览 ──────────────────────────────────────

uploaded_file = st.file_uploader(
    "上传知识库 Excel 文件",
    type=["xlsx", "xls"],
    help=f"上传 {kb_info['label']} 的 Excel 文件",
)

if uploaded_file is not None:
    import tempfile
    import pandas as pd

    with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
        tmp.write(uploaded_file.getbuffer())
        tmp_path = tmp.name

    try:
        df_preview = pd.read_excel(tmp_path, sheet_name=sheet_name, dtype=str)
        st.success(f"✅ 成功读取 Excel: {len(df_preview)} 行, {len(df_preview.columns)} 列")

        with st.expander("📋 查看数据预览与前 5 行", expanded=True):
            st.caption("检测到的列名：")
            cols_html = "".join(f"<code>{c}</code>&nbsp;" for c in df_preview.columns)
            st.markdown(cols_html, unsafe_allow_html=True)
            st.dataframe(df_preview.head(5), use_container_width=True)

            # 列名校验
            cols_missing = []
            if id_column not in df_preview.columns:
                cols_missing.append(f"ID列 `{id_column}`")
            if text_column not in df_preview.columns:
                cols_missing.append(f"内容列 `{text_column}`")

            if cols_missing:
                st.error(f"⚠️ 列名不匹配: {', '.join(cols_missing)}")
                st.info(f"📌 可用列: {list(df_preview.columns)}")
                st.caption("请在左侧「⛭ 高级选项」中修改列名映射再同步。")
                os.unlink(tmp_path)
                st.stop()

    except Exception as e:
        st.error(f"Excel 读取失败: {e}")
        st.caption("请检查工作表名（默认 Sheet1）和文件格式。")
        os.unlink(tmp_path)
        st.stop()

    # ── 同步按钮（含重建检测） ──
    st.divider()

    # 判断当前库是否为旧式库（无 source_hash）
    rebuild_needed = False
    try:
        from langchain_app.core import VectorDatabase
        from langchain_app.retrieval.sync.version_manager import read_active_pointer
        from langchain_app.retrieval.sync.sync_api import _resolve_blue_green

        _slot_a, _ = _resolve_blue_green(kb_info["collection"])
        _active_coll = read_active_pointer(db_dir, _slot_a)

        db_check = VectorDatabase(
            collection_name=_active_coll,
            persist_directory=db_dir,
            embedding_model=final_model,
        )
        raw = db_check.vector_store
        if raw is not None:
            existing = raw.get(include=["metadatas"])
            ids = existing.get("ids") or []
            metas = existing.get("metadatas") or []
            has_any_hash = any((m or {}).get("source_hash") for m in metas)
            rebuild_needed = bool(ids) and not has_any_hash
    except Exception:
        pass

    col_btn, col_rebuild = st.columns([1, 3])
    with col_btn:
        sync_btn = st.button("🚀 开始同步", type="primary", use_container_width=False)
    with col_rebuild:
        if rebuild_needed:
            st.warning(
                "⚠️ 当前库由旧版脚本创建（缺少 source_hash 元数据），"
                "首次同步将自动补充 source_hash 并切换至新集合，数据不会翻倍。"
                "建议勾选下方「全量重建」选项以获得最佳效果。"
            )
        force_rebuild = st.checkbox(
            "🔁 全量重建（清空后重新写入全部记录）",
            value=rebuild_needed,
            help="勾选后清空旧集合再写入所有记录（蓝绿切换，旧集合自动清理，数据不会重复）。首次同步建议勾选。",
        )

    if sync_btn:
        upload_dir = config.local_pdf_dir / "_kb_uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        upload_path = upload_dir / uploaded_file.name
        upload_path.write_bytes(uploaded_file.getbuffer())
        os.unlink(tmp_path)

        with st.status("同步进行中...", expanded=True) as status:
            st.write("📄 解析 Excel 文件...")
            records = build_from_excel(
                str(upload_path),
                sheet_name=sheet_name,
                id_column=id_column,
                text_column=text_column,
            )

            if records is None:
                st.error("Excel 解析失败，请检查列名配置和工作表名。")
                st.stop()

            st.write(f"📊 读取到 **{len(records)}** 条记录")

            if len(records) == 0:
                st.warning("Excel 文件中没有有效数据。")
                st.stop()

            st.write("🔍 检测变更并执行同步...")
            progress_bar = st.progress(0)
            for pct in [20, 40, 60, 80]:
                time.sleep(0.1)
                progress_bar.progress(pct)

            from types import SimpleNamespace

            sync_config = SimpleNamespace(
                embed_model_path=final_model,
                sync_kb_version=config.sync_kb_version if hasattr(config, "sync_kb_version") else "1.0",
                sync_max_deletion_ratio=config.sync_max_deletion_ratio if hasattr(config, "sync_max_deletion_ratio") else 0.3,
            )

            result = run_sync(
                sync_config,
                db_dir=db_dir,
                collection=kb_info["collection"],
                source_records=records,
                kb_version=kb_version if kb_version else None,
                batch_size=batch_size,
                force_rebuild=force_rebuild,
            )
            progress_bar.progress(100)

            changes = result.changes
            warn_count = len(result.validation_warnings)

            if result.success:
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("新增", len(changes.adds))
                c2.metric("修改", len(changes.updates))
                c3.metric("删除", len(changes.deletes))
                c4.metric("总文档数", result.total_after_sync)

                if warn_count > 0:
                    st.warning(f"校验警告 ({warn_count}):")
                    for w in result.validation_warnings:
                        st.caption(f"- {w}")

                status.update(
                    label="✅ 同步完成",
                    state="complete",
                    expanded=True,
                )
                st.success(f"版本: {result.kb_version} | 耗时: {result.duration_seconds:.1f}s")
            else:
                status.update(label="❌ 同步失败", state="error", expanded=True)
                st.error(f"错误: {result.error_message}")

            with st.expander("查看详细结果 (JSON)"):
                st.json(result.to_dict())

        st.rerun()
