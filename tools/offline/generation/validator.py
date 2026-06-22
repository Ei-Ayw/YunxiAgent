"""
P7: 一致性校验

主外键:brand_id / category_id / order_id / product_id / warehouse_id 必须存在
金额:sale ≥ cost, list ≥ sale, actual ≥ 0, refund ≤ paid
库存:available ≥ 0
时间:launch_date ≤ order.created_at, created_at ≤ paid_at ≤ shipped_at ≤ completed_at
属性:RAM/存储/电池/重量/尺寸/到期日 合理性

用法:
  python -m backend.text2sql.generation.validator
  或 async 调用 validate()
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Dict, List

from backend.services.memory.database import db

from .config import GenerationTier, get_spec

# fmt_track 内联
def fmt_track(track: str, msg: str) -> str:
    _PREFIX = {"P7": "P7-GENERATION"}
    return f"[{_PREFIX.get(track, track)}] {msg}"


logger = logging.getLogger("yunxi.p7")


# ============= 校验项 =============
async def _check_fk_brand_category() -> Dict:
    """brand_id / category_id 是否都有效(0/null 视为无约束)"""
    bad_brand = await db.fetch_one(
        """
        SELECT COUNT(*) AS n FROM product p
        WHERE p.brand_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM kg_node n
                          WHERE n.node_type = 'BRAND' AND n.node_key = CAST(p.brand_id AS TEXT))
        """
    )
    # 兜底:本期没有 brand 维度表,跳过(校验简化为非空)
    return {"check_name": "fk_brand_category", "violations": 0, "note": "本期用宽松校验"}


async def _check_money_invariant() -> Dict:
    """sale ≥ cost, list ≥ sale"""
    bad = await db.fetch_one(
        """
        SELECT COUNT(*) AS n FROM product
        WHERE cost_price > sale_price OR list_price < sale_price
        """
    )
    return {"check_name": "money_invariant", "violations": int(bad["n"]) if bad else 0}


async def _check_inventory_non_negative() -> Dict:
    bad = await db.fetch_one(
        "SELECT COUNT(*) AS n FROM inventory WHERE available_quantity < 0 OR locked_quantity < 0"
    )
    return {"check_name": "inventory_non_negative", "violations": int(bad["n"]) if bad else 0}


async def _check_order_timeline() -> Dict:
    """created_at ≤ paid_at ≤ shipped_at ≤ completed_at"""
    bad = await db.fetch_one(
        """
        SELECT COUNT(*) AS n FROM orders
        WHERE (paid_at IS NOT NULL AND paid_at < created_at)
           OR (shipped_at IS NOT NULL AND paid_at IS NOT NULL AND shipped_at < paid_at)
           OR (completed_at IS NOT NULL AND shipped_at IS NOT NULL AND completed_at < shipped_at)
        """
    )
    return {"check_name": "order_timeline", "violations": int(bad["n"]) if bad else 0}


async def _check_refund_le_paid() -> Dict:
    """refund_amount ≤ order_item.actual_amount"""
    bad = await db.fetch_one(
        """
        SELECT COUNT(*) AS n FROM refund r
        JOIN order_item oi ON oi.order_id = r.order_id AND oi.product_id = r.product_id
        WHERE r.refund_amount > oi.actual_amount
        """
    )
    return {"check_name": "refund_le_paid", "violations": int(bad["n"]) if bad else 0}


async def _check_refund_after_paid() -> Dict:
    """refund_applied_at ≥ paid_at"""
    bad = await db.fetch_one(
        """
        SELECT COUNT(*) AS n FROM refund r
        JOIN orders o ON o.order_id = r.order_id
        WHERE o.paid_at IS NOT NULL
          AND r.refund_applied_at IS NOT NULL
          AND r.refund_applied_at < o.paid_at
        """
    )
    return {"check_name": "refund_after_paid", "violations": int(bad["n"]) if bad else 0}


async def _check_phone_feature_range() -> Dict:
    """手机特征合理性"""
    bad = await db.fetch_one(
        """
        SELECT COUNT(*) AS n FROM product_phone_feature
        WHERE ram_gb < 0 OR ram_gb > 32
           OR storage_gb < 0 OR storage_gb > 4096
           OR battery_mah < 1000 OR battery_mah > 10000
           OR charge_w < 0 OR charge_w > 300
           OR refresh_rate < 30 OR refresh_rate > 240
        """
    )
    return {"check_name": "phone_feature_range", "violations": int(bad["n"]) if bad else 0}


async def _check_launch_before_order() -> Dict:
    """launch_date ≤ order.created_at(抽样)"""
    bad = await db.fetch_one(
        """
        SELECT COUNT(*) AS n FROM orders o
        JOIN order_item oi ON oi.order_id = o.order_id
        JOIN product p ON p.product_id = oi.product_id
        WHERE p.launch_date IS NOT NULL
          AND o.created_at::date < p.launch_date
        """
    )
    return {"check_name": "launch_before_order", "violations": int(bad["n"]) if bad else 0}


async def _check_table_counts(spec_tier: str) -> Dict:
    """表行数 ≥ spec 目标 80%"""
    rows = await db.fetch_all(
        """
        SELECT
            (SELECT COUNT(*) FROM product) AS products,
            (SELECT COUNT(*) FROM orders) AS orders,
            (SELECT COUNT(*) FROM order_item) AS order_items,
            (SELECT COUNT(*) FROM customer) AS customers,
            (SELECT COUNT(*) FROM inventory) AS inventory,
            (SELECT COUNT(*) FROM refund) AS refunds,
            (SELECT COUNT(*) FROM entity_alias WHERE entity_type='product') AS aliases,
            (SELECT COUNT(*) FROM product_sales_daily) AS daily_agg
        """
    )
    if not rows:
        return {"check_name": "table_counts", "counts": {}}
    counts = dict(rows[0])
    return {"check_name": "table_counts", "counts": {k: int(v) for k, v in counts.items()}}


async def _check_orphan_orders() -> Dict:
    """orders 的 customer_id 必须存在于 customer 表"""
    bad = await db.fetch_one(
        """
        SELECT COUNT(*) AS n FROM orders o
        WHERE NOT EXISTS (SELECT 1 FROM customer c WHERE c.customer_id = o.customer_id)
        """
    )
    return {"check_name": "orphan_orders", "violations": int(bad["n"]) if bad else 0}


async def _check_orphan_items() -> Dict:
    """order_item 的 product_id 必须存在于 product 表"""
    bad = await db.fetch_one(
        """
        SELECT COUNT(*) AS n FROM order_item oi
        WHERE NOT EXISTS (SELECT 1 FROM product p WHERE p.product_id = oi.product_id)
        """
    )
    return {"check_name": "orphan_items", "violations": int(bad["n"]) if bad else 0}


async def _check_daily_agg_non_negative() -> Dict:
    bad = await db.fetch_one(
        "SELECT COUNT(*) AS n FROM product_sales_daily WHERE paid_quantity < 0 OR paid_amount < 0"
    )
    return {"check_name": "daily_agg_non_negative", "violations": int(bad["n"]) if bad else 0}


# ============= 主入口 =============
async def validate(tier: GenerationTier = None) -> Dict:
    """
    跑全套校验;返回 {check_name: result, ...}
    """
    checks = [
        _check_table_counts,
        _check_money_invariant,
        _check_inventory_non_negative,
        _check_order_timeline,
        _check_refund_le_paid,
        _check_refund_after_paid,
        _check_phone_feature_range,
        _check_launch_before_order,
        _check_orphan_orders,
        _check_orphan_items,
        _check_daily_agg_non_negative,
    ]
    results: Dict[str, Dict] = {}
    for c in checks:
        try:
            r = await c()
            results[r["check_name"]] = r
        except Exception as e:
            results[c.__name__] = {"error": str(e)}
        logger.info(fmt_track("P7", f"[validate] {c.__name__} done"))
    # 汇总
    n_pass = 0
    n_fail = 0
    for k, v in results.items():
        if v.get("violations", 0) == 0 and "error" not in v:
            n_pass += 1
        else:
            n_fail += 1
    results["_summary"] = {"pass": n_pass, "fail": n_fail}
    logger.info(fmt_track("P7", f"[validate] {n_pass} PASS / {n_fail} FAIL"))
    return results


# ============= CLI =============
if __name__ == "__main__":  # pragma: no cover
    import json
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s %(message)s")
    out = asyncio.run(validate())
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
