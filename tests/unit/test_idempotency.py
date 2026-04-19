"""
幂等存储单元测试 (B-9)。
"""
import pytest
from unittest.mock import AsyncMock, patch

from backend.api.idempotency import IdempotencyStore


@pytest.mark.asyncio
async def test_get_hit():
    store = IdempotencyStore()

    fake_client = AsyncMock()
    fake_client.get = AsyncMock(return_value='{"status_code": 200, "body": "ok"}')

    with patch.object(store, "_client", return_value=fake_client):
        result = await store.get("idempotency:alice:POST:/x:abc")

    assert result == {"status_code": 200, "body": "ok"}


@pytest.mark.asyncio
async def test_get_miss():
    store = IdempotencyStore()

    fake_client = AsyncMock()
    fake_client.get = AsyncMock(return_value=None)

    with patch.object(store, "_client", return_value=fake_client):
        result = await store.get("idempotency:alice:POST:/x:abc")

    assert result is None


@pytest.mark.asyncio
async def test_try_lock_success():
    """SETNX 成功 → 拿到锁"""
    store = IdempotencyStore()

    fake_client = AsyncMock()
    fake_client.set = AsyncMock(return_value=True)

    with patch.object(store, "_client", return_value=fake_client):
        locked = await store.try_lock("key1", ttl=30)

    assert locked is True
    fake_client.set.assert_awaited_once()
    # 验证 NX + EX 参数
    call_kwargs = fake_client.set.await_args.kwargs
    assert call_kwargs.get("nx") is True
    assert call_kwargs.get("ex") == 30


@pytest.mark.asyncio
async def test_try_lock_contended():
    """SETNX 失败 → 并发同 key"""
    store = IdempotencyStore()

    fake_client = AsyncMock()
    fake_client.set = AsyncMock(return_value=None)  # Redis SET NX 失败返回 None

    with patch.object(store, "_client", return_value=fake_client):
        locked = await store.try_lock("key1", ttl=30)

    assert locked is False


@pytest.mark.asyncio
async def test_try_lock_fail_open_on_error():
    """Redis 异常时放行"""
    store = IdempotencyStore()

    fake_client = AsyncMock()
    fake_client.set = AsyncMock(side_effect=Exception("boom"))

    with patch.object(store, "_client", return_value=fake_client):
        locked = await store.try_lock("key1", ttl=30)

    # fail-open：异常时返回 True 避免死锁
    assert locked is True


@pytest.mark.asyncio
async def test_set_response():
    store = IdempotencyStore()

    fake_client = AsyncMock()
    fake_client.set = AsyncMock(return_value=True)

    snapshot = {"status_code": 201, "headers": {}, "body": '{"ok":1}'}

    with patch.object(store, "_client", return_value=fake_client):
        ok = await store.set("key1", snapshot, ttl=300)

    assert ok is True
    # 验证 json 序列化 + TTL
    call_args = fake_client.set.await_args
    assert call_args.kwargs.get("ex") == 300
