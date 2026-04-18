"""
模块: base_tool

功能描述: Agent 技能/工具的抽象基类定义。
遵循此规范的工具可被 AgentOrchestrator 自动识别，
并通过 LLM 的 Function Calling 机制进行智能调度。
"""
from abc import ABC, abstractmethod
from typing import Dict, Any


class BaseTool(ABC):
    """
    Agent 工具抽象基类。

    子类必须实现以下属性和方法:
    - name: 工具名称（供模型识别）
    - description: 功能描述（模型据此判断是否调用）
    - parameters: 参数 JSON Schema（定义入参结构）
    - execute: 实际执行逻辑
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """工具的唯一标识名称，供 LLM 识别和调用"""
        pass

    @property
    @abstractmethod
    def description(self) -> str:
        """工具的功能描述，LLM 根据此描述决定是否选用该工具"""
        pass

    @property
    @abstractmethod
    def parameters(self) -> Dict[str, Any]:
        """工具的输入参数定义，遵循 JSON Schema 标准格式"""
        pass

    @abstractmethod
    async def execute(self, **kwargs) -> Any:
        """
        执行工具的核心业务逻辑。

        :param kwargs: 由 LLM 解析出的参数键值对
        :return: 工具执行结果
        """
        pass
