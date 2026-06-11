"""
P3: TraceAggregator pushes events to Kafka with DLQ fallback.
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock
from backend.services.trace_aggregator import TraceAggregator
from backend.core.contracts import ToolExecEvent, SqlTraceEvent, ArchiveEvent, FeedbackEvent


def test_aggregator_publishes_tool_events():
    fake_producer = MagicMock()
    fake_producer.publish_json = AsyncMock(return_value=True)
    agg = TraceAggregator(producer=fake_producer)
    events = [
        ToolExecEvent(
            trace_id="t1", session_id="s1", tool_name="x",
            args={}, started_at=0.0, ended_at=0.1, status="ok",
        )
    ]
    ok = asyncio.run(agg.publish_tool_events(events))
    assert ok is True
    fake_producer.publish_json.assert_awaited_once()
    # topic is sql_trace for ToolExecEvent (overloaded), key from trace_id
    args, kwargs = fake_producer.publish_json.call_args
    assert kwargs["topic"] == "sql.trace"
    assert kwargs["key"] == "t1"


def test_aggregator_publishes_sql_traces():
    fake_producer = MagicMock()
    fake_producer.publish_json = AsyncMock(return_value=True)
    agg = TraceAggregator(producer=fake_producer)
    ev = SqlTraceEvent(
        trace_id="t2", session_id="s2", nl="x", generated_sql="SELECT 1",
        status="ok",
    )
    ok = asyncio.run(agg.publish_sql_traces([ev]))
    assert ok is True


def test_aggregator_publishes_archive_and_feedback():
    fake_producer = MagicMock()
    fake_producer.publish_json = AsyncMock(return_value=True)
    agg = TraceAggregator(producer=fake_producer)
    arch = ArchiveEvent(trace_id="t3", session_id="s3", user_id="u1", summary_text="hi")
    fb = FeedbackEvent(trace_id="t4", session_id="s4", user_id="u1", message_id="m1", rating="up")
    ok_a = asyncio.run(agg.publish_archive(arch))
    ok_f = asyncio.run(agg.publish_feedback(fb))
    assert ok_a is True and ok_f is True
    # 2 publish calls total
    assert fake_producer.publish_json.await_count == 2


def test_aggregator_dlq_on_publish_failure():
    fake_producer = MagicMock()
    fake_producer.publish_json = AsyncMock(side_effect=[False, True])  # first fails, DLQ succeeds
    agg = TraceAggregator(producer=fake_producer)
    ev = ToolExecEvent(
        trace_id="t5", session_id="s5", tool_name="x",
        args={}, started_at=0.0, ended_at=0.1, status="error",
    )
    ok = asyncio.run(agg.publish_tool_events([ev]))
    assert ok is False
    assert fake_producer.publish_json.await_count == 2
    # second call was DLQ
    dlq_args, dlq_kwargs = fake_producer.publish_json.call_args_list[1]
    assert dlq_kwargs["topic"] == "yunxi.dlq"
