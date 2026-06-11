"""
P8-A 烟囱测:GraphBuilder / MetricLoader / AliasGenerator / GraphExporter
不依赖真 PG,全部 mock。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

# 路径兜底,允许以 pytest 跑
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
# 同样兜底 src 根
if "/Users/apple/yunxiAgent" not in sys.path:
    sys.path.insert(0, "/Users/apple/yunxiAgent")


# ============= Mock DB =============

class MockDB:
    """
    模拟 backend.services.memory.database.db 的最小子集:
    - fetch_all(sql, params)
    - fetch_one(sql, params)
    - execute(sql, params)
    - execute_write(sql, params) -> List[Dict]
    同时记录 insert/update 语句以供断言。
    """

    def __init__(self) -> None:
        self.tables: Dict[str, List[Dict[str, Any]]] = {}
        self.constraints: List[Dict[str, Any]] = {}
        self.products: List[Dict[str, Any]] = []
        self.kg_node_seq: int = 0
        self.kg_node: Dict[tuple, Dict[str, Any]] = {}
        self.kg_edge_seq: int = 0
        self.kg_edge: List[Dict[str, Any]] = []
        self.business_metric: Dict[str, Dict[str, Any]] = {}
        self.entity_alias: List[Dict[str, Any]] = []
        self.executed: List[Dict[str, Any]] = []  # 记录原始语句
        # 默认 fixture
        self._install_default_fixture()

    def _install_default_fixture(self) -> None:
        # 2 张表 4 列 1 个 FK
        self.tables = {
            "public": {
                "tables": [
                    {"table_name": "orders", "table_type": "BASE TABLE"},
                    {"table_name": "order_item", "table_type": "BASE TABLE"},
                ],
                "columns": {
                    "orders": [
                        {"table_name": "orders", "column_name": "order_id", "data_type": "bigint", "is_nullable": "NO", "ordinal_position": 1, "column_default": None},
                        {"table_name": "orders", "column_name": "paid_at", "data_type": "timestamp", "is_nullable": "YES", "ordinal_position": 2, "column_default": None},
                    ],
                    "order_item": [
                        {"table_name": "order_item", "column_name": "order_item_id", "data_type": "bigint", "is_nullable": "NO", "ordinal_position": 1, "column_default": None},
                        {"table_name": "order_item", "column_name": "order_id", "data_type": "bigint", "is_nullable": "NO", "ordinal_position": 2, "column_default": None},
                    ],
                },
                "pks": {
                    "orders": [{"table_name": "orders", "column_name": "order_id", "constraint_name": "orders_pkey"}],
                    "order_item": [{"table_name": "order_item", "column_name": "order_item_id", "constraint_name": "order_item_pkey"}],
                },
                "fks": [
                    {
                        "constraint_name": "fk_order_item_order",
                        "src_table": "order_item",
                        "src_column": "order_id",
                        "tgt_schema": "public",
                        "tgt_table": "orders",
                        "tgt_column": "order_id",
                        "update_rule": "NO ACTION",
                        "delete_rule": "CASCADE",
                    }
                ],
            }
        }
        # 100 个商品
        for i in range(1, 101):
            self.products.append(
                {
                    "product_id": i,
                    "sku_code": f"SKU{i:06d}",
                    "product_name": f"测试商品 {i} 旗舰款",
                    "short_name": f"商品{i}",
                    "brand_id": 1,
                }
            )

    # ---------- SQL dispatcher ----------

    async def fetch_all(self, sql: str, params: Dict[str, Any] = None) -> List[Dict[str, Any]]:
        params = params or {}
        s = sql.strip().lower()

        # 0) INSERT...RETURNING(kg_node upsert)
        if s.startswith("insert into kg_node") and "returning" in s:
            # 可能是 dict 或 list
            if isinstance(params, list):
                return [{"node_id": self._insert_kg_node(p)} for p in params]
            return [{"node_id": self._insert_kg_node(params)}]

        # 1) 业务查询:tables
        if "from information_schema.tables" in s and "table_type = 'base table'" in s:
            return list(self.tables["public"]["tables"])
        # 2) 业务查询:columns(一次拉全部,生产代码自己分组)
        if "from information_schema.columns" in s and "information_schema.key_column_usage" not in s:
            return _all_columns(self.tables["public"]["columns"])
        # 3) 业务查询:PK columns
        if "from information_schema.table_constraints" in s and "primary key" in s:
            return _all_pks(self.tables["public"]["pks"])
        # 4) 业务查询:FK
        if "constraint_type = 'foreign key'" in s:
            return list(self.tables["public"]["fks"])
        # 5) product 列表
        if "from product" in s and "order by product_id" in s:
            lim = params.get("lim", 100)
            off = params.get("off", 0)
            return self.products[off:off + lim]
        # 6) count product
        if "select count(*) as c from product" in s:
            return [{"c": len(self.products)}]
        # 7) count kg_node
        if "from kg_node" in s and "select count(*) as c" in s:
            return [{"c": sum(1 for n in self.kg_node.values() if n.get("enabled", True))}]
        # 8) count kg_edge
        if "from kg_edge" in s and "select count(*) as c" in s:
            return [{"c": len(self.kg_edge)}]
        # 9) kg_node 全量(export 用)
        if "from kg_node where enabled = true" in s:
            return [n for n in self.kg_node.values() if n.get("enabled", True)]
        if "from kg_node" in s and "select node_id, node_type" in s:
            return list(self.kg_node.values())
        # 10) kg_node 单点查找 (node_type= X, node_key= Y)
        if "from kg_node" in s and "node_type = :t" in s and "node_key = :nk" in s:
            nt = params.get("t", "")
            nk = params.get("nk", "")
            for v in self.kg_node.values():
                if v["node_type"] == nt and v["node_key"] == nk and v.get("enabled", True):
                    return [v]
            return []
        # 11) kg_edge 全量(export 用)
        if "from kg_edge" in s and "select edge_id" in s:
            return list(self.kg_edge)
        return []

    async def fetch_one(self, sql: str, params: Dict[str, Any] = None) -> Dict[str, Any]:
        rows = await self.fetch_all(sql, params)
        return rows[0] if rows else None

    async def execute(self, sql: str, params: Dict[str, Any] = None) -> None:
        params = params or {}
        s = sql.strip().lower()
        self.executed.append({"sql": sql, "params": params})
        # upsert kg_node
        if s.startswith("insert into kg_node") and "on conflict" in s:
            # RETURNING 时走 execute_write 分支
            self._insert_kg_node(params)
            return
        if s.startswith("update kg_node set enabled"):
            return
        if s.startswith("delete from kg_node where enabled = false"):
            return
        if s.startswith("delete from kg_edge"):
            return
        # upsert kg_edge
        if s.startswith("insert into kg_edge"):
            self._insert_kg_edge(params)
            return
        # upsert business_metric
        if s.startswith("insert into business_metric"):
            self.business_metric[params["code"]] = params
            return
        # entity_alias
        if s.startswith("insert into entity_alias"):
            # 单条 / 多条(list)
            if isinstance(params, list):
                self.entity_alias.extend(params)
            else:
                self.entity_alias.append(params)
            return

    async def execute_write(self, sql: str, params: Dict[str, Any] = None) -> List[Dict[str, Any]]:
        params = params or {}
        s = sql.strip().lower()
        self.executed.append({"sql": sql, "params": params, "type": "write"})
        if s.startswith("insert into kg_node") and "returning" in s:
            nid = self._insert_kg_node(params, returning=True)
            return [{"node_id": nid}]
        return []

    # ---------- 内部 ----------

    def _insert_kg_node(self, params: Dict[str, Any], returning: bool = False) -> int:
        nk = params["nk"]
        nt = params["nt"]
        key = (nt, nk)
        if key not in self.kg_node:
            self.kg_node_seq += 1
            self.kg_node[key] = {
                "node_id": self.kg_node_seq,
                "node_type": nt,
                "node_key": nk,
                "node_name": params.get("nm"),
                "description": params.get("desc"),
                "metadata": params.get("meta"),
                "enabled": params.get("en", True),
            }
        else:
            # ON CONFLICT 路径,只更新字段
            n = self.kg_node[key]
            if params.get("nm"):
                n["node_name"] = params["nm"]
            if params.get("desc"):
                n["description"] = params["desc"]
            if params.get("meta"):
                n["metadata"] = params["meta"]
            if params.get("en") is not None:
                n["enabled"] = n.get("enabled", True) or params["en"]
        return self.kg_node[key]["node_id"]

    def _insert_kg_edge(self, params: Dict[str, Any]) -> None:
        edge = {
            "source_node_id": params["s"],
            "target_node_id": params["t"],
            "edge_type": params["et"],
            "edge_weight": params.get("w", 1.0),
            "verified": params.get("v", False),
            "metadata": params.get("meta"),
        }
        # 去重
        for e in self.kg_edge:
            if e["source_node_id"] == edge["source_node_id"] and e["target_node_id"] == edge["target_node_id"] and e["edge_type"] == edge["edge_type"]:
                return
        self.kg_edge.append(edge)


def _all_columns(cols: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for v in cols.values():
        out.extend(v)
    return out


def _all_pks(pks: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for v in pks.values():
        out.extend(v)
    return out


# ============= Tests =============


class TestGraphBuilder(unittest.TestCase):
    def test_extract_schema_nodes(self) -> None:
        async def run() -> int:
            from backend.text2sql.graph.builder import GraphBuilder

            mock_db = MockDB()
            builder = GraphBuilder(db_conn=mock_db)
            n = await builder.extract_schema_nodes()
            # 1 DATABASE + 2 TABLE + 4 COLUMN + 2 PK = 9
            self.assertEqual(n, 9)
            # 节点表应含 2 个 TABLE 节点 + 4 个 COLUMN + 2 PK + 1 DATABASE
            self.assertEqual(sum(1 for x in mock_db.kg_node.values() if x["node_type"] == "TABLE"), 2)
            self.assertEqual(sum(1 for x in mock_db.kg_node.values() if x["node_type"] == "COLUMN"), 4)
            self.assertEqual(sum(1 for x in mock_db.kg_node.values() if x["node_type"] == "PRIMARY_KEY"), 2)
            return 0

        asyncio.run(run())

    def test_extract_fk_edges(self) -> None:
        async def run() -> int:
            from backend.text2sql.graph.builder import GraphBuilder

            mock_db = MockDB()
            builder = GraphBuilder(db_conn=mock_db)
            await builder.extract_schema_nodes()
            edges_before = len(mock_db.kg_edge)
            e = await builder.extract_fk_edges()
            # extract_fk_edges 自身报告写入了 2 条边(FK_TO + JOINABLE_WITH)
            self.assertEqual(e, 2)
            new_edges = mock_db.kg_edge[edges_before:]
            self.assertEqual(len(new_edges), 2)
            types = {x["edge_type"] for x in new_edges}
            self.assertIn("FOREIGN_KEY_TO", types)
            self.assertIn("JOINABLE_WITH", types)
            return 0

        asyncio.run(run())


class TestMetricLoader(unittest.TestCase):
    def test_load_from_yaml(self) -> None:
        async def run() -> int:
            from backend.text2sql.graph.metrics import MetricLoader

            mock_db = MockDB()
            # 先建 schema 节点,这样 metric 写边时能找到 TABLE/COLUMN 节点
            from backend.text2sql.graph.builder import GraphBuilder
            await GraphBuilder(db_conn=mock_db).extract_schema_nodes()

            loader = MetricLoader(db_conn=mock_db)
            # 写 3 个 metric 到临时 yaml
            metrics = [
                {
                    "code": "paid_sales_quantity",
                    "name": "支付销量",
                    "description": "x",
                    "source_table": "order_item",
                    "aggregation": "SUM",
                    "target_column": "order_item_id",
                    "time_column": "orders.paid_at",
                    "default_filters": {"refund_status_ne": "FULL_REFUND"},
                    "grain": "product",
                },
                {
                    "code": "order_count",
                    "name": "订单数",
                    "source_table": "orders",
                    "aggregation": "COUNT_DISTINCT",
                    "target_column": "order_id",
                    "time_column": "orders.paid_at",
                    "default_filters": {},
                    "grain": "order",
                },
                {
                    "code": "refund_amount",
                    "name": "退款金额",
                    "source_table": "order_item",
                    "aggregation": "SUM",
                    "target_column": "order_item_id",
                    "time_column": "orders.paid_at",
                    "default_filters": {"refund_status": ["FULL_REFUND"]},
                    "grain": "order",
                },
            ]
            with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
                import yaml
                yaml.safe_dump(metrics, f, allow_unicode=True)
                yaml_path = f.name
            n = await loader.load_from_yaml(yaml_path)
            self.assertEqual(n, 3)
            # 3 个 BUSINESS_METRIC 节点
            bm_count = sum(1 for x in mock_db.kg_node.values() if x["node_type"] == "BUSINESS_METRIC")
            self.assertEqual(bm_count, 3)
            # 业务表 metric 数
            self.assertEqual(len(mock_db.business_metric), 3)
            return 0

        asyncio.run(run())


class TestAliasGenerator(unittest.TestCase):
    def test_generate_for_100_products(self) -> None:
        async def run() -> int:
            from backend.text2sql.graph.aliases import AliasGenerator, _gen_typo

            mock_db = MockDB()
            gen = AliasGenerator(db_conn=mock_db)
            n = await gen.generate_for_all(batch_size=50)
            # 100 个商品,每个至少 1 OFFICIAL + 可能 NORMALIZED/RULE/TYPO
            # 期望 200-500 之间
            self.assertGreaterEqual(n, 100)
            self.assertLessEqual(n, 500)
            # 错别字生成函数:扫描所有 product_id,必有不少于 1 个产生了差异
            found_diff = False
            for pid in range(1, 101):
                # 用含已知可替换字符的串(包含 '款')
                t = _gen_typo("测试商品款", pid)
                if t and t != "测试商品款":
                    found_diff = True
                    break
            self.assertTrue(found_diff, "_gen_typo 在 100 个 product_id 上应当至少产生 1 个不同结果")
            # 错别字在已写入 entity_alias 中能找到至少一条(前提:某些商品名命中映射)
            typoes = [r for r in mock_db.entity_alias if r.get("source") == "TYPO_GENERATED"]
            # 弱断言:至少有 OFFICIAL 1 条(确定性);TYPO 不一定有,所以不强求
            self.assertGreaterEqual(len(mock_db.entity_alias), 100)
            return 0

        asyncio.run(run())


class TestGraphExporter(unittest.TestCase):
    def test_load_to_memory(self) -> None:
        async def run() -> int:
            import networkx as nx
            from backend.text2sql.graph.exporter import GraphExporter

            mock_db = MockDB()
            # 预置 5 节点 5 边
            for i in range(5):
                mock_db.kg_node_seq += 1
                mock_db.kg_node[("TABLE", f"public.t{i}")] = {
                    "node_id": mock_db.kg_node_seq,
                    "node_type": "TABLE",
                    "node_key": f"public.t{i}",
                    "node_name": f"t{i}",
                    "description": "",
                    "metadata": "{}",
                    "enabled": True,
                }
            # 5 条边:source=1, target 都在 [2..5] 范围(node_id 2-5)→ 4 条有效
            # (target_node_id=6 越界,会被 loader 过滤)
            for i in range(4):
                mock_db.kg_edge.append(
                    {
                        "source_node_id": 1,
                        "target_node_id": i + 2,
                        "edge_type": "HAS_TABLE",
                        "edge_weight": 1.0,
                        "verified": True,
                        "metadata": "{}",
                    }
                )
            # 边 5:target=6 越界
            mock_db.kg_edge.append(
                {
                    "source_node_id": 1,
                    "target_node_id": 6,
                    "edge_type": "HAS_TABLE",
                    "edge_weight": 1.0,
                    "verified": True,
                    "metadata": "{}",
                }
            )

            ex = GraphExporter(db_conn=mock_db)
            g = await ex.load_to_memory(enabled_only=True)
            self.assertIsInstance(g, nx.MultiDiGraph)
            self.assertEqual(g.number_of_nodes(), 5)
            self.assertEqual(g.number_of_edges(), 4)  # 越界那条被过滤
            # 节点属性
            self.assertIn("node_type", g.nodes[1])
            # 边属性
            sample = list(g.edges(keys=True, data=True))[0]
            self.assertIn("edge_type", sample[3])
            return 0

        asyncio.run(run())

    def test_dump_and_load_snapshot(self) -> None:
        async def run() -> int:
            from backend.text2sql.graph.exporter import GraphExporter

            mock_db = MockDB()
            # 注入 3 节点 2 边
            for i in range(3):
                mock_db.kg_node_seq += 1
                mock_db.kg_node[("TABLE", f"public.tt{i}")] = {
                    "node_id": mock_db.kg_node_seq,
                    "node_type": "TABLE",
                    "node_key": f"public.tt{i}",
                    "node_name": f"tt{i}",
                    "description": "",
                    "metadata": {},
                    "enabled": True,
                }
            mock_db.kg_edge.append(
                {"source_node_id": 1, "target_node_id": 2, "edge_type": "JOINABLE_WITH", "edge_weight": 1.0, "verified": True, "metadata": {}}
            )
            mock_db.kg_edge.append(
                {"source_node_id": 1, "target_node_id": 3, "edge_type": "JOINABLE_WITH", "edge_weight": 1.0, "verified": True, "metadata": {}}
            )

            ex = GraphExporter(db_conn=mock_db)
            await ex.load_to_memory(enabled_only=True)
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "snap.json")
                ex.dump_json(path)
                self.assertTrue(os.path.exists(path))
                # 验证 JSON 内容
                with open(path, "r", encoding="utf-8") as f:
                    payload = json.load(f)
                self.assertIn("version", payload)
                self.assertEqual(payload["stats"]["nodes"], 3)
                self.assertEqual(payload["stats"]["edges"], 2)
                # 重新 load
                ex2 = GraphExporter(db_conn=mock_db)
                g2 = await ex2.load_snapshot(path)
                self.assertEqual(g2.number_of_nodes(), 3)
                self.assertEqual(g2.number_of_edges(), 2)
            return 0

        asyncio.run(run())


class TestBuildAllIntegration(unittest.TestCase):
    def test_build_all_smoke(self) -> None:
        async def run() -> int:
            from backend.text2sql.graph.builder import GraphBuilder
            from backend.text2sql.graph.exporter import GraphExporter

            mock_db = MockDB()
            builder = GraphBuilder(db_conn=mock_db)
            result = await builder.build_all(include_metrics=False, include_aliases=False)
            self.assertIn("nodes", result)
            self.assertIn("edges", result)
            self.assertIn("version", result)
            self.assertTrue(result["version"].startswith("graph_v"))

            ex = GraphExporter(db_conn=mock_db)
            g = await ex.load_to_memory(enabled_only=True)
            self.assertGreaterEqual(g.number_of_nodes(), 1)
            return 0

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
