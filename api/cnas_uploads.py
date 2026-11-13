"""Persist the reviewed PDF parse handoff without accepting arbitrary file paths."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID


def _manifest_path(root: Path, parse_id: str) -> Path:
    try:
        normalized = str(UUID(parse_id))
    except (TypeError, ValueError) as exc:
        raise ValueError("无效的 CNAS 解析任务编号") from exc
    if parse_id != normalized:
        raise ValueError("无效的 CNAS 解析任务编号")
    return root / "_cnas_uploads" / normalized / "manifest.json"


def save_manifest(root: Path, parse_id: str, data: dict) -> None:
    path = _manifest_path(root, parse_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def load_manifest(root: Path, parse_id: str) -> dict:
    path = _manifest_path(root, parse_id)
    if not path.is_file():
        raise ValueError("解析结果不存在，请重新上传 PDF")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("解析结果已损坏，请重新上传 PDF") from exc
    if not isinstance(data, dict) or not data.get("intermediate_path"):
        raise ValueError("解析结果不完整，请重新上传 PDF")
    return data
