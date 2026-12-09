import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from langchain_app.utils.config import AppConfig


def _prepare_isolated_root(tmp_path: Path, monkeypatch, env_text: str = "") -> Path:
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "config.json").write_text("{}", encoding="utf-8")
    (tmp_path / ".env").write_text(env_text, encoding="utf-8")

    monkeypatch.setenv("PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("EMBED_MODEL_PATH", "./models")
    monkeypatch.setenv("LOCAL_PDF_DIR", "./local_pdf")
    monkeypatch.setenv("LOCAL_MD_DIR", "./local_md")
    monkeypatch.setenv("LOCAL_JSON_DIR", "./local_json")
    monkeypatch.setenv("FINAL_REPORTS_DIR", "./final_reports")
    monkeypatch.setenv("REPORTS_DIR", "./reports")
    monkeypatch.setenv("CNAS_DB_DIR", "./vector_db/cnas_calibration")
    monkeypatch.setenv("TEMPERATURE_DB_DIR", "./vector_db/temperature")
    monkeypatch.setenv("GENERAL_CYCLE_DB_DIR", "./vector_db/general_cycle")
    monkeypatch.setenv("HUAWEI_CYCLE_DB_DIR", "./vector_db/huawei_cycle")
    monkeypatch.setenv("ADDRESS_DB_DIR", "./vector_db/address")
    return tmp_path


def test_get_system_settings_masks_api_key(tmp_path, monkeypatch):
    _prepare_isolated_root(
        tmp_path,
        monkeypatch,
        "# Top comment\nDEEPSEEK_API_KEY=sk-secret-value-987654\nDEEPSEEK_MODEL=deepseek-chat\n",
    )
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-secret-value-987654")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-chat")

    service_api = importlib.import_module("api.app")
    client = TestClient(service_api.app)

    resp = client.get("/api/v1/system-settings")
    assert resp.status_code == 200
    body = resp.json()
    assert "sk-secret-value-987654" not in json.dumps(body, ensure_ascii=False)
    assert body["llm"]["has_server_api_key"] is True
    assert body["llm"]["server_api_key_masked"] == "sk-***7654"
    assert body["path_status"]["embed_model_path"]["ready"] is True


def test_put_system_settings_updates_dotenv_preserves_comments_and_syncs_env(tmp_path, monkeypatch):
    _prepare_isolated_root(
        tmp_path,
        monkeypatch,
        "# Keep this comment\nUNRELATED_FLAG=keep_me\nDEEPSEEK_API_KEY=sk-initial-key-1111\n",
    )
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-initial-key-1111")
    monkeypatch.setenv("CNAS_EFFECTIVE_DATE_POLICY", "strict")
    monkeypatch.setenv("DEFAULT_FALLBACK_POLICY", "review")
    monkeypatch.setenv("TOPK", "50")

    service_api = importlib.import_module("api.app")
    client = TestClient(service_api.app)

    resp = client.put(
        "/api/v1/system-settings",
        json={
            "llm": {
                "model": "deepseek-reasoner",
                "topk": 35,
                "temperature": 0.2,
                "use_llm_verification": False,
            },
            "verification": {
                "cnas_effective_date_policy": "warn_only",
                "default_fallback_policy": "pass",
                "default_temp_range": "18℃～28℃",
                "parameter_enable_branch_adapters": True,
            },
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["llm"]["model"] == "deepseek-reasoner"
    assert body["llm"]["topk"] == 35
    assert body["llm"]["has_server_api_key"] is True
    assert body["verification"]["cnas_effective_date_policy"] == "warn_only"
    assert body["verification"]["default_fallback_policy"] == "pass"
    assert body["verification"]["default_temp_range"] == "18℃～28℃"

    env_text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "# Keep this comment" in env_text
    assert "UNRELATED_FLAG=keep_me" in env_text
    assert "DEEPSEEK_API_KEY=sk-initial-key-1111" in env_text
    assert "DEEPSEEK_MODEL=deepseek-reasoner" in env_text
    assert "CNAS_EFFECTIVE_DATE_POLICY=warn_only" in env_text

    cfg = AppConfig.from_env()
    assert cfg.model == "deepseek-reasoner"
    assert cfg.topk == 35
    assert cfg.cnas_effective_date_policy == "warn_only"
    assert cfg.default_fallback_policy == "pass"
    assert cfg.default_temp_range == "18℃～28℃"


def test_put_system_settings_rejects_invalid_values(tmp_path, monkeypatch):
    _prepare_isolated_root(tmp_path, monkeypatch)
    service_api = importlib.import_module("api.app")
    client = TestClient(service_api.app)

    bad_policy = client.put(
        "/api/v1/system-settings",
        json={"verification": {"cnas_effective_date_policy": "invalid"}},
    )
    assert bad_policy.status_code == 400

    bad_temp = client.put(
        "/api/v1/system-settings",
        json={"llm": {"temperature": 5.0}},
    )
    assert bad_temp.status_code == 400


def test_llm_connection_test_redacts_api_key_on_error(tmp_path, monkeypatch):
    from api import system_settings

    _prepare_isolated_root(tmp_path, monkeypatch)
    cfg = AppConfig.from_env()

    def ok_factory(**_kwargs):
        return SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **_kw: SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="pong"))]
                    )
                )
            )
        )

    ok_res = system_settings.test_llm_connection(
        cfg,
        provider="server",
        model="deepseek-chat",
        api_key="sk-live-secret-12345",
        api_base="https://api.deepseek.com/v1",
        client_factory=ok_factory,
    )
    assert ok_res["ok"] is True
    assert "pong" in ok_res["message"]

    def fail_factory(**_kwargs):
        def _boom(**_kw):
            raise RuntimeError("Unauthorized with token sk-live-secret-12345")

        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_boom)))

    fail_res = system_settings.test_llm_connection(
        cfg,
        provider="server",
        model="deepseek-chat",
        api_key="sk-live-secret-12345",
        api_base="https://api.deepseek.com/v1",
        client_factory=fail_factory,
    )
    assert fail_res["ok"] is False
    assert "sk-live-secret-12345" not in fail_res["message"]
    assert "[redacted]" in fail_res["message"]


