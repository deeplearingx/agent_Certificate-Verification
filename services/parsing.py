#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
解析服务 - 独立的解析服务模块，避免循环导入
"""

import shutil
import tempfile
from typing import Optional
from pathlib import Path

from langchain_app.utils.config import AppConfig


def pdf_to_md_first_step(
    pdf_path: Path,
    config: AppConfig,
    hooks=None,
    stop_event=None,
    lang: str = "ch",
) -> Optional[Path]:
    """
    PDF → MD 转换 - 使用 MinerU OCR

    与原始项目功能相同
    """
    if stop_event is not None and stop_event.is_set():
        return None

    stem = pdf_path.stem
    cached_md = config.local_md_dir / f"{stem}.md"
    if cached_md.exists() and cached_md.stat().st_size > 0:
        if hooks:
            hooks.emit_status("Processing [0/7]: PDF -> MD (cache hit)")
            hooks.emit_progress(10)
            hooks.emit_info(f"Cache hit: reuse MD {cached_md.name}")
        return cached_md

    if hooks:
        hooks.emit_status("Processing [0/7]: PDF -> MD")
        hooks.emit_progress(3)

    with tempfile.TemporaryDirectory() as tmp_out:
        tmp_out_dir = Path(tmp_out)
        if hooks:
            hooks.emit_status("Processing [0/7]: PDF -> MD (MinerU running)")
            hooks.emit_progress(6)
        try:
            import sys
            sys.path.insert(0, str(config.root_dir))
            import pdf_md

            pdf_md.parse_doc_md_only(
                path_list=[pdf_path],
                output_dir=str(tmp_out_dir),
                lang=lang,
                backend="hybrid-auto-engine",
                method="auto",
            )
            if stop_event is not None and stop_event.is_set():
                return None
            md_files = list(tmp_out_dir.glob("**/*.md"))
            if not md_files:
                if hooks:
                    hooks.emit_error("PDF -> MD failed: no markdown output found")
                return None
            md_path = md_files[0]
        except Exception as exc:
            if hooks:
                hooks.emit_error(f"PDF -> MD failed: {exc}")
            return None

        if hooks:
            hooks.emit_status("Processing [0/7]: PDF -> MD (finalizing)")
            hooks.emit_progress(9)
        dst_md_path = config.local_md_dir / f"{stem}.md"
        shutil.copyfile(md_path, dst_md_path)
        if hooks:
            hooks.emit_status("Processing [0/7]: PDF -> MD completed")
            hooks.emit_progress(10)
        return dst_md_path