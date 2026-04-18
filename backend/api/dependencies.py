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
# 初始化与自动发现
# ---------------------------------------------------------------------------
discover_tools()
tools = registry.get_all_tools()
logger.info(f"已加载 {len(tools)} 个基础技能模块")

# ---------------------------------------------------------------------------
# 全局单例实例化
# 在大规模并发的生产环境中，可配合 FastAPI 生命周期管理器 (lifespan) 异步初始化。
# 当前阶段为无持久化状态的内存模式，全局单例即可满足需求。
# ---------------------------------------------------------------------------
global_memory = MemoryManager()
global_zhipu_provider = ZhipuLLMProvider(
    api_key=settings.ZHIPU_API_KEY,
    default_model=settings.DEFAULT_MODEL,
)
global_agent_orchestrator = AgentOrchestrator(
    llm_provider=global_zhipu_provider,
    memory=global_memory,
)

logger.info("全局依赖注入容器初始化完成")


def get_agent_orchestrator() -> AgentOrchestrator:
    """依赖注入: 获取 Agent 编排器实例"""
    return global_agent_orchestrator


def get_memory_manager() -> MemoryManager:
    """依赖注入: 获取记忆管理器实例"""
    return global_memory
