"""P4: 用户 feedback + 同一 session 内 alternative SQL 构造 DPO pair。"""
from typing import Optional
from backend.core.contracts import FlywheelSample


def build_pair(
    trace_id: str,
    rating: str,
    sql: str,
    counter_sql: Optional[str] = None,
    nl: str = "",
    schema: Optional[dict] = None,
) -> dict:
    # DPO 训练对必须有两端;counter_sql 缺失则返回空,跳过写入
    if not counter_sql:
        return {}
    if rating == "up":
        preferred, rejected = sql, counter_sql
    elif rating == "down":
        preferred, rejected = counter_sql, sql
    else:
        return {}
    return FlywheelSample(
        task="preference",
        nl=nl,
        schema=schema or {},
        preferred_sql=preferred,
        rejected_sql=rejected,
        source="feedback",
        trace_id=f"pref::{trace_id}",
    ).model_dump(mode="json")
