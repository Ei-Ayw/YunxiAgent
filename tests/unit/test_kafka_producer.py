"""
Kafka 归档生产者单元测试 (B-7)。

策略：用 unittest.mock 替代 AIOKafkaProducer，验证业务层 behavior，
无需真实 Kafka 服务依赖。
"""
import pytest
from unittest.mock import AsyncMock, patch, MagicMock

from backend.services.kafka_producer import KafkaArchiveProducer


@pytest.mark.asyncio
async def test_publish_without_start():
    """未 start → publish 应返回 False，业务层可 fallback"""
    producer = KafkaArchiveProducer()
    ok = await producer.publish_archive("u1", "s1", "summary")
    assert ok is False


@pytest.mark.asyncio
async def test_start_disabled():
    """KAFKA_ENABLED=False → start 不创建真实 producer"""
    with patch("backend.services.kafka_producer.settings") as mock_settings:
        mock_settings.KAFKA_ENABLED = False

        producer = KafkaArchiveProducer()
        await producer.start()

        assert producer._producer is None
        assert producer._started is False


@pytest.mark.asyncio
async def test_publish_success():
    """已 start → publish 成功返回 True，并调用 send_and_wait"""
    producer = KafkaArchiveProducer()

    fake_inner = AsyncMock()
    fake_inner.send_and_wait = AsyncMock(return_value=None)
    producer._producer = fake_inner
    producer._started = True

    with patch("backend.services.kafka_producer.settings") as mock_settings:
        mock_settings.KAFKA_ARCHIVE_TOPIC = "memory.archive"

        ok = await producer.publish_archive(
            user_id="u1",
            session_id="s1",
            summary_text="this is a summary",
            topic="python agent",
        )

    assert ok is True
    fake_inner.send_and_wait.assert_awaited_once()
    call_args = fake_inner.send_and_wait.await_args
    assert call_args.args[0] == "memory.archive"
    # key 用 session_id 做分区
    assert call_args.kwargs.get("key") == b"s1"
    payload = call_args.kwargs.get("value")
    assert payload["user_id"] == "u1"
    assert payload["retry_count"] == 0


@pytest.mark.asyncio
async def test_publish_kafka_error_returns_false():
    """Kafka 发送抛异常 → 返回 False，不抛给上层"""
    from aiokafka.errors import KafkaError

    producer = KafkaArchiveProducer()

    fake_inner = AsyncMock()
    fake_inner.send_and_wait = AsyncMock(side_effect=KafkaError("boom"))
    producer._producer = fake_inner
    producer._started = True

    ok = await producer.publish_archive("u1", "s1", "summary")
    assert ok is False


@pytest.mark.asyncio
async def test_stop_graceful():
    producer = KafkaArchiveProducer()

    fake_inner = AsyncMock()
    fake_inner.stop = AsyncMock()
    producer._producer = fake_inner
    producer._started = True

    await producer.stop()

    fake_inner.stop.assert_awaited_once()
    assert producer._producer is None
    assert producer._started is False
