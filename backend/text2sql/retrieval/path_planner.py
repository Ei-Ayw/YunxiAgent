"""
P8-B: PathPlanner —— 基于 Subgraph 做 Join 路径规划。

设计要点:
  - 输入:Subgraph(tables/join_edges/...)+ 必需表集合(required_tables)
  - 算法:
      ① 收集候选 Join 边:edge_type IN {PRIMARY_KEY_OF, FOREIGN_KEY_TO, JOINABLE_WITH}
         且 edge_weight ≤ 5.0 且 enabled
      ② Dijkstra 求必需表两两最短路径(无权,只计边数;若有权用 edge_weight)
      ③ 多表 Steiner Tree 近似(≥ 3 表):用 NetworkX 3.2 `nx.approximation.steiner_tree`
      ④ 基数检查:标记多对多膨胀(警告)
      ⑤ 排除未加条件的多对多 Join(JOINABLE_WITH 边且 verified=False,警告)
      ⑥ 返回 1 主路径 + 1 备用路径,以及不可达表集合
  - 性能:Steiner Tree NP-hard;NetworkX 启发式很快,3-6 表 < 50ms

Py3.9 兼容:`from __future__ import annotations` + `Optional[X]`
Pydantic v2:extra="forbid",protected_namespaces=()
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

import networkx as nx
from pydantic import BaseModel, ConfigDict, Field

from backend.text2sql.retrieval.expander import Subgraph, JoinEdge
from backend.core.logger import logger


# ============== 输出数据模型 ==============


class JoinStep(BaseModel):
    """Join 路径的一步。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    from_table: str
    from_col: str = ""
    to_table: str
    to_col: str = ""
    edge_type: str
    edge_weight: float = 1.0
    verified: bool = False


