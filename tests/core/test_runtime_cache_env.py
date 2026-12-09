from __future__ import annotations

import os
import sys
import types
import json
from pathlib import Path

from langchain_app.services.parsing import pdf_to_md_first_step
from langchain_app.utils import AppConfig


def _build_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        root_dir=tmp_path,
        api_key="test-key",
        api_base="https://api.example.com",
        model="deepseek-chat",
        temperature=0.1,
        max_tokens=1024,
        topk=12,
        batch_size=4,
        max_workers=2,
        embed_model_path=str(tmp_path / "models"),
        cnas_db_dir=str(tmp_path / "vector_db" / "cnas_calibration"),
        temperature_db_dir=str(tmp_path / "vector_db" / "temperature"),
        general_cycle_db_dir=str(tmp_path / "vector_db" / "general_cycle"),
        huawei_cycle_db_dir=str(tmp_path / "vector_db" / "huawei_cycle"),
        address_db_dir=str(tmp_path / "vector_db" / "address"),
        cnas_collection="calibration_data",
        address_collection="calibration_address",
        default_cycle="12个月",
        use_llm_verification=True,
        use_llm_location_check=True,
        must_match_threshold=0.45,
        optional_match_threshold=0.4,
        llm_temperature=0.0,
        llm_max_tokens=256,
        local_pdf_dir=tmp_path / "local_pdf",
        local_md_dir=tmp_path / "local_md",
        local_json_dir=tmp_path / "local_json",
        final_reports_dir=tmp_path / "final_reports",
        reports_dir=tmp_path / "reports",
    )


def test_apply_default_windows_ai_cache_env_sets_expected_dirs(tmp_path, monkeypatch):
    from langchain_app.utils import runtime_cache

    root = tmp_path / "ai_cache"
    monkeypatch.setattr(runtime_cache.sys, "platform", "win32")
    monkeypatch.setenv("AI_CACHE_ROOT", str(root))

    for env_name in (
        "HF_HOME",
        "HF_HUB_CACHE",
        "HUGGINGFACE_HUB_CACHE",
        "MODELSCOPE_CACHE",
        "MODELSCOPE_HOME",
        "TORCH_HOME",
        "PIP_CACHE_DIR",
        "CONDA_PKGS_DIRS",
        "TMP",
        "TEMP",
        "DOC_VERIFICATION_MINERU_TMP_DIR",
        "KMP_DUPLICATE_LIB_OK",
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "TORCH_COMPILE_DISABLE",
    ):
        monkeypatch.delenv(env_name, raising=False)

    applied_root = runtime_cache.apply_default_windows_ai_cache_env()

    assert applied_root == root
    assert os.environ["HF_HOME"] == str(root / "hf")
    assert os.environ["MODELSCOPE_CACHE"] == str(root / "modelscope")
    assert os.environ["TORCH_HOME"] == str(root / "torch")
    assert os.environ["TMP"] == str(root / "temp")
    assert os.environ["DOC_VERIFICATION_MINERU_TMP_DIR"] == str(root / "mineru_output")
    assert os.environ["KMP_DUPLICATE_LIB_OK"] == "TRUE"
    assert os.environ["OMP_NUM_THREADS"] == "1"
    assert os.environ["MKL_NUM_THREADS"] == "1"
    assert os.environ["TORCH_COMPILE_DISABLE"] == "1"
    assert "TRANSFORMERS_CACHE" not in os.environ
    assert (root / "hf").is_dir()
    assert (root / "modelscope").is_dir()
    assert (root / "torch").is_dir()
    assert (root / "temp").is_dir()
    assert (root / "mineru_output").is_dir()


