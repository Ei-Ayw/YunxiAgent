"""P1: 指数退避重试,只对 transient 异常重试。"""
import asyncio
import random
from typing import Awaitable, Callable, TypeVar, Tuple, Type

T = TypeVar("T")

# 业务异常:ValueError / PermissionError / KeyError 等不该重试
TRANSIENT_EXCEPTIONS: Tuple[Type[BaseException], ...] = (
    ConnectionError, TimeoutError, asyncio.TimeoutError,
)


async def retry_async(
    fn: Callable[[], Awaitable[T]],
    max_retries: int = 2,
    base_backoff: float = 0.5,
    exceptions: Tuple[Type[BaseException], ...] = TRANSIENT_EXCEPTIONS,
) -> T:
    last_exc: BaseException | None = None
    for attempt in range(max_retries + 1):
        try:
            return await fn()
        except exceptions as e:
            last_exc = e
            if attempt >= max_retries:
                break
            # 0.5, 1.0, 2.0 ... + ±20% jitter
            sleep_s = base_backoff * (2 ** attempt) * (0.8 + 0.4 * random.random())
            await asyncio.sleep(sleep_s)
    assert last_exc is not None
    raise last_exc