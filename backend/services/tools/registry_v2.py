"""
P1: 包装 tool_manager.ToolRegistry,在原 register 上叠加:
- 自动 retry(对 transient 异常)
- 自动熔断
- 自动 record_tool_call 产出 ToolExecEvent
- 内部 buffer 暂存 events,供 P3 批量消费
"""
import asyncio
import time
from typing import Any, Dict, List, Optional

from backend.core.config import settings
from backend.core.contracts import ToolExecEvent
from backend.core.langfuse import get_current_trace_id, is_enabled
from backend.core.logger import logger

from backend.services.tool_manager import ToolRegistry, registry as _legacy_registry
from backend.services.tools.execution_record import record_tool_call
from backend.services.tools.retry import retry_async
from backend.services.tools.circuit_breaker import CircuitBreaker, CircuitOpenError


class ToolRegistryV2:
    """薄包装,不改 BaseTool 接口。"""

    def __init__(self) -> None:
        self._events: List[ToolExecEvent] = []
        self._breakers: Dict[str, CircuitBreaker] = {}
        self._lock: Optional[asyncio.Lock] = None

    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    def register(self, tool: Any) -> None:
        _legacy_registry.register(tool)
        name = tool.name
        if name not in self._breakers:
            self._breakers[name] = CircuitBreaker(name=name)
        logger.info("[P1-TOOLING] 工具已注册 v2: %s", name)

    async def invoke(
        self,
        tool_name: str,
        args: Dict[str, Any],
        session_id: str = "",
        user_id: Optional[str] = None,
        trace_id: Optional[str] = None,
    ) -> Any:
        tool = _legacy_registry.get_tool(tool_name)
        if tool is None:
            # 记录 not_found 事件
            resolved_tid = trace_id
            if resolved_tid is None and is_enabled():
                resolved_tid = get_current_trace_id()
            ev = ToolExecEvent(
                trace_id=resolved_tid or "",
                session_id=session_id, user_id=user_id, tool_name=tool_name,
                args=args, started_at=time.time(), ended_at=time.time(),
                latency_ms=0, status="not_found", error=f"tool {tool_name} not found",
            )
            async with self._get_lock():
                self._events.append(ev)
            return f"错误: 工具 '{tool_name}' 未找到。"

        breaker = self._breakers.setdefault(
            tool_name, CircuitBreaker(name=tool_name)
        )
        last_event: Optional[ToolExecEvent] = None

        async def _once(retries_left: int) -> Any:
            nonlocal last_event
            coro = tool.execute(**args)
            ev = await record_tool_call(
                tool_name=tool_name, args=args, coro=coro,
                trace_id=trace_id, session_id=session_id, user_id=user_id,
                retry_count=settings.TOOL_RETRY_MAX - retries_left,
            )
            ev.circuit_state = breaker.state  # type: ignore[assignment]
            last_event = ev
            if ev.status == "ok":
                return ev.output_excerpt
            if ev.status in ("timeout", "error"):
                raise RuntimeError(ev.error or f"tool {tool_name} {ev.status}")
            raise RuntimeError(ev.error or f"tool {tool_name} {ev.status}")

        try:
            result = await breaker.call(
                lambda: retry_async(
                    lambda: _once(settings.TOOL_RETRY_MAX),
                    max_retries=settings.TOOL_RETRY_MAX,
                    base_backoff=settings.TOOL_RETRY_BACKOFF_S,
                )
            )
        except CircuitOpenError as e:
            last_event = ToolExecEvent(
                trace_id=trace_id or "",
                session_id=session_id, user_id=user_id, tool_name=tool_name,
                args=args, started_at=time.time(), ended_at=time.time(),
                latency_ms=0, status="rejected", error=str(e),
                circuit_state="open",
            )
        except Exception as e:  # noqa: BLE001
            if last_event is None:
                last_event = ToolExecEvent(
                    trace_id=trace_id or "",
                    session_id=session_id, user_id=user_id, tool_name=tool_name,
                    args=args, started_at=time.time(), ended_at=time.time(),
                    latency_ms=0, status="error", error=str(e)[:500],
                )

        assert last_event is not None
        async with self._get_lock():
            self._events.append(last_event)

        if last_event.status == "ok":
            return last_event.output_excerpt
        return f"出错: {last_event.error or last_event.status}"

    def drain_events(self) -> List[ToolExecEvent]:
        evs = self._events[:]
        self._events.clear()
        return evs

    def get_schemas(self):
        return _legacy_registry.get_schemas()


# 全局单例
registry_v2 = ToolRegistryV2()