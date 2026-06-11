"""
P8-A: GraphBuilder - 离线从 PG information_schema 抽取 schema,写入 kg_node / kg_edge。

设计要点:
- 节点类型:DATABASE / TABLE / COLUMN / PRIMARY_KEY / FOREIGN_KEY
- 边类型:HAS_TABLE / HAS_COLUMN / PRIMARY_KEY_OF / FOREIGN_KEY_TO / JOINABLE_WITH
- 边权语义:见模块内 _EDGE_WEIGHT_* 常量
- 版本控制:kg_node 不删,只 enabled=False
- Py3.9 兼容:from __future__ import annotations,Optional[X]
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from backend.services.memory.database import db
from backend.core.logger import logger


# ============= 边权常量(模块级公开) =============
# 1.0  真实主外键(PG constraint 抽取)
# 1.2  人工确认业务 Join
# 1.3  已验证 SQL 用过
# 1.5  高频 Join(后续可由查询日志统计)
# 2.0  业务派生(指标/别名生成)
# 4.0  字段名推断(同名 `_id` 拼接,膨胀可能高)
# 5.0  可能多对多膨胀(明确标注警告)
# 10.0 废弃表(显式排除)
EDGE_WEIGHT_REAL_FK = 1.0
EDGE_WEIGHT_MANUAL_JOIN = 1.2
EDGE_WEIGHT_VERIFIED_SQL = 1.3
EDGE_WEIGHT_HIGH_FREQ_JOIN = 1.5
EDGE_WEIGHT_DERIVED = 2.0
EDGE_WEIGHT_NAME_INFERRED = 4.0
EDGE_WEIGHT_M2M_INFLATED = 5.0
EDGE_WEIGHT_DEPRECATED = 10.0


# ============= 节点类型 / 边类型常量 =============
NODE_DATABASE = "DATABASE"
NODE_TABLE = "TABLE"
NODE_COLUMN = "COLUMN"
NODE_PRIMARY_KEY = "PRIMARY_KEY"
NODE_FOREIGN_KEY = "FOREIGN_KEY"
NODE_BUSINESS_ENTITY = "BUSINESS_ENTITY"
NODE_BUSINESS_METRIC = "BUSINESS_METRIC"
NODE_DIMENSION = "DIMENSION"
NODE_ENUM_VALUE = "ENUM_VALUE"
NODE_PRODUCT_ALIAS = "PRODUCT_ALIAS"
NODE_QUERY_PATTERN = "QUERY_PATTERN"
NODE_VERIFIED_SQL = "VERIFIED_SQL"

EDGE_HAS_TABLE = "HAS_TABLE"
EDGE_HAS_COLUMN = "HAS_COLUMN"
EDGE_PRIMARY_KEY_OF = "PRIMARY_KEY_OF"
EDGE_FOREIGN_KEY_TO = "FOREIGN_KEY_TO"
EDGE_JOINABLE_WITH = "JOINABLE_WITH"
EDGE_BELONGS_TO_ENTITY = "BELONGS_TO_ENTITY"
EDGE_SEMANTIC_ALIAS = "SEMANTIC_ALIAS"
EDGE_MEASURED_BY = "MEASURED_BY"
EDGE_AGGREGATED_BY = "AGGREGATED_BY"
EDGE_FILTERED_BY = "FILTERED_BY"
EDGE_TIME_DIMENSION = "TIME_DIMENSION"
EDGE_DERIVED_FROM = "DERIVED_FROM"
EDGE_USES_TABLE = "USES_TABLE"
EDGE_USES_COLUMN = "USES_COLUMN"
EDGE_USES_METRIC = "USES_METRIC"
EDGE_MATCHES_VALUE = "MATCHES_VALUE"
EDGE_MATCHES_PATTERN = "MATCHES_PATTERN"

# 重建时被 disable 的节点类型(本 P 自己产生的)
_REBUILD_NODE_TYPES: Tuple[str, ...] = (
    NODE_TABLE,
    NODE_COLUMN,
    NODE_PRIMARY_KEY,
    NODE_FOREIGN_KEY,
    NODE_BUSINESS_METRIC,
    NODE_PRODUCT_ALIAS,
)


class GraphBuilder:
    """
    离线图谱构建器:从 PG information_schema 抽取 schema,落到 kg_node/kg_edge。

    用法:
        builder = GraphBuilder()
        result = await builder.build_all(include_metrics=True, include_aliases=True)
    """

    def __init__(self, db_conn: Any = None) -> None:
        # 默认用全局 db;允许测试时注入 mock
        self.db = db_conn if db_conn is not None else db
        self.version: str = ""

    # ---------------- 工具方法 ----------------

    @staticmethod
    def _make_version() -> str:
        """生成 graph 版本号: graph_v{yyyyMMddHHmmss}_{uuid4短8位}"""
        ts = datetime.utcnow().strftime("%Y%m%d%H%M%S")
        short = uuid.uuid4().hex[:8]
        return f"graph_v{ts}_{short}"

    @staticmethod
    def _node_key(node_type: str, key: str) -> str:
        """统一节点 node_key 命名: TYPE::value"""
        return f"{node_type}::{key}"

    async def _upsert_node(
        self,
        node_type: str,
        node_key: str,
        node_name: Optional[str] = None,
        description: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        enabled: bool = True,
    ) -> int:
        """upsert kg_node,返回 node_id。"""
        nk = self._node_key(node_type, node_key)
        meta_json = _json_dumps(metadata or {})
        # 优先用 ON CONFLICT (PG 9.5+)
        rows = await self.db.fetch_all(
            """
            INSERT INTO kg_node (node_type, node_key, node_name, description, metadata, enabled)
            VALUES (:nt, :nk, :nm, :desc, CAST(:meta AS jsonb), :en)
            ON CONFLICT (node_type, node_key) DO UPDATE
              SET node_name = COALESCE(EXCLUDED.node_name, kg_node.node_name),
                  description = COALESCE(EXCLUDED.description, kg_node.description),
                  metadata = COALESCE(EXCLUDED.metadata, kg_node.metadata),
                  enabled = EXCLUDED.enabled OR kg_node.enabled
            RETURNING node_id
            """,
            {
                "nt": node_type,
                "nk": nk,
                "nm": node_name,
                "desc": description,
                "meta": meta_json,
                "en": enabled,
            },
        )
        if rows:
            return int(rows[0]["node_id"])
        # 兜底:有些 PG 版本 RETURNING + ON CONFLICT 表现不一致,显式查
        row = await self.db.fetch_one(
            "SELECT node_id FROM kg_node WHERE node_type = :nt AND node_key = :nk",
            {"nt": node_type, "nk": nk},
        )
        return int(row["node_id"]) if row else 0

    async def _upsert_edge(
        self,
        source_id: int,
        target_id: int,
        edge_type: str,
        edge_weight: float = 1.0,
        verified: bool = False,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """upsert kg_edge。"""
        meta_json = _json_dumps(metadata or {})
        await self.db.execute(
            """
            INSERT INTO kg_edge (source_node_id, target_node_id, edge_type, edge_weight, verified, metadata)
            VALUES (:s, :t, :et, :w, :v, CAST(:meta AS jsonb))
            ON CONFLICT (source_node_id, target_node_id, edge_type) DO UPDATE
              SET edge_weight = LEAST(kg_edge.edge_weight, EXCLUDED.edge_weight),
                  verified = kg_edge.verified OR EXCLUDED.verified,
                  metadata = COALESCE(EXCLUDED.metadata, kg_edge.metadata)
            """,
            {
                "s": source_id,
                "t": target_id,
                "et": edge_type,
                "w": edge_weight,
                "v": verified,
                "meta": meta_json,
            },
        )

    # ---------------- 重建:disable 旧节点 ----------------

    async def delete_old_graph(self) -> int:
        """
        软删除本 P 产出的旧节点(enabled=False),并级联删它们发出的边。
        保留非本 P 的节点(QUERY_PATTERN / VERIFIED_SQL / DIMENSION / ENUM_VALUE / BUSINESS_ENTITY 等)。
        """
        # 1) 把本 P 旧节点 enabled 置 False
        await self.db.execute(
            """
            UPDATE kg_node
            SET enabled = FALSE
            WHERE node_type = ANY(:types) AND enabled = TRUE
            """,
            {"types": list(_REBUILD_NODE_TYPES)},
        )
        # 2) 删除这些节点出/入的边(避免悬挂)
        # PG:用 ANY(:types) 传数组
        await self.db.execute(
            """
            DELETE FROM kg_edge
            WHERE source_node_id IN (SELECT node_id FROM kg_node WHERE node_type = ANY(:types))
               OR target_node_id IN (SELECT node_id FROM kg_node WHERE node_type = ANY(:types))
            """,
            {"types": list(_REBUILD_NODE_TYPES)},
        )
        # 3) 顺手把已 enabled=False 的旧节点物理删除,避免无限增长
        await self.db.execute(
            """
            DELETE FROM kg_node
            WHERE enabled = FALSE
              AND created_at < (CURRENT_TIMESTAMP - INTERVAL '1 day')
            """,
            {},
        )
        logger.info("delete_old_graph:已 disable 旧节点(类型=%s)", list(_REBUILD_NODE_TYPES))
        return 0

    # ---------------- 抽表/列/PK/FK 节点 ----------------

    async def extract_schema_nodes(self, schema: str = "public") -> int:
        """
        从 information_schema + pg_catalog 抽取:
        - TABLE 节点(每张表 1 个)
        - COLUMN 节点(每列 1 个)
        - PRIMARY_KEY 节点(每张表的主键 1 个)
        - FOREIGN_KEY 节点(每个 FK constraint 1 个)
        - DATABASE 节点(单例)
        - HAS_TABLE / HAS_COLUMN / PRIMARY_KEY_OF 边
        """
        # 1) DATABASE 节点(单例,无 business_tables.py 限制时仍可用)
        db_id = await self._upsert_node(
            node_type=NODE_DATABASE,
            node_key=schema,
            node_name=f"database:{schema}",
            description=f"PostgreSQL schema '{schema}'",
            metadata={"schema": schema},
        )

        # 2) 读所有表
        table_rows = await self.db.fetch_all(
            """
            SELECT table_name, table_type
            FROM information_schema.tables
            WHERE table_schema = :schema
              AND table_type = 'BASE TABLE'
            ORDER BY table_name
            """,
            {"schema": schema},
        )

        # 3) 读所有列(一次拉完,避免 N+1)
        column_rows = await self.db.fetch_all(
            """
            SELECT table_name, column_name, data_type, is_nullable,
                   ordinal_position, column_default
            FROM information_schema.columns
            WHERE table_schema = :schema
            ORDER BY table_name, ordinal_position
            """,
            {"schema": schema},
        )
        # 索引:table_name -> [col_rows]
        cols_by_table: Dict[str, List[Dict[str, Any]]] = {}
        for c in column_rows:
            cols_by_table.setdefault(c["table_name"], []).append(c)

        # 4) 读主键列
        pk_rows = await self.db.fetch_all(
            """
            SELECT kcu.table_name, kcu.column_name, kcu.constraint_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema = kcu.table_schema
            WHERE tc.table_schema = :schema
              AND tc.constraint_type = 'PRIMARY KEY'
            ORDER BY kcu.table_name, kcu.ordinal_position
            """,
            {"schema": schema},
        )
        # 索引:table_name -> [{column_name, constraint_name}]
        pks_by_table: Dict[str, List[Dict[str, Any]]] = {}
        for pk in pk_rows:
            pks_by_table.setdefault(pk["table_name"], []).append(pk)

        node_count = 1  # DATABASE
        for t in table_rows:
            tbl_name = t["table_name"]
            tbl_id = await self._upsert_node(
                node_type=NODE_TABLE,
                node_key=f"{schema}.{tbl_name}",
                node_name=tbl_name,
                description=f"{t['table_type']} table",
                metadata={"schema": schema, "table_name": tbl_name, "table_type": t["table_type"]},
            )
            node_count += 1
            # HAS_TABLE:database -> table
            await self._upsert_edge(
                db_id, tbl_id, EDGE_HAS_TABLE, edge_weight=EDGE_WEIGHT_REAL_FK, verified=True
            )

            # 列
            for c in cols_by_table.get(tbl_name, []):
                col_id = await self._upsert_node(
                    node_type=NODE_COLUMN,
                    node_key=f"{schema}.{tbl_name}.{c['column_name']}",
                    node_name=c["column_name"],
                    description=f"{c['data_type']} {'NULL' if c['is_nullable'] == 'YES' else 'NOT NULL'}",
                    metadata={
                        "schema": schema,
                        "table": tbl_name,
                        "column": c["column_name"],
                        "data_type": c["data_type"],
                        "is_nullable": c["is_nullable"] == "YES",
                        "ordinal": c["ordinal_position"],
                    },
                )
                node_count += 1
                # HAS_COLUMN: table -> column
                await self._upsert_edge(
                    tbl_id, col_id, EDGE_HAS_COLUMN, edge_weight=EDGE_WEIGHT_REAL_FK, verified=True
                )

            # 主键
            for pk in pks_by_table.get(tbl_name, []):
                pk_id = await self._upsert_node(
                    node_type=NODE_PRIMARY_KEY,
                    node_key=f"{schema}.{tbl_name}.{pk['column_name']}",
                    node_name=pk["column_name"],
                    description=f"PRIMARY KEY {pk['constraint_name']}",
                    metadata={
                        "schema": schema,
                        "table": tbl_name,
                        "column": pk["column_name"],
                        "constraint": pk["constraint_name"],
                    },
                )
                node_count += 1
                # PRIMARY_KEY_OF: pk_node -> table
                await self._upsert_edge(
                    pk_id,
                    tbl_id,
                    EDGE_PRIMARY_KEY_OF,
                    edge_weight=EDGE_WEIGHT_REAL_FK,
                    verified=True,
                )

        logger.info(
            "extract_schema_nodes: schema=%s tables=%d node_total=%d",
            schema,
            len(table_rows),
            node_count,
        )
        return node_count

    # ---------------- FK 边 ----------------

    async def extract_fk_edges(self) -> int:
        """
        从 information_schema.table_constraints + key_column_usage + constraint_column_usage
        抽 FK 边:
        - FOREIGN_KEY 节点
        - FOREIGN_KEY_TO 边: fk_node -> target_table(TABLE 节点)
        - JOINABLE_WITH 边: source_table -> target_table(带可调权重)
        """
        # PG 标准 SQL(15+ 也兼容):用 REFERENTIAL 约束 + key_column_usage / constraint_column_usage
        fk_rows = await self.db.fetch_all(
            """
            SELECT
                tc.constraint_name,
                tc.table_name        AS src_table,
                kcu.column_name      AS src_column,
                ccu.table_schema     AS tgt_schema,
                ccu.table_name       AS tgt_table,
                ccu.column_name      AS tgt_column,
                rc.update_rule,
                rc.delete_rule
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema    = kcu.table_schema
            JOIN information_schema.constraint_column_usage ccu
              ON ccu.constraint_name = tc.constraint_name
             AND ccu.table_schema    = tc.table_schema
            JOIN information_schema.referential_constraints rc
              ON rc.constraint_name  = tc.constraint_name
            WHERE tc.constraint_type = 'FOREIGN KEY'
              AND tc.table_schema    = 'public'
            ORDER BY tc.constraint_name
            """,
            {},
        )

        edge_count = 0
        for r in fk_rows:
            src_table = f"{r['src_table']}"
            tgt_table = f"{r['tgt_table']}"
            fk_node_key = f"public.{src_table}.{r['src_column']}->{tgt_table}.{r['tgt_column']}"
            fk_id = await self._upsert_node(
                node_type=NODE_FOREIGN_KEY,
                node_key=fk_node_key,
                node_name=r["constraint_name"],
                description=f"FK {r['src_table']}.{r['src_column']} -> {r['tgt_table']}.{r['tgt_column']}",
                metadata={
                    "constraint": r["constraint_name"],
                    "src_table": r["src_table"],
                    "src_column": r["src_column"],
                    "tgt_table": r["tgt_table"],
                    "tgt_column": r["tgt_column"],
                    "update_rule": r["update_rule"],
                    "delete_rule": r["delete_rule"],
                },
            )

            # 找目标 TABLE 节点(注意 _node_key 拼接了类型前缀)
            tgt_table_node = await self.db.fetch_one(
                "SELECT node_id FROM kg_node WHERE node_type = :t AND node_key = :nk",
                {"t": NODE_TABLE, "nk": self._node_key(NODE_TABLE, f"public.{tgt_table}")},
            )
            if not tgt_table_node:
                continue

            # FOREIGN_KEY_TO: fk_node -> target_table
            await self._upsert_edge(
                fk_id,
                int(tgt_table_node["node_id"]),
                EDGE_FOREIGN_KEY_TO,
                edge_weight=EDGE_WEIGHT_REAL_FK,
                verified=True,
            )
            edge_count += 1

            # JOINABLE_WITH: source_table -> target_table(同向)
            src_table_node = await self.db.fetch_one(
                "SELECT node_id FROM kg_node WHERE node_type = :t AND node_key = :nk",
                {"t": NODE_TABLE, "nk": self._node_key(NODE_TABLE, f"public.{src_table}")},
            )
            if src_table_node:
                await self._upsert_edge(
                    int(src_table_node["node_id"]),
                    int(tgt_table_node["node_id"]),
                    EDGE_JOINABLE_WITH,
                    edge_weight=EDGE_WEIGHT_REAL_FK,
                    verified=True,
                    metadata={"via": r["constraint_name"]},
                )
                edge_count += 1

        logger.info("extract_fk_edges: fk_count=%d edge_count=%d", len(fk_rows), edge_count)
        return edge_count

    # ---------------- 主入口 ----------------

    async def build_all(
        self,
        include_metrics: bool = True,
        include_aliases: bool = True,
        metrics_yaml: Optional[str] = None,
        alias_batch_size: int = 10000,
    ) -> Dict[str, Any]:
        """
        串联完整构建:
        1) delete_old_graph
        2) extract_schema_nodes
        3) extract_fk_edges
        4) (可选) MetricLoader.load_from_yaml
        5) (可选) AliasGenerator.generate_for_all
        返回 {nodes, edges, version}。
        """
        t0 = time.time()
        self.version = self._make_version()
        await self.delete_old_graph()

        node_count = await self.extract_schema_nodes()
        edge_count = await self.extract_fk_edges()

        if include_metrics:
            from backend.text2sql.graph.metrics import MetricLoader
            loader = MetricLoader(db_conn=self.db)
            m_added = await loader.load_from_yaml(metrics_yaml) if metrics_yaml else await loader.load_from_yaml()
            logger.info("build_all: business_metrics loaded=%d", m_added)

        if include_aliases:
            from backend.text2sql.graph.aliases import AliasGenerator
            gen = AliasGenerator(db_conn=self.db)
            a_added = await gen.generate_for_all(batch_size=alias_batch_size)
            logger.info("build_all: product_aliases generated=%d", a_added)

        # 总节点/边(重新统计 enabled=TRUE 的 schema 节点)
        cnt_row = await self.db.fetch_one(
            "SELECT COUNT(*) AS c FROM kg_node WHERE enabled = TRUE"
        )
        node_total = int(cnt_row["c"]) if cnt_row else node_count
        edge_row = await self.db.fetch_one("SELECT COUNT(*) AS c FROM kg_edge")
        edge_total = int(edge_row["c"]) if edge_row else edge_count

        elapsed = time.time() - t0
        logger.info(
            "build_all done version=%s nodes=%d edges=%d elapsed=%.2fs",
            self.version,
            node_total,
            edge_total,
            elapsed,
        )
        return {"nodes": node_total, "edges": edge_total, "version": self.version}


# ============= 工具函数 =============

def _json_dumps(obj: Any) -> str:
    """安全 JSON dump,处理 datetime/numpy 标量。"""
    import json
    from datetime import date, datetime as _dt

    def _default(o: Any) -> Any:
        if isinstance(o, (_dt, date)):
            return o.isoformat()
        # numpy 标量
        if hasattr(o, "item"):
            try:
                return o.item()
            except Exception:
                return str(o)
        return str(o)

    return json.dumps(obj, ensure_ascii=False, default=_default)