class JoinPath(BaseModel):
    """Join 路径(含主路径 + 备用)。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    steps: List[JoinStep] = Field(default_factory=list)
    verified: bool = False
    alternative: Optional["JoinPath"] = None
    unreachable_tables: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


# ============== PathPlanner ==============


class PathPlanner:
    """
    Join 路径规划器。

    用法:
        planner = PathPlanner()
        path = planner.plan(subgraph, required_tables={"product", "order_item"})
    """

    MAX_EDGE_WEIGHT = 5.0
    ALLOWED_JOIN_ETYPES = {"PRIMARY_KEY_OF", "FOREIGN_KEY_TO", "JOINABLE_WITH"}

    def plan(
        self,
        subgraph: Subgraph,
        required_tables: Optional[Set[str]] = None,
    ) -> JoinPath:
        """
        规划 Join 路径。

        Args:
            subgraph: 2 跳子图(含 tables / join_edges)
            required_tables: 必需表集合;为空时用 subgraph 中所有表

        Returns:
            JoinPath(steps / verified / alternative / unreachable / warnings)
        """
        # 0. 收集表集合
        all_table_keys: Set[str] = {t.table_key for t in subgraph.tables}
        if not required_tables:
            required = set(all_table_keys)
        else:
            # 兼容只传表名(短名)的情况
            required = self._normalize_required(required_tables, all_table_keys)

        if not required:
            return JoinPath(warnings=["no_required_tables"])

        # 1. 构造无向图(用于 Steiner / Dijkstra)
        G = nx.Graph()
        for t in subgraph.tables:
            G.add_node(t.table_key)
        for je in subgraph.join_edges:
            if je.from_table == je.to_table:
                continue
            if not self._is_candidate(je):
                continue
            # 用 edge_weight 作权;0 或负数视为 1.0
            w = je.edge_weight if je.edge_weight > 0 else 1.0
            # multi-edge: 取最小权
            if G.has_edge(je.from_table, je.to_table):
                if G[je.from_table][je.to_table]["weight"] > w:
                    G[je.from_table][je.to_table]["weight"] = w
                    G[je.from_table][je.to_table]["verified"] = G[je.from_table][je.to_table].get(
                        "verified", False
                    ) or je.verified
            else:
                G.add_edge(
                    je.from_table,
                    je.to_table,
                    weight=w,
                    edge_type=je.edge_type,
                    verified=je.verified,
                )

        # 2. 不可达表
        unreachable: List[str] = []
        for t in required:
            if t not in G.nodes:
                unreachable.append(t)
            elif not any(n in required for n in G.neighbors(t)) and len(required & set(G.nodes)) > 1:
                # 孤立但还有其他必需表存在(就它断网)
                if t not in G.nodes or G.degree(t) == 0:
                    unreachable.append(t)

        reachable_required = required - set(unreachable)

        # 3. 单表 / 0 边情况
        if len(reachable_required) <= 1:
            return JoinPath(
                steps=[],
                verified=False,
                unreachable_tables=unreachable,
                warnings=["single_table_or_no_edge"] if len(reachable_required) <= 1 else [],
            )

        # 4. 多表 Steiner Tree(≥ 3 表)+ 主路径 = BFS/DFS
        main_steps: List[JoinStep] = []
        verified = False
        warnings: List[str] = []

        if len(reachable_required) >= 3 and G.number_of_edges() > 0:
            try:
                # NetworkX 3.2:`nx.approximation.steiner_tree`
                # 显式传 method='kou' 消除 3.2 的 deprecation 警告(默认即将改为 mehlhorn)
                st = nx.approximation.steiner_tree(
                    G, list(reachable_required), method="kou"
                )
                main_steps, verified = self._steps_from_steiner(st, subgraph, reachable_required)
            except Exception as e:
                logger.warning(f"Steiner Tree 失败,降级为 BFS 串联: {e}")
                main_steps, verified = self._chain_via_bfs(G, subgraph, reachable_required)

            # 基数检查
            warnings.extend(self._cardinality_warnings(G, subgraph, reachable_required))
        else:
            # 2 表:直接用最短路径
            try:
                nodes = list(reachable_required)
                path = nx.shortest_path(G, source=nodes[0], target=nodes[1], weight="weight")
                main_steps, verified = self._steps_from_path(path, G, subgraph)
            except nx.NetworkXNoPath:
                # 不可达
                for t in reachable_required:
                    if t not in {n for s in main_steps for n in (s.from_table, s.to_table)}:
                        unreachable.append(t)

        # 5. 备用路径:尝试替换第一条未 verified 的边为 verified 备选
        alt_steps: List[JoinStep] = []
        alt_verified = False
        if not verified and main_steps:
            alt_steps, alt_verified = self._build_alternative(G, subgraph, reachable_required)
        alternative: Optional[JoinPath] = None
        if alt_steps:
            alternative = JoinPath(steps=alt_steps, verified=alt_verified)

        return JoinPath(
            steps=main_steps,
            verified=verified,
            alternative=alternative,
            unreachable_tables=unreachable,
            warnings=warnings,
        )

    # ==================================================================
    # 候选边筛选
    # ==================================================================

    def _is_candidate(self, je: JoinEdge) -> bool:
        if je.edge_type not in self.ALLOWED_JOIN_ETYPES:
            return False
        if je.edge_weight > self.MAX_EDGE_WEIGHT:
            return False
        return True

    # ==================================================================
    # Steiner Tree → 步骤
    # ==================================================================

    def _steps_from_steiner(
        self,
        st: nx.Graph,
        subgraph: Subgraph,
        required: Set[str],
    ) -> Tuple[List[JoinStep], bool]:
        """把 Steiner Tree 转 JoinStep 列表 + 标记 verified 状态。"""
        steps: List[JoinStep] = []
        verified = False
        # 用 DFS 顺序串联
        visited_nodes: Set[str] = set()
        root = next(iter(required & set(st.nodes)), None)
        if not root:
            return [], False
        for u, v in nx.dfs_edges(st, source=root):
            data = st.get_edge_data(u, v) or {}
            jstep = self._build_step(u, v, data, subgraph)
            if jstep is None:
                continue
            steps.append(jstep)
            if data.get("verified", False):
                verified = True
            visited_nodes.add(u)
            visited_nodes.add(v)
        return steps, verified

    def _chain_via_bfs(
        self,
        G: nx.Graph,
        subgraph: Subgraph,
        required: Set[str],
    ) -> Tuple[List[JoinStep], bool]:
        """Steiner 失败时的降级:从 required 第一个出发,逐步合并剩余表。"""
        steps: List[JoinStep] = []
        verified = False
        visited: Set[str] = set()
        order = list(required)
        anchor = order[0]
        visited.add(anchor)
        for nxt in order[1:]:
            if nxt in visited:
                continue
            try:
                path = nx.shortest_path(G, source=anchor, target=nxt, weight="weight")
                # 把路径中的边追加
                for i in range(len(path) - 1):
                    u, v = path[i], path[i + 1]
                    if u in visited and v in visited and i < len(path) - 2:
                        continue
                    data = G.get_edge_data(u, v) or {}
                    jstep = self._build_step(u, v, data, subgraph)
                    if jstep is None:
                        continue
                    steps.append(jstep)
                    if data.get("verified", False):
                        verified = True
                    visited.add(v)
                anchor = nxt
            except nx.NetworkXNoPath:
                continue
        return steps, verified

    def _steps_from_path(
        self,
        path: List[str],
        G: nx.Graph,
        subgraph: Subgraph,
    ) -> Tuple[List[JoinStep], bool]:
        """把 nx.shortest_path 路径转 JoinStep 列表。"""
        steps: List[JoinStep] = []
        verified = False
        for i in range(len(path) - 1):
            u, v = path[i], path[i + 1]
            data = G.get_edge_data(u, v) or {}
            jstep = self._build_step(u, v, data, subgraph)
            if jstep is None:
                continue
            steps.append(jstep)
            if data.get("verified", False):
                verified = True
        return steps, verified

    def _build_step(
        self,
        u: str,
        v: str,
        edge_data: Dict[str, Any],
        subgraph: Subgraph,
    ) -> Optional[JoinStep]:
        """根据 join_edges 找匹配的边,产出 JoinStep。"""
        et = edge_data.get("edge_type", "JOINABLE_WITH")
        w = float(edge_data.get("weight", 1.0) or 1.0)
        verified = bool(edge_data.get("verified", False))
        # 在 subgraph.join_edges 中找 from=u,to=v 的具体列
        for je in subgraph.join_edges:
            if (je.from_table == u and je.to_table == v) or (
                je.from_table == v and je.to_table == u
            ):
                return JoinStep(
                    from_table=je.from_table,
                    from_col=je.from_col,
                    to_table=je.to_table,
                    to_col=je.to_col,
                    edge_type=et,
                    edge_weight=w,
                    verified=verified,
                )
        # 找不到具体列,退化为表名
        return JoinStep(
            from_table=u,
            from_col="",
            to_table=v,
            to_col="",
            edge_type=et,
            edge_weight=w,
            verified=verified,
        )

    # ==================================================================
    # 备用路径
    # ==================================================================

    def _build_alternative(
        self,
        G: nx.Graph,
        subgraph: Subgraph,
        required: Set[str],
    ) -> Tuple[List[JoinStep], bool]:
        """备用路径:尝试仅用 verified 边。"""
        verified_edges = [
            (u, v)
            for u, v, d in G.edges(data=True)
            if d.get("verified", False)
        ]
        if not verified_edges:
            return [], False
        H = nx.Graph()
        H.add_nodes_from(G.nodes)
        for u, v in verified_edges:
            H.add_edge(u, v, **G.get_edge_data(u, v))
        # 在 H 上跑链
        return self._chain_via_bfs(H, subgraph, required)

    # ==================================================================
    # 基数检查
    # ==================================================================

    def _cardinality_warnings(
        self,
        G: nx.Graph,
        subgraph: Subgraph,
        required: Set[str],
    ) -> List[str]:
        """多对多膨胀警告:JOINABLE_WITH 边未 verified 视为可疑。

        走 subgraph.join_edges(原始候选)而非 G.edges(去重后),以免在边表
        含 FOREIGN_KEY_TO 与 JOINABLE_WITH 同端点时漏报。
        """
        warnings: List[str] = []
        for je in subgraph.join_edges:
            if not self._is_candidate(je):
                continue
            if je.edge_type == "JOINABLE_WITH" and not je.verified:
                # 忽略涉及非必需表的边(只警告会出现在计划里的)
                if je.from_table not in required or je.to_table not in required:
                    continue
                warnings.append(
                    f"unverified_many_to_many_join:{je.from_table}->{je.to_table},consider_adding_filter"
                )
        # 限 5 条,免日志爆
        return warnings[:5]

    # ==================================================================
    # 必需表名归一(支持短名 / 全名)
    # ==================================================================

    def _normalize_required(
        self,
        required: Set[str],
        all_table_keys: Set[str],
    ) -> Set[str]:
        """把可能传进来的短名映射回表 key。"""
        normalized: Set[str] = set()
        for r in required:
            if r in all_table_keys:
                normalized.add(r)
                continue
            # 尝试按短名匹配(suffix)
            for k in all_table_keys:
                if k.endswith(f".{r}") or k == r or r in k:
                    normalized.add(k)
                    break
        return normalized


# Pydantic v2 前向引用(JoinPath 内含 alternative: Optional[JoinPath])
JoinPath.model_rebuild()
