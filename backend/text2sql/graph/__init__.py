"""
P8-A: Text-to-SQL Schema Graph 离线构建管线。

包内暴露:
    - GraphBuilder      : 离线从 PG information_schema 抽取 schema 节点/边
    - MetricLoader      : 业务指标 YAML 加载 -> kg_node + kg_edge
    - AliasGenerator    : 商品别名批量生成 -> entity_alias
    - GraphExporter     : KG 序列化到 NetworkX 内存 + 快照文件

子模块拆分:
    builder.py   - GraphBuilder
    metrics.py   - MetricLoader
    aliases.py   - AliasGenerator
    exporter.py  - GraphExporter + graph_memory 单例
"""
from __future__ import annotations

from backend.text2sql.graph.builder import GraphBuilder
from backend.text2sql.graph.metrics import MetricLoader
from backend.text2sql.graph.aliases import AliasGenerator
from backend.text2sql.graph.exporter import GraphExporter, graph_memory

__all__ = [
    "GraphBuilder",
    "MetricLoader",
    "AliasGenerator",
    "GraphExporter",
    "graph_memory",
]
