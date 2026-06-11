"""
P3: FlywheelConsumer decodes sql.trace / feedback events.
"""
from backend.services.kafka_consumer import FlywheelConsumer
from backend.core.contracts import SqlTraceEvent, FeedbackEvent


def test_consumer_decodes_sql_trace():
    payload = {
        "trace_id": "t1", "session_id": "s1", "nl": "x", "user_id": None,
        "table_set": [], "columns": [], "row_count": 0, "exec_ms": 0,
        "status": "ok", "exec_error": None, "verdict": "correct",
        "verdict_source": None, "confidence": None,
        "generated_sql": "SELECT 1",
    }
    out = FlywheelConsumer._decode("sql.trace", payload)
    assert isinstance(out, SqlTraceEvent)
    assert out.generated_sql == "SELECT 1"


def test_consumer_decodes_feedback():
    payload = {
        "trace_id": "t2", "session_id": "s2", "user_id": "u1",
        "message_id": "m1", "rating": "up", "comment": None,
    }
    out = FlywheelConsumer._decode("feedback.events", payload)
    assert isinstance(out, FeedbackEvent)
    assert out.rating == "up"


def test_consumer_unknown_topic_returns_none():
    assert FlywheelConsumer._decode("unknown.topic", {}) is None
