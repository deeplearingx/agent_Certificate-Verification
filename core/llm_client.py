#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LLM 客户端模块 - LangChain重构版

统一的 LLM 调用入口，支持文本、消息列表和结构化输出
"""

from typing import Optional, List, Any, Type
from pydantic import BaseModel
from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage, SystemMessage, BaseMessage
from langchain_core.output_parsers import StrOutputParser, PydanticOutputParser


class LLMClient:
    """LangChain LLM 客户端 - 统一接口"""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        temperature: float = 0.0,
        max_tokens: int = 2048,
        config: Optional[Any] = None
    ):
        """
        初始化 LLM 客户端

        Args:
            api_key: API 密钥（可选，如果提供 config 则优先使用）
            base_url: API 基础 URL（可选）
            model: 模型名称（可选）
            temperature: 温度参数
            max_tokens: 最大 Token 数
            config: AppConfig 配置对象（可选）
        """
        # 如果提供了 config，优先使用配置
        if config is not None:
            api_key = config.api_key
            base_url = config.api_base
            model = config.model
            temperature = config.temperature
            max_tokens = config.max_tokens

        # 默认值
        api_key = api_key or ""
        base_url = base_url or "https://api.deepseek.com/v1"
        model = model or "deepseek-chat"

        self.llm = ChatOpenAI(
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            openai_api_key=api_key,
            openai_api_base=base_url
        )

    def invoke_text(self, user_prompt: str, system_prompt: Optional[str] = None) -> str:
        """
        生成简单文本响应 - 统一接口

        Args:
            user_prompt: 用户提示词
            system_prompt: 系统提示词（可选）

        Returns:
            str: 生成的文本响应
        """
        messages: List[BaseMessage] = []
        if system_prompt:
            messages.append(SystemMessage(content=system_prompt))
        messages.append(HumanMessage(content=user_prompt))

        return self.invoke_messages(messages)

    def invoke_messages(self, messages: List[BaseMessage]) -> str:
        """
        调用 LLM 并返回文本响应

        Args:
            messages: LangChain 消息列表

        Returns:
            str: 生成的文本响应
        """
        chain = self.llm | StrOutputParser()
        try:
            return chain.invoke(messages)
        except Exception as e:
            return f"Error generating response: {str(e)}"

    async def ainvoke_messages(self, messages: List[BaseMessage]) -> str:
        """
        异步调用 LLM 并返回文本响应

        Args:
            messages: LangChain 消息列表

        Returns:
            str: 生成的文本响应
        """
        chain = self.llm | StrOutputParser()
        try:
            return await chain.ainvoke(messages)
        except Exception as e:
            return f"Error generating response: {str(e)}"

    def invoke_structured(
        self,
        user_prompt: str,
        output_model: Type[BaseModel],
        system_prompt: Optional[str] = None
    ) -> Optional[BaseModel]:
        """
        生成结构化输出（Pydantic 模型）

        Args:
            user_prompt: 用户提示词
            output_model: 期望的输出模型类型
            system_prompt: 系统提示词（可选）

        Returns:
            Optional[BaseModel]: 结构化输出，失败返回 None
        """
        messages: List[BaseMessage] = []
        if system_prompt:
            messages.append(SystemMessage(content=system_prompt))
        messages.append(HumanMessage(content=user_prompt))

        try:
            model_with_structure = self.llm.with_structured_output(output_model)
            return model_with_structure.invoke(messages)
        except Exception as e:
            print(f"Error generating structured response: {e}")
            return None

    # 兼容性方法 - 保持向后兼容
    def generate_response(self, prompt: str, system_prompt: str = "") -> str:
        """生成简单文本响应（旧方法名，保持兼容）"""
        return self.invoke_text(prompt, system_prompt)

    async def agenerate_response(self, prompt: str, system_prompt: str = "") -> str:
        """异步生成文本响应（旧方法名，保持兼容）"""
        messages: List[BaseMessage] = []
        if system_prompt:
            messages.append(SystemMessage(content=system_prompt))
        messages.append(HumanMessage(content=prompt))
        return await self.ainvoke_messages(messages)

    def get_model_info(self) -> dict:
        """获取模型信息"""
        return {
            "model": self.llm.model_name,
            "temperature": self.llm.temperature,
            "max_tokens": self.llm.max_tokens
        }


def create_llm_client(config) -> LLMClient:
    """
    根据配置创建 LLM 客户端

    Args:
        config: AppConfig 配置对象

    Returns:
        LLMClient: LLM 客户端实例
    """
    return LLMClient(config=config)

