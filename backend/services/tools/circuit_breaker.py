"""P1: 熔断器(per-tool 单例)。"""
import asyncio
import time
from typing import Awaitable, Callable, Optional, TypeVar
from backend.core.config import settings

T = TypeVar("T")


class CircuitOpenError(RuntimeError):
    pass


class CircuitBreaker:
    def __init__(
        self,
        name: str,
        fail_threshold: Optional[int] = None,
        cooldown_s: Optional[int] = None,
    ):
        self.name = name
        self.fail_threshold = (
            fail_threshold if fail_threshold is not None
            else settings.TOOL_CIRCUIT_FAIL_THRESHOLD
        )
        self.cooldown_s = (
            cooldown_s if cooldown_s is not None
            else settings.TOOL_CIRCUIT_COOLDOWN_S
        )
        self._fail_count = 0
        self._opened_at: Optional[float] = None
        self._lock: Optional[asyncio.Lock] = None

    def _get_lock(self) -> asyncio.Lock:
        # Python 3.9 requires a running loop to create asyncio.Lock; defer to call-time.
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    @property
    def state(self) -> str:
        if self._opened_at is None:
            return "closed"
        if time.time() - self._opened_at >= self.cooldown_s:
            return "half_open"
        return "open"

    async def call(self, fn: Callable[[], Awaitable[T]]) -> T:
        async with self._get_lock():
            if self.state == "open":
                raise CircuitOpenError(f"circuit {self.name} is open")
        try:
            result = await fn()
        except Exception:
            await self._on_fail()
            raise
        else:
            await self._on_success()
            return result

    async def _on_fail(self) -> None:
        async with self._get_lock():
            self._fail_count += 1
            if self._fail_count >= self.fail_threshold and self._opened_at is None:
                self._opened_at = time.time()

    async def _on_success(self) -> None:
        async with self._get_lock():
            self._fail_count = 0
            self._opened_at = None