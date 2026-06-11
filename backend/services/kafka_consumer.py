"""
P3: flywheel-builder consumer。
订阅 sql.trace / feedback.events,解码成 Pydantic,
调用 P4 的回调(由 P4 在 main 里注入)。
"""
import asyncio
import json
import logging
from typing import Callable, Awaitable, Optional, Dict, Any

from backend.core.config import settings
from backend.core.contracts import SqlTraceEvent, FeedbackEvent
from backend.core.obs import fmt_track
from backend.services.kafka_topics import topic_for

logger = logging.getLogger("yunxi.p3")


class FlywheelConsumer:
    """Consume sql.trace / feedback.events topics and dispatch to callbacks.

    The callbacks ``on_sql_trace`` and ``on_feedback`` are injected at construction
    time (typically from ``main.py`` lifespan, where P4 / P3 are wired together).
    Decoding is a pure function (``_decode``) so it is unit-testable without
    requiring a live Kafka broker.
    """

    def __init__(
        self,
        on_sql_trace: Optional[Callable[[SqlTraceEvent], Awaitable[None]]] = None,
        on_feedback: Optional[Callable[[FeedbackEvent], Awaitable[None]]] = None,
    ):
        self.on_sql_trace: Optional[Callable[[SqlTraceEvent], Awaitable[None]]] = on_sql_trace
        self.on_feedback: Optional[Callable[[FeedbackEvent], Awaitable[None]]] = on_feedback
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()

    @staticmethod
    def _decode(topic: str, raw: Dict[str, Any]):
        """Decode a raw Kafka payload into a typed contract event.

        Returns ``None`` for topics we do not understand — callers should skip them.
        """
        if topic == topic_for("sql_trace"):
            return SqlTraceEvent.model_validate(raw)
        if topic == topic_for("feedback"):
            return FeedbackEvent.model_validate(raw)
        return None

    async def start(self) -> None:
        """Run the consumer loop until ``stop()`` is called.

        If ``aiokafka`` is not installed the loop logs and returns silently —
        this keeps unit tests and minimal installs free of hard dependencies.
        """
        try:
            from aiokafka import AIOKafkaConsumer
        except ImportError:
            logger.warning(fmt_track("P3", "aiokafka 未安装,consumer 启动失败"))
            return

        consumer = AIOKafkaConsumer(
            topic_for("sql_trace"),
            topic_for("feedback"),
            bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
            group_id=settings.KAFKA_CONSUMER_GROUP_FLYWHEEL,
            enable_auto_commit=True,
        )
        await consumer.start()
        logger.info(fmt_track("P3", "flywheel consumer started"))
        self._stop.clear()
        try:
            async for msg in consumer:
                if self._stop.is_set():
                    break
                try:
                    raw = json.loads(msg.value)
                except Exception:
                    await self._send_dlq(msg, "json decode")
                    continue
                ev = self._decode(msg.topic, raw)
                if ev is None:
                    continue
                try:
                    if isinstance(ev, SqlTraceEvent) and self.on_sql_trace:
                        await self.on_sql_trace(ev)
                    elif isinstance(ev, FeedbackEvent) and self.on_feedback:
                        await self.on_feedback(ev)
                except Exception as e:
                    logger.exception(fmt_track("P3", f"handler 失败: {e}"))
        finally:
            await consumer.stop()

    def stop(self) -> None:
        """Signal the consumer loop to exit on the next message."""
        self._stop.set()

    @staticmethod
    async def _send_dlq(msg, reason: str) -> None:
        from backend.services.kafka_producer import kafka_producer
        try:
            await kafka_producer.publish_json(
                topic=topic_for("dlq"),
                key="decode-fail",
                value={"reason": reason, "raw": msg.value[:1024].decode("utf-8", errors="ignore")},
            )
        except Exception:
            logger.exception("DLQ 投递失败")
