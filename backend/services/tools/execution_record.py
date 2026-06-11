"""
P1: 工具执行记录器(替代 orchestrator 里散落的 try/except)。
所有工具调用必须通过本模块,自动产出 ToolExecEvent 供 P3 归档。
"""
import time
import asyncio
import logging
import json
from typing import Any, Awaitable, Optional, Dict

from backend.core.config import settings
from backend.core.contracts import ToolExecEvent
from backend.core.langfuse import (
    langfuse_span, get_current_trace_id, is_enabled,
)

logger = logging.getLogger("yunxi.p1")


async def record_tool_call(
    tool_name: str,
    args: Dict[str, Any],
    coro: Awaitable[Any],
    trace_id: Optional[str] = None,
    session_id: str = "",
    user_id: Optional[str] = None,
    retry_count: int = 0,
    timeout_s: Optional[int] = None,
) -> ToolExecEvent:
    """统一包裹单次工具调用,产出 Langfuse span + ToolExecEvent。

    Args:
        coro: 工具的 awaitable。**必须是已 coroutine(调用方传 `tool.execute(**args)`)**。
        timeout_s: 覆盖 settings.TOOL_DEFAULT_TIMEOUT_S。
    """
    if trace_id is None and is_enabled():
        trace_id = get_current_trace_id()

    span = langfuse_span(
        f"agent.tool.{tool_name}",
        as_type="tool",
        input={"arguments": json.dumps(args, ensure_ascii=False, default=str)[:2000]},
        metadata={
            "tool.name": tool_name,
            "tool.call_id": f"{tool_name}:{int(time.time()*1000)}",
            "tool.retry": retry_count,
        },
    )

    started = time.perf_counter()
    status = "ok"
    output = ""
    error: Optional[str] = None
    try:
        to = timeout_s or settings.TOOL_DEFAULT_TIMEOUT_S
        output = await asyncio.wait_for(coro, timeout=to)
        output = str(output)
    except asyncio.TimeoutError:
        status = "timeout"
        error = f"timeout after {timeout_s or settings.TOOL_DEFAULT_TIMEOUT_S}s"
        output = ""
    except Exception as e:  # noqa: BLE001
        status = "error"
        error = f"{type(e).__name__}: {e}"[:500]
        output = ""
        logger.exception("[P1-TOOLING] 工具执行失败: %s args=%s", tool_name, args)
    finally:
        latency_ms = (time.perf_counter() - started) * 1000

    excerpt = output[: settings.TOOL_OUTPUT_EXCERPT_BYTES]

    try:
        span.end(output=excerpt, metadata={"tool.status": status})
    except Exception:
        pass

    return ToolExecEvent(
        trace_id=trace_id or "",
        session_id=session_id,
        user_id=user_id,
        tool_name=tool_name,
        args=args,
        started_at=started,
        ended_at=started + latency_ms / 1000,
        latency_ms=latency_ms,
        status=status,  # type: ignore[arg-type]
        output_excerpt=excerpt,
        error=error,
        retry_count=retry_count,
    )