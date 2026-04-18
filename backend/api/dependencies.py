"""
模块: dependencies

功能描述: FastAPI 依赖注入容器。
管理全局单例的业务层对象（LLM 提供商、记忆管理器、Agent 编排器），
供路由层通过 Depends() 机制自动注入。
"""
from backend.core.config import settings
from backend.core.logger import logger
from backend.services.memory.memory_manager import MemoryManager
from backend.services.llm_provider.zhipu_provider import ZhipuLLMProvider
from backend.services.agent_orchestrator import AgentOrchestrator
from backend.services.tool_manager import discover_tools, registry

# ---------------------------------------------------------------------------
# 全局单例 (由 lifespan 异步初始化)
# ---------------------------------------------------------------------------
global_memory = None
global_zhipu_provider = None
global_agent_orchestrator = None


async def initialize_global_dependencies():
    """
    异步初始化全局依赖。
    由 main.py 的 lifespan 调用，确保只初始化一次。
    """
    global global_memory, global_zhipu_provider, global_agent_orchestrator
    
    if global_memory is not None:
        return

    # 1. 自动发现基础工具
    discover_tools()
    
    # 2. 实例化核心服务
    global_memory = MemoryManager()
    global_zhipu_provider = ZhipuLLMProvider(
        api_key=settings.ZHIPU_API_KEY,
        default_model=settings.DEFAULT_MODEL,
    )
    global_agent_orchestrator = AgentOrchestrator(
        llm_provider=global_zhipu_provider,
        memory=global_memory,
    )
    
    logger.info("全局依赖注入容器异步初始化完成")


def get_agent_orchestrator() -> AgentOrchestrator:
    """依赖注入: 获取 Agent 编排器实例"""
    if global_agent_orchestrator is None:
        raise RuntimeError("Dependencies not initialized. Call initialize_global_dependencies first.")
    return global_agent_orchestrator


def get_memory_manager() -> MemoryManager:
    """依赖注入: 获取记忆管理器实例"""
    if global_memory is None:
        raise RuntimeError("Dependencies not initialized. Call initialize_global_dependencies first.")
    return global_memory
