#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Parsing services for LangGraph mainline.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Optional

from langchain_app.utils.config import AppConfig


def pdf_to_md_first_step(
    pdf_path: Path,
    config: AppConfig,
    hooks=None,
    stop_event=None,
    lang: str = "ch",
) -> Optional[Path]:
    """
    Convert PDF to Markdown using MinerU, preserving the original cache behavior.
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
        offload_dir = tmp_out_dir / "mineru_offload"
        offload_dir.mkdir(parents=True, exist_ok=True)
        if hooks:
            hooks.emit_status("Processing [0/7]: PDF -> MD (MinerU running)")
            hooks.emit_progress(6)
        try:
            import sys

            sys.path.insert(0, str(config.root_dir))
            import pdf_md  # type: ignore

            pdf_md.parse_doc_md_only(
                path_list=[pdf_path],
                output_dir=str(tmp_out_dir),
                lang=lang,
                backend="hybrid-auto-engine",
                method="auto",
                offload_folder=str(offload_dir),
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


def json_cache_needs_refresh(json_path: Path) -> bool:
    """
    Recreate the original stale-cache detection for JSON parsing output.
    """
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        return True

    rows = next((value for value in data.values() if isinstance(value, list)), None)
    if not isinstance(rows, list):
        return True
    if not rows:
        return True

    props = (
        data.get("properties", {})
        .get("证书列表", {})
        .get("items", {})
        .get("properties", {})
    )

    def meta_contains_embedded_label(value: object) -> bool:
        text = str(value or "").strip()
        if not text:
            return False
        return bool(
            re.search(
                r"(?:委托单位|委托方地址|仪器名称|型号规格|制造商|制造厂|机身号|管理号)\s*[：:]",
                text,
            )
        )

    for key in ("委托单位", "委托方地址", "制造商", "制造厂"):
        if meta_contains_embedded_label(props.get(key)):
            return True

    def row_has_only_channel(details: dict) -> bool:
        if not isinstance(details, dict) or len(details) != 1:
            return False
        key = next(iter(details.keys()), "")
        key_text = str(key).lower()
        return "channel" in key_text or "閫氶亾" in key_text

    def values_include_any_unit(details: dict, candidate_keys: tuple[str, ...]) -> bool:
        for key, value in (details or {}).items():
            key_text = str(key).lower()
            if any(token in key_text for token in candidate_keys):
                value_text = str(value)
                if any(
                    unit in value_text
                    for unit in ("kHz", "MHz", "Hz", "ns", "μs", "us", "mV", "V", "m/s", "m/s2", "m/s3", "m/s²", "m/s³")
                ):
                    return True
        return False

    def motion_row_needs_refresh(title: str, details: dict, parser_meta: dict | None) -> bool:
        lowered_title = str(title or "").lower()
        if not any(token in lowered_title for token in ("accelerated speed", "stacking velocity", "加速度", "加加速度", "速度")):
            return False
        if isinstance(parser_meta, dict) and parser_meta.get("unit_inherited"):
            return False
        return not values_include_any_unit(details, ("nominal", "reference", "indicated", "error", "limit", "u"))

    def looks_like_condition_frequency(value: object) -> bool:
        text = str(value or "").strip().lower()
        if not text or "dbc/hz" in text or "/hz" in text:
            return False
        return bool(re.search(r"[-+]?\d+(?:\.\d+)?\s*(?:g|m|k)?hz\b", text))

    def needs_signal_quality_refresh(title: str, normalized: dict, parser_meta: dict | None) -> bool:
        section_rule = str((parser_meta or {}).get("section_rule") or "").strip().lower()
        lowered_title = str(title or "").lower()
        is_signal_quality = (
            section_rule in {"modulation_quality", "phase_noise", "spectral_purity"}
            or any(token in lowered_title for token in ("信号质量", "signal quality", "相位噪声", "phase noise", "信号纯度", "spectral purity"))
        )
        if not is_signal_quality:
            return False

        measure_value = str((normalized or {}).get("measure_value") or "").strip()
        reference_value = str((normalized or {}).get("reference_value") or "").strip()
        if not measure_value or not reference_value:
            return False
        return looks_like_condition_frequency(measure_value) and not looks_like_condition_frequency(reference_value)

    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("测量值", row.get("标题", "")))
        details = row.get("数据明细", row.get("详细数据", {}))
        parser_meta = row.get("__parser_meta", {})
        normalized = row.get("__normalized_fields", {})
        if not isinstance(details, dict):
            continue

        if row_has_only_channel(details):
            return True

        if motion_row_needs_refresh(title, details, parser_meta):
            return True

        if isinstance(normalized, dict) and needs_signal_quality_refresh(title, normalized, parser_meta):
            return True

        if "Frequency Measurement Error" in title:
            channel = str(details.get("通道 (Channel)", details.get("Channel", ""))).strip()
            if channel and channel not in {"1", "2"}:
                return True
            if not values_include_any_unit(details, ("reference", "indicated", "error", "limit")):
                return True

        if "Period Measurement Error" in title:
            channel = str(details.get("通道 (Channel)", details.get("Channel", ""))).strip()
            if channel and channel not in {"1", "2"}:
                return True
            if not values_include_any_unit(details, ("reference", "indicated", "error")):
                return True

        if "Input Sensitivity Check" in title:
            if not values_include_any_unit(details, ("frequency", "sensitivity")):
                return True

    return False


def parse_md_to_json(md_path: str, out_dir: Optional[Path] = None) -> Optional[Path]:
    """
    Parse Markdown to JSON and return the generated JSON path.
    """
    try:
        import md_parser_no_llm

        md_path_obj = Path(md_path)
        output_dir = Path(out_dir) if out_dir is not None else md_path_obj.parent
        result = md_parser_no_llm.parse_md_to_json(md_path=str(md_path_obj), out_dir=output_dir)
        if not result:
            return None

        json_path = output_dir / md_path_obj.with_suffix(".json").name
        return json_path if json_path.exists() else None
    except Exception:
        return None
