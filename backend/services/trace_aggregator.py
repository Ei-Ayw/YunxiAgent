"""
P3: 跨轨道事件汇聚 -> Kafka。
所有 Kafka 序列化走这里,失败一律进 DLQ。
"""
import json
import logging
from typing import List, Sequence

from backend.core.config import settings
from backend.core.contracts import (
    ToolExecEvent, SqlTraceEvent, ArchiveEvent, FeedbackEvent,
)
from backend.core.obs import fmt_track
from backend.services.kafka_topics import topic_for

logger = logging.getLogger("yunxi.p3")


def _to_jsonable(ev) -> dict:
    """Serialize a Pydantic v2 event to a JSON-safe dict."""
    return ev.model_dump(mode="json")


class TraceAggregator:
    """Aggregates P1/P2/P3 events and pushes them to Kafka.

    The underlying producer must expose an async ``publish_json(topic, key, value) -> bool``
    method (typically a thin wrapper around ``aiokafka``'s ``send_and_wait``).

    On any publish failure (False return *or* exception), the event is sent to the DLQ
    topic. If the DLQ send itself raises, the event is dropped (best-effort: we never
    block the caller for observability).
    """

    def __init__(self, producer=None):
        self._producer = producer

    async def _ensure_producer(self):
        if self._producer is None:
            from backend.services.kafka_producer import kafka_producer
            self._producer = kafka_producer

    # ------------------------------------------------------------------ public

    async def publish_tool_events(self, events: Sequence[ToolExecEvent]) -> bool:
        """Publish a batch of ToolExecEvent items to the sql_trace topic.

        Tool execution events share the sql_trace topic — downstream consumers
        (P4) can filter by event-type field if needed.
        """
        return await self._batch_publish(
            topic=topic_for("sql_trace"), events=events,
        )

    async def publish_sql_traces(self, events: Sequence[SqlTraceEvent]) -> bool:
        return await self._batch_publish(
            topic=topic_for("sql_trace"), events=events,
        )

    async def publish_archive(self, ev: ArchiveEvent) -> bool:
        return await self._single_publish(topic_for("archive"), ev)

    async def publish_feedback(self, ev: FeedbackEvent) -> bool:
        return await self._single_publish(topic_for("feedback"), ev)

    # ------------------------------------------------------------------ internal

    async def _batch_publish(self, topic: str, events: Sequence) -> bool:
        if not events:
            return True
        await self._ensure_producer()
        ok_all = True
        for ev in events:
            try:
                ok = await self._producer.publish_json(
                    topic=topic,
                    key=str(getattr(ev, "trace_id", "") or ""),
                    value=_to_jsonable(ev),
                )
                if not ok:
                    ok_all = False
                    await self._send_dlq(ev, "publish_json returned False")
            except Exception as e:
                logger.warning(fmt_track("P3", f"publish {topic} 失败: {e}"))
                await self._send_dlq(ev, str(e))
                ok_all = False
        return ok_all

    async def _single_publish(self, topic: str, ev) -> bool:
        await self._ensure_producer()
        try:
            ok = await self._producer.publish_json(
                topic=topic,
                key=str(getattr(ev, "trace_id", "") or getattr(ev, "session_id", "")),
                value=_to_jsonable(ev),
            )
            if not ok:
                await self._send_dlq(ev, "publish_json returned False")
                return False
            return True
        except Exception as e:
            logger.warning(fmt_track("P3", f"publish {topic} 失败: {e}"))
            await self._send_dlq(ev, str(e))
            return False

    async def _send_dlq(self, ev, reason: str) -> None:
        try:
            payload = {
                "reason": reason,
                "event": _to_jsonable(ev) if hasattr(ev, "model_dump") else str(ev),
            }
            await self._producer.publish_json(
                topic=topic_for("dlq"), key="dlq", value=payload,
            )
        except Exception:
            logger.exception(fmt_track("P3", "DLQ 投递失败,事件丢失"))


trace_aggregator = TraceAggregator()
