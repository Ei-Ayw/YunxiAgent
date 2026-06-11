"""
P4: 把 SqlTraceEvent + SqlVerdict 持久化到 PG 训练表。
要求: batch insert + 幂等(同一 trace_id 不重复)。
"""
import asyncio
import json
import logging
from typing import Dict, Any, List, Optional

from backend.core.config import settings
from backend.core.contracts import SqlTraceEvent, SqlVerdict, FlywheelSample
from backend.core.obs import fmt_track

logger = logging.getLogger("yunxi.p4")


DDL_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS flywheel_samples (
        id SERIAL PRIMARY KEY,
        task TEXT NOT NULL,
        nl TEXT NOT NULL,
        schema_json JSONB,
        sql TEXT,
        preferred_sql TEXT,
        rejected_sql TEXT,
        reward REAL,
        source TEXT,
        trace_id TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT uq_flywheel_trace UNIQUE (trace_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_flywheel_task ON flywheel_samples (task)",
    "CREATE INDEX IF NOT EXISTS idx_flywheel_created ON flywheel_samples (created_at DESC)",
]


_pending: List[FlywheelSample] = []
_lock: Optional[asyncio.Lock] = None  # P3.9: defer lock to first await to avoid "no running loop"


def _get_lock() -> asyncio.Lock:
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


async def ensure_table() -> None:
    """确保 flywheel_samples 表存在(在 P4.7 也已加到 database.initialize_tables 顶层,
    此函数可被独立启动脚本调用)。"""
    from backend.services.memory.database import db
    for stmt in DDL_STATEMENTS:
        await db.execute(stmt)


async def persist_sql_trace_sample(
    ev: SqlTraceEvent, verdict: Optional[SqlVerdict] = None
) -> int:
    """缓存 1 条 FlywheelSample。返回当前 buffer 大小。"""
    sample = FlywheelSample(
        task="text2sql",
        nl=ev.nl,
        schema={"tables": ev.table_set, "columns": ev.columns},
        sql=ev.generated_sql,
        reward=verdict.confidence if verdict else None,
        source="archive",
        trace_id=ev.trace_id,
    )
    async with _get_lock():
        _pending.append(sample)
    return len(_pending)


async def on_sql_trace_event(ev: SqlTraceEvent) -> None:
    """P3 回调入口:P4 接到 SqlTraceEvent 就缓存,稍后批量落盘。"""
    await persist_sql_trace_sample(ev)


async def flush_pending_samples() -> Dict[str, int]:
    """批量 INSERT,单次最多 settings.FLYWHEEL_MIN_SAMPLES_BATCH。

    为避免修改 db.execute_write 签名,采用逐行写入(对 batch<=64 的场景
    性能足够),失败时回滚到 _pending 头部。"""
    from backend.services.memory.database import db

    async with _get_lock():
        batch = _pending[: settings.FLYWHEEL_MIN_SAMPLES_BATCH]
        _pending[: len(batch)] = []

    if not batch:
        return {"flushed": 0}

    insert_sql = (
        "INSERT INTO flywheel_samples "
        "(task, nl, schema_json, sql, preferred_sql, rejected_sql, "
        " reward, source, trace_id) VALUES "
        "(:task, :nl, CAST(:schema AS JSONB), :sql, :preferred_sql, "
        " :rejected_sql, :reward, :source, :trace_id) "
        "ON CONFLICT (trace_id) DO NOTHING"
    )
    rows = [
        {
            "task": s.task, "nl": s.nl,
            "schema": json.dumps(s.schema, ensure_ascii=False),
            "sql": s.sql, "preferred_sql": s.preferred_sql,
            "rejected_sql": s.rejected_sql, "reward": s.reward,
            "source": s.source, "trace_id": s.trace_id,
        }
        for s in batch
    ]
    try:
        # 逐行写入,兼容现有 execute_write(dict) 签名
        for row in rows:
            await db.execute_write(insert_sql, row)
        logger.info(fmt_track("P4", f"flushed {len(rows)} samples"))
        return {"flushed": len(rows)}
    except Exception as e:
        logger.warning(fmt_track("P4", f"flush 失败,回滚: {e}"))
        async with _get_lock():
            _pending[:0] = batch
        raise
