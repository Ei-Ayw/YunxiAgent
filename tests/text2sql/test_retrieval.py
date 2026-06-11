"""
P8-B: 烟囱测试 —— Graph 在线检索模块 (Hybrid / Expander / Planner / MSchema)

跑法: pytest tests/text2sql/test_retrieval.py -v

策略:不连真 PG,用 mock / 假图覆盖关键路径,验证:
  - HybridRetriever 3 路都贡献分 + 合并逻辑
  - SubgraphExpander 2 跳扩展 + max_nodes 截断
  - PathPlanner 3 表 star 拓扑 → Steiner 找 hub + 候选边筛选
  - MSchemaSerializer 渲染含表名 + JOIN + metric + example 标记
"""
from __future__ import annotations

import sys
from pathlib import Path

import networkx as nx
import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.retrieval.hybrid_retriever import (
    HybridRetriever,
    RetrievedNode,
)
from backend.text2sql.retrieval.expander import (
    SubgraphExpander,
    TableInfo,
    ColumnInfo,
    JoinEdge,
    Subgraph,
)
from backend.text2sql.retrieval.path_planner import PathPlanner, JoinPath
from backend.text2sql.retrieval.mschema import MSchemaSerializer
from backend.text2sql.retrieval.context import (
    QueryContext,
    QueryContextBuilder,
    MatchedEntity,
)


# ======================================================================
# 1. HybridRetriever —— mock db + 假 embedding,验 3 路都贡献分
# ======================================================================


class _FakeEmbedder:
    """假 EmbeddingService,返回固定维度的 0 向量。"""

    def __init__(self, dim: int = 8) -> None:
        self.dim = dim
        self.called = 0

    async def embed_text_async(self, text: str):
        self.called += 1
        # 简单"哈希"得到一个向量,保证不同文本略有不同
        h = abs(hash(text)) % 1000
        return [float((h + i) % 7 - 3) / 3.0 for i in range(self.dim)]


def _seed_node(nid: int, ntype: str, key: str, name: str = "", score: float = 0.5, src: str = "kw"):
    return RetrievedNode(
        node_id=nid,
        node_type=ntype,
        node_key=key,
        node_name=name or key,
        description="",
        score=score,
        match_sources=[src],
        metadata={},
    )


