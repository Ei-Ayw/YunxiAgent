"""
P7: 日销量聚合表生成器(product_sales_daily)

从 orders + order_item 聚合成 (stat_date, product_id) 维度:
  paid_quantity / paid_amount / order_count / refund_quantity / refund_amount

聚合范围:近 spec.daily_agg_days 天
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Dict, Iterator, List, Optional, Tuple

from .config import TierSpec


def __parse_dt(s) -> datetime:
    if not s:
        return None
    if isinstance(s, datetime):
        return s
    if hasattr(s, "year") and hasattr(s, "month") and hasattr(s, "day"):
        return datetime(s.year, s.month, s.day)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(s), fmt)
        except Exception:
            continue
    return None


def aggregate_daily_sales(
    spec: TierSpec,
    orders: List[Tuple[Dict, List[Dict]]],
    refunds: List[Dict] = None,
) -> Iterator[Dict]:
    """
    yield 日聚合行
    """
    refunds = refunds or []
    # paid 聚合:(date, product_id) -> qty/amt/order_count
    agg: Dict[Tuple[str, int], Dict[str, float]] = defaultdict(
        lambda: {"paid_quantity": 0, "paid_amount": 0.0, "order_count": 0}
    )
    for order, items in orders:
        if order.get("order_status") in ("CANCELLED", "CREATED", None):
            continue
        dt = __parse_dt(order.get("paid_at") or order.get("created_at") or "")
        if dt is None:
            continue
        d = dt.date()  # P9 修复:date 对象,asyncpg 直接绑定
        order_counted = False
        for it in items:
            pid = int(it["product_id"])
            qty = int(it["quantity"])
            amt = float(it["actual_amount"])
            key = (d, pid)
            agg[key]["paid_quantity"] += qty
            agg[key]["paid_amount"] += amt
            if not order_counted:
                agg[key]["order_count"] += 1
                order_counted = True
    # refunds
    for r in refunds:
        dt = __parse_dt(r.get("refund_completed_at") or r.get("refund_applied_at") or "")
        if dt is None:
            continue
        d = dt.date()  # P9 修复:date 对象(不是字符串)
        pid = int(r["product_id"])
        key = (d, pid)
        if key not in agg:
            agg[key] = {"paid_quantity": 0, "paid_amount": 0.0, "order_count": 0}
        agg[key]["refund_quantity"] = agg[key].get("refund_quantity", 0) + int(r["refund_quantity"])
        agg[key]["refund_amount"] = agg[key].get("refund_amount", 0.0) + float(r["refund_amount"])

    for (d, pid), v in agg.items():
        yield {
            "stat_date": d,
            "product_id": pid,
            "paid_quantity": int(v["paid_quantity"]),
            "paid_amount": round(v["paid_amount"], 2),
            "order_count": int(v["order_count"]),
            "refund_quantity": int(v.get("refund_quantity", 0)),
            "refund_amount": round(v.get("refund_amount", 0.0), 2),
        }
