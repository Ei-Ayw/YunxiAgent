"""
模块: tool_manager

功能描述: 工具注册与自动发现引擎。
灵感源自 Hermes Agent，支持通过目录扫描自动加载技能文件，
并提供统一的工具调用接口与 Schema 生成。
"""
import os
import importlib
import pkgutil
from typing import Dict, List, Any, Type
from backend.core.interfaces.base_tool import BaseTool
from backend.core.logger import logger


class ToolRegistry:
    """
    工具注册中心 (单例)。
    负责管理所有已加载的工具实例。
    """

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(ToolRegistry, cls).__new__(cls)
            cls._instance._tools = {}
            cls._instance._schemas_cache = None
            cls._instance._schemas_cache_ts = 0.0
        return cls._instance

    _SCHEMAS_TTL = 2.0  # P2-BBB1: schema 缓存 TTL(秒)

    def register(self, tool: BaseTool):
        """注册一个工具实例"""
        if tool.name in self._tools:
            logger.warning(f"工具名称冲突，已覆盖: {tool.name}")
        self._tools[tool.name] = tool
        # P2-BBB1: 失效 schema 缓存(register/unregister 后下次 get_schemas 重建)
        self._schemas_cache = None
        logger.info(f"已加载技能: {tool.name} [{tool.description[:20]}...]")

    def unregister(self, name: str) -> bool:
        """P2-BBB1 配合: 反注册一个工具。reload 流程先 stop_all 再重新 init。"""
        removed = self._tools.pop(name, None)
        if removed is not None:
            self._schemas_cache = None
            logger.info(f"已卸载工具: {name}")
            return True
        return False

    def get_tool(self, name: str) -> BaseTool:
        """根据名称获取工具实例"""
        return self._tools.get(name)

    def get_all_tools(self) -> List[BaseTool]:
        """获取所有已注册的工具"""
        return list(self._tools.values())

    def get_schemas(self) -> List[Dict[str, Any]]:
        """
        P2-BBB1: 加 2s TTL 缓存,长会话/多并发下避免每个 ReAct turn 重建。
        工具集稳定 99% 时间,缓存命中率 ≈ 100%。
        """
        import time
        now = time.time()
        if self._schemas_cache is None or (now - self._schemas_cache_ts) > self._SCHEMAS_TTL:
            self._schemas_cache = [tool.to_dict() for tool in self._tools.values()]
            self._schemas_cache_ts = now
        return self._schemas_cache


# 全局单例
registry = ToolRegistry()


def discover_tools(tools_package_path: str = "backend.services.tools"):
    """
    自动发现并加载指定包下的所有工具。
    工具文件应包含一个简单的加载逻辑（例如在模块层实例化并调用 registry.register）。
    """
    try:
        # 获取包的实际文件路径
        package = importlib.import_module(tools_package_path)
        package_path = os.path.dirname(package.__file__)

        for _, name, is_pkg in pkgutil.iter_modules([package_path]):
            if not is_pkg:
                module_name = f"{tools_package_path}.{name}"
                importlib.import_module(module_name)
                logger.debug(f"已扫描模块: {module_name}")

    except Exception as e:
        logger.error(f"技能自动发现失败: {str(e)}")