def test_diagnostics_and_optional_spa_serving(tmp_path, monkeypatch):
    _prepare_isolated_root(tmp_path, monkeypatch)
    (tmp_path / "frontend" / "dist").mkdir(parents=True)
    (tmp_path / "frontend" / "dist" / "index.html").write_text("<html>spa-ok</html>", encoding="utf-8")

    service_api = importlib.import_module("api.app")
    client = TestClient(service_api.app)

    diag_resp = client.get("/api/v1/system-settings/diagnostics")
    assert diag_resp.status_code == 200
    diag = diag_resp.json()
    assert "python" in diag
    assert "torch" in diag
    assert "mineru" in diag
    assert len(diag["knowledge_bases"]) == 5
    assert diag["frontend_build"]["ready"] is True

    # Default mode keeps GET / as JSON health
    assert client.get("/").json()["status"] == "ok"

    # Opt-in SPA mode serves dist/index.html on / and /workbench/settings while /api/v1/health stays JSON
    (tmp_path / "frontend" / "dist" / "assets").mkdir(parents=True)
    (tmp_path / "frontend" / "dist" / "assets" / "pdf.worker.min-test.mjs").write_text(
        "export default {};",
        encoding="utf-8",
    )
    monkeypatch.setenv("DOC_VERIFICATION_SERVE_FRONTEND", "1")
    assert "spa-ok" in client.get("/").text
    assert "spa-ok" in client.get("/workbench/settings").text
    mjs_resp = client.get("/assets/pdf.worker.min-test.mjs")
    assert mjs_resp.status_code == 200
    assert "javascript" in mjs_resp.headers["content-type"].lower()
    assert client.get("/api/v1/health").json()["status"] == "ok"
    assert client.get("/api/v1/nonexistent").status_code == 404


def test_check_env_script_json_output(monkeypatch):
    from scripts import check_env

    diag, exit_code = check_env.run_check()
    assert isinstance(diag, dict)
    assert exit_code in {0, 1}
    assert len(diag["knowledge_bases"]) == 5


def test_init_env_creates_dotenv_and_preserves_existing_settings(tmp_path):
    import os
    from cryptography.fernet import Fernet
    from scripts.init_env import ensure_env_initialized

    tracked_keys = (
        "MODEL_SETTINGS_ENCRYPTION_KEY",
        "CNAS_EFFECTIVE_DATE_POLICY",
        "DEFAULT_FALLBACK_POLICY",
        "EMBED_MODEL_PATH",
        "PARAMETER_ENABLE_BRANCH_ADAPTERS",
        "MINERU_MODEL_SOURCE",
    )
    saved_env = {k: os.environ.get(k) for k in tracked_keys}
    for k in tracked_keys:
        os.environ.pop(k, None)

    try:
        (tmp_path / ".env.example").write_text(
            "DEEPSEEK_API_KEY=\nMODEL_SETTINGS_ENCRYPTION_KEY=\nEMBED_MODEL_PATH=./models\n"
            "CNAS_EFFECTIVE_DATE_POLICY=strict\nDEFAULT_FALLBACK_POLICY=review\n",
            encoding="utf-8",
        )
        (tmp_path / "models").mkdir()
        (tmp_path / "models" / "config.json").write_text("{}", encoding="utf-8")

        first = ensure_env_initialized(tmp_path)
        assert first["env_created"] is True
        assert first["embed_model_path"] == "./models"
        env_text = (tmp_path / ".env").read_text(encoding="utf-8")
        assert "CNAS_EFFECTIVE_DATE_POLICY=warn_only" in env_text
        assert "DEFAULT_FALLBACK_POLICY=pass" in env_text

        key_line = [ln for ln in env_text.splitlines() if ln.startswith("MODEL_SETTINGS_ENCRYPTION_KEY=")][0]
        key = key_line.split("=", 1)[1].strip()
        assert len(Fernet(key.encode("ascii")).encrypt(b"ok")) > 0

        (tmp_path / ".env").write_text(
            env_text.replace("DEEPSEEK_API_KEY=", "DEEPSEEK_API_KEY=sk-user-custom")
            .replace("CNAS_EFFECTIVE_DATE_POLICY=warn_only", "CNAS_EFFECTIVE_DATE_POLICY=strict"),
            encoding="utf-8",
        )
        second = ensure_env_initialized(tmp_path)
        assert second["env_created"] is False
        assert second["updated_keys"] == []
        preserved = (tmp_path / ".env").read_text(encoding="utf-8")
        assert "DEEPSEEK_API_KEY=sk-user-custom" in preserved
        assert "CNAS_EFFECTIVE_DATE_POLICY=strict" in preserved
        assert f"MODEL_SETTINGS_ENCRYPTION_KEY={key}" in preserved
    finally:
        for k, prev in saved_env.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
