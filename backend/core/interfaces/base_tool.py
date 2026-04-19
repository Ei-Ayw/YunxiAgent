"""
模块: base_tool

功能描述: Agent 技能/工具的抽象基类定义。
遵循此规范的工具可被 ToolRegistry 自动识别。

v2.0 修复: 将 @property @abstractmethod 改为 __init__ 构造器 + 属性存储，
解决 MCPToolProxy 等子类通过 __init__ 赋值时的覆盖冲突问题。
"""
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional


class BaseTool(ABC):
    """
    Agent 工具抽象基类。

    子类有两种实现方式:
    1. 覆盖 name/description/parameters 属性 (推荐用于静态工具)
    2. 通过 __init__ 传参 (推荐用于动态代理工具，如 MCPToolProxy)
    """

    def __init__(
        self,
        name: str = None,
        description: str = None,
        parameters: Dict[str, Any] = None,
    ):
        """
        可选的构造器初始化。
        如果子类通过构造器传入参数，则直接使用；
        否则子类应覆盖对应的属性。
        """
        if name is not None:
            self._name = name
        if description is not None:
            self._description = description
        if parameters is not None:
            self._parameters = parameters

    @property
    def name(self) -> str:
        """工具唯一识别名"""
        return getattr(self, "_name", "unnamed_tool")

    @property
    def description(self) -> str:
        """工具描述，LLM 据此判断是否调用"""
        return getattr(self, "_description", "")

    @property
    def parameters(self) -> Dict[str, Any]:
        """参数 JSON Schema 定义"""
        return getattr(self, "_parameters", {"type": "object", "properties": {}})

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
