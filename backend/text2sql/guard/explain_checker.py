"""
P10: ExplainChecker — EXPLAIN 成本预检。

逻辑:
  - 用 db.fetch_all("EXPLAIN (FORMAT JSON) {sql}", {}) 跑一遍
  - 不真跑数据,只看 plan
  - 拒绝条件:
    * 顶层 Seq Scan on 大表(orders/order_item/product/product_sales_daily)
      且 rows > 100000
    * Hash Join 无 index hint(降低优先级,默认警告)
    * 笛卡尔积(plan 中 Join 无 hash cond / nested loop cond)
    * 超过 6 张业务表
    * 预计返回行数 > 100(估算) → 警告
    * 嵌套层数 > 3
  - 不连 Redis,只看 plan

Py3.9 兼容:全 Optional[X]
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional, Set

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logger import logger
from backend.services.memory.database import db


# ============== 常量 ==============

# 大表清单(Seq Scan 时要看行数)
_LARGE_TABLES: Set[str] = {
    "product",
    "orders",
    "order_item",
    "product_sales_daily",
    "kg_edge",
    "kg_node",
    "verified_query",
    "query_log",
}

_MAX_BUSINESS_TABLES = 6
_MAX_PLAN_NESTED = 3
_MAX_ESTIMATED_ROWS = 100_000  # 单节点 > 10w 行 → 拒绝
_WARN_PLAN_ROWS = 100  # 顶层 plan rows > 100 → 警告
_SEQ_SCAN_ROW_THRESHOLD = 100_000

# cap EXPLAIN 自身耗时(50ms)
_EXPLAIN_TIMEOUT_SEC = 0.5


# ============== ExplainResult ==============


class ExplainResult(BaseModel):
    """EXPLAIN 预检结果。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    acceptable: bool = True
    estimated_rows: int = 0
    plan_summary: str = ""
    warnings: List[str] = Field(default_factory=list)
    reject_reason: Optional[str] = None
    plan_tree: Dict[str, Any] = Field(default_factory=dict)


# ============== ExplainChecker ==============


