#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LLM client wrapper for the LangChain-based app.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Iterator, List, Optional, Type

from pydantic import BaseModel


_PROXY_ENV_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)


class LLMInvocationError(RuntimeError):
    """Raised when the wrapped LLM call fails."""


@contextmanager
def _temporarily_disable_proxy_environment() -> Iterator[None]:
    """Temporarily remove proxy variables while constructing the client."""
    original = {key: os.environ[key] for key in _PROXY_ENV_KEYS if key in os.environ}
    for key in _PROXY_ENV_KEYS:
        os.environ.pop(key, None)
    try:
        yield
    finally:
        for key in _PROXY_ENV_KEYS:
            os.environ.pop(key, None)
        os.environ.update(original)


class LLMClient:
    """Unified LLM client wrapper."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        temperature: float = 0.0,
        max_tokens: int = 2048,
        config: Optional[Any] = None,
    ):
        if config is not None:
            api_key = config.api_key
            base_url = config.api_base
            model = config.model
            temperature = config.temperature
            max_tokens = config.max_tokens

        api_key = api_key or ""
        base_url = base_url or "https://api.deepseek.com/v1"
        model = model or "deepseek-chat"

        try:
            from langchain_openai import ChatOpenAI
        except ModuleNotFoundError as exc:
            raise ModuleNotFoundError(
                "langchain_openai is required to instantiate LLMClient"
            ) from exc

        client_kwargs = {
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "openai_api_key": api_key,
            "openai_api_base": base_url,
            "openai_proxy": "",
        }
        with _temporarily_disable_proxy_environment():
            try:
                self.llm = ChatOpenAI(**client_kwargs)
            except TypeError:
                client_kwargs.pop("openai_proxy", None)
                self.llm = ChatOpenAI(**client_kwargs)

    def invoke_text(self, user_prompt: str, system_prompt: Optional[str] = None) -> str:
        from langchain_core.messages import HumanMessage, SystemMessage

        messages: List[Any] = []
        if system_prompt:
            messages.append(SystemMessage(content=system_prompt))
        messages.append(HumanMessage(content=user_prompt))
        return self.invoke_messages(messages)

    def invoke_messages(self, messages: List[Any]) -> str:
        from langchain_core.output_parsers import StrOutputParser

        chain = self.llm | StrOutputParser()
        try:
            return chain.invoke(messages)
        except Exception as exc:
            raise LLMInvocationError(f"Error generating response: {exc}") from exc

    async def ainvoke_messages(self, messages: List[Any]) -> str:
        from langchain_core.output_parsers import StrOutputParser

        chain = self.llm | StrOutputParser()
        try:
            return await chain.ainvoke(messages)
        except Exception as exc:
            raise LLMInvocationError(f"Error generating response: {exc}") from exc

    def invoke_structured(
        self,
        user_prompt: str,
        output_model: Type[BaseModel],
        system_prompt: Optional[str] = None,
    ) -> BaseModel:
        from langchain_core.messages import HumanMessage, SystemMessage

        messages: List[Any] = []
        if system_prompt:
            messages.append(SystemMessage(content=system_prompt))
        messages.append(HumanMessage(content=user_prompt))

        try:
            model_with_structure = self.llm.with_structured_output(output_model)
            return model_with_structure.invoke(messages)
        except Exception as exc:
            raise LLMInvocationError(f"Error generating structured response: {exc}") from exc

    def generate_response(self, prompt: str, system_prompt: str = "") -> str:
        return self.invoke_text(prompt, system_prompt)

    async def agenerate_response(self, prompt: str, system_prompt: str = "") -> str:
        from langchain_core.messages import HumanMessage, SystemMessage

        messages: List[Any] = []
        if system_prompt:
            messages.append(SystemMessage(content=system_prompt))
        messages.append(HumanMessage(content=prompt))
        return await self.ainvoke_messages(messages)

    def get_model_info(self) -> dict:
        return {
            "model": getattr(self.llm, "model_name", ""),
            "temperature": getattr(self.llm, "temperature", 0.0),
            "max_tokens": getattr(self.llm, "max_tokens", 0),
        }


def create_llm_client(config) -> LLMClient:
    return LLMClient(config=config)
