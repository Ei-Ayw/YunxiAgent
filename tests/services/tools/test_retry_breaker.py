import asyncio
import pytest
from backend.services.tools.retry import retry_async
from backend.services.tools.circuit_breaker import CircuitBreaker, CircuitOpenError


def test_retry_succeeds_after_transient():
    calls = {"n": 0}
    async def flaky():
        calls["n"] += 1
        if calls["n"] < 2:
            raise ConnectionError("boom")
        return 42
    result = asyncio.run(retry_async(flaky, max_retries=2, base_backoff=0.01))
    assert result == 42
    assert calls["n"] == 2


def test_circuit_breaker_opens_after_threshold():
    cb = CircuitBreaker(name="x", fail_threshold=2, cooldown_s=10)
    async def always_fail():
        raise RuntimeError("nope")
    async def runner():
        for _ in range(2):
            try:
                await cb.call(always_fail)
            except RuntimeError:
                pass
        with pytest.raises(CircuitOpenError):
            await cb.call(always_fail)
    asyncio.run(runner())


def test_circuit_breaker_recovers_after_cooldown():
    cb = CircuitBreaker(name="y", fail_threshold=1, cooldown_s=0)
    async def fail():
        raise RuntimeError("x")
    async def succeed():
        return 99
    async def runner():
        with pytest.raises(RuntimeError):
            await cb.call(fail)
        # cooldown_s=0 means after first failure, state becomes half_open
        # one success closes it again
        r = await cb.call(succeed)
        assert r == 99
    asyncio.run(runner())