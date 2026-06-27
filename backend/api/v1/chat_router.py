"""
模块: chat_router

功能描述: 对话相关的 API 路由定义。
Stage A 优化: 异步方法调用适配、SSE 心跳机制、客户端断连检查。

P0-2 改造: 关键端点用 Depends(get_current_user) 注入 JWT 鉴权。
P0-5 改造: 所有 try/except 错误响应只返通用文案,详情进 logger.exception。
P0-6 改造: 不再从 Query/Header 取 user_id,统一走 JWT。
"""
import asyncio
import json
from typing import List
from fastapi import APIRouter, Depends, HTTPException, Request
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
from backend.api.dependencies import (
    get_agent_orchestrator,
    get_memory_manager,
    get_current_user,
    CurrentUser,
)
from backend.core.langfuse import score_current_trace, is_enabled, get_current_trace_id
from backend.core.logger import logger

router = APIRouter()


@router.get("/sessions", response_model=List[SessionSchema], summary="获取所有会话列表")
async def list_sessions(
    current_user: CurrentUser = Depends(get_current_user),
    memory: MemoryManager = Depends(get_memory_manager),
):
    """返回当前用户(JWT)的所有历史会话,按活跃时间排序。"""
    return await memory.list_sessions(current_user.id)


@router.get("/session/{session_id}/messages", response_model=List[MessageSchema], summary="加载会话历史消息")
async def get_session_messages(
    session_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    memory: MemoryManager = Depends(get_memory_manager),
):
    """根据 session_id 载入该会话的所有历史消息(带 owner 校验)。"""
    try:
        owner = await db.get_session_owner(session_id)
    except Exception:
        logger.exception("get_session_messages: 读 owner 失败")
        raise HTTPException(status_code=503, detail={"error": "服务暂时不可用"})
    if owner is None:
        raise HTTPException(status_code=404, detail={"error": "session 不存在"})
    if owner != current_user.id:
        raise HTTPException(status_code=403, detail={"error": "无权访问该 session"})
    return await memory.get_messages(session_id)


@router.post("/session", response_model=SessionResponse, summary="创建新会话")
async def create_session(
    current_user: CurrentUser = Depends(get_current_user),
    memory: MemoryManager = Depends(get_memory_manager),
):
    """创建一个新的持久化会话上下文,归属于当前 JWT 用户。"""
    session_id = await memory.create_session(user_id=current_user.id)
    return SessionResponse(session_id=session_id, message="会话创建成功")


@router.delete("/session/{session_id}", summary="彻底删除会话")
async def delete_session(
    session_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    memory: MemoryManager = Depends(get_memory_manager),
):
    """彻底删除指定会话及其所有关联消息(带 owner 校验)。"""
    try:
        owner = await db.get_session_owner(session_id)
    except Exception:
        logger.exception("delete_session: 读 owner 失败")
        raise HTTPException(status_code=503, detail={"error": "服务暂时不可用"})
    if owner is None:
        raise HTTPException(status_code=404, detail={"error": "session 不存在"})
    if owner != current_user.id:
        raise HTTPException(status_code=403, detail={"error": "无权访问该 session"})
    await memory.clear_session(session_id)
    return {"status": "ok", "message": "会话数据已抹除"}


@router.delete("/sessions", summary="清空当前用户的全部会话")
async def clear_all_sessions(
    current_user: CurrentUser = Depends(get_current_user),
    memory: MemoryManager = Depends(get_memory_manager),
):
    """一次性删除当前用户的所有会话及其消息(原子操作)。"""
    deleted = await memory.clear_all_sessions(current_user.id)
    return {"status": "ok", "deleted": deleted, "message": f"已清空 {deleted} 个会话"}


