"""
模块: base_llm

功能描述: 大型语言模型提供商的抽象基类定义。
所有 LLM 接入实现（智谱、OpenAI、Claude 等）均须继承此基类，
以保证业务层可通过统一接口进行多态调用。
"""
from abc import ABC, abstractmethod
from typing import AsyncGenerator, Dict, List, Any, Optional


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
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        流式对话接口。

        :param messages: 标准化格式的会话历史
        :param kwargs: 包含模型参数 (model, temperature) 及工具定义 (tools)
        :return: 异步生成器，产出文本或工具调用指令
        """
        pass

    async def complete(self, messages: List[Dict[str, str]], **kwargs) -> Dict[str, Any]:
        """非流式对话接口，默认由子类按需实现。"""
        raise NotImplementedError("当前 LLM 提供商未实现 complete 接口")

    def bind_tools(self, tools: List[Any]) -> None:
        """
        [可选/不推荐] 绑定工具定义。
        推荐在 chat_stream 的 kwargs 中直接传入 tools 参数以实现无状态化。
        """
        pass
