#!/usr/bin/env python3
"""Standalone deployment environment diagnostic CLI for target PCs."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def run_check() -> tuple[dict, int]:
    from api.app import _CNAS_KB_CONFIG, _KB_CONFIG
    from api.system_settings import collect_environment_diagnostics
    from langchain_app.utils.config import get_app_config

    config = get_app_config()
    diag = collect_environment_diagnostics(config, {**_KB_CONFIG, "cnas": _CNAS_KB_CONFIG})
    missing_core = [d["name"] for d in diag["dependencies"] if not d["installed"]]
    exit_code = 1 if (not diag["python"]["recommended_ok"] or missing_core) else 0
    return diag, exit_code


def _print_human(diag: dict) -> None:
    py = diag["python"]
    print(f"[{'OK' if py['recommended_ok'] else 'FAIL'}] Python {py['version']} ({py['executable']})")

    torch_info = diag["torch"]
    if torch_info.get("installed"):
        gpu_note = (
            f"CUDA ready ({torch_info.get('device_name')})"
            if torch_info.get("cuda_available")
            else "CPU only (no CUDA)"
        )
        print(f"[OK] PyTorch {torch_info.get('version', '')} - {gpu_note}")
    else:
        print("[WARN] PyTorch not installed")

    mineru = diag["mineru"]
    if mineru.get("installed"):
        print(f"[OK] MinerU {mineru.get('version', 'installed')}")
    else:
        print("[WARN] MinerU not installed (full PDF->MD parsing requires mineru)")

    missing_core = [d["name"] for d in diag["dependencies"] if not d["installed"]]
    if missing_core:
        print(f"[FAIL] Missing core packages: {', '.join(missing_core)}")
    else:
        print(f"[OK] All {len(diag['dependencies'])} core Python packages installed")

    emb = diag["embedding_model"]
    print(f"[{'OK' if emb['ready'] else 'WARN'}] Embedding model: {emb['path']} (ready={emb['ready']})")

    env_cfg = diag["env_config"]
    print(
        f"[{'OK' if env_cfg['env_exists'] else 'WARN'}] .env file: {env_cfg['env_file']} "
        f"(exists={env_cfg['env_exists']}, has_api_key={env_cfg['has_server_api_key']}, "
        f"encryption_key_ready={env_cfg['encryption_key_ready']})"
    )

    fe = diag["frontend_build"]
    print(f"[{'OK' if fe['ready'] else 'WARN'}] Frontend dist build: {fe['dist_index']} (ready={fe['ready']})")

    print("Knowledge bases:")
    for kb in diag["knowledge_bases"]:
        tag = "OK" if kb.get("usable") else "WARN"
        print(f"  [{tag}] {kb['label']} ({kb['type']}): count={kb.get('count')} version={kb.get('version')}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify local deployment readiness.")
    parser.add_argument("--json", action="store_true", help="Output raw JSON diagnostics.")
    args = parser.parse_args()

    diag, exit_code = run_check()
    if args.json:
        print(json.dumps(diag, ensure_ascii=False, indent=2))
    else:
        _print_human(diag)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