@router.post("/stream", summary="流式对话接口")
async def chat_stream(
    req: Request,
    payload: ChatPromptRequest,
    current_user: CurrentUser = Depends(get_current_user),
    orchestrator: AgentOrchestrator = Depends(get_agent_orchestrator),
):
    """
    接收用户 Prompt，自动拼装上下文并返回 SSE 流式响应。
    包含断连检查与 15s 心跳保持连接。
    P1-修复: 把 JWT user_id 写入 ctx,供 memory_tools.execute 在
    工具被 LLM 注入调用时强制使用,防止 prompt injection 跨用户访问。
    注意: ctx 必须在 sse_generator 内部 set,否则路由函数 return 时
    会被 finally reset 掉。
    """
    async def sse_generator():
        # P1-修复: 在 generator 内部 set ctx,这样 ctx 的生命周期
        # 与 generator 同步,finally 块负责 reset
        from backend.api.middleware import user_id_ctx
        ctx_token = user_id_ctx.set(current_user.id)
        chat_gen = None
        try:
            chat_gen = orchestrator.handle_chat_stream(
                session_id=payload.session_id,
                prompt=payload.prompt,
                user_id=current_user.id,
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
            except asyncio.CancelledError:
                # P0-8: 客户端断开时 SSE generator 被 cancel,显式 catch 一次,
                # 记录后直接 return,避免再 raise 触发 GlobalExceptionMiddleware
                # 重复发 500 错误帧。
                logger.info(f"SSE 客户端取消,结束会话 {payload.session_id[:8]}")
                return
            except Exception:
                # P0-5: 错误原文收敛,只返通用文案,详情 logger.exception
                logger.exception(f"SSE 流发生异常: session={payload.session_id[:8]}")
                try:
                    tid = get_current_trace_id()
                except Exception:
                    tid = None
                if tid:
                    yield f"event: trace\ndata: {json.dumps({'trace_id': tid}, ensure_ascii=False)}\n\n"
                yield f"data: {json.dumps({'error': '服务暂时不可用'}, ensure_ascii=False)}\n\n"
                yield "data: [DONE]\n\n"
            finally:
                if pending_next is not None and not pending_next.done():
                    pending_next.cancel()
                if chat_gen is not None:
                    try:
                        await chat_gen.aclose()
                    except Exception as close_err:
                        logger.debug(f"关闭 chat_gen 失败(已吞): {close_err}")
        finally:
            # P1-修复: 与 ctx.set 配对 reset,防止内存泄漏 / 跨请求污染
            user_id_ctx.reset(ctx_token)

    return StreamingResponse(sse_generator(), media_type="text/event-stream")


@router.get(
    "/session/{session_id}/feedback",
    summary="获取会话的所有历史反馈记录",
)
async def get_session_feedback(
    session_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    """返回指定会话的全部反馈,前端用于恢复历史消息的 👍/👎 状态。"""
    # owner 校验
    try:
        owner = await db.get_session_owner(session_id)
    except Exception:
        logger.exception("get_session_feedback: 读 owner 失败")
        raise HTTPException(status_code=503, detail={"error": "服务暂时不可用"})
    if owner is None:
        raise HTTPException(status_code=404, detail={"error": "session 不存在"})
    if owner != current_user.id:
        raise HTTPException(status_code=403, detail={"error": "无权访问该 session"})
    try:
        rows = await db.get_session_feedback(session_id)
        return rows
    except Exception:
        logger.exception("get_session_feedback: 查询失败")
        raise HTTPException(status_code=500, detail={"error": "服务暂时不可用"})


@router.post(
    "/session/{session_id}/feedback",
    response_model=FeedbackResponse,
    summary="提交用户对助手回复的反馈(👍/👎/1-5 星),同步上报 Langfuse score",
)
async def submit_feedback(
    session_id: str,
    payload: FeedbackRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    - P0-2:user_id 必须来自 JWT,不允许从 query 注入
    - P0-5:所有 DB 错误原文收敛
    - 带 session owner 校验 + 4xx 错误返回
    """
    user_id = current_user.id

    # 1. session 存在性 + 归属校验(防止越权写他人 session 的反馈)
    try:
        owner = await db.get_session_owner(session_id)
    except Exception:
        logger.exception("submit_feedback: 读 session owner 失败")
        raise HTTPException(status_code=503, detail={"error": "服务暂时不可用"})
    if owner is None:
        raise HTTPException(status_code=404, detail={"error": "session 不存在"})
    if owner != user_id:
        logger.warning(
            f"feedback 越权: session={session_id[:8]} 期望={user_id} 实际={owner}"
        )
        raise HTTPException(status_code=403, detail={"error": "无权访问该 session"})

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
    except Exception:
        # P0-5: 错误原文收敛
        logger.exception("submit_feedback: 落库失败")
        raise HTTPException(status_code=500, detail={"error": "服务暂时不可用"})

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