@pytest.mark.asyncio
async def test_hybrid_retriever_three_sources_merge(monkeypatch):
    """
    mock db.fetch_all 返 3 路数据 + fake embedder,验证:
      - 3 路都贡献 match_sources
      - 同一 node_id 合并后 match_sources 去重
      - top_k 截断生效
    """
    retriever = HybridRetriever(embedder=_FakeEmbedder(dim=8))

    # 准备假 kg_node 行(向量路需要 embedding 列)
    kw_rows = [
        {"node_id": 1, "node_type": "TABLE", "node_key": "product", "node_name": "product",
         "description": "", "metadata": {}, "sim": 0.9},
        {"node_id": 2, "node_type": "TABLE", "node_key": "order_item", "node_name": "order_item",
         "description": "", "metadata": {}, "sim": 0.7},
    ]
    vec_rows = [
        {"node_id": 2, "node_type": "TABLE", "node_key": "order_item", "node_name": "order_item",
         "description": "", "metadata": {}, "embedding": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]},
        {"node_id": 3, "node_type": "TABLE", "node_key": "orders", "node_name": "orders",
         "description": "", "metadata": {}, "embedding": [-0.1, 0.5, 0.0, 0.3, 0.2, 0.1, 0.4, 0.6]},
    ]
    ent_rows = [
        {"alias_id": 100, "entity_type": "PRODUCT", "raw_text": "iPhone", "normalized_text": "iphone",
         "canonical_value": "iPhone 15", "entity_id": 555, "confidence": 0.95},
    ]
    metric_rows = [
        {"metric_id": 10, "metric_code": "paid_sales_quantity", "metric_name": "销量",
         "description": "已支付销量", "aliases": ["销量", "销售量"]},
    ]
    hist_rows: list = []  # 空,测试无历史路径

    # kg_node 查询(供 entity_value_search 用)
    knode_for_alias = {
        "node_id": 1, "node_type": "TABLE", "node_key": "product", "node_name": "product",
        "description": "", "metadata": {},
    }
    # kg_node 查询(供 metric_alias_search 用)
    knode_for_metric = {
        "node_id": 99, "node_type": "BUSINESS_METRIC", "node_key": "paid_sales_quantity",
        "node_name": "销量", "description": "已支付销量", "metadata": {"metric_code": "paid_sales_quantity"},
    }

    async def fake_fetch_all(sql: str, params=None):
        sql_l = sql.lower()
        if "similarity(" in sql_l or "node_name %" in sql_l or "like :like_q" in sql_l and "kg_node" in sql_l:
            # 关键词路
            if "embedding is not null" in sql_l:
                return vec_rows
            return kw_rows
        if "embedding is not null" in sql_l:
            return vec_rows
        if "from entity_alias" in sql_l:
            return ent_rows
        if "from business_metric" in sql_l:
            return metric_rows
        if "from query_log" in sql_l:
            return hist_rows
        return []

    async def fake_fetch_one(sql: str, params=None):
        sql_l = sql.lower()
        if "from kg_node" in sql_l:
            if params and params.get("k") == "paid_sales_quantity":
                return knode_for_metric
            return knode_for_alias
        return None

    # 用 monkeypatch 替换 db 上的方法
    from backend.text2sql.retrieval import hybrid_retriever as hr_mod

    async def _fa(sql, params=None):
        return await fake_fetch_all(sql, params)

    async def _fo(sql, params=None):
        return await fake_fetch_one(sql, params)

    monkeypatch.setattr(hr_mod.db, "fetch_all", _fa)
    monkeypatch.setattr(hr_mod.db, "fetch_one", _fo)

    nodes = await retriever.search("iPhone 销量", top_k=10)

    assert len(nodes) > 0
    # 至少 3 个不同 node_id
    keys = {n.node_id for n in nodes}
    assert 1 in keys  # product
    assert 2 in keys  # order_item
    assert 3 in keys  # orders
    # 验证 product 节点同时被关键词和实体路命中
    p = next(n for n in nodes if n.node_id == 1)
    assert "kw" in p.match_sources
    assert "entity" in p.match_sources
    # 验证 metric 节点被指标别名路命中
    m = next((n for n in nodes if n.node_id == 99), None)
    assert m is not None
    assert "metric" in m.match_sources
    # 验证 order_item 被 kw + vec 双路命中
    oi = next(n for n in nodes if n.node_id == 2)
    assert "kw" in oi.match_sources
    assert "vec" in oi.match_sources
    # 排序:综合分降序
    for a, b in zip(nodes, nodes[1:]):
        assert a.score >= b.score
    # 截断生效
    assert len(nodes) <= 10


# ======================================================================
# 2. SubgraphExpander —— 5 节点 5 边小图,验 2 跳 + max_nodes 截断
# ======================================================================


def _make_small_graph() -> nx.MultiDiGraph:
    """构造 5 节点 5 边的小图:
        DATABASE -[HAS_TABLE]-> product
        product -[HAS_COLUMN]-> product_id (PK)
        product -[HAS_COLUMN]-> product_name
        product -[FOREIGN_KEY_TO]-> order_item
        order_item -[HAS_COLUMN]-> order_item_id (PK)
    """
    G = nx.MultiDiGraph()
    nodes = {
        "db:yunxi_agent": {
            "node_type": "DATABASE",
            "node_name": "yunxi_agent",
            "description": "main db",
            "metadata": {},
            "enabled": True,
        },
        "product": {
            "node_type": "TABLE",
            "node_name": "product",
            "description": "商品主表",
            "metadata": {},
            "enabled": True,
        },
        "order_item": {
            "node_type": "TABLE",
            "node_name": "order_item",
            "description": "订单明细",
            "metadata": {},
            "enabled": True,
        },
        "product.product_id": {
            "node_type": "PRIMARY_KEY",
            "node_name": "product_id",
            "description": "PK",
            "metadata": {"table_key": "product", "data_type": "BIGINT"},
            "enabled": True,
        },
        "order_item.order_item_id": {
            "node_type": "PRIMARY_KEY",
            "node_name": "order_item_id",
            "description": "PK",
            "metadata": {"table_key": "order_item", "data_type": "BIGINT"},
            "enabled": True,
        },
    }
    for k, v in nodes.items():
        G.add_node(k, **v)
    G.add_edge("db:yunxi_agent", "product", edge_type="HAS_TABLE", edge_weight=1.0, verified=True, metadata={})
    G.add_edge("product", "product.product_id", edge_type="HAS_COLUMN", edge_weight=1.0, verified=True, metadata={})
    G.add_edge("product", "order_item", edge_type="FOREIGN_KEY_TO", edge_weight=1.0, verified=True, metadata={})
    G.add_edge("order_item", "order_item.order_item_id", edge_type="HAS_COLUMN", edge_weight=1.0, verified=True, metadata={})
    return G


