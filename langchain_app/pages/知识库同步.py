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


def _cnas_parse_hooks(status):
    """为 CNAS 解析链路构造 hooks，把后端进度透出到 st.status。"""
    class _CnasParseHooks:
        def emit_status(self, message: str):
            status.update(label=f"⏳ {message}")

        def emit_info(self, message: str):
            st.write(message)

        def emit_progress(self, _value: int):
            pass

        def emit_warning(self, message: str):
            st.warning(message)

        def emit_error(self, message: str):
            st.error(message)

        def emit_success(self, _message: str):
            pass

    return _CnasParseHooks()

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
            value=st.session_state.get("embed_model_path", str(config.embed_model_path)),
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

    # Excel 模式：可选知识库类型（cnas 仅走 PDF 解析入库，不在此列出）；
    # CNAS PDF 模式：锁定为 cnas
    if sync_mode == "excel":
        kb_key = st.selectbox(
            "选择知识库类型",
            options=[k for k in KB_TYPES if k != "cnas"],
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
    # ── CNAS PDF 模式：① 解析生成中间文件 ② 中间文件入库 ──
    uploaded_pdf = st.file_uploader(
        "上传 CNAS 校准能力范围 PDF",
        type=["pdf"],
        help="上传从 CNAS 官网下载的「认可的校准和测量能力范围」PDF 文件",
    )

    st.divider()
    st.subheader("① PDF 解析 → 生成中间文件")
    if uploaded_pdf is not None:
        st.write(f"📄 文件名: **{uploaded_pdf.name}**")
        st.write(f"📏 大小: {uploaded_pdf.size / 1024:.1f} KB")

        force_reparse_cnas = st.checkbox(
            "忽略结构化缓存并重新解析",
            value=False,
            key="force_reparse_cnas",
            help="默认按 PDF 内容、解析器版本和配置复用 .cnas.json v2 缓存。",
        )

        # 解析按钮（缓存身份变化时会生成新的内容寻址中间文件）
        if st.button("🔍 解析 PDF 并生成中间文件", type="primary", key="parse_cnas_btn"):
            # 保存 PDF 到临时位置
            upload_dir = config.local_pdf_dir / "_cnas_uploads"
            upload_dir.mkdir(parents=True, exist_ok=True)
            pdf_path = upload_dir / uploaded_pdf.name
            pdf_path.write_bytes(uploaded_pdf.getbuffer())

            with st.status("⏳ 正在解析 CNAS PDF...", expanded=True) as parse_status:
                st.write(
                    "📄 PDF → CNAS 结构化表格"
                    f"（请求后端: `{getattr(config, 'cnas_parser_backend', 'auto')}`）..."
                )
                try:
                    from langchain_app.services.cnas_parser import (
                        build_cnas_preview,
                        parse_cnas_pdf_detailed,
                    )

                    # 解析、预览和中间文件共用同一份结构化结果。
                    parsed = parse_cnas_pdf_detailed(
                        pdf_path,
                        config,
                        hooks=_cnas_parse_hooks(parse_status),
                        lang="ch",
                        force_reparse=force_reparse_cnas,
                        use_cache=True,
                        persist_intermediate=True,
                    )
                    preview = build_cnas_preview(parsed.records)

                    if preview["total"] == 0:
                        st.error("❌ 未解析到任何有效校准能力记录。")
                        st.stop()

                    st.success(f"✅ 解析完成！共提取 **{preview['total']}** 条校准能力记录")
                    st.info(f"🔬 涉及 **{preview['instrument_count']}** 种测量仪器")
                    cache_text = "命中结构化缓存" if parsed.cache_hit else "新生成结构化缓存"
                    st.caption(f"解析后端: `{parsed.backend}` · {cache_text}")

                    quality = parsed.quality or {}
                    q1, q2, q3, q4 = st.columns(4)
                    q1.metric("PDF 页数", quality.get("pdf_pages", "—"))
                    q2.metric("接受表格", quality.get("accepted_tables", "—"))
                    q3.metric("候选行", quality.get("candidate_records", "—"))
                    q4.metric("最终记录", quality.get("record_count", preview["total"]))
                    quality_warnings = quality.get("warnings") or []
                    if quality_warnings:
                        with st.expander(f"⚠️ 解析质量警告（{len(quality_warnings)}）"):
                            for warning in quality_warnings:
                                st.caption(f"- {warning}")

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

                    # 解析服务已经原子发布内容寻址的 v2 中间文件。
                    out_path = parsed.intermediate_path
                    if out_path is None:
                        raise RuntimeError("解析成功但未生成 CNAS 中间文件")
                    st.session_state["cnas_intermediate_path"] = str(out_path)
                    st.session_state["cnas_mid_input"] = str(out_path)

                    parse_status.update(label="✅ 解析完成，中间文件已生成", state="complete", expanded=True)

                except Exception as e:
                    st.error(f"❌ 解析失败: {e}")
                    st.stop()

        # 展示已保存的中间文件
        if st.session_state.get("cnas_intermediate_path"):
            p = Path(st.session_state["cnas_intermediate_path"])
            if p.exists():
                st.caption(f"💾 中间文件: `{p}`")
                st.download_button(
                    "⬇️ 下载中间文件",
                    data=p.read_bytes(),
                    file_name=p.name,
                    mime="application/json",
                    key="dl_cnas_mid",
                )
    else:
        st.caption("（上传 PDF 后可解析并生成中间文件；也可跳过本块，直接在②中选择已有中间文件入库。）")

    st.divider()
    st.subheader("② 中间文件入库")
    st.caption("选择上一步生成的 .cnas.json 中间文件，直接入库（不再重新解析 PDF）。")

    def _browse_cnas_mid():
        # on_click 回调在 widget 实例化之前执行，可安全写入 widget 的会话状态；
        # 写入 widget key 后 Streamlit 会自动触发一次 rerun。
        root = _tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        file = _filedialog.askopenfilename(
            filetypes=[("CNAS 中间文件", "*.cnas.json"), ("JSON 文件", "*.json")]
        )
        root.destroy()
        if file:
            st.session_state["cnas_mid_input"] = file

    _row = st.columns([5, 1])
    with _row[0]:
        mid_input = st.text_input(
            "中间文件路径",
            value=st.session_state.get("cnas_intermediate_path", ""),
            key="cnas_mid_input",
            placeholder="local_json/cnas/xxx.cnas.json",
            label_visibility="collapsed",
        )
    with _row[1]:
        st.button(
            "📂",
            key="browse_cnas_mid_btn",
            help="选择中间文件",
            on_click=_browse_cnas_mid,
        )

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
        if not mid_input.strip():
            st.error("请先填写中间文件路径。")
            st.stop()
        mid_path = Path(mid_input.strip())
        if not mid_path.exists():
            st.error(f"中间文件不存在: {mid_path}")
            st.stop()

        with st.status("⏳ 正在同步到知识库...", expanded=True) as sync_status:
            try:
                from langchain_app.services.cnas_intermediate import (
                    cnas_intermediate_is_stale,
                    load_cnas_records,
                )

                cnas_file = load_cnas_records(mid_path)
            except Exception as e:
                st.error(f"中间文件读取失败: {e}")
                st.stop()

            records = cnas_file.records
            prov = cnas_file.provenance
            source_file = prov.get("source_pdf_name") or mid_path.stem

            stale, stale_reason = cnas_intermediate_is_stale(prov)
            if stale:
                st.warning(f"⚠️ {stale_reason} — 建议在①中重新解析后再入库。")

            st.write(
                f"📊 共 **{len(records)}** 条记录 | 源 PDF: `{source_file}`"
                f" | 解析时间: {prov.get('parsed_at')}"
            )

            if len(records) == 0:
                st.warning("中间文件没有有效记录。")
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
                source_file=source_file,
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
