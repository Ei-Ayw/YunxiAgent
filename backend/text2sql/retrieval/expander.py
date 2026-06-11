"""
P8-B: SubgraphExpander —— 围绕种子节点做 2 跳子图扩展。

设计要点:
  - 数据源:P8-A 产出的 `graph_memory` 单例(`nx.MultiDiGraph`)
  - 节点类型:DATABASE / TABLE / COLUMN / PRIMARY_KEY / FOREIGN_KEY /
             BUSINESS_ENTITY / BUSINESS_METRIC / DIMENSION / ENUM_VALUE /
             PRODUCT_ALIAS / QUERY_PATTERN / VERIFIED_SQL
  - 边类型扩展规则:
      Column → 走 HAS_COLUMN 反向边 → 跳到 Table
      Table  → 走 FOREIGN_KEY_TO 边 → 跳到外键 Table
      Metric → 走 MEASURED_BY 反向 → Source Column;
               走 FILTERED_BY    → Default Filter;
               走 TIME_DIMENSION → Time Dim
      Entity → 走 MATCHES_VALUE → Matched Value
      VerifiedSQL → 走 USES_TABLE / USES_COLUMN
  - 限流:总节点数 ≤ max_nodes,边数 ≤ 3 × max_nodes
  - 输出:Subgraph(tables[]/metrics[]/verified_sqls[]/join_edges[])

Py3.9 兼容:`from __future__ import annotations` + `Optional[X]`
Pydantic v2:extra="forbid",protected_namespaces=()
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

import networkx as nx
from pydantic import BaseModel, ConfigDict, Field

from backend.text2sql.retrieval.hybrid_retriever import RetrievedNode
from backend.core.logger import logger


# ============== 输出数据模型 ==============


class ColumnInfo(BaseModel):
    """子图中的列信息。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    column_key: str
    column_name: str = ""
    data_type: str = ""
    description: str = ""
    is_primary_key: bool = False
    is_foreign_key: bool = False
    fk_target: Optional[str] = None  # "table.column"
    metadata: Dict[str, Any] = Field(default_factory=dict)


class TableInfo(BaseModel):
    """子图中的表信息。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    table_key: str
    table_name: str = ""
    description: str = ""
    columns: List[ColumnInfo] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class MetricInfo(BaseModel):
    """业务指标信息。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    metric_code: str
    metric_name: str = ""
    description: str = ""
    expression: str = ""
    aggregation: str = ""
    source_table: str = ""
    time_column: str = ""
    default_filters: Dict[str, Any] = Field(default_factory=dict)
    aliases: List[str] = Field(default_factory=list)


class VerifiedSQLInfo(BaseModel):
    """已验证 SQL 示例。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    verified_query_id: int
    question: str = ""
    sql_text: str = ""
    intent: str = ""
    used_tables: List[str] = Field(default_factory=list)
    used_columns: List[str] = Field(default_factory=list)
    used_metrics: List[str] = Field(default_factory=list)
    verified_by: str = ""


class JoinEdge(BaseModel):
    """候选 Join 边。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    from_table: str
    from_col: str
    to_table: str
    to_col: str
    edge_type: str
    edge_weight: float = 1.0
    verified: bool = False


