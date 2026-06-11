"""
P9: 静态 few-shot 示例(查 verified_query 不到时用)。

注意:
  - 用 List[dict] 存 question / sql
  - 走 PostgreSQL 语法
  - 例 3 条足够(超出走 verified_query 表查)
  - 数据库表名/字段以 DDL 为准(P6 business_tables)
"""
from __future__ import annotations

from typing import Any, Dict, List

# 静态兜底 few-shot(verified_query 表查不到时使用)
FEW_SHOT_EXAMPLES: List[Dict[str, Any]] = [
    {
        "question": "iPhone 15 Pro Max 上个月卖了多少台",
        "sql": (
            "SELECT COALESCE(SUM(oi.quantity), 0) AS sold_qty\n"
            "FROM order_item oi\n"
            "JOIN product p ON p.id = oi.product_id\n"
            "JOIN \"order\" o ON o.id = oi.order_id\n"
            "WHERE p.name ILIKE '%iPhone 15 Pro Max%'\n"
            "  AND o.created_at >= CURRENT_DATE - INTERVAL '30 days'\n"
            "  AND o.status = 'completed'\n"
            "LIMIT 100;"
        ),
    },
    {
        "question": "北京仓库还有多少 iPhone 15 库存",
        "sql": (
            "SELECT COALESCE(SUM(i.available_quantity), 0) AS available_quantity\n"
            "FROM inventory i\n"
            "JOIN product p ON p.id = i.product_id\n"
            "JOIN warehouse w ON w.id = i.warehouse_id\n"
            "WHERE p.name ILIKE '%iPhone 15%'\n"
            "  AND w.city = '北京'\n"
            "LIMIT 100;"
        ),
    },
    {
        "question": "近 7 天退款率",
        "sql": (
            "SELECT\n"
            "  COUNT(*) FILTER (WHERE status = 'refunded')::numeric\n"
            "    / NULLIF(COUNT(*), 0) AS refund_rate\n"
            "FROM \"order\"\n"
            "WHERE created_at >= CURRENT_DATE - INTERVAL '7 days'\n"
            "LIMIT 100;"
        ),
    },
]
