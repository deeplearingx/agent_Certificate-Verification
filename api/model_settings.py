"""Persistent model-provider settings; API keys never leave this module on reads."""

from __future__ import annotations

import json
import os
from pathlib import Path
from threading import Lock
from typing import Any

from cryptography.fernet import Fernet, InvalidToken


PROVIDERS = ("server", "deepseek", "qwen", "zhipu", "siliconflow")
DEFAULT_MODELS = {
    "deepseek": "deepseek-flash",
    "qwen": "qwen-plus",
    "zhipu": "glm-5.3",
    "siliconflow": "",
}
_LOCK = Lock()


def _paths(root: Path) -> tuple[Path, Path]:
    directory = root / ".runtime"
    return directory / "model_settings.json", directory / "model_settings.key"


def _read(root: Path) -> dict[str, Any]:
    path, _ = _paths(root)
    if not path.exists():
        return {"selected_provider": "server", "profiles": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict):
        raise ValueError("Saved model settings are invalid.")
    return data


def _cipher(root: Path) -> Fernet:
    configured_key = os.getenv("MODEL_SETTINGS_ENCRYPTION_KEY", "").strip()
    if configured_key:
        return Fernet(configured_key.encode("ascii"))
    settings_path, key_path = _paths(root)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    if not key_path.exists():
        if settings_path.exists():
            raise ValueError("Model settings encryption key is missing; saved API keys cannot be read.")
        try:
            descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(Fernet.generate_key())
        except FileExistsError:
            pass
    return Fernet(key_path.read_bytes())


def summary(root: Path, server_model: str, server_has_key: bool) -> dict[str, Any]:
    with _LOCK:
        data = _read(root)
    profiles = data["profiles"]
    encrypted_keys = [profile["encrypted_api_key"] for profile in profiles.values() if profile.get("encrypted_api_key")]
    if encrypted_keys:
        cipher = _cipher(root)
        try:
            for encrypted_key in encrypted_keys:
                cipher.decrypt(encrypted_key.encode("ascii"))
        except InvalidToken as exc:
            raise ValueError("Saved API Key cannot be decrypted; check the model settings encryption key.") from exc
    saved = {
        provider: {
            "model": profiles.get(provider, {}).get("model", server_model if provider == "server" else DEFAULT_MODELS.get(provider, "")),
            "api_base": profiles.get(provider, {}).get("api_base", ""),
            "has_api_key": server_has_key if provider == "server" else bool(profiles.get(provider, {}).get("encrypted_api_key")),
        }
        for provider in PROVIDERS
    }
    selected = data.get("selected_provider", "server")
    return {
        "model": server_model,
        "has_api_key": server_has_key,
        "selected_provider": selected if selected in PROVIDERS else "server",
        "saved": saved,
    }


def saved_profile(root: Path, provider: str) -> dict[str, str]:
    with _LOCK:
        profile = _read(root)["profiles"].get(provider, {}).copy()
    encrypted_key = profile.pop("encrypted_api_key", "")
    if encrypted_key:
        try:
            profile["api_key"] = _cipher(root).decrypt(encrypted_key.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Saved API Key cannot be decrypted; check the model settings encryption key.") from exc
    return profile


def save(root: Path, provider: str, model: str, api_key: str = "", api_base: str = "") -> None:
    if provider not in PROVIDERS:
        raise ValueError("Unsupported model provider.")
    with _LOCK:
        cipher = _cipher(root)
        data = _read(root)
        profiles = data["profiles"]
        old = profiles.get(provider, {})
        profile = {"model": model, "api_base": api_base if provider == "qwen" else ""}
        if provider != "server":
            if api_key:
                profile["encrypted_api_key"] = cipher.encrypt(api_key.encode("utf-8")).decode("ascii")
            elif old.get("encrypted_api_key"):
                profile["encrypted_api_key"] = old["encrypted_api_key"]
        profiles[provider] = profile
        data["selected_provider"] = provider
        path, _ = _paths(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        if os.name != "nt":
            temporary.chmod(0o600)
        temporary.replace(path)