def test_subgraph_expander_2hops_and_truncation():
    G = _make_small_graph()
    expander = SubgraphExpander(graph=G)

    seeds = [
        _seed_node(1, "TABLE", "product", "product", score=0.9, src="kw"),
    ]
    sub: Subgraph = expander.expand(seeds, hops=2, max_nodes=50)
    # 期望:product → product_id + order_item → order_item_id 全 2 跳可达
    assert len(sub.tables) == 2
    table_keys = {t.table_key for t in sub.tables}
    assert "product" in table_keys
    assert "order_item" in table_keys
    # product 应该有 product_id (PK)
    prod = next(t for t in sub.tables if t.table_key == "product")
    assert any(c.is_primary_key for c in prod.columns)
    # join_edges 应含 product<->order_item
    assert any(
        (je.from_table == "product" and je.to_table == "order_item")
        or (je.from_table == "order_item" and je.to_table == "product")
        for je in sub.join_edges
    )

    # max_nodes 截断:max_nodes=2 只能保留 seed + 1 跳
    sub2 = expander.expand(seeds, hops=2, max_nodes=2)
    # 节点最多 2 个(seed + 一个 1 跳节点)
    total_nodes = len(sub2.tables) + len(sub2.other_nodes)
    # tables 是从 node_pool 算的,可能 0 或 1
    # 重点是 node_pool 不超过 max_nodes
    assert total_nodes <= 2


# ======================================================================
# 3. PathPlanner —— 3 表 star 拓扑,验 Steiner 找 hub + 候选边筛选
# ======================================================================


def _star_subgraph():
    """3 表 star 拓扑:orders (hub) <-> product, orders <-> order_item
    product <-> order_item 是 JOINABLE_WITH 但未 verified(应被警告)。
    """
    tables = [
        TableInfo(
            table_key="orders", table_name="orders",
            description="订单主表",
            columns=[
                ColumnInfo(column_key="orders.order_id", column_name="order_id", data_type="BIGINT",
                           is_primary_key=True),
            ],
        ),
        TableInfo(
            table_key="product", table_name="product",
            description="商品主表",
            columns=[
                ColumnInfo(column_key="product.product_id", column_name="product_id", data_type="BIGINT",
                           is_primary_key=True),
            ],
        ),
        TableInfo(
            table_key="order_item", table_name="order_item",
            description="订单明细",
            columns=[
                ColumnInfo(column_key="order_item.order_item_id", column_name="order_item_id", data_type="BIGINT",
                           is_primary_key=True),
                ColumnInfo(column_key="order_item.product_id", column_name="product_id", data_type="BIGINT",
                           is_foreign_key=True, fk_target="product.product_id"),
            ],
        ),
    ]
    edges = [
        JoinEdge(from_table="orders", from_col="order_id", to_table="order_item",
                 to_col="order_id", edge_type="FOREIGN_KEY_TO", edge_weight=1.0, verified=True),
        JoinEdge(from_table="product", from_col="product_id", to_table="order_item",
                 to_col="product_id", edge_type="FOREIGN_KEY_TO", edge_weight=1.0, verified=True),
        JoinEdge(from_table="product", from_col="product_id", to_table="order_item",
                 to_col="order_item_id", edge_type="JOINABLE_WITH", edge_weight=3.0, verified=False),
    ]
    return Subgraph(tables=tables, join_edges=edges)


def test_path_planner_star_topology_steiner():
    sg = _star_subgraph()
    planner = PathPlanner()
    path: JoinPath = planner.plan(sg, required_tables={"orders", "product", "order_item"})

    # 至少 2 步(orders<->order_item + product<->order_item)
    assert len(path.steps) >= 2
    # 步骤中应包含 orders/order_item/product
    tables_in_path = set()
    for s in path.steps:
        tables_in_path.add(s.from_table)
        tables_in_path.add(s.to_table)
    assert "orders" in tables_in_path
    assert "order_item" in tables_in_path
    assert "product" in tables_in_path
    # 警告:JOINABLE_WITH 边未 verified
    assert any("unverified_many_to_many_join" in w for w in path.warnings)
    # 不可达表应为空
    assert path.unreachable_tables == []


