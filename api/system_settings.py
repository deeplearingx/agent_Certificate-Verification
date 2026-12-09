"""Persistent system settings (.env), LLM connectivity probes, and deployment diagnostics."""

from __future__ import annotations

from importlib import metadata as importlib_metadata
from importlib import util as importlib_util
import json
import os
import platform
import re
import sys
import time
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from api import model_settings
from api.knowledge_catalog import describe_catalog
from langchain_app.utils.config import AppConfig

_ENV_LOCK = Lock()

_CORE_PACKAGES = (
    "fastapi",
    "uvicorn",
    "langchain",
    "langgraph",
    "chromadb",
    "fitz",
    "sentence_transformers",
    "cryptography",
    "pdfplumber",
    "openpyxl",
    "dotenv",
)

_ENV_LINE_PATTERN = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=.*$")


def _mask_secret(secret: str) -> str:
    text = str(secret or "").strip()
    if not text:
        return ""
    if len(text) >= 10:
        return f"{text[:3]}***{text[-4:]}"
    return "已配置"


def _resolve_path(root: Path, raw_path: Any) -> Path:
    path = Path(str(raw_path or ""))
    return path if path.is_absolute() else (root / path)


def _display_path(root: Path, raw_path: Any) -> str:
    text = str(raw_path or "").strip()
    if not text:
        return ""
    path = Path(text)
    if path.is_absolute():
        try:
            rel = path.resolve().relative_to(root.resolve())
            return f"./{rel.as_posix()}" if str(rel) != "." else "."
        except Exception:
            return str(path)
    return text


def _is_embed_model_ready(model_dir: Path) -> bool:
    if not model_dir.is_dir():
        return False
    direct_markers = (
        model_dir / "config.json",
        model_dir / "pytorch_model.bin",
        model_dir / "model.safetensors",
        model_dir / "onnx" / "model.onnx",
    )
    if any(marker.is_file() for marker in direct_markers):
        return True
    snapshots_dir = model_dir / "models--BAAI--bge-m3" / "snapshots"
    if snapshots_dir.is_dir():
        for snap in snapshots_dir.iterdir():
            if snap.is_dir() and (snap / "config.json").is_file():
                return True
    return False


def _format_dotenv_value(value: str) -> str:
    text = str(value)
    if any(ch in text for ch in ("\r", "\n", "\x00")):
        raise ValueError("Environment value cannot contain control or newline characters.")
    if text == "":
        return ""
    needs_quotes = (
        text != text.strip()
        or any(ch in text for ch in (" ", "\t", "#", '"', "'", "$"))
    )
    if not needs_quotes:
        return text
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def update_dotenv_file(dotenv_path: Path, updates: dict[str, str]) -> None:
    """Atomically update or append key=value entries in ``.env`` while preserving comments."""
    if not updates:
        return
    formatted = {str(k): _format_dotenv_value(str(v)) for k, v in updates.items()}
    raw_updates = {str(k): str(v) for k, v in updates.items()}

    with _ENV_LOCK:
        existing_lines: list[str] = []
        if dotenv_path.is_file():
            existing_lines = dotenv_path.read_text(encoding="utf-8").splitlines()

        seen_keys: set[str] = set()
        new_lines: list[str] = []
        for line in existing_lines:
            match = _ENV_LINE_PATTERN.match(line)
            if match:
                key = match.group(1)
                if key in formatted:
                    new_lines.append(f"{key}={formatted[key]}")
                    seen_keys.add(key)
                    continue
            new_lines.append(line)

        missing = [k for k in formatted if k not in seen_keys]
        if missing:
            if new_lines and new_lines[-1].strip():
                new_lines.append("")
            for key in missing:
                new_lines.append(f"{key}={formatted[key]}")

        dotenv_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = dotenv_path.with_suffix(".env.tmp")
        content = "\n".join(new_lines).rstrip("\n") + "\n"
        temp_path.write_text(content, encoding="utf-8")
        if os.name != "nt":
            try:
                temp_path.chmod(0o600)
            except OSError:
                pass
        temp_path.replace(dotenv_path)

        for key, raw_val in raw_updates.items():
            if raw_val == "":
                os.environ.pop(key, None)
            else:
                os.environ[key] = raw_val


