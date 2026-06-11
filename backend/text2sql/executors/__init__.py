"""
P10: Executors — 只读执行器。

- ReadOnlyExecutor : 强化只读执行器(SET LOCAL + READ ONLY + 行数限制)
- ReadOnlyResult   : 执行结果(Pydantic v2)
- ReadOnlyExecutionError : 异常(error_type 字段)

包装 backend.services.sql_executor,不重写。
"""
from __future__ import annotations

from backend.text2sql.executors.readonly_executor import (
    ReadOnlyExecutor,
    ReadOnlyResult,
    ReadOnlyExecutionError,
    readonly_executor,
)

__all__ = [
    "ReadOnlyExecutor",
    "ReadOnlyResult",
    "ReadOnlyExecutionError",
    "readonly_executor",
]
