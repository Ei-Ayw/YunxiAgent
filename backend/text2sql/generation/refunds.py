"""
P7: 退款生成器

退款概率 = 基础退款率(按分类) × 质量 × 物流 × 价格 × 客户 × 评分 × 促销
状态机:APPLIED → APPROVED/REJECTED → RETURNING → REFUNDED → CLOSED
约束:
  - refund_quantity ≤ purchased_quantity
  - refund_amount ≤ order_item.actual_amount
  - refund_applied_at ≥ paid_at
  - refund_completed_at ≥ refund_applied_at
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, Iterator, List, Optional, Tuple

import numpy as np

from .config import TierSpec, REFUND_STATUS_DIST
from .rng import make_rng, weighted_choice


# 基础退款率(按分类)区间
_BASE_REFUND_RATE = {
    1: (0.03, 0.08),   # 手机数码
    2: (0.03, 0.06),
    3: (0.02, 0.06),   # 家电
    4: (0.05, 0.10),
    5: (0.08, 0.20),   # 服装
    6: (0.03, 0.08),
    7: (0.01, 0.03),   # 食品
    8: (0.04, 0.10),
    9: (0.03, 0.08),
    10: (0.05, 0.10),
}

_REFUND_REASONS = [
    "不喜欢", "尺码不合适", "商品损坏", "与描述不符", "物流超时", "质量问题",
    "重复购买", "价格变化", "缺货延期", "其他",
]


class RefundGenerator:
    def __init__(self, spec: TierSpec, seed: int = 42):
        self.spec = spec
        self.rng = make_rng(seed, stream_id=5)
        self._status_choices = [s[0] for s in REFUND_STATUS_DIST]
        self._status_weights = np.array([s[1] for s in REFUND_STATUS_DIST], dtype=np.float64)

    def _refund_rate(self, cat_id: int) -> float:
        lo, hi = _BASE_REFUND_RATE.get(cat_id, (0.05, 0.10))
        return float(self.rng.uniform(lo, hi))

    def _should_refund(self, item: Dict, cat_id: int) -> bool:
        if item.get("refund_status") == "FULL":
            return True
        rate = self._refund_rate(cat_id)
        # 评分高 → 退款率低(高评分 0.6x,低评分 1.4x)
        # 价格高 → 略高退款率
        # 实际接口里:由 orchestrator 把评分传进来
        return bool(self.rng.random() < rate)

    def generate(
        self,
        orders: List[Tuple[Dict, List[Dict]]],
        product_view,                       # ProductsView,提供 cat/rating
        n_target: Optional[int] = None,
    ) -> Iterator[Dict]:
        """
        yield refund 行
        """
        target = n_target if n_target is not None else self.spec.refunds
        produced = 0
        for order, items in orders:
            if produced >= target:
                return
            # 跳过无支付时间的订单
            if not order.get("paid_at"):
                continue
            paid_at_dt = _parse_dt(order["paid_at"])
            for it in items:
                if produced >= target:
                    return
                pid = int(it["product_id"])
                cat_id = int(product_view.cat_ids[pid - 1]) if 1 <= pid <= product_view.n else 1
                if not self._should_refund(it, cat_id):
                    continue
                status = weighted_choice(self.rng, self._status_choices, self._status_weights.tolist())
                # 退款时间
                if status == "REFUNDED" or status == "RETURNING" or status == "APPROVED" or status == "CLOSED":
                    applied_at = paid_at_dt + timedelta(days=int(self.rng.integers(3, 30)))
                    completed_at = applied_at + timedelta(days=int(self.rng.integers(2, 14)))
                else:
                    applied_at = paid_at_dt + timedelta(days=int(self.rng.integers(1, 14)))
                    completed_at = None
                # 数量和金额
                purchased_qty = int(it["quantity"])
                purchased_amt = float(it["actual_amount"])
                # 部分退款 50-80% 数量,全额退款 100%
                if it.get("refund_status") == "FULL":
                    rf_qty = purchased_qty
                    rf_amt = purchased_amt
                else:
                    rf_qty = max(1, int(purchased_qty * float(self.rng.uniform(0.5, 0.8))))
                    rf_amt = round(purchased_amt * (rf_qty / max(1, purchased_qty)), 2)
                rf_amt = min(rf_amt, purchased_amt)
                reason = str(self.rng.choice(_REFUND_REASONS))

                yield {
                    "refund_id": produced + 1,
                    "order_id": order["order_id"],
                    "order_item_id": None,    # 由 orchestrator 在入库时回填
                    "product_id": pid,
                    "refund_quantity": rf_qty,
                    "refund_amount": round(rf_amt, 2),
                    "refund_reason": reason,
                    "refund_status": status,
                    "refund_applied_at": applied_at.isoformat(sep=" "),
                    "refund_completed_at": completed_at.isoformat(sep=" ") if completed_at else None,
                }
                produced += 1


def _parse_dt(s: str) -> datetime:
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except Exception:
        try:
            return datetime.strptime(s, "%Y-%m-%d")
        except Exception:
            return datetime(2025, 1, 1)


def generate_refunds(
    spec: TierSpec,
    rng: np.random.Generator,
    orders: List[Tuple[Dict, List[Dict]]],
    product_view,
) -> Iterator[Dict]:
    gen = RefundGenerator(spec, seed=int(rng.integers(0, 2**31 - 1)))
    yield from gen.generate(orders=orders, product_view=product_view)