def _parse_int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def read_system_settings(config: AppConfig) -> dict[str, Any]:
    """Return structured, non-secret system settings plus path readiness metadata."""
    root = config.root_dir
    env_path = root / ".env"

    embed_dir = _resolve_path(root, config.embed_model_path)
    cnas_dir = _resolve_path(root, config.cnas_db_dir)
    temp_dir = _resolve_path(root, config.temperature_db_dir)
    gen_dir = _resolve_path(root, config.general_cycle_db_dir)
    hw_dir = _resolve_path(root, config.huawei_cycle_db_dir)
    addr_dir = _resolve_path(root, config.address_db_dir)

    db_entries = {
        "cnas_db_dir": cnas_dir,
        "temperature_db_dir": temp_dir,
        "general_cycle_db_dir": gen_dir,
        "huawei_cycle_db_dir": hw_dir,
        "address_db_dir": addr_dir,
    }
    data_entries = {
        "local_pdf_dir": config.local_pdf_dir,
        "local_md_dir": config.local_md_dir,
        "local_json_dir": config.local_json_dir,
        "final_reports_dir": config.final_reports_dir,
        "reports_dir": config.reports_dir,
    }

    path_status: dict[str, dict[str, Any]] = {
        "embed_model_path": {
            "resolved": str(embed_dir),
            "exists": embed_dir.exists(),
            "ready": _is_embed_model_ready(embed_dir),
        }
    }
    for key, p in db_entries.items():
        path_status[key] = {
            "resolved": str(p),
            "exists": p.exists(),
            "ready": (p / "chroma.sqlite3").is_file(),
        }
    for key, p in data_entries.items():
        path_status[key] = {
            "resolved": str(p),
            "exists": p.exists(),
            "ready": p.is_dir(),
        }

    return {
        "env_file": str(env_path),
        "env_exists": env_path.is_file(),
        "llm": {
            "api_base": config.api_base,
            "model": config.model,
            "has_server_api_key": bool(config.api_key),
            "server_api_key_masked": _mask_secret(config.api_key),
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
            "topk": config.topk,
            "batch_size": config.batch_size,
            "max_workers": config.max_workers,
            "use_llm_verification": config.use_llm_verification,
            "use_llm_location_check": config.use_llm_location_check,
        },
        "verification": {
            "cnas_effective_date_policy": config.cnas_effective_date_policy,
            "default_fallback_policy": config.default_fallback_policy,
            "default_cycle": config.default_cycle,
            "default_temp_range": config.default_temp_range,
            "default_humidity_range": config.default_humidity_range,
            "default_temp_delta": config.default_temp_delta,
            "parameter_enable_branch_adapters": _parse_bool_env("PARAMETER_ENABLE_BRANCH_ADAPTERS", False),
            "parameter_planner_mode": config.parameter_planner_mode,
            "parameter_semantic_auditor_mode": config.parameter_semantic_auditor_mode,
            "task_timeout_seconds": _parse_int_env("VERIFICATION_TASK_TIMEOUT_SECONDS", 900),
            "mineru_parse_timeout_seconds": _parse_int_env("DOC_VERIFICATION_MINERU_PARSE_TIMEOUT_SECONDS", 600),
            "reuse_stale_md_source_match": _parse_bool_env("DOC_VERIFICATION_REUSE_STALE_MD_SOURCE_MATCH", True),
        },
        "paths": {
            "embed_model_path": _display_path(root, config.embed_model_path),
            "cnas_db_dir": _display_path(root, config.cnas_db_dir),
            "temperature_db_dir": _display_path(root, config.temperature_db_dir),
            "general_cycle_db_dir": _display_path(root, config.general_cycle_db_dir),
            "huawei_cycle_db_dir": _display_path(root, config.huawei_cycle_db_dir),
            "address_db_dir": _display_path(root, config.address_db_dir),
            "local_pdf_dir": _display_path(root, config.local_pdf_dir),
            "local_md_dir": _display_path(root, config.local_md_dir),
            "local_json_dir": _display_path(root, config.local_json_dir),
            "final_reports_dir": _display_path(root, config.final_reports_dir),
            "reports_dir": _display_path(root, config.reports_dir),
        },
        "path_status": path_status,
    }


