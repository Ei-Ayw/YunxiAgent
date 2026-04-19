"""
模块: dependencies

功能描述: FastAPI 依赖注入容器。
管理全局单例的业务层对象（LLM 提供商、三层记忆系统、Agent 编排器），
供路由层通过 Depends() 机制自动注入。

v2.0 新增:
- UserMemoryStore (用户偏好记忆)
- EmbeddingService (向量化服务)
- SessionCompactor (会话压缩器)
- HistoryRetriever (历史记忆检索器)
- ContextAssembler (上下文组装器)
"""
from backend.core.config import settings
from backend.core.logger import logger
from backend.services.memory.memory_manager import MemoryManager
from backend.services.memory.user_memory import UserMemoryStore
from backend.services.memory.session_compactor import SessionCompactor
from backend.services.memory.history_retriever import HistoryRetriever
from backend.services.memory.context_assembler import ContextAssembler
from backend.services.embedding_service import EmbeddingService
from backend.services.llm_provider.zhipu_provider import ZhipuLLMProvider
from backend.services.agent_orchestrator import AgentOrchestrator
from backend.services.tool_manager import discover_tools, registry

# ---------------------------------------------------------------------------
# 全局单例 (由 lifespan 异步初始化)
# ---------------------------------------------------------------------------
global_memory = None
global_zhipu_provider = None
global_agent_orchestrator = None
global_user_memory = None
global_embedding_service = None
global_session_compactor = None
global_history_retriever = None
global_context_assembler = None


async def initialize_global_dependencies():
    """
    异步初始化全局依赖。
    由 main.py 的 lifespan 调用，确保只初始化一次。
    
    初始化顺序（依赖关系决定）:
    1. 工具自动发现
    2. 基础服务: Memory, LLM, Embedding
    3. 记忆层: UserMemory, SessionCompactor, HistoryRetriever
    4. 组装层: ContextAssembler
    5. 调度层: AgentOrchestrator
    """
    global global_memory, global_zhipu_provider, global_agent_orchestrator
    global global_user_memory, global_embedding_service
    global global_session_compactor, global_history_retriever
    global global_context_assembler
    
    if global_memory is not None:
        return

    # 1. 自动发现基础工具
    discover_tools()
    
    # 2. 基础服务实例化
    global_memory = MemoryManager()
    global_zhipu_provider = ZhipuLLMProvider(
        api_key=settings.ZHIPU_API_KEY,
        default_model=settings.DEFAULT_MODEL,
    )
    global_embedding_service = EmbeddingService(
        api_key=settings.ZHIPU_API_KEY,
        model=settings.EMBEDDING_MODEL,
    )
    
    # 3. 三层记忆系统实例化
    global_user_memory = UserMemoryStore()
    global_session_compactor = SessionCompactor(
        llm_provider=global_zhipu_provider,
    )
    global_history_retriever = HistoryRetriever(
        embedding_service=global_embedding_service,
    )
    # 初始化 ES 连接 (如果 ES 不可用会自动降级)
    await global_history_retriever.initialize()
    
    # 4. 上下文组装器
    global_context_assembler = ContextAssembler(
        memory=global_memory,
        user_memory=global_user_memory,
        session_compactor=global_session_compactor,
        history_retriever=global_history_retriever,
    )
    
    # 5. Agent 编排器
    global_agent_orchestrator = AgentOrchestrator(
        llm_provider=global_zhipu_provider,
        memory=global_memory,
        context_assembler=global_context_assembler,
        history_retriever=global_history_retriever,
    )
    
    logger.info("全局依赖注入容器 v2.0 异步初始化完成 (三层记忆系统已就绪)")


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


def get_user_memory() -> UserMemoryStore:
    """依赖注入: 获取用户偏好记忆存储器实例"""
    if global_user_memory is None:
        raise RuntimeError("Dependencies not initialized. Call initialize_global_dependencies first.")
    return global_user_memory


def get_context_assembler() -> ContextAssembler:
    """依赖注入: 获取上下文组装器实例"""
    if global_context_assembler is None:
        raise RuntimeError("Dependencies not initialized. Call initialize_global_dependencies first.")
    return global_context_assembler
