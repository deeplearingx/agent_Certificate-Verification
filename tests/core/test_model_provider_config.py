import pytest
from fastapi import HTTPException

from api.app import _normalize_overrides


def settings(provider, *, api_key="task-only-secret", model="example-model", api_base=None):
    return _normalize_overrides(
        provider=provider, api_key=api_key, api_base=api_base, model=model,
        temperature=None, max_tokens=None, topk=None,
    )


@pytest.mark.parametrize("provider,base", [
    ("deepseek", "https://api.deepseek.com"),
    ("qwen", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
    ("zhipu", "https://open.bigmodel.cn/api/paas/v4"),
    ("siliconflow", "https://api.siliconflow.cn/v1"),
])
def test_domestic_provider_selects_its_own_endpoint(provider, base):
    overrides = settings(provider)
    assert overrides == {"api_key": "task-only-secret", "api_base": base, "model": "example-model"}


def test_qwen_workspace_address_is_supported():
    base = "https://workspace.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    assert settings("qwen", api_base=base)["api_base"] == base


@pytest.mark.parametrize("provider,api_key,api_base", [
    ("openai", "key", None),
    ("deepseek", "", None),
    ("qwen", "key", "http://example.com/compatible-mode/v1"),
    ("qwen", "key", "https://example.aliyuncs.com/compatible-mode/v1"),
])
def test_unsupported_or_unsafe_provider_settings_are_rejected(provider, api_key, api_base):
    with pytest.raises(HTTPException) as error:
        settings(provider, api_key=api_key, api_base=api_base)
    assert error.value.status_code == 400
