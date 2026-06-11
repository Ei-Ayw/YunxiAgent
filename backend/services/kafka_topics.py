"""P3: 集中管理 Kafka topic 名,避免散落硬编码。"""
from backend.core.config import settings

_TOPIC_MAP = {
    "archive": settings.KAFKA_TOPIC_ARCHIVE,
    "feedback": settings.KAFKA_TOPIC_FEEDBACK,
    "sql_trace": settings.KAFKA_TOPIC_SQL_TRACE,
    "dlq": settings.KAFKA_DLQ_TOPIC,
}


def topic_for(name: str) -> str:
    """Return the configured Kafka topic for a given alias.

    Args:
        name: short alias (archive / feedback / sql_trace / dlq)

    Returns:
        The full topic name from settings.

    Raises:
        ValueError: when ``name`` is not a known alias.
    """
    if name not in _TOPIC_MAP:
        raise ValueError(f"未知 topic 别名: {name},允许: {list(_TOPIC_MAP)}")
    return _TOPIC_MAP[name]