def test_path_planner_filters_by_edge_weight():
    """edge_weight > 5.0 的边应被排除。"""
    sg = _star_subgraph()
    # 把所有外键边 weight 改成 10.0
    for je in sg.join_edges:
        if je.edge_type == "FOREIGN_KEY_TO":
            je.edge_weight = 10.0
    planner = PathPlanner()
    path = planner.plan(sg, required_tables={"orders", "product", "order_item"})
    # 3 表应全不可达(因为 hub 边被 weight 过滤)
    # orders 和 product 仍可能通过 JOINABLE_WITH 相连
    # 主要验:没有 FOREIGN_KEY_TO 边被采纳
    fk_steps = [s for s in path.steps if s.edge_type == "FOREIGN_KEY_TO"]
    assert fk_steps == []


# ======================================================================
# 4. MSchemaSerializer —— 验输出含表名 + JOIN + metric + example 标记
# ======================================================================


def test_mschema_serializer_contains_all_sections():
    sg = _star_subgraph()
    # 加 metric 和 verified_sql
    from backend.text2sql.retrieval.expander import MetricInfo, VerifiedSQLInfo

    sg.metrics = [
        MetricInfo(
            metric_code="paid_sales_quantity",
            metric_name="销量",
            description="已支付销量",
            expression="SUM(order_item.quantity)",
            aggregation="SUM",
            source_table="order_item",
            time_column="created_at",
            default_filters={"order_status": ["PAID", "SHIPPED", "COMPLETED"]},
            aliases=["销量", "销售量"],
        ),
    ]
    sg.verified_sqls = [
        VerifiedSQLInfo(
            verified_query_id=1,
            question="iPhone 15 Pro Max 销量",
            sql_text="SELECT SUM(oi.quantity) FROM order_item oi JOIN product p ON oi.product_id=p.product_id WHERE p.product_name ILIKE '%iPhone 15 Pro Max%';",
            intent="sales_query",
            used_tables=["order_item", "product"],
        ),
    ]

    planner = PathPlanner()
    path = planner.plan(sg, required_tables={"orders", "product", "order_item"})

    ser = MSchemaSerializer(database_name="yunxi_agent", db_kind="PostgreSQL")
    text = ser.to_mschema(sg, path, max_chars=6000)

    # 验 4 大段都在
    assert "# Database: yunxi_agent" in text
    assert "## Tables" in text
    assert "## Joins" in text
    assert "## Business Metrics" in text
    assert "## Verified SQL Examples" in text
    # 表名出现
    assert "orders" in text
    assert "product" in text
    assert "order_item" in text
    # Join 标记
    assert "=" in text  # a.b = c.d 形式
    # Metric 标记
    assert "paid_sales_quantity" in text
    # Example 标记
    assert "Q:" in text
    assert "SQL:" in text


def test_mschema_serializer_truncates_when_too_long():
    """字符超 max_chars 时输出被截断到 max_chars 附近。"""
    sg = _star_subgraph()
    from backend.text2sql.retrieval.expander import MetricInfo, VerifiedSQLInfo

    sg.metrics = [
        MetricInfo(
            metric_code="m_" + "x" * 50,
            metric_name="name_" + "y" * 100,
            description="d_" * 200,
            expression="e_" * 200,
            default_filters={"k": "v_" * 100},
            aliases=["a_" * 30] * 10,
        )
    ] * 5
    sg.verified_sqls = [
        VerifiedSQLInfo(
            verified_query_id=i,
            question="Q " * 100,
            sql_text="SELECT " + "x" * 500,
        )
        for i in range(10)
    ]
    planner = PathPlanner()
    path = planner.plan(sg, required_tables={"orders", "product", "order_item"})
    ser = MSchemaSerializer()
    text = ser.to_mschema(sg, path, max_chars=2000)
    assert len(text) <= 2500  # 留点 buffer


# ======================================================================
# 5. QueryContextBuilder 集成(无 PG,仅验 fallback 路径)
# ======================================================================


@pytest.mark.asyncio
async def test_query_context_builder_fallback_when_no_seeds(monkeypatch):
    """无召回时 QueryContext.subgraph=None,latency_detail 含 error=no_seeds。"""
    from backend.text2sql.retrieval import context as ctx_mod

    # mock 三个子组件
    class _HR:
        async def search(self, q, top_k=30, cached_query_embedding=None):
            return []

    class _EX:
        def expand(self, seeds, hops=2, max_nodes=50):
            return Subgraph()

    builder = QueryContextBuilder(
        hybrid_retriever=_HR(),
        expander=_EX(),
    )
    ctx = await builder.build("empty query")
    assert ctx.subgraph is None
    assert ctx.join_path is None
    assert ctx.mschema_text == ""
    assert ctx.retrieved_nodes == []
    assert ctx.latency_detail.get("error") == "no_seeds"
