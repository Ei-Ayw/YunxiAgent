"""
模块: chat_router

功能描述: 对话相关的 API 路由定义。
支持会话列表查询、历史消息加载、新会话创建与流式对话。
"""
from typing import List
from fastapi import APIRouter, Depends

from backend.models.chat_schemas import (
    ChatPromptRequest, 
    SessionResponse, 
    SessionSchema, 
    MessageSchema
)
from backend.services.agent_orchestrator import AgentOrchestrator
from backend.services.memory.memory_manager import MemoryManager
from backend.api.dependencies import get_agent_orchestrator, get_memory_manager

router = APIRouter()


@router.get("/sessions", response_model=List[SessionSchema], summary="获取所有会话列表")
async def list_sessions(
    user_id: str = "guest_user",
    memory: MemoryManager = Depends(get_memory_manager),
):
    """
    返回指定用户的所有历史会话，按活跃时间排序。
    """
    return memory.list_sessions(user_id)


@router.get("/session/{session_id}/messages", response_model=List[MessageSchema], summary="加载会话历史消息")
async def get_session_messages(
    session_id: str,
    memory: MemoryManager = Depends(get_memory_manager),
):
    """
    根据 session_id 载入该会话的所有历史消息，用于前端恢复界面。
    """
    return memory.get_messages(session_id)


@router.post("/session", response_model=SessionResponse, summary="创建新会话")
async def create_session(
    memory: MemoryManager = Depends(get_memory_manager),
):
    """创建一个新的持久化会话上下文"""
    session_id = memory.create_session()
    return SessionResponse(session_id=session_id, message="会话创建成功")


@router.delete("/session/{session_id}", summary="彻底删除会话")
async def delete_session(
    session_id: str,
    memory: MemoryManager = Depends(get_memory_manager),
):
    """彻底删除指定会话及其所有关联消息"""
    memory.clear_session(session_id)
    return {"status": "ok", "message": "会话数据已抹除"}


@router.post("/stream", summary="流式对话接口")
async def chat_stream(
    request: ChatPromptRequest,
    orchestrator: AgentOrchestrator = Depends(get_agent_orchestrator),
):
    """
    接收用户 Prompt，自动拼装上下文并返回 SSE 流式响应。
    """
    generator = orchestrator.handle_chat_stream(
        session_id=request.session_id,
        prompt=request.prompt,
        model=request.model,
        max_tokens=request.max_tokens,
        temperature=request.temperature,
    )

    return StreamingResponse = StreamingResponse(generator, media_type="text/event-stream")


# 注意: 上面的 StreamingResponse 导入可能需要修复
from fastapi.responses import StreamingResponse # 补全导入
