"""
P3: centralize Kafka topic name lookups.
"""
from backend.core.config import settings
from backend.services.kafka_topics import topic_for


def test_topic_for_archive():
    assert topic_for("archive") == settings.KAFKA_TOPIC_ARCHIVE


def test_topic_for_feedback():
    assert topic_for("feedback") == settings.KAFKA_TOPIC_FEEDBACK


def test_topic_for_sql_trace():
    assert topic_for("sql_trace") == settings.KAFKA_TOPIC_SQL_TRACE


def test_topic_for_dlq():
    assert topic_for("dlq") == settings.KAFKA_DLQ_TOPIC


def test_topic_for_unknown_raises():
    import pytest
    with pytest.raises(ValueError):
        topic_for("nope")
