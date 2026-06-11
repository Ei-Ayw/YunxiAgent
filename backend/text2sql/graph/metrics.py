"""
P8-A: MetricLoader - 业务指标 YAML 加载器。

读取 configs/business_metrics.yaml(50 个指标)写入 business_metric 表,
同时在 kg_node 建 BUSINESS_METRIC 节点,在 kg_edge 建:
    - MEASURED_BY     : TABLE -> METRIC
    - AGGREGATED_BY   : METRIC -> COLUMN(被 SUM/AVG/COUNT 的列)
    - TIME_DIMENSION  : METRIC -> COLUMN(时间列)
    - FILTERED_BY     : METRIC -> COLUMN(过滤列)

YAML 结构示例:
    - code: paid_sales_quantity
      name: 支付销量
      description: 支付/发货/完成订单的总销量(剔除全额退款)
      source_table: order_item
      aggregation: SUM
      target_column: quantity
      time_column: orders.paid_at
      default_filters: { order_status: [PAID, SHIPPED, COMPLETED], refund_status_ne: FULL_REFUND }
      grain: product
      join_with: orders
      join_condition: order_item.order_id = orders.order_id
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

import yaml

from backend.services.memory.database import db
from backend.core.logger import logger
from backend.text2sql.graph.builder import (
    _json_dumps,
    NODE_BUSINESS_METRIC,
    NODE_TABLE,
    NODE_COLUMN,
    EDGE_MEASURED_BY,
    EDGE_AGGREGATED_BY,
    EDGE_TIME_DIMENSION,
    EDGE_FILTERED_BY,
)


DEFAULT_METRICS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__)))),
    "configs",
    "business_metrics.yaml",
)


class MetricLoader:
    """业务指标加载器:从 YAML -> business_metric + kg_node + kg_edge。"""

    def __init__(self, db_conn: Any = None, default_path: Optional[str] = None) -> None:
        self.db = db_conn if db_conn is not None else db
        self.default_path = default_path or DEFAULT_METRICS_PATH

    async def load_from_yaml(self, path: Optional[str] = None) -> int:
        """
        读 YAML -> upsert business_metric -> 写 kg_node/kg_edge 边。
        返回新增/更新的 metric 数量。
        """
        yaml_path = path or self.default_path
        if not os.path.exists(yaml_path):
            logger.warning("MetricLoader: 找不到 YAML 文件 %s,跳过", yaml_path)
            return 0

        with open(yaml_path, "r", encoding="utf-8") as f:
            metrics: List[Dict[str, Any]] = yaml.safe_load(f) or []
        if not isinstance(metrics, list):
            logger.error("MetricLoader: YAML 根节点必须是 list,实际=%s", type(metrics).__name__)
            return 0

        added = 0
        for m in metrics:
            if not isinstance(m, dict):
                continue
            code = m.get("code")
            if not code:
                logger.warning("MetricLoader: 缺少 code 字段,跳过 entry=%s", m)
                continue
            ok = await self._upsert_metric(m)
            if ok:
                added += 1

        logger.info("MetricLoader: loaded %d metrics from %s", added, yaml_path)
        return added

    async def _upsert_metric(self, m: Dict[str, Any]) -> bool:
        """写入一行 business_metric,同步建 kg 节点和边。"""
        code = m["code"]
        name = m.get("name", code)
        desc = m.get("description", "")
        expr = m.get("expression", "")
        agg = m.get("aggregation", "")
        source_table = m.get("source_table", "")
        time_col = m.get("time_column", "")
        default_filters = m.get("default_filters", {}) or {}
        aliases = m.get("aliases", []) or []
        grain = m.get("grain", "")
        target_column = m.get("target_column", "")

        # 1) 写业务表
        await self.db.execute(
            """
            INSERT INTO business_metric (
                metric_code, metric_name, description, expression, aggregation,
                source_table, time_column, default_filters, aliases, grain, enabled
            ) VALUES (
                :code, :name, :desc, :expr, :agg,
                :src, :tc, CAST(:df AS jsonb), CAST(:al AS jsonb), :grain, TRUE
            )
            ON CONFLICT (metric_code) DO UPDATE
              SET metric_name = EXCLUDED.metric_name,
                  description = EXCLUDED.description,
                  expression = EXCLUDED.expression,
                  aggregation = EXCLUDED.aggregation,
                  source_table = EXCLUDED.source_table,
                  time_column = EXCLUDED.time_column,
                  default_filters = EXCLUDED.default_filters,
                  aliases = EXCLUDED.aliases,
                  grain = EXCLUDED.grain,
                  enabled = TRUE
            """,
            {
                "code": code,
                "name": name,
                "desc": desc,
                "expr": expr,
                "agg": agg,
                "src": source_table,
                "tc": time_col,
                "df": _json_dumps(default_filters),
                "al": _json_dumps(aliases),
                "grain": grain,
            },
        )

        # 2) kg_node: BUSINESS_METRIC
        bm_id = await self._upsert_kg_node(
            NODE_BUSINESS_METRIC,
            f"public.{code}",
            node_name=name,
            description=desc,
            metadata={
                "code": code,
                "source_table": source_table,
                "aggregation": agg,
                "target_column": target_column,
                "time_column": time_col,
                "grain": grain,
            },
        )
        if not bm_id:
            return False

        # 3) MEASURED_BY: TABLE -> METRIC
        if source_table:
            tbl_id = await self._find_table_node(source_table)
            if tbl_id:
                await self._upsert_edge(tbl_id, bm_id, EDGE_MEASURED_BY, weight=2.0, verified=False)

        # 4) AGGREGATED_BY: METRIC -> COLUMN
        if target_column and source_table:
            col_id = await self._find_column_node(source_table, target_column)
            if col_id:
                await self._upsert_edge(bm_id, col_id, EDGE_AGGREGATED_BY, weight=2.0, verified=False)

        # 5) TIME_DIMENSION: METRIC -> COLUMN(可能跨表,支持 orders.paid_at 写法)
        if time_col:
            tt, tc = _split_qualified(time_col)
            col_id = await self._find_column_node(tt, tc)
            if col_id:
                await self._upsert_edge(bm_id, col_id, EDGE_TIME_DIMENSION, weight=2.0, verified=False)

        # 6) FILTERED_BY: METRIC -> COLUMN(从 default_filters 推)
        for fk, fv in default_filters.items():
            # fk 形如 order_status / refund_status_ne
            base = str(fk).replace("_ne", "")
            if source_table:
                col_id = await self._find_column_node(source_table, base)
                if col_id:
                    await self._upsert_edge(
                        bm_id, col_id, EDGE_FILTERED_BY, weight=2.0, verified=False,
                        metadata={"values": fv, "op": "ne" if fk.endswith("_ne") else "in"},
                    )

        return True

    # ---------------- KG 辅助 ----------------

    async def _upsert_kg_node(
        self,
        node_type: str,
        node_key: str,
        node_name: Optional[str] = None,
        description: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> int:
        meta_json = _json_dumps(metadata or {})
        rows = await self.db.fetch_all(
            """
            INSERT INTO kg_node (node_type, node_key, node_name, description, metadata, enabled)
            VALUES (:nt, :nk, :nm, :desc, CAST(:meta AS jsonb), TRUE)
            ON CONFLICT (node_type, node_key) DO UPDATE
              SET node_name = COALESCE(EXCLUDED.node_name, kg_node.node_name),
                  description = COALESCE(EXCLUDED.description, kg_node.description),
                  metadata = COALESCE(EXCLUDED.metadata, kg_node.metadata),
                  enabled = TRUE
            RETURNING node_id
            """,
            {"nt": node_type, "nk": node_key, "nm": node_name, "desc": description, "meta": meta_json},
        )
        if rows:
            return int(rows[0]["node_id"])
        return 0

    async def _upsert_edge(
        self,
        src: int,
        tgt: int,
        edge_type: str,
        weight: float = 1.0,
        verified: bool = False,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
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
            {"s": src, "t": tgt, "et": edge_type, "w": weight, "v": verified, "meta": meta_json},
        )

    async def _find_table_node(self, table_name: str) -> Optional[int]:
        # 注意:GraphBuilder._node_key 拼接了类型前缀,这里要保持一致
        nk = f"TABLE::public.{table_name}"
        row = await self.db.fetch_one(
            "SELECT node_id FROM kg_node WHERE node_type = :t AND node_key = :nk",
            {"t": NODE_TABLE, "nk": nk},
        )
        return int(row["node_id"]) if row else None

    async def _find_column_node(self, table_name: str, column_name: str) -> Optional[int]:
        if not table_name or not column_name:
            return None
        nk = f"COLUMN::public.{table_name}.{column_name}"
        row = await self.db.fetch_one(
            "SELECT node_id FROM kg_node WHERE node_type = :t AND node_key = :nk",
            {"t": NODE_COLUMN, "nk": nk},
        )
        return int(row["node_id"]) if row else None


def _split_qualified(qualified: str) -> Tuple[str, str]:
    """'orders.paid_at' -> ('orders', 'paid_at')。无 . 则 table 留空。"""
    if "." in qualified:
        a, b = qualified.split(".", 1)
        return a, b
    return "", qualified
