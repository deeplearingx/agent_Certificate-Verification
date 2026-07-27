#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
知识库同步 — Streamlit 页面

支持两种方式更新知识库:
1. Excel 上传同步：上传 Excel 文件，增量更新向量知识库
2. CNAS PDF 解析入库：上传 CNAS PDF，自动解析校准能力数据并同步入库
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

# 选择模式
sync_mode = st.radio(
    "选择同步方式",
    options=["excel", "cnas_pdf"],
    format_func=lambda x: {
        "excel": "📊 Excel 上传同步",
        "cnas_pdf": "📄 CNAS PDF 解析入库",
    }[x],
    horizontal=True,
    label_visibility="collapsed",
)

config = get_app_config()

# ── 侧边栏 ──────────────────────────────────────────────

with st.sidebar:
    # ── 嵌入模型路径 ──
    st.write("**Embedding Model**")
    import tkinter as _tk
    from tkinter import filedialog as _filedialog

    _row = st.columns([4, 1], vertical_alignment="bottom")
    with _row[0]:
        embed_model_path = st.text_input(
            "模型路径",
            value=st.session_state.get("embed_model_path", ""),
            placeholder="BAAI/bge-m3 或点击右侧浏览",
            label_visibility="collapsed",
        )
    with _row[1]:
        if st.button("📂", key="browse_btn", help="打开资源管理器选择目录"):
            import ctypes
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                try:
                    ctypes.windll.user32.SetProcessDPIAware()
                except Exception:
                    pass
            root = _tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            folder = _filedialog.askdirectory()
            root.destroy()
            if folder:
                st.session_state.embed_model_path = folder
                st.rerun()

    if embed_model_path:
        st.session_state.embed_model_path = embed_model_path
    final_model = embed_model_path or "BAAI/bge-m3"

    st.divider()

    # Excel 模式：可选知识库类型；CNAS PDF 模式：锁定为 cnas
    if sync_mode == "excel":
        kb_key = st.selectbox(
            "选择知识库类型",
            options=list(KB_TYPES.keys()),
            format_func=lambda k: KB_TYPES[k]["label"],
            key="kb_type",
        )
    else:
        kb_key = "cnas"
        st.info(f"📋 **CNAS 校准能力**  \n自动解析 PDF 中的校准能力表并同步入库")

    kb_info = KB_TYPES[kb_key]
    if sync_mode == "excel":
        st.info(
            f"**{kb_info['label']}**  \n"
            f"{kb_info['description']}  \n"
            f"集合: `{kb_info['collection']}`"
        )

    with st.expander("⛭ 高级选项", expanded=False):
        kb_version = st.text_input("知识库版本号", value="", placeholder="留空自动使用默认")
        batch_size = st.number_input("批量写入大小", min_value=10, max_value=500, value=100)
        if sync_mode == "excel":
            sheet_name = st.text_input("Excel 工作表名", value="Sheet1")
            id_column = st.text_input("ID 列名", value=kb_info["id_column"])
            text_column = st.text_input("内容列名", value=kb_info["text_column"])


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

if sync_mode == "excel":
    # ── Excel 上传模式 ───────────────────────────────────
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

