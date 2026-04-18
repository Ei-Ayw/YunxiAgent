"""
模块: base_llm

功能描述: 大型语言模型提供商的抽象基类定义。
所有 LLM 接入实现（智谱、OpenAI、Claude 等）均须继承此基类，
以保证业务层可通过统一接口进行多态调用。
"""
from abc import ABC, abstractmethod
from typing import AsyncGenerator, Dict, List, Any


class BaseLLMProvider(ABC):
    """
    LLM 提供商抽象基类。

    子类必须实现:
    - chat_stream: 流式对话生成
    - bind_tools: 工具绑定（用于 Function Calling / Tool Calling）
    """

    @abstractmethod
    async def chat_stream(
        self, messages: List[Dict[str, str]], **kwargs
    ) -> AsyncGenerator[str, None]:
        """
        流式对话接口。

        :param messages: 标准化格式的会话历史，如 [{'role': 'user', 'content': 'hello'}, ...]
        :param kwargs: 其他模型参数（如 max_tokens, temperature 等）
        :return: 异步生成器，逐块产出文本内容（chunk）
        """
        pass

    @abstractmethod
    def bind_tools(self, tools: List[Any]) -> None:
        """
        绑定供模型决策使用的工具列表（Tool Calling）。

        :param tools: 工具对象列表，每个工具应实现 BaseTool 接口
        """
        pass
