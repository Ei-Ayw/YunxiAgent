"""
模块: chat_router

功能描述: 对话相关的 API 路由定义。
提供会话创建、会话清除和流式对话三个核心接口，
路由层仅负责参数解析与响应封装，业务逻辑由 AgentOrchestrator 处理。
"""
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from backend.models.chat_schemas import ChatPromptRequest, SessionResponse
from backend.services.agent_orchestrator import AgentOrchestrator
from backend.services.memory.memory_manager import MemoryManager
from backend.api.dependencies import get_agent_orchestrator, get_memory_manager

router = APIRouter()


@router.post("/session", response_model=SessionResponse, summary="创建新会话")
async def create_session(
    memory: MemoryManager = Depends(get_memory_manager),
):
    """创建一个新的会话上下文，返回分配的 session_id，后续请求均需携带该 ID"""
    session_id = memory.create_session()
    return SessionResponse(session_id=session_id, message="会话创建成功")


@router.delete("/session/{session_id}", summary="清除会话记忆")
async def clear_session(
    session_id: str,
    memory: MemoryManager = Depends(get_memory_manager),
):
    """清空指定会话的所有历史消息记忆"""
    memory.clear_session(session_id)
    return {"status": "ok", "message": "会话记忆已清除"}


@router.post("/stream", summary="流式对话接口")
async def chat_stream(
    request: ChatPromptRequest,
    orchestrator: AgentOrchestrator = Depends(get_agent_orchestrator),
):
    """
    接收用户 Prompt，自动拼装上下文并返回 SSE 流式响应。

    响应格式为 text/event-stream，每个数据块形如:
    - data: {"content": "文本片段"}
    - data: [DONE]  （流结束标志）
    """
    generator = orchestrator.handle_chat_stream(
        session_id=request.session_id,
        prompt=request.prompt,
        model=request.model,
        max_tokens=request.max_tokens,
        temperature=request.temperature,
    )

    return StreamingResponse(generator, media_type="text/event-stream")
