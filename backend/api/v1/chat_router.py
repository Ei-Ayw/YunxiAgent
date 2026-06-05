"""
模块: chat_router

功能描述: 对话相关的 API 路由定义。
Stage A 优化: 异步方法调用适配、SSE 心跳机制、客户端断连检查。
"""
import asyncio
import json
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from backend.models.chat_schemas import (
    ChatPromptRequest,
    SessionResponse,
    SessionSchema,
    MessageSchema,
    FeedbackRequest,
    FeedbackResponse,
)
from backend.services.agent_orchestrator import AgentOrchestrator
from backend.services.memory.memory_manager import MemoryManager
from backend.services.memory.database import db
from backend.api.dependencies import get_agent_orchestrator, get_memory_manager
from backend.core.langfuse import score_current_trace, is_enabled
from backend.core.logger import logger

router = APIRouter()


@router.get("/sessions", response_model=List[SessionSchema], summary="获取所有会话列表")
async def list_sessions(
    user_id: str = "guest_user",
    memory: MemoryManager = Depends(get_memory_manager),
):
    """返回指定用户的所有历史会话，按活跃时间排序。"""
    return await memory.list_sessions(user_id)


@router.get("/session/{session_id}/messages", response_model=List[MessageSchema], summary="加载会话历史消息")
async def get_session_messages(
    session_id: str,
    memory: MemoryManager = Depends(get_memory_manager),
):
    """根据 session_id 载入该会话的所有历史消息，用于前端恢复界面。"""
    return await memory.get_messages(session_id)


@router.post("/session", response_model=SessionResponse, summary="创建新会话")
async def create_session(
    user_id: str = Query(default="guest_user"),
    memory: MemoryManager = Depends(get_memory_manager),
):
    """创建一个新的持久化会话上下文，归属于指定用户。"""
    session_id = await memory.create_session(user_id=user_id)
    return SessionResponse(session_id=session_id, message="会话创建成功")


@router.delete("/session/{session_id}", summary="彻底删除会话")
async def delete_session(
    session_id: str,
    memory: MemoryManager = Depends(get_memory_manager),
):
    """彻底删除指定会话及其所有关联消息。"""
    await memory.clear_session(session_id)
    return {"status": "ok", "message": "会话数据已抹除"}


@router.delete("/sessions", summary="清空指定用户的全部会话")
async def clear_all_sessions(
    user_id: str = Query(default="guest_user", description="目标用户 ID"),
    memory: MemoryManager = Depends(get_memory_manager),
):
    """一次性删除某用户的所有会话及其消息(原子操作,仅 1 次 DELETE messages + 1 次 DELETE sessions)。
    返回被删除的会话数量。"""
    deleted = await memory.clear_all_sessions(user_id)
    return {"status": "ok", "deleted": deleted, "message": f"已清空 {deleted} 个会话"}


@router.post("/stream", summary="流式对话接口")
async def chat_stream(
    req: Request,
    payload: ChatPromptRequest,
    orchestrator: AgentOrchestrator = Depends(get_agent_orchestrator),
):
    """
    接收用户 Prompt，自动拼装上下文并返回 SSE 流式响应。
    包含断连检查与 15s 心跳保持连接。
    """
    async def sse_generator():
        # 获取原始生成器
        chat_gen = orchestrator.handle_chat_stream(
            session_id=payload.session_id,
            prompt=payload.prompt,
            model=payload.model,
            max_tokens=payload.max_tokens,
            temperature=payload.temperature,
        )

        pending_next = None
        try:
            while True:
                if pending_next is None:
                    pending_next = asyncio.create_task(chat_gen.__anext__())

                done, _ = await asyncio.wait({pending_next}, timeout=15.0)

                if not done:
                    if await req.is_disconnected():
                        logger.info(f"检测到客户端断开连接，停止会话 {payload.session_id[:8]}")
                        pending_next.cancel()
                        break
                    yield ": ping\n\n"
                    continue

                try:
                    chunk = pending_next.result()
                except StopAsyncIteration:
                    break
                finally:
                    pending_next = None

                yield chunk
        except Exception as e:
            import json
            err_text = str(e)
            logger.error(f"SSE 流发生异常: {err_text}")
            yield f"data: {json.dumps({'error': err_text}, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        finally:
            if pending_next is not None and not pending_next.done():
                pending_next.cancel()

    return StreamingResponse(sse_generator(), media_type="text/event-stream")


@router.post(
    "/session/{session_id}/feedback",
    response_model=FeedbackResponse,
    summary="提交用户对助手回复的反馈(👍/👎/1-5 星),同步上报 Langfuse score",
)
async def submit_feedback(
    session_id: str,
    payload: FeedbackRequest,
    user_id: Optional[str] = Query(
        default=None,
        description="提交反馈的用户 ID(临时未接 auth,从 query 取)",
    ),
):
    """
    - 持久化到 PG message_feedback 表(便于后续分析)
    - 若 trace_id 存在,调用 langfuse.create_score(name="user_rating", data_type=BOOLEAN/NUMERIC)
    - 带 session owner 校验 + 4xx 错误返回
    """
    # 0. 解析 user_id(临时方案:query / header / 默认 guest)
    if not user_id:
        user_id = "guest_user"

    # 1. session 存在性 + 归属校验(防止越权写他人 session 的反馈)
    owner = await db.get_session_owner(session_id)
    if owner is None:
        raise HTTPException(
            status_code=404,
            detail=f"session 不存在: {session_id[:8]}",
        )
    if owner != user_id:
        logger.warning(
            f"feedback 越权: session={session_id[:8]} 期望={user_id} 实际={owner}"
        )
        raise HTTPException(
            status_code=403,
            detail="无权访问该 session",
        )

    # 2. 落库(带 user_id 字段,UNIQUE 约束保证同一 message 同 rating 只能一条)
    try:
        await db.execute(
            """
            INSERT INTO message_feedback (session_id, user_id, message_id, trace_id, rating, comment)
            VALUES (:session_id, :user_id, :message_id, :trace_id, :rating, :comment)
            ON CONFLICT ON CONSTRAINT uq_feedback_unique DO NOTHING
            """,
            {
                "session_id": session_id,
                "user_id": user_id,
                "message_id": payload.message_id,
                "trace_id": payload.trace_id,
                "rating": payload.rating,
                "comment": payload.comment,
            },
        )
    except Exception as e:
        logger.error(f"feedback 落库失败: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"feedback 落库失败: {str(e)[:200]}",
        )

    # 3. 上报 Langfuse score
    score_uploaded = False
    if payload.trace_id and is_enabled():
        try:
            if payload.rating in ("up", "down"):
                # BOOLEAN score
                score_current_trace(
                    name="user_thumbs",
                    value=1.0 if payload.rating == "up" else 0.0,
                    data_type="BOOLEAN",
                    comment=payload.comment,
                    trace_id=payload.trace_id,
                )
            else:
                # 1-5 NUMERIC
                score_current_trace(
                    name="user_rating",
                    value=float(payload.rating),
                    data_type="NUMERIC",
                    comment=payload.comment,
                    trace_id=payload.trace_id,
                )
            score_uploaded = True
        except Exception as e:
            logger.warning(f"feedback 上报 Langfuse 失败: {e}")

    return FeedbackResponse(
        status="ok",
        trace_id=payload.trace_id,
        score_uploaded=score_uploaded,
    )
