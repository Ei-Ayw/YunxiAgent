"""
模块: zhipu_provider

功能描述: 智谱大模型（GLM 系列）的 LLM 提供商实现。
继承 BaseLLMProvider 抽象基类，封装了智谱 SDK 的流式调用逻辑，
并通过 asyncio.to_thread 避免同步 SDK 阻塞异步事件循环。
"""
import asyncio
from typing import AsyncGenerator, Dict, List, Any

from zhipuai import ZhipuAI
from backend.core.interfaces.base_llm import BaseLLMProvider
from backend.core.logger import logger


class ZhipuLLMProvider(BaseLLMProvider):
    """
    智谱大模型的具体实现类。

    通过智谱官方 Python SDK 与 GLM 系列模型进行交互，
    将同步的流式响应转换为异步生成器供上层消费。
    """

    def __init__(self, api_key: str, default_model: str = "glm-4.7-flash"):
        """
        初始化智谱 LLM 提供商。

        :param api_key: 智谱开放平台的 API 密钥
        :param default_model: 默认使用的模型标识
        """
        self.client = ZhipuAI(api_key=api_key)
        self.default_model = default_model
        self.tools: List[Any] = []
        logger.info(f"智谱 LLM 提供商初始化完成，默认模型: {default_model}")

    def bind_tools(self, tools: List[Any]) -> None:
        """绑定工具列表，供后续 Tool Calling 使用"""
        self.tools = tools
        logger.info(f"已绑定 {len(tools)} 个工具")

    def _sync_stream(self, messages: List[Dict[str, str]], **kwargs):
        """
        同步流式调用智谱 API（内部方法）。

        智谱 SDK 的 stream=True 返回的是同步迭代器，
        此方法将其收集为列表，供异步包装器使用。

        :param messages: 会话消息列表
        :return: 文本块列表
        """
        model = kwargs.get("model", self.default_model)
        temperature = kwargs.get("temperature", 0.7)
        max_tokens = kwargs.get("max_tokens", 4096)

        response = self.client.chat.completions.create(
            model=model,
            messages=messages,
            stream=True,
            temperature=temperature,
            max_tokens=max_tokens,
        )

        chunks = []
        for chunk in response:
            if chunk.choices and chunk.choices[0].delta:
                content = chunk.choices[0].delta.content
                if content:
                    chunks.append(content)
        return chunks

    async def chat_stream(
        self, messages: List[Dict[str, str]], **kwargs
    ) -> AsyncGenerator[str, None]:
        """
        异步流式对话接口。

        通过 asyncio.to_thread 将同步的智谱 SDK 调用放入线程池执行，
        避免阻塞 FastAPI 的异步事件循环。

        :param messages: 标准化的会话历史列表
        :param kwargs: 模型参数（model, temperature, max_tokens 等）
        :return: 异步生成器，逐块产出文本
        """
        try:
            # 将同步阻塞调用放入线程池，避免阻塞事件循环
            chunks = await asyncio.to_thread(self._sync_stream, messages, **kwargs)
            for chunk in chunks:
                yield chunk
        except Exception as e:
            logger.error(f"智谱 API 调用异常: {str(e)}")
            raise Exception(f"智谱 API 调用异常: {str(e)}")
