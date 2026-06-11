"""
P8-B: Text-to-SQL Schema Graph 在线检索模块。

包内暴露:
    - HybridRetriever     : 关键词 + 向量 + 实体值 三路混合召回
    - SubgraphExpander    : 围绕种子节点做 2 跳子图扩展
    - PathPlanner         : 基于子图做 Join 路径规划 (Dijkstra / Steiner Tree)
    - MSchemaSerializer   : 把 Subgraph + JoinPath 渲染为 3B 模型可读的 M-Schema 文本
    - QueryContext        : 对外接口的 Pydantic v2 上下文容器
    - QueryContextBuilder : 串联上述 4 步,产出最终 QueryContext

子模块拆分:
    hybrid_retriever.py - HybridRetriever
    expander.py         - SubgraphExpander
    path_planner.py     - PathPlanner
    mschema.py          - MSchemaSerializer
    context.py          - QueryContext + QueryContextBuilder
"""
from __future__ import annotations

from backend.text2sql.retrieval.hybrid_retriever import HybridRetriever, RetrievedNode
from backend.text2sql.retrieval.expander import SubgraphExpander, Subgraph
from backend.text2sql.retrieval.path_planner import PathPlanner, JoinPath
from backend.text2sql.retrieval.mschema import MSchemaSerializer
from backend.text2sql.retrieval.context import (
    QueryContext,
    QueryContextBuilder,
    MatchedEntity,
)

__all__ = [
    "HybridRetriever",
    "RetrievedNode",
    "SubgraphExpander",
    "Subgraph",
    "PathPlanner",
    "JoinPath",
    "MSchemaSerializer",
    "QueryContext",
    "QueryContextBuilder",
    "MatchedEntity",
]