else:
    # ── CNAS PDF 解析入库模式 ───────────────────────────
    uploaded_pdf = st.file_uploader(
        "上传 CNAS 校准能力范围 PDF",
        type=["pdf"],
        help="上传从 CNAS 官网下载的「认可的校准和测量能力范围」PDF 文件",
    )

    if uploaded_pdf is not None:
        st.write(f"📄 文件名: **{uploaded_pdf.name}**")
        st.write(f"📏 大小: {uploaded_pdf.size / 1024:.1f} KB")

        st.divider()

        # 解析按钮（可重复点击）
        if st.button("🔍 开始解析 PDF", type="primary", key="parse_cnas_btn"):
            # 保存 PDF 到临时位置
            upload_dir = config.local_pdf_dir / "_cnas_uploads"
            upload_dir.mkdir(parents=True, exist_ok=True)
            pdf_path = upload_dir / uploaded_pdf.name
            pdf_path.write_bytes(uploaded_pdf.getbuffer())

            with st.status("⏳ 正在解析 CNAS PDF...", expanded=True) as parse_status:
                st.write("📄 PDF → Markdown（使用 MinerU 引擎）...")
                try:
                    from langchain_app.services.cnas_parser import parse_cnas_pdf, preview_cnas_records

                    # 先预览（不执行同步）
                    preview = preview_cnas_records(pdf_path, config, lang="ch")

                    if preview["total"] == 0:
                        st.error("❌ 未解析到任何有效校准能力记录。")
                        st.stop()

                    st.success(f"✅ 解析完成！共提取 **{preview['total']}** 条校准能力记录")
                    st.info(f"🔬 涉及 **{preview['instrument_count']}** 种测量仪器")

                    # 仪器列表
                    if preview["instruments"]:
                        with st.expander(f"📋 检测到的仪器列表（{preview['instrument_count']} 种）"):
                            for name in preview["instruments"]:
                                st.text(name)

                    # 数据预览
                    if preview["records_preview"]:
                        with st.expander("📊 解析数据预览（前 10 条）", expanded=True):
                            import pandas as pd
                            st.dataframe(pd.DataFrame(preview["records_preview"]), use_container_width=True)

                    # 保存解析结果到 session_state 供同步使用
                    st.session_state["cnas_records"] = None  # 标记已解析
                    st.session_state["cnas_pdf_path"] = str(pdf_path)

                    parse_status.update(label="✅ 解析完成", state="complete", expanded=True)

                except Exception as e:
                    st.error(f"❌ 解析失败: {e}")
                    st.stop()

        # 同步按钮（解析完成后出现）
        if st.session_state.get("cnas_pdf_path"):
            st.divider()
            st.subheader("🚀 同步到知识库")

            col_btn2, col_rebuild2 = st.columns([1, 3])
            with col_btn2:
                sync_cnas_btn = st.button("📦 执行同步", type="primary", key="sync_cnas_btn")
            with col_rebuild2:
                force_rebuild_cnas = st.checkbox(
                    "🔁 全量重建",
                    value=True,
                    help="勾选后清空旧集合再写入全部记录（首次同步建议勾选）。",
                    key="force_rebuild_cnas",
                )

            if sync_cnas_btn:
                pdf_path = Path(st.session_state["cnas_pdf_path"])
                if not pdf_path.exists():
                    st.error("PDF 文件已丢失，请重新上传。")
                    st.stop()

                with st.status("⏳ 正在同步到知识库...", expanded=True) as sync_status:
                    st.write("📄 重新解析 PDF...")
                    try:
                        from langchain_app.services.cnas_parser import parse_cnas_pdf

                        records = parse_cnas_pdf(pdf_path, config, lang="ch")
                    except Exception as e:
                        st.error(f"重新解析失败: {e}")
                        st.stop()

                    st.write(f"📊 共 **{len(records)}** 条记录准备同步")

                    if len(records) == 0:
                        st.warning("没有有效记录可同步。")
                        st.stop()

                    st.write("🔍 执行同步...")
                    progress_bar2 = st.progress(0)
                    for pct in [20, 40, 60, 80]:
                        time.sleep(0.1)
                        progress_bar2.progress(pct)

                    from types import SimpleNamespace

                    sync_config2 = SimpleNamespace(
                        embed_model_path=final_model,
                        sync_kb_version=config.sync_kb_version if hasattr(config, "sync_kb_version") else "1.0",
                        sync_max_deletion_ratio=config.sync_max_deletion_ratio if hasattr(config, "sync_max_deletion_ratio") else 0.3,
                    )

                    result = run_sync(
                        sync_config2,
                        db_dir=db_dir,
                        collection=kb_info["collection"],
                        source_records=records,
                        kb_version=kb_version if kb_version else None,
                        batch_size=batch_size,
                        force_rebuild=force_rebuild_cnas,
                        source_type="cnas",
                        source_file=uploaded_pdf.name,
                    )
                    progress_bar2.progress(100)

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

                        sync_status.update(
                            label="✅ 同步完成",
                            state="complete",
                            expanded=True,
                        )
                        st.success(f"版本: {result.kb_version} | 耗时: {result.duration_seconds:.1f}s")
                    else:
                        sync_status.update(label="❌ 同步失败", state="error", expanded=True)
                        st.error(f"错误: {result.error_message}")

                    with st.expander("查看详细结果 (JSON)"):
                        st.json(result.to_dict())

                st.rerun()