def test_apply_default_windows_ai_cache_env_prefers_complete_local_mineru_vlm(tmp_path, monkeypatch):
    from langchain_app.utils import runtime_cache

    root = tmp_path / "ai_cache"
    model_dir = root / "modelscope" / "models" / "OpenDataLab" / "MinerU2___5-2509-1___2B"
    model_dir.mkdir(parents=True)
    (model_dir / "model.safetensors").write_bytes(b"weights")
    (model_dir / "config.json").write_text("{}", encoding="utf-8")
    pipeline_dir = root / "modelscope" / "models" / "OpenDataLab" / "PDF-Extract-Kit-1___0"
    (pipeline_dir / "models" / "OCR" / "paddleocr_torch").mkdir(parents=True)

    monkeypatch.setattr(runtime_cache.sys, "platform", "win32")
    monkeypatch.setenv("AI_CACHE_ROOT", str(root))
    monkeypatch.delenv("MINERU_MODEL_SOURCE", raising=False)
    monkeypatch.delenv("MINERU_TOOLS_CONFIG_JSON", raising=False)

    runtime_cache.apply_default_windows_ai_cache_env()

    config_path = root / "mineru.local.json"
    config_payload = json.loads(config_path.read_text(encoding="utf-8"))
    assert os.environ["MINERU_MODEL_SOURCE"] == "local"
    assert os.environ["MINERU_TOOLS_CONFIG_JSON"] == str(config_path)
    assert config_payload["models-dir"]["vlm"] == str(model_dir)
    assert config_payload["models-dir"]["pipeline"] == str(pipeline_dir)


def test_pdf_to_md_first_step_uses_windows_ai_cache_mineru_tmp_dir(tmp_path, monkeypatch):
    from langchain_app.utils import runtime_cache

    config = _build_config(tmp_path)
    config.local_md_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")

    root = tmp_path / "ai_cache"
    seen: dict[str, str] = {}

    def fake_parse_doc_md_only(*, path_list, output_dir, lang, backend, method, **kwargs):
        seen["output_dir"] = output_dir
        md_path = Path(output_dir) / "sample.md"
        md_path.write_text("# parsed", encoding="utf-8")

    monkeypatch.setattr(runtime_cache.sys, "platform", "win32")
    monkeypatch.setenv("AI_CACHE_ROOT", str(root))
    monkeypatch.delenv("DOC_VERIFICATION_MINERU_TMP_DIR", raising=False)
    fake_module = types.SimpleNamespace(parse_doc_md_only=fake_parse_doc_md_only)
    monkeypatch.setitem(sys.modules, "pdf_md", fake_module)

    md_path = pdf_to_md_first_step(pdf_path, config)

    assert md_path == config.local_md_dir / "sample.md"
    assert Path(seen["output_dir"]).parent == root / "mineru_output"


def test_resolve_mineru_backend_uses_effective_windows_backend(monkeypatch):
    from langchain_app.utils import runtime_cache

    monkeypatch.setattr(runtime_cache.sys, "platform", "win32")
    monkeypatch.delenv("MINERU_WINDOWS_HYBRID_BACKEND", raising=False)
    assert runtime_cache.resolve_mineru_backend("hybrid-auto-engine") == "hybrid-transformers"

    monkeypatch.setenv("MINERU_WINDOWS_HYBRID_BACKEND", "hybrid-auto-engine")
    assert runtime_cache.resolve_mineru_backend("hybrid-auto-engine") == "hybrid-auto-engine"

    monkeypatch.setattr(runtime_cache.sys, "platform", "linux")
    assert runtime_cache.resolve_mineru_backend("hybrid-auto-engine") == "hybrid-auto-engine"


def test_apply_default_windows_ai_cache_env_falls_back_when_default_drive_missing(tmp_path, monkeypatch):
    from langchain_app.utils import runtime_cache

    missing_root = Path(r"Z:\__nonexistent_docverify_drive__\ai_cache")
    fallback_root = tmp_path / "proj_runtime_ai_cache"

    monkeypatch.setattr(runtime_cache.sys, "platform", "win32")
    monkeypatch.delenv("AI_CACHE_ROOT", raising=False)
    monkeypatch.setattr(runtime_cache, "DEFAULT_WINDOWS_AI_CACHE_ROOT", missing_root)
    monkeypatch.setattr(runtime_cache, "_project_fallback_ai_cache_root", lambda: fallback_root)
    for env_name in ("HF_HOME", "MODELSCOPE_CACHE", "DOC_VERIFICATION_MINERU_TMP_DIR"):
        monkeypatch.delenv(env_name, raising=False)

    applied = runtime_cache.apply_default_windows_ai_cache_env()
    assert applied == fallback_root
    assert os.environ["HF_HOME"] == str(fallback_root / "hf")
    assert (fallback_root / "mineru_output").is_dir()