def save_system_settings(config: AppConfig, payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and persist updated sections into ``.env`` and ``os.environ``."""
    updates: dict[str, str] = {}

    llm = payload.get("llm")
    if isinstance(llm, dict):
        if llm.get("api_base") is not None:
            api_base = str(llm["api_base"]).strip()
            if not api_base:
                raise ValueError("LLM 接口地址不能为空。")
            parsed = urlsplit(api_base)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError("LLM 接口地址格式无效，需以 http:// 或 https:// 开头。")
            updates["DEEPSEEK_API_BASE"] = api_base
        if llm.get("model") is not None:
            model = str(llm["model"]).strip()
            if not model:
                raise ValueError("默认模型名称不能为空。")
            updates["DEEPSEEK_MODEL"] = model
        if llm.get("clear_server_api_key"):
            updates["DEEPSEEK_API_KEY"] = ""
        elif llm.get("server_api_key"):
            key = str(llm["server_api_key"]).strip()
            if key:
                updates["DEEPSEEK_API_KEY"] = key
        if llm.get("temperature") is not None:
            temp = float(llm["temperature"])
            if not (0.0 <= temp <= 2.0):
                raise ValueError("温度系数必须在 0.0 到 2.0 之间。")
            updates["DEEPSEEK_TEMPERATURE"] = f"{temp:g}"
        if llm.get("max_tokens") is not None:
            max_tokens = int(llm["max_tokens"])
            if not (128 <= max_tokens <= 32768):
                raise ValueError("最大输出 Token 数必须在 128 到 32768 之间。")
            updates["DEEPSEEK_MAX_TOKENS"] = str(max_tokens)
        if llm.get("topk") is not None:
            topk = int(llm["topk"])
            if not (1 <= topk <= 500):
                raise ValueError("TopK 检索数必须在 1 到 500 之间。")
            updates["TOPK"] = str(topk)
        if llm.get("batch_size") is not None:
            batch_size = int(llm["batch_size"])
            if not (1 <= batch_size <= 50):
                raise ValueError("批次大小必须在 1 到 50 之间。")
            updates["BATCH_SIZE"] = str(batch_size)
        if llm.get("max_workers") is not None:
            max_workers = int(llm["max_workers"])
            if not (1 <= max_workers <= 32):
                raise ValueError("并发工作线程数必须在 1 到 32 之间。")
            updates["MAX_WORKERS"] = str(max_workers)
        if llm.get("use_llm_verification") is not None:
            updates["USE_LLM_VERIFICATION"] = "true" if bool(llm["use_llm_verification"]) else "false"
        if llm.get("use_llm_location_check") is not None:
            updates["USE_LLM_LOCATION_CHECK"] = "true" if bool(llm["use_llm_location_check"]) else "false"

    verification = payload.get("verification")
    if isinstance(verification, dict):
        if verification.get("cnas_effective_date_policy") is not None:
            policy = str(verification["cnas_effective_date_policy"]).strip().lower()
            if policy not in {"strict", "warn_only"}:
                raise ValueError("CNAS 生效日期策略仅支持 strict 或 warn_only。")
            updates["CNAS_EFFECTIVE_DATE_POLICY"] = policy
        if verification.get("default_fallback_policy") is not None:
            fb_policy = str(verification["default_fallback_policy"]).strip().lower()
            if fb_policy not in {"pass", "review"}:
                raise ValueError("默认兜底策略仅支持 pass 或 review。")
            updates["DEFAULT_FALLBACK_POLICY"] = fb_policy
        for field_key, env_key, label in (
            ("default_cycle", "DEFAULT_CYCLE", "默认建议校准周期"),
            ("default_temp_range", "DEFAULT_TEMP_RANGE", "默认温度范围"),
            ("default_humidity_range", "DEFAULT_HUMIDITY_RANGE", "默认湿度范围"),
            ("default_temp_delta", "DEFAULT_TEMP_DELTA", "默认最大温差"),
        ):
            if verification.get(field_key) is not None:
                val = str(verification[field_key]).strip()
                if not val:
                    raise ValueError(f"{label}不能为空。")
                updates[env_key] = val
        if verification.get("parameter_enable_branch_adapters") is not None:
            updates["PARAMETER_ENABLE_BRANCH_ADAPTERS"] = (
                "1" if bool(verification["parameter_enable_branch_adapters"]) else "0"
            )
        for mode_field, env_key, label in (
            ("parameter_planner_mode", "PARAMETER_PLANNER_MODE", "参数规划器模式"),
            ("parameter_semantic_auditor_mode", "PARAMETER_SEMANTIC_AUDITOR_MODE", "语义复核器模式"),
        ):
            if verification.get(mode_field) is not None:
                mode_val = str(verification[mode_field]).strip().lower()
                if mode_val not in {"live", "shadow", "off"}:
                    raise ValueError(f"{label}仅支持 live、shadow 或 off。")
                updates[env_key] = mode_val
        if verification.get("task_timeout_seconds") is not None:
            timeout = int(verification["task_timeout_seconds"])
            if timeout < 0:
                raise ValueError("任务超时时间不能为负数。")
            updates["VERIFICATION_TASK_TIMEOUT_SECONDS"] = str(timeout)
        if verification.get("mineru_parse_timeout_seconds") is not None:
            mineru_timeout = int(verification["mineru_parse_timeout_seconds"])
            if mineru_timeout < 0:
                raise ValueError("MinerU 解析超时时间不能为负数。")
            updates["DOC_VERIFICATION_MINERU_PARSE_TIMEOUT_SECONDS"] = str(mineru_timeout)
        if verification.get("reuse_stale_md_source_match") is not None:
            updates["DOC_VERIFICATION_REUSE_STALE_MD_SOURCE_MATCH"] = (
                "true" if bool(verification["reuse_stale_md_source_match"]) else "false"
            )

    paths = payload.get("paths")
    if isinstance(paths, dict):
        path_mapping = (
            ("embed_model_path", "EMBED_MODEL_PATH", "Embedding 模型目录"),
            ("cnas_db_dir", "CNAS_DB_DIR", "CNAS 向量库目录"),
            ("temperature_db_dir", "TEMPERATURE_DB_DIR", "温度向量库目录"),
            ("general_cycle_db_dir", "GENERAL_CYCLE_DB_DIR", "通用周期向量库目录"),
            ("huawei_cycle_db_dir", "HUAWEI_CYCLE_DB_DIR", "华为周期向量库目录"),
            ("address_db_dir", "ADDRESS_DB_DIR", "校准地点向量库目录"),
            ("local_pdf_dir", "LOCAL_PDF_DIR", "PDF 缓存目录"),
            ("local_md_dir", "LOCAL_MD_DIR", "Markdown 缓存目录"),
            ("local_json_dir", "LOCAL_JSON_DIR", "JSON 缓存目录"),
            ("final_reports_dir", "FINAL_REPORTS_DIR", "最终报告目录"),
            ("reports_dir", "REPORTS_DIR", "分项报告目录"),
        )
        for field_key, env_key, label in path_mapping:
            if paths.get(field_key) is not None:
                val = str(paths[field_key]).strip()
                if not val:
                    raise ValueError(f"{label}不能为空。")
                updates[env_key] = val

    update_dotenv_file(config.root_dir / ".env", updates)
    refreshed = AppConfig.from_env().ensure_directories()
    return read_system_settings(refreshed)


def test_llm_connection(
    config: AppConfig,
    *,
    provider: str = "server",
    model: str = "",
    api_key: str = "",
    api_base: str = "",
    client_factory: Optional[Callable[..., Any]] = None,
) -> dict[str, Any]:
    """Send a minimal chat completion ping to verify endpoint reachability and API key validity."""
    norm_provider = str(provider or "server").strip().lower()
    if norm_provider not in model_settings.PROVIDERS:
        return {
            "ok": False,
            "provider": norm_provider,
            "model": model,
            "api_base": api_base,
            "latency_ms": 0,
            "message": f"不支持的模型提供商: {norm_provider}",
        }

    saved = (
        {}
        if norm_provider == "server"
        else model_settings.saved_profile(config.root_dir, norm_provider)
    )
    effective_key = api_key.strip() or (
        config.api_key if norm_provider == "server" else saved.get("api_key", "")
    )
    effective_model = (
        model.strip()
        or (config.model if norm_provider == "server" else saved.get("model", ""))
        or model_settings.DEFAULT_MODELS.get(norm_provider, "")
    )
    if norm_provider == "server":
        effective_base = api_base.strip() or config.api_base
    elif norm_provider == "deepseek":
        effective_base = "https://api.deepseek.com/v1"
    elif norm_provider == "qwen":
        effective_base = (
            api_base.strip()
            or saved.get("api_base", "")
            or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        )
    elif norm_provider == "zhipu":
        effective_base = "https://open.bigmodel.cn/api/paas/v4"
    else:
        effective_base = "https://api.siliconflow.cn/v1"

    if not effective_key:
        return {
            "ok": False,
            "provider": norm_provider,
            "model": effective_model,
            "api_base": effective_base,
            "latency_ms": 0,
            "message": "未配置 API Key，请先填写或保存密钥后再测试。",
        }
    if not effective_model:
        return {
            "ok": False,
            "provider": norm_provider,
            "model": effective_model,
            "api_base": effective_base,
            "latency_ms": 0,
            "message": "未指定模型名称。",
        }

    started = time.perf_counter()
    try:
        if client_factory is None:
            from openai import OpenAI

            client = OpenAI(api_key=effective_key, base_url=effective_base, timeout=15.0)
        else:
            client = client_factory(api_key=effective_key, base_url=effective_base, timeout=15.0)
        response = client.chat.completions.create(
            model=effective_model,
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=8,
        )
        latency_ms = int((time.perf_counter() - started) * 1000)
        reply = ""
        choices = getattr(response, "choices", None) or []
        if choices:
            message_obj = getattr(choices[0], "message", None)
            reply = str(getattr(message_obj, "content", "") or "").strip()
        return {
            "ok": True,
            "provider": norm_provider,
            "model": effective_model,
            "api_base": effective_base,
            "latency_ms": latency_ms,
            "message": f"连接成功（耗时 {latency_ms} ms）" + (f"，响应: {reply[:40]}" if reply else ""),
        }
    except Exception as exc:
        latency_ms = int((time.perf_counter() - started) * 1000)
        err_text = str(exc)
        for secret in (effective_key, config.api_key):
            if secret:
                err_text = err_text.replace(secret, "[redacted]")
        return {
            "ok": False,
            "provider": norm_provider,
            "model": effective_model,
            "api_base": effective_base,
            "latency_ms": latency_ms,
            "message": f"连接失败: {err_text[:280]}",
        }


def collect_environment_diagnostics(
    config: AppConfig,
    kb_specs: dict[str, dict[str, str]],
) -> dict[str, Any]:
    """Inspect runtime dependencies, GPU/CUDA, MinerU, models, and vector DB readiness."""
    root = config.root_dir
    deps = [
        {"name": pkg, "installed": importlib_util.find_spec(pkg) is not None}
        for pkg in _CORE_PACKAGES
    ]

    torch_info: dict[str, Any] = {
        "installed": False,
        "version": "",
        "cuda_available": False,
        "device_count": 0,
        "device_name": "",
    }
    if importlib_util.find_spec("torch") is not None:
        try:
            import torch

            cuda_ok = bool(torch.cuda.is_available())
            dev_count = int(torch.cuda.device_count()) if cuda_ok else 0
            dev_name = str(torch.cuda.get_device_name(0)) if dev_count > 0 else ""
            torch_info = {
                "installed": True,
                "version": str(getattr(torch, "__version__", "")),
                "cuda_available": cuda_ok,
                "device_count": dev_count,
                "device_name": dev_name,
            }
        except Exception as exc:
            torch_info["error"] = str(exc)[:200]

    mineru_installed = importlib_util.find_spec("mineru") is not None
    mineru_version = ""
    if mineru_installed:
        try:
            mineru_version = importlib_metadata.version("mineru")
        except Exception:
            mineru_version = "installed"

    embed_dir = _resolve_path(root, config.embed_model_path)
    _, key_file = model_settings._paths(root)
    encryption_ready = bool(os.getenv("MODEL_SETTINGS_ENCRYPTION_KEY", "").strip()) or key_file.is_file()
    dist_index = root / "frontend" / "dist" / "index.html"
    install_meta_path = root / ".runtime" / "install_meta.json"
    install_meta: dict[str, Any] = {}
    if install_meta_path.is_file():
        try:
            loaded = json.loads(install_meta_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                install_meta = loaded
        except Exception:
            install_meta = {}

    return {
        "python": {
            "version": platform.python_version(),
            "executable": sys.executable,
            "platform": platform.platform(),
            "recommended_ok": sys.version_info >= (3, 10),
        },
        "torch": torch_info,
        "mineru": {
            "installed": mineru_installed,
            "version": mineru_version,
        },
        "dependencies": deps,
        "embedding_model": {
            "path": str(embed_dir),
            "exists": embed_dir.exists(),
            "ready": _is_embed_model_ready(embed_dir),
        },
        "env_config": {
            "env_file": str(root / ".env"),
            "env_exists": (root / ".env").is_file(),
            "has_server_api_key": bool(config.api_key),
            "encryption_key_ready": encryption_ready,
        },
        "frontend_build": {
            "dist_index": str(dist_index),
            "ready": dist_index.is_file(),
        },
        "install_meta": install_meta,
        "knowledge_bases": describe_catalog(root, kb_specs),
    }