class Subgraph(BaseModel):
    """最终 2 跳子图。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    tables: List[TableInfo] = Field(default_factory=list)
    metrics: List[MetricInfo] = Field(default_factory=list)
    verified_sqls: List[VerifiedSQLInfo] = Field(default_factory=list)
    join_edges: List[JoinEdge] = Field(default_factory=list)
    other_nodes: List[Dict[str, Any]] = Field(default_factory=list)


# ============== Expander ==============


class SubgraphExpander:
    """
    围绕种子节点做 2 跳子图扩展。

    用法:
        expander = SubgraphExpander(graph_memory.graph)
        sub = expander.expand(seeds, hops=2, max_nodes=50)
    """

    def __init__(self, graph: Optional[nx.MultiDiGraph] = None) -> None:
        self.graph = graph

    def set_graph(self, graph: nx.MultiDiGraph) -> None:
        """支持延迟注入(在 graph_memory 完成加载后再 set)。"""
        self.graph = graph

    # ==================================================================
    # 主入口
    # ==================================================================

    def expand(
        self,
        seeds: List[RetrievedNode],
        hops: int = 2,
        max_nodes: int = 50,
    ) -> Subgraph:
        """
        扩展子图。

        规则:从每个 seed 节点出发,沿规则允许的边类型扩展最多 hops 跳。
        总节点数硬上限 max_nodes,边数 ≤ 3 × max_nodes。

        Args:
            seeds: 召回的种子节点
            hops: 跳数(默认 2)
            max_nodes: 总节点上限

        Returns:
            Subgraph(可能为空 subgraph if no seeds / no graph)
        """
        if self.graph is None or self.graph.number_of_nodes() == 0:
            logger.warning("SubgraphExpander: graph 为空,返空 Subgraph")
            return Subgraph()
        if not seeds:
            return Subgraph()

        # 1. 收集 hop 0 节点
        visited: Set[str] = set()
        # {node_key: {node_type, node_data}}
        node_pool: Dict[str, Dict[str, Any]] = {}
        # 边列表[(src_key, tgt_key, edge_type, edge_weight, verified, meta)]
        edge_pool: List[Tuple[str, str, str, float, bool, Dict[str, Any]]] = []

        def _add_node(key: str) -> None:
            if key in visited:
                return
            if len(visited) >= max_nodes:
                return
            if not self.graph.has_node(key):
                return
            data = self.graph.nodes[key]
            node_pool[key] = {
                "node_key": key,
                "node_type": data.get("node_type", ""),
                "node_name": data.get("node_name", ""),
                "description": data.get("description", ""),
                "metadata": data.get("metadata", {}) or {},
                "enabled": data.get("enabled", True),
            }
            visited.add(key)

        for s in seeds:
            _add_node(s.node_key)
            if len(visited) >= max_nodes:
                break

        # 2. BFS 扩展
        frontier: Set[str] = set(visited)
        for _ in range(hops):
            if not frontier or len(visited) >= max_nodes:
                break
            next_frontier: Set[str] = set()
            for nk in list(frontier):
                if len(visited) >= max_nodes:
                    break
                if not self.graph.has_node(nk):
                    continue
                # 决定本节点允许扩展的边类型
                allowed_edge_types = self._allowed_edges_for(
                    node_pool.get(nk, {}).get("node_type", "")
                )
                if not allowed_edge_types:
                    continue
                # 双向扩展(无向语义)
                for u, v, k, d in self.graph.out_edges(nk, keys=True, data=True):
                    et = d.get("edge_type", "")
                    if et not in allowed_edge_types:
                        continue
                    if v in visited:
                        # 边已访问过节点,仅补边
                        if len(edge_pool) < 3 * max_nodes:
                            edge_pool.append(
                                (
                                    u,
                                    v,
                                    et,
                                    float(d.get("edge_weight", 1.0) or 1.0),
                                    bool(d.get("verified", False)),
                                    d.get("metadata", {}) or {},
                                )
                            )
                        continue
                    if len(visited) >= max_nodes:
                        break
                    _add_node(v)
                    next_frontier.add(v)
                    if len(edge_pool) < 3 * max_nodes:
                        edge_pool.append(
                            (
                                u,
                                v,
                                et,
                                float(d.get("edge_weight", 1.0) or 1.0),
                                bool(d.get("verified", False)),
                                d.get("metadata", {}) or {},
                            )
                        )
                # 反向边(对无向语义)
                for u, v, k, d in self.graph.in_edges(nk, keys=True, data=True):
                    et = d.get("edge_type", "")
                    if et not in allowed_edge_types:
                        continue
                    if u in visited:
                        if len(edge_pool) < 3 * max_nodes:
                            edge_pool.append(
                                (
                                    u,
                                    v,
                                    et,
                                    float(d.get("edge_weight", 1.0) or 1.0),
                                    bool(d.get("verified", False)),
                                    d.get("metadata", {}) or {},
                                )
                            )
                        continue
                    if len(visited) >= max_nodes:
                        break
                    _add_node(u)
                    next_frontier.add(u)
                    if len(edge_pool) < 3 * max_nodes:
                        edge_pool.append(
                            (
                                u,
                                v,
                                et,
                                float(d.get("edge_weight", 1.0) or 1.0),
                                bool(d.get("verified", False)),
                                d.get("metadata", {}) or {},
                            )
                        )
            frontier = next_frontier

        # 3. 组装 Subgraph
        return self._assemble_subgraph(node_pool, edge_pool)

    # ==================================================================
    # 扩展规则: 节点类型 → 允许的边类型集合
    # ==================================================================

    def _allowed_edges_for(self, node_type: str) -> Set[str]:
        """根据节点类型决定允许扩展的边类型(双向)。"""
        if not node_type:
            return set()
        if node_type == "COLUMN" or node_type == "PRIMARY_KEY" or node_type == "FOREIGN_KEY":
            return {
                "HAS_COLUMN",  # 反向:列→表
                "PRIMARY_KEY_OF",  # 列→主键
                "FOREIGN_KEY_TO",  # 列→外键目标
                "JOINABLE_WITH",  # 列↔列
            }
        if node_type == "TABLE":
            return {
                "HAS_TABLE",  # 反向:表→库
                "HAS_COLUMN",  # 表→列
                "PRIMARY_KEY_OF",  # 表↔主键
                "FOREIGN_KEY_TO",  # 表↔外键表
                "JOINABLE_WITH",
                "USES_TABLE",  # 反向:verified_sql→表
            }
        if node_type == "BUSINESS_METRIC":
            return {
                "MEASURED_BY",
                "FILTERED_BY",
                "TIME_DIMENSION",
                "AGGREGATED_BY",
                "DERIVED_FROM",
                "USES_METRIC",  # 反向:verified_sql→metric
            }
        if node_type == "BUSINESS_ENTITY":
            return {
                "BELONGS_TO_ENTITY",
                "MATCHES_VALUE",
                "SEMANTIC_ALIAS",
            }
        if node_type == "DIMENSION":
            return {
                "AGGREGATED_BY",
                "FILTERED_BY",
                "TIME_DIMENSION",
                "DERIVED_FROM",
            }
        if node_type == "ENUM_VALUE" or node_type == "PRODUCT_ALIAS":
            return {
                "BELONGS_TO_ENTITY",
                "MATCHES_VALUE",
                "SEMANTIC_ALIAS",
            }
        if node_type == "QUERY_PATTERN":
            return {
                "MATCHES_PATTERN",
                "USES_TABLE",
                "USES_COLUMN",
                "USES_METRIC",
            }
        if node_type == "VERIFIED_SQL":
            return {
                "USES_TABLE",
                "USES_COLUMN",
                "USES_METRIC",
            }
        if node_type == "DATABASE":
            return {"HAS_TABLE"}
        return set()

    # ==================================================================
    # 组装 Subgraph
    # ==================================================================

    def _assemble_subgraph(
        self,
        node_pool: Dict[str, Dict[str, Any]],
        edge_pool: List[Tuple[str, str, str, float, bool, Dict[str, Any]]],
    ) -> Subgraph:
        """把 node_pool / edge_pool 组装成 Subgraph。"""
        # 1. 把节点按类型分组
        tables: Dict[str, TableInfo] = {}
        col_index: Dict[Tuple[str, str], ColumnInfo] = {}  # (table_key, col_key) -> ColumnInfo
        metrics: List[MetricInfo] = []
        verified_sqls: List[VerifiedSQLInfo] = []
        other_nodes: List[Dict[str, Any]] = []
        # 先把 PK/FK 列追踪到所属表
        col_to_table: Dict[str, str] = {}  # col_key -> table_key
        for nk, nd in node_pool.items():
            nt = nd["node_type"]
            meta = nd["metadata"] or {}
            if nt == "TABLE":
                tables[nk] = TableInfo(
                    table_key=nk,
                    table_name=nd["node_name"] or nk,
                    description=nd["description"] or "",
                    columns=[],
                    metadata=meta,
                )
            elif nt == "COLUMN":
                # 通过 metadata.table_key 或遍历 HAS_COLUMN 边找所属表
                col_index[(meta.get("table_key", ""), nk)] = ColumnInfo(
                    column_key=nk,
                    column_name=nd["node_name"] or nk,
                    data_type=meta.get("data_type", ""),
                    description=nd["description"] or "",
                    is_primary_key=bool(meta.get("is_primary_key", False)),
                    is_foreign_key=bool(meta.get("is_foreign_key", False)),
                    fk_target=meta.get("fk_target"),
                    metadata=meta,
                )
            elif nt == "PRIMARY_KEY":
                # PK 节点:metadata.table_key 标识所属表
                tk = meta.get("table_key", "")
                ci = ColumnInfo(
                    column_key=nk,
                    column_name=nd["node_name"] or nk,
                    data_type=meta.get("data_type", ""),
                    description=nd["description"] or "",
                    is_primary_key=True,
                    is_foreign_key=False,
                    fk_target=None,
                    metadata=meta,
                )
                col_index[(tk, nk)] = ci
                col_to_table[nk] = tk
            elif nt == "FOREIGN_KEY":
                tk = meta.get("table_key", "")
                ci = ColumnInfo(
                    column_key=nk,
                    column_name=nd["node_name"] or nk,
                    data_type=meta.get("data_type", ""),
                    description=nd["description"] or "",
                    is_primary_key=False,
                    is_foreign_key=True,
                    fk_target=meta.get("fk_target"),
                    metadata=meta,
                )
                col_index[(tk, nk)] = ci
                col_to_table[nk] = tk
            elif nt == "BUSINESS_METRIC":
                metrics.append(
                    MetricInfo(
                        metric_code=meta.get("metric_code", nk),
                        metric_name=nd["node_name"] or meta.get("metric_code", nk),
                        description=nd["description"] or "",
                        expression=meta.get("expression", ""),
                        aggregation=meta.get("aggregation", ""),
                        source_table=meta.get("source_table", ""),
                        time_column=meta.get("time_column", ""),
                        default_filters=meta.get("default_filters", {}) or {},
                        aliases=meta.get("aliases", []) or [],
                    )
                )
            elif nt == "VERIFIED_SQL":
                verified_sqls.append(
                    VerifiedSQLInfo(
                        verified_query_id=int(meta.get("verified_query_id", 0) or 0),
                        question=nd["node_name"] or meta.get("question", ""),
                        sql_text=meta.get("sql_text", ""),
                        intent=meta.get("intent", ""),
                        used_tables=meta.get("used_tables", []) or [],
                        used_columns=meta.get("used_columns", []) or [],
                        used_metrics=meta.get("used_metrics", []) or [],
                        verified_by=meta.get("verified_by", ""),
                    )
                )
            else:
                other_nodes.append(
                    {
                        "node_key": nk,
                        "node_type": nt,
                        "node_name": nd["node_name"],
                        "description": nd["description"],
                        "metadata": meta,
                    }
                )

        # 2. 把列挂到所属表
        for (tk, ck), ci in col_index.items():
            if tk in tables:
                tables[tk].columns.append(ci)
            else:
                # 列没找到表,挂到"虚拟表"
                vt_key = tk or f"__orphan__{ck}"
                if vt_key not in tables:
                    tables[vt_key] = TableInfo(
                        table_key=vt_key,
                        table_name=tk or "(orphan)",
                        description="",
                        columns=[],
                        metadata={},
                    )
                tables[vt_key].columns.append(ci)

        # 3. 收集 Join 边(限定 PRIMARY_KEY_OF / FOREIGN_KEY_TO / JOINABLE_WITH)
        join_types = {"PRIMARY_KEY_OF", "FOREIGN_KEY_TO", "JOINABLE_WITH"}
        join_edges: List[JoinEdge] = []
        for src, tgt, et, w, v, _meta in edge_pool:
            if et not in join_types:
                continue
            # 尝试把 src/tgt 解析成 table/column
            src_table, src_col = self._resolve_table_col(src, col_to_table, node_pool)
            tgt_table, tgt_col = self._resolve_table_col(tgt, col_to_table, node_pool)
            if not src_table or not tgt_table:
                continue
            join_edges.append(
                JoinEdge(
                    from_table=src_table,
                    from_col=src_col or "",
                    to_table=tgt_table,
                    to_col=tgt_col or "",
                    edge_type=et,
                    edge_weight=w,
                    verified=v,
                )
            )

        # 4. 列排序:PK 在前,其余按名称
        for t in tables.values():
            t.columns.sort(
                key=lambda c: (
                    0 if c.is_primary_key else (1 if c.is_foreign_key else 2),
                    c.column_name,
                )
            )

        return Subgraph(
            tables=list(tables.values()),
            metrics=metrics,
            verified_sqls=verified_sqls,
            join_edges=join_edges,
            other_nodes=other_nodes,
        )

    @staticmethod
    def _resolve_table_col(
        node_key: str,
        col_to_table: Dict[str, str],
        node_pool: Dict[str, Dict[str, Any]],
    ) -> Tuple[Optional[str], Optional[str]]:
        """把节点 key 解析为 (table_name, col_name)。"""
        nd = node_pool.get(node_key)
        if not nd:
            return None, None
        nt = nd["node_type"]
        meta = nd["metadata"] or {}
        if nt == "TABLE":
            return node_key, ""
        if nt in ("COLUMN", "PRIMARY_KEY", "FOREIGN_KEY"):
            tk = meta.get("table_key") or col_to_table.get(node_key) or ""
            return tk, node_key
        if nt == "BUSINESS_METRIC":
            return meta.get("source_table") or "", ""
        return None, None
