"""
模块: zhipu_provider

功能描述: 智谱大模型（GLM 系列）的 LLM 提供商实现。
无状态化重构：推荐直接在 chat_stream 中通过 kwargs 传递 tools。
"""
import asyncio
import json
from typing import AsyncGenerator, Dict, List, Any, Optional

from zhipuai import ZhipuAI
from backend.core.interfaces.base_llm import BaseLLMProvider
from backend.core.logger import logger


class ZhipuLLMProvider(BaseLLMProvider):
    """
    智谱大模型的具体实现类。
    """

    def __init__(self, api_key: str, default_model: str = "glm-4.7-flash"):
        """
        初始化智谱 LLM 提供商。
        """
        self.client = ZhipuAI(api_key=api_key)
        self.default_model = default_model
        self._legacy_tools: List[Dict[str, Any]] = []
        logger.info(f"智谱 LLM 提供商初始化完成，默认模型: {default_model}")

    def bind_tools(self, tools: List[Dict[str, Any]]) -> None:
        """
        [不推荐] 绑定工具。仅为兼容旧版。
        """
        self._legacy_tools = tools

    async def chat_stream(
        self, messages: List[Dict[str, str]], **kwargs
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        异步流式对话接口 (无状态化支持)。
        """
        model = kwargs.get("model", self.default_model)
        temperature = kwargs.get("temperature", 0.7)
        max_tokens = kwargs.get("max_tokens", 4096)
        
        # 优先使用 kwargs 中的 tools，实现无状态化
        tools = kwargs.get("tools") or self._legacy_tools
        tool_choice = kwargs.get("tool_choice", "auto") if tools else None

        # 准备 API 调用参数
        params = {
            "model": model,
            "messages": messages,
            "stream": True,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        if tools:
            params["tools"] = tools
            params["tool_choice"] = tool_choice

        try:
            def _get_response():
                return self.client.chat.completions.create(**params)

            response = await asyncio.to_thread(_get_response)

            tool_calls_buffer = {}

            for chunk in response:
                if not chunk.choices:
                    continue
                
                delta = chunk.choices[0].delta
                
                # 情况 1: 普通文本内容
                if delta.content:
                    yield {"type": "text", "content": delta.content}
                
                # 情况 2: 工具调用
                if hasattr(delta, "tool_calls") and delta.tool_calls:
                    for tc in delta.tool_calls:
                        idx = tc.index
                        if idx not in tool_calls_buffer:
                            tool_calls_buffer[idx] = {
                                "id": tc.id,
                                "name": tc.function.name,
                                "arguments": ""
                            }
                        if tc.function.arguments:
                            tool_calls_buffer[idx]["arguments"] += tc.function.arguments

            if tool_calls_buffer:
                final_tool_calls = []
                for idx in sorted(tool_calls_buffer.keys()):
                    final_tool_calls.append({
                        "id": tool_calls_buffer[idx]["id"],
                        "type": "function",
                        "function": {
                            "name": tool_calls_buffer[idx]["name"],
                            "arguments": tool_calls_buffer[idx]["arguments"]
                        }
                    })
                yield {"type": "tool_call", "tool_calls": final_tool_calls}

        except Exception as e:
            logger.error(f"智谱 API 调用异常: {str(e)}")
            yield {"type": "error", "content": str(e)}
