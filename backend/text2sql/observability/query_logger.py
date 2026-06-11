"""
P10: QueryLogger — 写 query_log 表。

单条 INSERT 到 query_log 表(P6 DDL 已有,IF NOT EXISTS)。
失败不致命(降级只打日志)。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from backend.core.logger import logger
from backend.services.memory.database import db


class QueryLogger:
    """query_log 落库。"""

    def __init__(self) -> None:
        pass

    async def log(
        self,
        result: Any,  # QueryOrchestratorResult
        request_id: str,
        user_id: str,
        session_id: Optional[str] = None,
    ) -> None:
        """
        主入口 — 失败不致命。
        """
        try:
            # 提取字段(防御性访问)
            latency = getattr(result, "latency_detail", {}) or {}
            matched_entities = getattr(result, "matched_entities", []) or []
            # 简化处理:尽量覆盖字段
            payload: Dict[str, Any] = {
                "request_id": request_id,
                "session_id": session_id or "",
                "user_id": user_id,
                "original_question": getattr(result, "original_question", "") or "",
                "normalized_question": getattr(result, "normalized_question", "") or "",
                "channel": getattr(result, "channel", "") or "",
                "matched_entities": json.dumps(matched_entities, ensure_ascii=False, default=str),
                "retrieved_nodes": json.dumps(
                    getattr(result, "retrieved_nodes", []) or [],
                    ensure_ascii=False,
                    default=str,
                ),
                "selected_tables": json.dumps(
                    getattr(result, "selected_tables", []) or [],
                    ensure_ascii=False,
                ),
                "selected_columns": json.dumps(
                    getattr(result, "selected_columns", []) or [],
                    ensure_ascii=False,
                ),
                "selected_metrics": json.dumps(
                    getattr(result, "selected_metrics", []) or [],
                    ensure_ascii=False,
                ),
                "join_path": json.dumps(
                    getattr(result, "join_path", []) or [],
                    ensure_ascii=False,
                ),
                "generated_sql": getattr(result, "generated_sql", "") or "",
                "final_sql": getattr(result, "final_sql", "") or "",
                "execution_status": getattr(result, "state", "") or "",
                "result_summary": json.dumps(
                    getattr(result, "result_summary", {}) or {},
                    ensure_ascii=False,
                    default=str,
                ),
                "error_type": getattr(result, "error_type", None),
                "latency_detail": json.dumps(latency, ensure_ascii=False, default=str),
                "graph_version": getattr(result, "graph_version", "") or "",
                "model_name": getattr(result, "model_name", "") or "",
            }

            # 字段名跟 DDL 一致,直接用 ON CONFLICT 覆盖
            # 用 execute() 而非 execute_write():这是写操作但不需要 RETURNING 行
            await db.execute(
                """
                INSERT INTO query_log (
                    request_id, session_id, user_id, original_question, normalized_question,
                    channel, matched_entities, retrieved_nodes,
                    selected_tables, selected_columns, selected_metrics, join_path,
                    generated_sql, final_sql, execution_status, result_summary,
                    error_type, latency_detail, graph_version, model_name
                ) VALUES (
                    :request_id, :session_id, :user_id, :original_question, :normalized_question,
                    :channel, CAST(:matched_entities AS JSONB), CAST(:retrieved_nodes AS JSONB),
                    CAST(:selected_tables AS JSONB), CAST(:selected_columns AS JSONB),
                    CAST(:selected_metrics AS JSONB), CAST(:join_path AS JSONB),
                    :generated_sql, :final_sql, :execution_status, CAST(:result_summary AS JSONB),
                    :error_type, CAST(:latency_detail AS JSONB), :graph_version, :model_name
                )
                ON CONFLICT (request_id) DO UPDATE SET
                    execution_status = EXCLUDED.execution_status,
                    final_sql = EXCLUDED.final_sql,
                    result_summary = EXCLUDED.result_summary,
                    error_type = EXCLUDED.error_type,
                    latency_detail = EXCLUDED.latency_detail
                """,
                payload,
            )
        except Exception as e:
            # 不致命
            logger.warning(f"QueryLogger: 落库失败(已吞): {e}")
