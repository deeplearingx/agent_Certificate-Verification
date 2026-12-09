#!/usr/bin/env python3
"""Initialize and safely bootstrap the project's .env file on target PCs."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _read_env_map(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def detect_embed_model_path(root: Path) -> str:
    if (root / "models" / "config.json").is_file():
        return "./models"
    if (root / "models" / "BAAI" / "bge-m3" / "config.json").is_file():
        return "./models/BAAI/bge-m3"
    return "./models"


def _maybe_extract_bge_rar(root: Path) -> str:
    if (root / "models" / "config.json").is_file():
        return "already_ready"
    rar_path = root / "bge-m3.rar"
    if not rar_path.is_file():
        return "no_archive"
    models_dir = root / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    for exe, args_fn in (
        ("7z", lambda: ["7z", "x", "-y", f"-o{models_dir}", str(rar_path)]),
        ("unrar", lambda: ["unrar", "x", "-o+", str(rar_path), str(models_dir) + os.sep]),
    ):
        found = shutil.which(exe)
        if not found:
            continue
        cmd = [found, *args_fn()[1:]]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
        if proc.returncode == 0 and (models_dir / "config.json").is_file():
            return "extracted"
    return "manual_required"


def ensure_env_initialized(root: Path, *, extract_models: bool = False) -> dict[str, object]:
    """Ensure .env exists, has an encryption key, and preserves user settings."""
    from cryptography.fernet import Fernet
    from api.system_settings import update_dotenv_file

    root = root.resolve()
    env_path = root / ".env"
    example_path = root / ".env.example"
    created = False

    if not env_path.exists():
        if example_path.is_file():
            shutil.copyfile(example_path, env_path)
        else:
            env_path.write_text("", encoding="utf-8")
        created = True

    existing = _read_env_map(env_path)
    updates: dict[str, str] = {}

    if not existing.get("MODEL_SETTINGS_ENCRYPTION_KEY"):
        updates["MODEL_SETTINGS_ENCRYPTION_KEY"] = Fernet.generate_key().decode("ascii")

    if created:
        detected_embed = detect_embed_model_path(root)
        updates.update(
            {
                "CNAS_EFFECTIVE_DATE_POLICY": "warn_only",
                "DEFAULT_FALLBACK_POLICY": "pass",
                "EMBED_MODEL_PATH": detected_embed,
                "PARAMETER_ENABLE_BRANCH_ADAPTERS": "1",
                "MINERU_MODEL_SOURCE": existing.get("MINERU_MODEL_SOURCE") or "modelscope",
            }
        )
    elif not existing.get("EMBED_MODEL_PATH"):
        updates["EMBED_MODEL_PATH"] = detect_embed_model_path(root)

    if updates:
        update_dotenv_file(env_path, updates)

    extract_status = _maybe_extract_bge_rar(root) if extract_models else (
        "already_ready" if (root / "models" / "config.json").is_file() else (
            "archive_present" if (root / "bge-m3.rar").is_file() else "missing"
        )
    )
    return {
        "env_created": created,
        "updated_keys": sorted(updates.keys()),
        "embed_model_path": updates.get("EMBED_MODEL_PATH") or existing.get("EMBED_MODEL_PATH") or "",
        "model_status": extract_status,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Initialize .env safely without printing secrets.")
    parser.add_argument("--root", type=Path, default=ROOT_DIR, help="Project root directory.")
    parser.add_argument(
        "--extract-models",
        action="store_true",
        help="Attempt automatic extraction of bge-m3.rar using 7z/unrar if models/config.json is missing.",
    )
    args = parser.parse_args(argv)

    result = ensure_env_initialized(args.root, extract_models=args.extract_models)
    action = "Created .env from template" if result["env_created"] else "Verified existing .env"
    updated = ", ".join(result["updated_keys"]) or "none"
    print(
        f"[OK] {action}; updated keys: {updated}; "
        f"embed_model_path={result['embed_model_path']}; models={result['model_status']}"
    )
    if result["model_status"] in {"archive_present", "manual_required"}:
        print("[WARN] Found bge-m3.rar without models/config.json; extract bge-m3.rar into models/ before verification.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
