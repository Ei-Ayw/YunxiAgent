"""
模块: base_tool

功能描述: Agent 技能/工具的抽象基类定义。
遵循此规范的工具可被 ToolRegistry 自动识别。
"""
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional


class BaseTool(ABC):
    """
    Agent 工具抽象基类。

    子类应定义工具的元数据与执行逻辑。
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """工具唯一识别名"""
        pass

    @property
    @abstractmethod
    def description(self) -> str:
        """工具描述，LLM 据此判断是否调用"""
        pass

    @property
    @abstractmethod
    def parameters(self) -> Dict[str, Any]:
        """参数 JSON Schema 定义"""
        pass

    @abstractmethod
    async def execute(self, **kwargs) -> Any:
        """执行工具逻辑"""
        pass

    def to_dict(self) -> Dict[str, Any]:
        """将工具导出为智谱 API 兼容的 tools 格式"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }
