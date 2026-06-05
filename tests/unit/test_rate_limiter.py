"""
限流器单元测试 (B-8)。

覆盖:
- 滑动窗口放行：Lua 返回 {1, N} → (True, N)
- 滑动窗口拦截：Lua 返回 {0, 0} → (False, 0)
- Redis 异常：Fail-closed 抛 RateLimiterUnavailable (P0-4 安全修复)
"""
import pytest
from unittest.mock import AsyncMock, patch

from backend.api.rate_limiter import RateLimiter, RateLimiterUnavailable


@pytest.mark.asyncio
async def test_check_allowed():
    """窗口内未达上限，放行并返回剩余配额"""
    limiter = RateLimiter()

    fake_client = AsyncMock()
    fake_client.script_load = AsyncMock(return_value="fake_sha")
    fake_client.evalsha = AsyncMock(return_value=[1, 5])

    with patch.object(limiter, "_client", return_value=fake_client):
        allowed, remaining = await limiter.check("uid:alice", limit=10, window_sec=60)

    assert allowed is True
    assert remaining == 5
    fake_client.evalsha.assert_awaited_once()


@pytest.mark.asyncio
async def test_check_blocked():
    """窗口内已达上限，拦截"""
    limiter = RateLimiter()

    fake_client = AsyncMock()
    fake_client.script_load = AsyncMock(return_value="fake_sha")
    fake_client.evalsha = AsyncMock(return_value=[0, 0])

    with patch.object(limiter, "_client", return_value=fake_client):
        allowed, remaining = await limiter.check("uid:alice", limit=10, window_sec=60)

    assert allowed is False
    assert remaining == 0


@pytest.mark.asyncio
async def test_check_fail_closed_on_redis_error():
    """Redis 异常时 fail-closed 抛 RateLimiterUnavailable (P0-4 安全修复)"""
    import redis.asyncio as redis

    limiter = RateLimiter()

    fake_client = AsyncMock()
    fake_client.script_load = AsyncMock(side_effect=redis.ConnectionError("boom"))

    with patch.object(limiter, "_client", return_value=fake_client):
        with pytest.raises(RateLimiterUnavailable):
            await limiter.check("uid:alice", limit=10, window_sec=60)


@pytest.mark.asyncio
async def test_script_sha_cached():
    """Lua 脚本只应 load 一次，后续复用 SHA"""
    limiter = RateLimiter()

    fake_client = AsyncMock()
    fake_client.script_load = AsyncMock(return_value="fake_sha")
    fake_client.evalsha = AsyncMock(return_value=[1, 3])

    with patch.object(limiter, "_client", return_value=fake_client):
        await limiter.check("uid:a", 10, 60)
        await limiter.check("uid:b", 10, 60)
        await limiter.check("uid:c", 10, 60)

    assert fake_client.script_load.await_count == 1
    assert fake_client.evalsha.await_count == 3
