"""
P10: t2sql_router — Text-to-SQL 业务 API。

端点:
  POST /t2sql/query    : 同步接口(等全跑完返 QueryOrchestratorResult)
  POST /t2sql/stream   : SSE 流式
  POST /t2sql/feedback : 写 FeedbackEvent 到 Kafka
  GET  /t2sql/health   : 健康检查 + 返 backend 类型
  GET  /t2sql/metrics  : Prometheus exposition

鉴权:
  - POST 端点用 Depends(get_current_user)
  - GET /health /metrics 不强制鉴权

Py3.9 兼容:全 Optional[X]
SSE 心跳 + 客户端断连检测 — 参考 chat_router
"""
from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.api.dependencies import CurrentUser, get_current_user
from backend.core.config import settings
from backend.core.contracts import FeedbackEvent
from backend.core.logger import logger
from backend.services.kafka_producer import kafka_producer
from backend.text2sql.inference import get_generator
from backend.text2sql.observability.metrics import t2sql_metrics
from backend.text2sql.orchestrator import (
    QueryOrchestrator,
    QueryOrchestratorResult,
    query_orchestrator,
)


router = APIRouter()


# ============== 请求/响应模型 ==============


class QueryRequest(BaseModel):
    """query/stream 接口入参。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    question: str
    request_id: Optional[str] = None
    session_id: Optional[str] = None
    domain: str = "general"  # P13: "general" / "retail"


class FeedbackRequestT2SQL(BaseModel):
    """feedback 接口入参。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    message_id: str
    rating: str  # up / down / 1 / 2 / 3 / 4 / 5
    comment: Optional[str] = None
    trace_id: Optional[str] = None


# ============== 依赖注入 ==============


def get_orchestrator() -> QueryOrchestrator:
    """获取全局 query_orchestrator 单例。"""
    return query_orchestrator


# ============== POST /t2sql/query ==============


@router.post(
    "/query",
    summary="Text-to-SQL 同步查询",
    response_model=Dict[str, Any],
)
async def t2sql_query(
    payload: QueryRequest,
    current_user: CurrentUser = Depends(get_current_user),
    orchestrator: QueryOrchestrator = Depends(get_orchestrator),
) -> Dict[str, Any]:
    """
    同步跑完整 7 步链路,返 QueryOrchestratorResult dict。
    """
    if not payload.question or not payload.question.strip():
        raise HTTPException(status_code=400, detail="question 不能为空")
    request_id = payload.request_id or str(uuid.uuid4())
    try:
        result = await orchestrator.process(
            question=payload.question,
            request_id=request_id,
            user_id=current_user.id,
            session_id=payload.session_id,
            domain=payload.domain,
        )
        return result.model_dump(mode="json")
    except Exception as e:
        logger.exception(f"t2sql_query: 异常: {e}")
        raise HTTPException(status_code=500, detail={"error": "服务暂时不可用"})


# ============== POST /t2sql/stream ==============


