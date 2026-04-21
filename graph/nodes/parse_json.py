#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Markdown -> JSON graph node.
"""

from pathlib import Path
from typing import Optional

from langchain_app.graph.state import VerificationState
from langchain_app.services.parsing import json_cache_needs_refresh, parse_md_to_json


def parse_json_node(state: VerificationState) -> VerificationState:
    if state.stop_event is not None and state.stop_event.is_set():
        state.should_stop = True
        return state

    state.emit_status("Processing [1/6]: MD -> JSON")
    state.emit_progress(10)
    state.set_progress(0.3, "Markdown解析")
    state.add_log("开始Markdown解析")

    try:
        md_path = Path(state.md_path)
        expected_json_name = md_path.with_suffix(".json").name
        json_path = Path(state.config.local_json_dir) / expected_json_name

        if json_path.exists() and json_cache_needs_refresh(json_path):
            state.emit_warning(f"Detected stale JSON cache, reparsing {expected_json_name}")
            json_path.unlink()

        if json_path.exists():
            state.emit_info(f"Cache hit: reuse JSON {expected_json_name}")
            state.add_report_section(
                f"## MD 解析 (跳过)\n> 检测到现有 JSON `{expected_json_name}`，直接使用。\n"
            )
        else:
            result = parse_md_to_json(str(md_path), state.config.local_json_dir)
            if result is None:
                raise RuntimeError("MD parser returned empty result")
            if not json_path.exists():
                raise FileNotFoundError(f"JSON file was not written: {json_path}")
            state.add_report_section(f"## MD 解析成功\n> 生成 JSON: `{json_path.name}`\n")

        state.json_path = str(json_path)
        state.set_progress(0.4, "Markdown解析完成")
        state.add_log(f"Markdown解析成功: {json_path}")
        return state
    except Exception as exc:
        state.emit_error(f"MD -> JSON failed: {exc}")
        state.should_stop = True
        state.set_progress(0.4, "Markdown解析失败")
        return state


def parse_md_to_json_wrapper(md_path: str, config) -> Optional[str]:
    try:
        json_path = parse_md_to_json(md_path, config.local_json_dir)
        return str(json_path) if json_path else None
    except Exception:
        return None
