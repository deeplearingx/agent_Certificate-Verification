import importlib

from api import model_settings


def test_saved_key_survives_new_reads_and_can_be_replaced(tmp_path):
    model_settings.save(tmp_path, "server", "default-model")
    model_settings.save(tmp_path, "deepseek", "deepseek-flash", api_key="first-secret")

    settings_path = tmp_path / ".runtime" / "model_settings.json"
    key_path = tmp_path / ".runtime" / "model_settings.key"
    assert settings_path.is_file() and key_path.is_file()
    assert "first-secret" not in settings_path.read_text(encoding="utf-8")
    assert model_settings.saved_profile(tmp_path, "deepseek")["api_key"] == "first-secret"

    snapshot = model_settings.summary(tmp_path, "default-model", False)
    assert snapshot["selected_provider"] == "deepseek"
    assert snapshot["saved"]["deepseek"]["has_api_key"] is True
    assert "first-secret" not in str(snapshot)

    model_settings.save(tmp_path, "deepseek", "deepseek-v4-pro", api_key="replacement-secret")
    assert model_settings.saved_profile(tmp_path, "deepseek")["api_key"] == "replacement-secret"
    assert "first-secret" not in settings_path.read_text(encoding="utf-8")


def test_editing_model_keeps_saved_key(tmp_path):
    model_settings.save(tmp_path, "qwen", "qwen-plus", api_key="saved-secret")
    model_settings.save(tmp_path, "qwen", "qwen-max", api_base="https://workspace.cn-beijing.maas.aliyuncs.com/compatible-mode/v1")
    profile = model_settings.saved_profile(tmp_path, "qwen")
    assert profile["model"] == "qwen-max"
    assert profile["api_key"] == "saved-secret"
    assert profile["api_base"].endswith("/compatible-mode/v1")


def test_settings_endpoint_returns_saved_status_without_key(tmp_path, monkeypatch):
    service = importlib.import_module("api.app")
    config = service.get_app_config().with_overrides(root_dir=tmp_path)
    monkeypatch.setattr(service, "get_app_config", lambda: config)

    saved = service.save_verification_settings(service.VerificationSettingsUpdate(
        provider="zhipu", model="glm-5.3", api_key="saved-through-endpoint",
    ))
    assert saved.selected_provider == "zhipu"
    assert saved.saved["zhipu"]["has_api_key"] is True
    assert "saved-through-endpoint" not in saved.model_dump_json()
    assert service.verification_settings().selected_provider == "zhipu"