@router.post(
    "/stream",
    summary="Text-to-SQL SSE 流式接口",
)
async def t2sql_stream(
    req: Request,
    payload: QueryRequest,
    current_user: CurrentUser = Depends(get_current_user),
    orchestrator: QueryOrchestrator = Depends(get_orchestrator),
):
    """
    SSE 流式:
      event: status  — 每阶段 latency
      event: sql     — SQL 出炉
      event: result  — 结果出炉
      event: error   — 出错
      data: [DONE]   — 结束
    """
    if not payload.question or not payload.question.strip():
        raise HTTPException(status_code=400, detail="question 不能为空")
    request_id = payload.request_id or str(uuid.uuid4())

    async def sse_generator():
        orch_task: Optional[asyncio.Task] = None
        try:
            orch_task = asyncio.create_task(
                orchestrator.process(
                    question=payload.question,
                    request_id=request_id,
                    user_id=current_user.id,
                    session_id=payload.session_id,
                    domain=payload.domain,
                )
            )
            seen_state: Optional[str] = None
            while True:
                if orch_task.done():
                    try:
                        result: QueryOrchestratorResult = orch_task.result()
                    except Exception as e:
                        logger.exception(f"t2sql_stream: 状态机异常: {e}")
                        yield (
                            f"event: error\n"
                            f"data: {json.dumps({'error_type': type(e).__name__, 'error': str(e)[:200]}, ensure_ascii=False)}\n\n"
                        )
                        break
                    # 终态:一次性把剩余信息推完
                    if result.state != seen_state:
                        yield (
                            f"event: status\n"
                            f"data: {json.dumps({'stage': result.state, 'latency_ms': (result.latency_detail or {}).get('total_ms', 0)}, ensure_ascii=False)}\n\n"
                        )
                    if result.generated_sql:
                        yield (
                            f"event: sql\n"
                            f"data: {json.dumps({'generated_sql': result.generated_sql, 'channel': result.channel}, ensure_ascii=False)}\n\n"
                        )
                    if result.read_only_result is not None:
                        ro = result.read_only_result
                        yield (
                            f"event: result\n"
                            f"data: {json.dumps({'columns': ro.columns, 'rows': ro.rows, 'row_count': ro.row_count, 'summary': ro.summary, 'truncated': ro.truncated, 'execution_time_ms': ro.execution_time_ms}, ensure_ascii=False, default=str)}\n\n"
                        )
                    if result.rendered is not None:
                        yield (
                            f"event: answer\n"
                            f"data: {json.dumps({'text': result.rendered.text, 'confidence': result.rendered.confidence, 'sql_status': result.rendered.sql_status}, ensure_ascii=False)}\n\n"
                        )
                    if result.error_type:
                        yield (
                            f"event: error\n"
                            f"data: {json.dumps({'error_type': result.error_type, 'error_message': (result.error_message or '')[:300]}, ensure_ascii=False)}\n\n"
                        )
                    break

                # 客户端断连检测
                if await req.is_disconnected():
                    logger.info(f"t2sql_stream: 客户端断开 {request_id[:8]}")
                    if orch_task and not orch_task.done():
                        orch_task.cancel()
                    break

                # 心跳
                yield ": ping\n\n"
                await asyncio.sleep(2.0)

            yield "data: [DONE]\n\n"
        except asyncio.CancelledError:
            logger.info(f"t2sql_stream: SSE 取消 {request_id[:8]}")
            if orch_task and not orch_task.done():
                orch_task.cancel()
            return
        except Exception as e:
            logger.exception(f"t2sql_stream: 异常: {e}")
            try:
                yield (
                    f"event: error\n"
                    f"data: {json.dumps({'error_type': 'system_error', 'error': str(e)[:200]}, ensure_ascii=False)}\n\n"
                )
            except Exception:
                pass
            yield "data: [DONE]\n\n"
        finally:
            if orch_task and not orch_task.done():
                orch_task.cancel()
                try:
                    await orch_task
                except (asyncio.CancelledError, Exception):
                    pass

    return StreamingResponse(sse_generator(), media_type="text/event-stream")


# ============== POST /t2sql/feedback ==============


@router.post(
    "/feedback",
    summary="用户对 Text-to-SQL 答案的反馈",
)
async def t2sql_feedback(
    payload: FeedbackRequestT2SQL,
    current_user: CurrentUser = Depends(get_current_user),
) -> Dict[str, Any]:
    """写 FeedbackEvent 到 Kafka(feedback.events topic)。"""
    if payload.rating not in ("up", "down", "1", "2", "3", "4", "5"):
        raise HTTPException(status_code=400, detail="rating 非法")
    try:
        event = FeedbackEvent(
            trace_id=payload.trace_id,
            session_id="t2sql",  # text2sql 没有传统 session
            user_id=current_user.id,
            message_id=payload.message_id,
            rating=payload.rating,  # type: ignore[arg-type]
            comment=payload.comment,
        )
        topic = getattr(settings, "KAFKA_TOPIC_FEEDBACK", "feedback.events")
        ok = await kafka_producer.publish_json(
            topic=topic, key=current_user.id, value=event.model_dump(mode="json")
        )
        return {"status": "ok" if ok else "degraded", "kafka_published": ok}
    except Exception as e:
        logger.exception(f"t2sql_feedback: 异常: {e}")
        return {"status": "degraded", "error": str(e)[:200]}


# ============== GET /t2sql/health ==============


@router.get(
    "/health",
    summary="Text-to-SQL 健康检查",
)
async def t2sql_health() -> Dict[str, Any]:
    """返 backend 类型(mlx / mock)+ orchestrator 是否就绪。"""
    try:
        gen = get_generator()
        backend = getattr(gen, "backend", None)
        backend_str = backend.value if hasattr(backend, "value") else str(backend) if backend else "unknown"
        return {
            "status": "ok",
            "backend": backend_str,
            "orchestrator_ready": query_orchestrator is not None,
        }
    except Exception as e:
        return {
            "status": "degraded",
            "backend": "unknown",
            "error": str(e)[:200],
        }


# ============== GET /t2sql/metrics ==============


@router.get(
    "/metrics",
    summary="Prometheus exposition",
    response_class=Response,
)
async def t2sql_metrics_endpoint() -> Response:
    """Prometheus exposition 格式。"""
    try:
        body, content_type = t2sql_metrics.render()
        return Response(content=body, media_type=content_type)
    except Exception as e:
        logger.warning(f"t2sql_metrics: 渲染失败: {e}")
        return Response(
            content=f"# metrics_render_failed: {e}\n",
            media_type="text/plain; version=0.0.4",
        )
