"""
P10: KafkaEmitter — SqlTraceEvent 推 Kafka。

用 F0 contracts.SqlTraceEvent Pydantic v2 模型 →
model_dump(mode="json") → kafka_producer.publish_json(topic, key, value)。

失败不致命(降级打日志)。
"""
from __future__ import annotations

from typing import Any, Optional

from backend.core.config import settings
from backend.core.contracts import SqlTraceEvent
from backend.core.logger import logger
from backend.services.kafka_producer import kafka_producer


class KafkaEmitter:
    """SqlTraceEvent 推 Kafka 发射器。"""

    def __init__(self, topic: Optional[str] = None) -> None:
        # 默认 topic 用 settings.KAFKA_TOPIC_SQL_TRACE
        self.topic = topic or getattr(
            settings, "KAFKA_TOPIC_SQL_TRACE", "sql.trace"
        )

    async def emit_sql_trace(
        self,
        result: Any,  # QueryOrchestratorResult
        request_id: str,
        user_id: str,
        session_id: Optional[str] = None,
    ) -> bool:
        """
        主入口。

        :return: True 已送 Kafka;False 降级失败
        """
        try:
            # 构造 SqlTraceEvent — 防御性字段访问
            latency = getattr(result, "latency_detail", {}) or {}
            exec_ms = int(latency.get("total_ms", 0) or 0)
            row_count = 0
            read_only = getattr(result, "read_only_result", None)
            if read_only is not None:
                row_count = int(getattr(read_only, "row_count", 0) or 0)
            state = getattr(result, "state", "") or ""
            error_type = getattr(result, "error_type", None)
            if state in ("ok", "executed", "ANSWER_RENDERED", "RESULT_VALIDATED", "QUERY_EXECUTED"):
                status: str = "ok"
            elif state in ("SQL_REJECTED", "rejected"):
                status = "safety_reject"
            elif state in ("SQL_EXECUTION_FAILED", "QUERY_TIMEOUT", "NO_RESULT", "NEED_CLARIFICATION"):
                status = "sql_error"
            else:
                status = "no_table"

            event = SqlTraceEvent(
                trace_id=request_id,
                session_id=session_id or "",
                user_id=user_id,
                nl=getattr(result, "original_question", "") or "",
                table_set=list(getattr(result, "selected_tables", []) or []),
                columns=list(getattr(result, "selected_columns", []) or []),
                generated_sql=getattr(result, "final_sql", "") or "",
                exec_ms=exec_ms,
                row_count=row_count,
                status=status,  # type: ignore[arg-type]
                exec_error=error_type,
                verdict="unknown",  # 用户未反馈,默认 unknown
                verdict_source="exec_only",
                confidence=0.0,
            )
            payload = event.model_dump(mode="json")
            ok = await kafka_producer.publish_json(
                topic=self.topic, key=request_id, value=payload
            )
            return bool(ok)
        except Exception as e:
            logger.warning(f"KafkaEmitter: emit 失败(已吞): {e}")
            return False
