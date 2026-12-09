"""Run one MinerU Markdown parse in an isolated process.

The hybrid MinerU backend can enter a native/CUDA call that does not return an
exception.  Keeping that call in a child process lets the caller enforce a
hard timeout and terminate the child before falling back to PyMuPDF.

This module is intentionally a small command-line worker.  It is invoked by
``langchain_app.services.parsing`` and is not part of the public application
API.
"""

from __future__ import annotations

import contextlib
import importlib
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any

from langchain_app.windows_error_mode import suppress_windows_crash_dialogs


def _load_spec(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("MinerU worker spec must be a JSON object")
    return payload


def _run(spec: dict[str, Any]) -> None:
    root_dir = Path(str(spec["root_dir"])).resolve()
    if str(root_dir) not in sys.path:
        sys.path.insert(0, str(root_dir))

    # The parent environment contains the model/cache settings.  Explicit
    # values in the spec make the worker deterministic when it is launched by
    # a supervisor with a different working directory.
    for key, value in (spec.get("environment") or {}).items():
        if value is not None:
            os.environ[str(key)] = str(value)

    log_path = Path(str(spec["log_path"]))
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8", buffering=1) as log_stream:
        def log(message: str) -> None:
            log_stream.write(f"[worker] {message}\n")
            log_stream.flush()

        with contextlib.redirect_stdout(log_stream), contextlib.redirect_stderr(log_stream):
            log("starting")
            module_name = str(spec.get("module_name") or "pdf_md")
            log(f"importing {module_name}")
            module = importlib.import_module(module_name)
            log("module imported")
            kwargs = dict(spec.get("kwargs") or {})
            module.parse_doc_md_only(
                path_list=[Path(str(value)) for value in spec["path_list"]],
                output_dir=str(spec["output_dir"]),
                lang=str(spec.get("lang") or "ch"),
                backend=str(spec.get("backend") or "hybrid-auto-engine"),
                method=str(spec.get("method") or "auto"),
                **kwargs,
            )
            log("parse returned")


def _run_server() -> int:
    """Keep one imported MinerU module alive and process JSON jobs on stdin."""
    # The server is launched with the repository as cwd/PYTHONPATH.  Importing
    # MinerU is intentionally done once: its model/runtime initialization is
    # expensive, and repeating it for every PDF would make a safe subprocess
    # fallback unusably slow.
    module = importlib.import_module("pdf_md")
    print(json.dumps({"ready": True}), flush=True)
    input_stream = getattr(sys.stdin, "buffer", sys.stdin)
    for raw_line in input_stream:
        # ``sys.stdin`` may use the Windows console code page even though the
        # parent pipe is UTF-8.  Decode the pipe bytes explicitly so Chinese
        # certificate paths and backslash escapes remain valid JSON.
        line = (
            raw_line.decode("utf-8")
            if isinstance(raw_line, bytes)
            else str(raw_line)
        )
        if not line.strip():
            continue
        spec: Any = {}
        try:
            spec = json.loads(line)
            if not isinstance(spec, dict):
                raise ValueError("MinerU worker request must be a JSON object")
            log_path = Path(str(spec["log_path"]))
            log_path.parent.mkdir(parents=True, exist_ok=True)
            kwargs = dict(spec.get("kwargs") or {})
            with log_path.open("w", encoding="utf-8", buffering=1) as log_stream:
                with contextlib.redirect_stdout(log_stream), contextlib.redirect_stderr(log_stream):
                    module.parse_doc_md_only(
                        path_list=[Path(str(value)) for value in spec["path_list"]],
                        output_dir=str(spec["output_dir"]),
                        lang=str(spec.get("lang") or "ch"),
                        backend=str(spec.get("backend") or "hybrid-auto-engine"),
                        method=str(spec.get("method") or "auto"),
                        **kwargs,
                    )
            print(json.dumps({"ok": True}), flush=True)
        except BaseException as exc:
            try:
                log_path = Path(str((spec if isinstance(spec, dict) else {}).get("log_path", "")))
                if str(log_path):
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    with log_path.open("a", encoding="utf-8", buffering=1) as log_stream:
                        traceback.print_exc(file=log_stream)
            except Exception:
                pass
            print(
                json.dumps(
                    {"ok": False, "error": str(exc), "raw": repr(line[:500])},
                    ensure_ascii=True,
                ),
                flush=True,
            )
    return 0


def main(argv: list[str] | None = None) -> int:
    # MinerU and its multiprocessing descendants load native CUDA/Arrow code.
    # Keep Windows' crash UI from blocking the supervised worker; the parent
    # process still observes its exit or timeout and records a fallback.
    suppress_windows_crash_dialogs()
    args = list(argv if argv is not None else sys.argv[1:])
    if args == ["--server"]:
        try:
            return _run_server()
        except BaseException:
            traceback.print_exc()
            return 1
    if len(args) != 1:
        print(
            "usage: python -m langchain_app.services.mineru_worker SPEC.json | --server",
            file=sys.stderr,
        )
        return 2
    try:
        _run(_load_spec(Path(args[0])))
    except BaseException:
        # Keep a traceback in the worker log and return non-zero.  The parent
        # process will include the tail in the normal parser exception path.
        try:
            spec = _load_spec(Path(args[0]))
            log_path = Path(str(spec.get("log_path", "")))
            if log_path:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("a", encoding="utf-8", buffering=1) as log_stream:
                    traceback.print_exc(file=log_stream)
        except Exception:
            traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
