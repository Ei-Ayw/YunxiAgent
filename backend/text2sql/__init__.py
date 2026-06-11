"""
P6-P10: Text-to-SQL 顶层包。

子模块:
  - schemas     : 业务表 DDL + 迁移
  - generation  : 业务数据生成器
  - retrieval   : Schema Graph + 在线检索
  - intent      : 意图路由 + 模板
  - prompts     : Prompt Builder
  - inference   : MLX / Mock / SqlExtractor
  - guard       : SqlGlotValidator + ExplainChecker
  - executors   : ReadOnlyExecutor
  - validation  : ResultValidator + ResponseRenderer
  - observability: QueryLogger + Prometheus + Kafka
  - orchestrator: 顶层状态机

P10 状态机单例: query_orchestrator
"""
from __future__ import annotations

__version__ = "0.10.0"

from backend.text2sql.orchestrator import (
    QueryOrchestrator,
    QueryOrchestratorResult,
    State,
    query_orchestrator,
)

__all__ = [
    "__version__",
    "QueryOrchestrator",
    "QueryOrchestratorResult",
    "State",
    "query_orchestrator",
]
