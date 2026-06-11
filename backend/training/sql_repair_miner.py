"""
P4: 从 SqlTraceEvent(exec_error) + 后续的 retry-success 序列中,
构造 sql_repair 训练对。
"""
from typing import Dict, Any
from backend.core.contracts import FlywheelSample


def make_repair_pair(
    nl: str, bad_sql: str, good_sql: str, error: str
) -> Dict[str, Any]:
    return FlywheelSample(
        task="sql_repair",
        nl=nl,
        schema={},
        sql="",
        preferred_sql=good_sql,
        rejected_sql=bad_sql,
        source="archive",
        trace_id=f"repair::{hash((nl, bad_sql)) & 0xffffffff}",
    ).model_dump(mode="json")
