"""
模块: zhipu_provider

功能描述: 智谱大模型（GLM 系列）的 LLM 提供商实现。
继承 BaseLLMProvider 抽象基类，封装了智谱 SDK 的流式调用逻辑，
支持 Function Calling (工具调用) 与增量流式解析。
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

    支持文本流式输出与工具调用指令解析。
    """

    def __init__(self, api_key: str, default_model: str = "glm-4.7-flash"):
        """
        初始化智谱 LLM 提供商。
        """
        self.client = ZhipuAI(api_key=api_key)
        self.default_model = default_model
        self.tools: List[Dict[str, Any]] = []
        logger.info(f"智谱 LLM 提供商初始化完成，默认模型: {default_model}")

    def bind_tools(self, tools: List[Dict[str, Any]]) -> None:
        """
        将工具定义列表绑定到提供商。
        """
        self.tools = tools

    async def chat_stream(
        self, messages: List[Dict[str, str]], **kwargs
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        异步流式对话接口。

        不仅产出文本块，还会识别并提取 tool_calls。
        返回格式:
        - {"type": "text", "content": "..."}
        - {"type": "tool_call", "tool_calls": [...]}
        """
        model = kwargs.get("model", self.default_model)
        temperature = kwargs.get("temperature", 0.7)
        max_tokens = kwargs.get("max_tokens", 4096)

        # 准备 API 调用参数
        params = {
            "model": model,
            "messages": messages,
            "stream": True,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        # 如果绑定了工具，则传入 tools 参数
        if self.tools:
            params["tools"] = self.tools
            params["tool_choice"] = "auto"

        try:
            # 智谱 SDK 的 stream 调用是同步阻塞的，需在线程池中执行迭代
            def _get_response():
                return self.client.chat.completions.create(**params)

            response = await asyncio.to_thread(_get_response)

            # 用于累积工具调用的缓冲区 (智谱在流中会逐块返回参数)
            # tool_call_id -> {name, arguments_str}
            tool_calls_buffer = {}

            for chunk in response:
                if not chunk.choices:
                    continue
                
                delta = chunk.choices[0].delta
                
                # 情况 1: 普通文本内容
                if delta.content:
                    yield {"type": "text", "content": delta.content}
                
                # 情况 2: 工具调用 (Function Calling)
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

            # 如果存在工具调用，在流结束前统一产出结果
            if tool_calls_buffer:
                # 将缓冲区转化为最终结构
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
