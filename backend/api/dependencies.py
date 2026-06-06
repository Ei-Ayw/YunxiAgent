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

P0-2 改造: 引入 JWT 鉴权,新增 get_current_user 依赖。
P0-6 改造: 删除所有 X-User-Id / ?user_id= 解析路径,只走 Authorization: Bearer。
P0-7 改造: user_id 必须匹配 ^[a-zA-Z0-9_-]{1,64}$。
"""
import hmac
import hashlib
import base64
import json
import re
import time
from typing import Optional

from fastapi import Header, HTTPException, status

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
# P0-7: user_id 字符集白名单(防止路径注入/越权)
# ---------------------------------------------------------------------------
_USER_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def validate_user_id(user_id: str) -> str:
    """校验 user_id 字符集,失败抛 400。"""
    if not user_id or not _USER_ID_RE.match(user_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="user_id 非法:仅允许字母数字 _ - 且长度 1-64",
        )
    return user_id


# ---------------------------------------------------------------------------
# P0-2: HS256 JWT 实现(纯 stdlib,避免引入第三方库)
# ---------------------------------------------------------------------------
def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def encode_jwt(user_id: str, expire_minutes: Optional[int] = None) -> str:
    """签发 HS256 JWT。"""
    header = {"alg": settings.JWT_ALGORITHM, "typ": "JWT"}
    now = int(time.time())
    exp = now + (expire_minutes or settings.JWT_EXPIRE_MINUTES) * 60
    payload = {"sub": user_id, "iat": now, "exp": exp}
    segments = [
        _b64url_encode(json.dumps(header, separators=(",", ":")).encode()),
        _b64url_encode(json.dumps(payload, separators=(",", ":")).encode()),
    ]
    signing_input = ".".join(segments).encode("ascii")
    sig = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()
    segments.append(_b64url_encode(sig))
    return ".".join(segments)


def decode_jwt(token: str) -> dict:
    """校验并解析 JWT;失败抛 HTTPException(401)。"""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("malformed token")
        signing_input = (".".join(parts[:2])).encode("ascii")
        sig_provided = _b64url_decode(parts[2])
        sig_expected = hmac.new(
            settings.SECRET_KEY.encode("utf-8"),
            signing_input,
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(sig_provided, sig_expected):
            raise ValueError("signature mismatch")
        payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
        if "exp" in payload and int(payload["exp"]) < int(time.time()):
            raise ValueError("token expired")
        return payload
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid or expired token",
        ) from exc


# ---------------------------------------------------------------------------
# P0-2: 鉴权依赖 —— 只走 Authorization: Bearer <token>
# P0-6: 彻底禁用 X-User-Id / ?user_id= 解析
# ---------------------------------------------------------------------------
class CurrentUser:
    """注入到路由函数的当前用户上下文。"""

    __slots__ = ("id", "raw_claims")

    def __init__(self, user_id: str, claims: Optional[dict] = None):
        self.id = user_id
        self.raw_claims = claims or {}

    def __repr__(self) -> str:
        return f"CurrentUser(id={self.id!r})"


def get_current_user(authorization: Optional[str] = Header(default=None)) -> CurrentUser:
    """
    P0-2 鉴权依赖:解析 Authorization: Bearer <jwt>。
    P0-6:不再回退到 X-User-Id / ?user_id= 等任何头/查询。
    P0-7:user_id 字符集白名单校验。
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing or malformed Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="empty bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_jwt(token)
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="token missing subject (sub)",
        )
    validate_user_id(user_id)
    return CurrentUser(user_id=user_id, claims=payload)

# ---------------------------------------------------------------------------
# 全局单例对象 (初始为 None，由 main.py 的 lifespan 钩子函数统一初始化)
# ---------------------------------------------------------------------------
global_memory = None               # 全局对话上下文记忆管理器
global_zhipu_provider = None       # 智谱大模型调用接口
global_agent_orchestrator = None   # Agent 核心调度编排器
global_user_memory = None          # 用户长期偏好记忆
global_embedding_service = None    # 文本向量化服务
global_session_compactor = None    # 会话历史自动压缩工具
global_history_retriever = None    # 历史记忆检索器（从数据库查旧记录）
global_context_assembler = None    # 上下文组装器（把各种记忆拼成给 AI 的提示词）


async def initialize_global_dependencies():
    """
    异步初始化全局依赖。
    这个函数由 main.py 的 lifespan 调用，确保服务器启动时只跑一次。
    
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
    
    # 防止重复初始化（如果已经初始化过了，直接返回）
    if global_memory is not None:
        return

    # 1. 自动发现基础工具（扫描插件文件夹里的所有工具函数）
    discover_tools()
    
    # 2. 实例化最基础的服务（不依赖别人的）
    global_memory = MemoryManager()
    global_zhipu_provider = ZhipuLLMProvider(
        api_key=settings.MiniMax_API_KEY,  # 2026-06-06: chat 改走 MiniMax;embedding 仍用 ZHIPU_API_KEY
        default_model=settings.DEFAULT_MODEL,
    )
    global_embedding_service = EmbeddingService(
        api_key=settings.ZHIPU_API_KEY,
        model=settings.EMBEDDING_MODEL,
    )
    
    # 3. 实例化三层记忆系统（需要用到上面的基础服务）
    global_user_memory = UserMemoryStore()
    global_session_compactor = SessionCompactor(
        llm_provider=global_zhipu_provider,
    )
    global_history_retriever = HistoryRetriever(
        embedding_service=global_embedding_service,
    )
    # 初始化 Elasticsearch 连接（用于检索海量历史）
    await global_history_retriever.initialize()
    
    # 4. 实例化上下文组装器（它把所有的记忆模块都整合在一起）
    global_context_assembler = ContextAssembler(
        memory=global_memory,
        user_memory=global_user_memory,
        session_compactor=global_session_compactor,
        history_retriever=global_history_retriever,
    )
    
    # 5. 实例化 Agent 编排器（这是最顶层的逻辑控制中心）
    global_agent_orchestrator = AgentOrchestrator(
        llm_provider=global_zhipu_provider,
        memory=global_memory,
        context_assembler=global_context_assembler,
        history_retriever=global_history_retriever,
    )
    
    logger.info("全局依赖注入容器 v2.0 异步初始化完成 (三层记忆系统已就绪)")


# ---------------------------------------------------------------------------
# 以下是 FastAPI 的“依赖注入”函数，供路由层使用。
# 例如：async def chat(orchestrator = Depends(get_agent_orchestrator))
# ---------------------------------------------------------------------------

def get_agent_orchestrator() -> AgentOrchestrator:
    """获取全局唯一的 Agent 编排器"""
    if global_agent_orchestrator is None:
        raise RuntimeError("依赖尚未初始化。请检查 main.py 是否正确调用了 initialize_global_dependencies。")
    return global_agent_orchestrator


def get_memory_manager() -> MemoryManager:
    """获取全局唯一的记忆管理器"""
    if global_memory is None:
        raise RuntimeError("依赖尚未初始化。")
    return global_memory


def get_user_memory() -> UserMemoryStore:
    """获取用户长期偏好记忆实例"""
    if global_user_memory is None:
        raise RuntimeError("依赖尚未初始化。")
    return global_user_memory


def get_context_assembler() -> ContextAssembler:
    """获取上下文组装器实例"""
    if global_context_assembler is None:
        raise RuntimeError("依赖尚未初始化。")
    return global_context_assembler
