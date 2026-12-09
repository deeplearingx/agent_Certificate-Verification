"""Read-only knowledge-base catalog information for the web workbench."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable


def _collection_count(directory: Path, collection: str) -> int | None:
    if not (directory / "chroma.sqlite3").is_file():
        return None
    try:
        import chromadb
        from chromadb.config import Settings

        client = chromadb.PersistentClient(
            path=str(directory.resolve()), settings=Settings(anonymized_telemetry=False)
        )
        return int(client.get_collection(collection).count())
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit, GeneratorExit)):
            raise
        return None


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def describe_catalog(
    root: Path,
    specs: dict[str, dict[str, str]],
    *,
    count_reader: Callable[[Path, str], int | None] = _collection_count,
) -> list[dict[str, Any]]:
    result = []
    for key, spec in specs.items():
        configured = Path(os.getenv(spec["db_dir_env"], spec["db_dir_default"]))
        directory = configured if configured.is_absolute() else root / configured
        pointer = _read_json(directory / "_active_pointer.json")
        logical = spec["collection"]
        candidates = list(dict.fromkeys(filter(None, (
            pointer.get("active_collection"), f"{logical}_a", f"{logical}_b", logical,
        ))))
        collection = candidates[0]
        count: int | None = None
        for candidate in candidates:
            candidate_count = count_reader(directory, candidate)
            if candidate_count is None:
                continue
            if count is None:
                collection, count = candidate, candidate_count
            if candidate_count > 0:
                collection, count = candidate, candidate_count
                break
        history = []
        for path in sorted((directory / "_sync_log").glob("sync_*.json"), reverse=True)[:5]:
            record = _read_json(path)
            if record:
                history.append({
                    "timestamp": record.get("timestamp"),
                    "kb_version": record.get("kb_version"),
                    "success": bool(record.get("success")),
                    "adds": _as_int(record.get("changes_added")),
                    "updates": _as_int(record.get("changes_updated")),
                    "deletes": _as_int(record.get("changes_deleted")),
                    "total": _as_int(record.get("total_after_sync")),
                    "error_message": str(record.get("error_message") or "")[:300],
                })
        latest_success = next((item for item in history if item["success"]), None)
        result.append({
            "type": key,
            "label": spec["label"],
            "available": (directory / "_active_pointer.json").is_file() or (directory / "chroma.sqlite3").is_file(),
            "usable": count is not None and count > 0,
            "count": count,
            "collection": collection,
            "version": pointer.get("kb_version") or (latest_success or {}).get("kb_version") or None,
            "updated_at": pointer.get("updated_at") or (latest_success or {}).get("timestamp") or None,
            "history": history,
        })
    return result
