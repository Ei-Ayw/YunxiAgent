"""
P10: Guard — SQL 安全校验 + EXPLAIN 成本检查。

- SqlGlotValidator : AST 静态安全校验(表/列/函数/LIMIT/复杂度)
- ExplainChecker    : EXPLAIN (FORMAT JSON) 预检,plan 层面 reject
- ValidationResult  : SqlGlotValidator 输出
- ExplainResult     : ExplainChecker 输出
- ReadOnlyExecutor / ReadOnlyResult : 见 backend.text2sql.executors

Py3.9 兼容:全 Optional[X]
"""
from __future__ import annotations

from backend.text2sql.guard.sqlglot_validator import (
    SqlGlotValidator,
    ValidationResult,
)
from backend.text2sql.guard.explain_checker import (
    ExplainChecker,
    ExplainResult,
)

__all__ = [
    "SqlGlotValidator",
    "ValidationResult",
    "ExplainChecker",
    "ExplainResult",
]