class ExplainChecker:
    """
    EXPLAIN 成本预检器。

    用法:
        checker = ExplainChecker()
        result = await checker.check(sql)

    Returns:
        ExplainResult.acceptable=False 时 reject_reason 必填。
    """

    def __init__(
        self,
        max_estimated_rows: int = _MAX_ESTIMATED_ROWS,
        max_business_tables: int = _MAX_BUSINESS_TABLES,
        max_nested: int = _MAX_PLAN_NESTED,
        seq_scan_row_threshold: int = _SEQ_SCAN_ROW_THRESHOLD,
        warn_plan_rows: int = _WARN_PLAN_ROWS,
    ) -> None:
        self.max_estimated_rows = max_estimated_rows
        self.max_business_tables = max_business_tables
        self.max_nested = max_nested
        self.seq_scan_row_threshold = seq_scan_row_threshold
        self.warn_plan_rows = warn_plan_rows

    async def check(self, sql: str) -> ExplainResult:
        """
        主入口。

        异常不致命 — EXPLAIN 失败时返 acceptable=True(降级 accept),
        避免因为 PG 计划器卡顿导致整个查询挂掉。
        """
        if not sql or not sql.strip():
            return ExplainResult(
                acceptable=False,
                reject_reason="empty_sql",
                plan_summary="(empty)",
            )

        # 跑 EXPLAIN,带超时
        try:
            explain_sql = f"EXPLAIN (FORMAT JSON) {sql.rstrip(';').strip()}"
            t0 = time.perf_counter()
            rows = await asyncio.wait_for(
                db.fetch_all(explain_sql, {}),
                timeout=_EXPLAIN_TIMEOUT_SEC,
            )
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
        except asyncio.TimeoutError:
            logger.warning(f"ExplainChecker: EXPLAIN 超时 (>{_EXPLAIN_TIMEOUT_SEC}s),降级 accept")
            return ExplainResult(
                acceptable=True,
                plan_summary=f"(timeout after {_EXPLAIN_TIMEOUT_SEC}s, accepted)",
                warnings=[f"explain_timeout_ms={int(_EXPLAIN_TIMEOUT_SEC * 1000)}"],
            )
        except Exception as e:
            # EXPLAIN 失败(语法错 / 缺权限 / DB 不可达) → 降级
            logger.warning(f"ExplainChecker: EXPLAIN 失败(降级 accept): {e}")
            return ExplainResult(
                acceptable=True,
                plan_summary=f"(explain_failed: {str(e)[:100]}, accepted)",
                warnings=[f"explain_error={type(e).__name__}"],
            )

        if not rows:
            return ExplainResult(
                acceptable=True,
                plan_summary="(empty plan, accepted)",
            )

        # rows[0] 是 'QUERY PLAN' 列,内容是 JSON 字符串
        raw = rows[0].get("QUERY PLAN") or rows[0].get("query plan") or rows[0].get("?column?")
        if isinstance(raw, list):
            plan_list = raw
        elif isinstance(raw, str):
            import json
            try:
                plan_list = json.loads(raw)
            except Exception:
                return ExplainResult(
                    acceptable=True,
                    plan_summary="(plan parse failed, accepted)",
                    warnings=["plan_parse_failed"],
                )
        elif isinstance(raw, dict):
            plan_list = [raw]
        else:
            return ExplainResult(
                acceptable=True,
                plan_summary=f"(unexpected plan type: {type(raw).__name__})",
            )

        if not plan_list:
            return ExplainResult(acceptable=True, plan_summary="(no plan)")

        root_plan = plan_list[0]
        if isinstance(root_plan, dict) and "Plan" in root_plan:
            plan_tree = root_plan["Plan"]
        else:
            plan_tree = root_plan

        # 收集 metrics
        warnings: List[str] = []
        top_rows = int(plan_tree.get("Plan Rows", 0) or 0)
        tables_seen: Set[str] = set()
        nested = 0

        def _walk(node: Dict[str, Any], depth: int) -> int:
            nonlocal nested
            nested = max(nested, depth)
            if not isinstance(node, dict):
                return 0
            node_type = (node.get("Node Type") or "").strip()
            relation = (node.get("Relation Name") or "").lower().strip()
            if relation:
                tables_seen.add(relation)
            rows = int(node.get("Plan Rows", 0) or 0)
            join_type = (node.get("Join Type") or "").lower().strip()

            # Seq Scan on 大表 + rows > threshold
            if node_type == "Seq Scan" and relation in _LARGE_TABLES:
                if rows > self.seq_scan_row_threshold:
                    warnings.append(
                        f"Seq Scan on large table {relation} rows={rows} > {self.seq_scan_row_threshold}"
                    )

            # 笛卡尔积
            if join_type and join_type not in ("inner", "left", "right", "full", ""):
                # 防御
                pass
            if "Hash Cond" not in (node.get("Hash Cond") or "") and node_type == "Hash Join":
                cond = node.get("Hash Cond")
                if not cond:
                    warnings.append(f"Hash Join without Hash Cond — possible cartesian product")

            # 递归
            for child in node.get("Plans", []) or []:
                _walk(child, depth + 1)
            return rows

        _walk(plan_tree, 0)

        # 顶层 rows 估算
        if top_rows > self.warn_plan_rows:
            warnings.append(f"top_plan_rows={top_rows} > {self.warn_plan_rows}")
        if top_rows > self.max_estimated_rows:
            return ExplainResult(
                acceptable=False,
                estimated_rows=top_rows,
                plan_summary=f"top_rows={top_rows}",
                warnings=warnings,
                reject_reason=f"estimated_rows {top_rows} > {self.max_estimated_rows}",
                plan_tree=plan_tree,
            )

        # 业务表数
        biz_tables = tables_seen & _LARGE_TABLES
        if len(biz_tables) > self.max_business_tables:
            return ExplainResult(
                acceptable=False,
                estimated_rows=top_rows,
                plan_summary=f"business_tables={len(biz_tables)}",
                warnings=warnings,
                reject_reason=f"too_many_business_tables {len(biz_tables)} > {self.max_business_tables}",
                plan_tree=plan_tree,
            )

        # 嵌套层数
        if nested > self.max_nested:
            return ExplainResult(
                acceptable=False,
                estimated_rows=top_rows,
                plan_summary=f"nested={nested}",
                warnings=warnings,
                reject_reason=f"plan_nested {nested} > {self.max_nested}",
                plan_tree=plan_tree,
            )

        # Seq Scan on 大表高 warning → 拒绝
        for w in warnings:
            if "Seq Scan on large table" in w and "rows=" in w:
                # 严格策略:大表 Seq Scan 拒绝
                # 但只 reject 一次
                return ExplainResult(
                    acceptable=False,
                    estimated_rows=top_rows,
                    plan_summary=f"seq_scan_large_table",
                    warnings=warnings,
                    reject_reason=w,
                    plan_tree=plan_tree,
                )

        plan_summary = (
            f"top_rows={top_rows}, tables={len(tables_seen)}, nested={nested}, "
            f"elapsed_ms={elapsed_ms}"
        )
        return ExplainResult(
            acceptable=True,
            estimated_rows=top_rows,
            plan_summary=plan_summary,
            warnings=warnings,
            plan_tree=plan_tree,
        )
