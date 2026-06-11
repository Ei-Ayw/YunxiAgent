"""
P7: 订单 + 明细生成器(最复杂)

流程:
  1) 抽 customer
  2) 决定商品数 N(按分布 + 批发特殊化)
  3) 抽主商品(按热度 Zipf + 加权)
  4) 按 affinity 抽配套商品 N-1 个
  5) 校验库存(本期:假设库存够,只用作最终过滤)
  6) 生成明细行
  7) 抽订单状态 + 时间线(created ≤ paid ≤ shipped ≤ completed)
  8) 算金额(line = qty × unit;actual = line - discount;order = sum + freight)
  9) yield (order, [item, item, ...])

性能:
  - 商品价格/品牌/分类/库存按 numpy 数组预生成(由 orchestrator 传入 ProductsView)
  - 不维护大 list,Iterator 模式直接 yield
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, Iterator, List, Optional, Tuple

import numpy as np

from .config import (
    TierSpec,
    ORDER_STATUS_DIST,
    ORDER_ITEM_COUNT_DIST,
    ORDER_ITEM_TAIL_PROB,
    ORDER_ITEM_TAIL_MIN,
    ORDER_ITEM_TAIL_MAX,
    HOURLY_DIST,
    PRICE_RANGES,
    CATEGORY_SPECS,
    ORDER_TIME_RANGE_DAYS,
)
from .rng import make_rng, weighted_choice, zipf_weights, zipf_sample


# ============= 工具:在 numpy 数组里做 O(1) 查 =============
class ProductsView:
    """
    把生成/读入的商品封装为 numpy 视图,供订单生成器用向量化方式快速采样。
    字段:
      ids: 1..N int64
      cat_ids: 分类 int64
      brand_ids: 品牌 int64
      sale_prices: float32
      ratings: float32
      ratings_count: int32
      launch_days_ago: int32
      on_sale_mask: bool(是否在售)
    """
    __slots__ = (
        "ids", "cat_ids", "brand_ids", "sale_prices", "ratings",
        "rating_counts", "launch_days_ago", "on_sale_mask",
        "stock_totals", "category_name_map", "n",
    )

    def __init__(self, n: int):
        self.n = n
        self.ids = np.arange(1, n + 1, dtype=np.int64)
        self.cat_ids = np.zeros(n, dtype=np.int64)
        self.brand_ids = np.zeros(n, dtype=np.int64)
        self.sale_prices = np.zeros(n, dtype=np.float32)
        self.ratings = np.zeros(n, dtype=np.float32)
        self.rating_counts = np.zeros(n, dtype=np.int32)
        self.launch_days_ago = np.zeros(n, dtype=np.int32)
        self.on_sale_mask = np.ones(n, dtype=bool)
        self.stock_totals = np.zeros(n, dtype=np.int32)
        self.category_name_map: Dict[int, str] = {c.category_id: c.name for c in CATEGORY_SPECS}

    def populate(self, products_iter) -> int:
        """
        从生成器/列表填回数组;返回实际填入的条数(通常 == n)
        products_iter 每个元素可能是:
          - dict 含 'product' 键(P7 包装格式)
          - dict 直接是商品行(已 unwrap 格式)
        """
        # 一次性收集(orders 需要完整产品池)
        prods: List[Dict] = []
        for item in products_iter:
            p = item["product"] if isinstance(item, dict) and "product" in item else item
            prods.append(p)
            if len(prods) >= self.n:
                break
        actual = len(prods)
        for i, p in enumerate(prods[:actual]):
            self.cat_ids[i] = int(p["category_id"])
            self.brand_ids[i] = int(p["brand_id"])
            self.sale_prices[i] = float(p["sale_price"])
            self.ratings[i] = float(p["rating"])
            self.rating_counts[i] = int(p["rating_count"])
            self.launch_days_ago[i] = int((datetime(2026, 6, 1).date() - _parse_date(p["launch_date"])).days)
            self.on_sale_mask[i] = (p["market_status"] == "ON_SALE")
        return actual

    def weight_for(
        self,
        cat_id: int,
        popularity_alpha: float = 1.10,
        brand_alpha: float = 1.0,
    ) -> np.ndarray:
        """
        商品热度 = popularity × rating × price 信号 × on_sale
        popularity = 1/i^1.10 (Zipf)
        """
        n = self.n
        # popularity Zipf
        k = np.arange(1, n + 1, dtype=np.float64)
        pop = 1.0 / np.power(k, popularity_alpha)
        # rating 信号(归一到 0-1)
        r = np.clip(self.ratings / 5.0, 0.1, 1.0)
        # 价格(归一到对数)
        p_norm = np.log1p(self.sale_prices) / np.log1p(self.sale_prices.max() + 1.0)
        # 同分类权重(主商品分类 5x,配套分类 1.5x)
        cat_factor = np.where(self.cat_ids == cat_id, 5.0, 1.0)
        # 评分数(评分数多 → 0.5-1.0 系数)
        rc = np.log1p(self.rating_counts.astype(np.float64)) / 12.0
        rc = np.clip(rc, 0.0, 1.0)
        w = pop * (0.6 + 0.4 * r) * (0.5 + 0.5 * p_norm) * cat_factor * (0.5 + 0.5 * rc)
        # 不在售的权重降为 1/100
        w = np.where(self.on_sale_mask, w, w / 100.0)
        # 价格 0 归 0
        w = np.where(self.sale_prices > 0, w, 0.0)
        return w


def _parse_date(s: str):
    from datetime import date
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return date(2024, 1, 1)


# ============= 订单生成器 =============
class OrderGenerator:
    def __init__(
        self,
        spec: TierSpec,
        products_view: ProductsView,
        customers: List[Dict],
        affinity_map: Dict[int, List[Tuple[int, float, str]]],
        seed: int = 42,
    ):
        self.spec = spec
        self.rng = make_rng(seed, stream_id=3)
        self.pv = products_view
        self.customers = customers
        self.affinity = affinity_map

        # 状态分布
        self._status_choices = [s[0] for s in ORDER_STATUS_DIST]
        self._status_weights = np.array([s[1] for s in ORDER_STATUS_DIST], dtype=np.float64)
        # 时段分布
        self._hour_choices = np.array([h[0] for h in HOURLY_DIST], dtype=np.int64)
        self._hour_weights = np.array([h[1] for h in HOURLY_DIST], dtype=np.float64)
        # 商品数分布
        self._count_choices = [c[0] for c in ORDER_ITEM_COUNT_DIST]
        self._count_weights = np.array([c[1] for c in ORDER_ITEM_COUNT_DIST], dtype=np.float64)
        # 客户权重(活跃/批发客户多分)
        self._customer_weights = self._build_customer_weights()

    def _build_customer_weights(self) -> np.ndarray:
        # 按 lifetime_value 当权重(批发/高价值 → 更高权重)
        if not self.customers:
            return np.zeros(0, dtype=np.float64)
        ltv = np.array([c.get("lifetime_value", 0.0) for c in self.customers], dtype=np.float64)
        # log 缩放
        w = np.log1p(ltv) + 0.5
        return w

    def _pick_n_items(self, tier: str) -> int:
        if tier == "WHOLESALE":
            # 批发客户 5-50 件
            return int(self.rng.integers(5, 50))
        # 头部 + 长尾
        c = weighted_choice(self.rng, self._count_choices, self._count_weights.tolist())
        if c == max(self._count_choices) and self.rng.random() < ORDER_ITEM_TAIL_PROB:
            return int(self.rng.integers(ORDER_ITEM_TAIL_MIN, ORDER_ITEM_TAIL_MAX + 1))
        return int(c)

    def _pick_timestamp(self) -> datetime:
        """按日内时段 + 近 N 天"""
        days_back = int(self.rng.integers(0, ORDER_TIME_RANGE_DAYS))
        hour = int(weighted_choice(self.rng, self._hour_choices.tolist(), self._hour_weights.tolist()))
        minute = int(self.rng.integers(0, 60))
        second = int(self.rng.integers(0, 60))
        base = datetime(2026, 6, 1, 12, 0, 0) - timedelta(days=days_back)
        return base.replace(hour=hour, minute=minute, second=second)

    def _pick_status(self) -> str:
        return weighted_choice(self.rng, self._status_choices, self._status_weights.tolist())

    def _pick_customer(self) -> Dict:
        if not self.customers:
            return {"customer_id": 1, "tier": "NORMAL"}
        idx = int(self.rng.choice(len(self.customers), p=self._customer_weights / self._customer_weights.sum()))
        return self.customers[idx]

    def _sample_product(self, cat_id: int, n: int, exclude: set) -> List[int]:
        """
        在指定分类(或全分类)内按热度抽 n 个商品 ID
        """
        if n <= 0:
            return []
        weights = self.pv.weight_for(cat_id, popularity_alpha=1.10)
        # 排除已选
        if exclude:
            mask = np.ones(self.pv.n, dtype=bool)
            for pid in exclude:
                if 1 <= pid <= self.pv.n:
                    mask[pid - 1] = False
            weights = weights * mask
        total = weights.sum()
        if total <= 0:
            # 没候选就随便抽
            return [int(x) for x in self.rng.choice(self.pv.n, size=n, replace=False) + 1]
        p = weights / total
        try:
            chosen = self.rng.choice(self.pv.n, size=n, replace=False, p=p)
        except ValueError:
            # replace=True 兜底
            chosen = self.rng.choice(self.pv.n, size=n, replace=True, p=p)
        return [int(x + 1) for x in chosen]

    def _category_from_product(self, pid: int) -> int:
        if 1 <= pid <= self.pv.n:
            return int(self.pv.cat_ids[pid - 1])
        return 1

    def generate(
        self,
        total_orders: Optional[int] = None,
        customers: Optional[List[Dict]] = None,
    ) -> Iterator[Tuple[Dict, List[Dict]]]:
        """
        yield (order_dict, [item_dict, ...])
        order_dict 包含主表字段(无 order_id,自增)
        item_dict 包含明细字段(无 order_item_id,自增;order_id 需在入库时回填)
        """
        n_orders = total_orders if total_orders is not None else self.spec.orders
        if customers is not None:
            self.customers = customers
            self._customer_weights = self._build_customer_weights()
        if not self.customers:
            # 兜底:1 个客户
            self.customers = [{"customer_id": 1, "tier": "NORMAL", "lifetime_value": 1000.0}]
            self._customer_weights = self._build_customer_weights()

        for i in range(n_orders):
            order_id = i + 1
            cust = self._pick_customer()
            tier = cust.get("tier", "NORMAL")
            n_items = self._pick_n_items(tier)
            if n_items < 1:
                n_items = 1

            created = self._pick_timestamp()
            status = self._pick_status()

            # 时间线(created ≤ paid ≤ shipped ≤ completed,各段时间 5-72 小时)
            paid = None
            shipped = None
            completed = None
            if status != "CREATED" and status != "CANCELLED":
                paid = created + timedelta(hours=int(self.rng.integers(1, 12)))
            if status in ("SHIPPED", "COMPLETED", "PARTIAL_REFUND", "FULL_REFUND"):
                shipped = (paid or created) + timedelta(hours=int(self.rng.integers(2, 48)))
            if status in ("COMPLETED", "PARTIAL_REFUND", "FULL_REFUND"):
                completed = (shipped or paid or created) + timedelta(hours=int(self.rng.integers(2, 72)))

            # 主商品 + 配套
            main_pid = self._sample_product(cat_id=0, n=1, exclude=set())[0]
            exclude = {main_pid}
            main_cat = self._category_from_product(main_pid)
            items: List[Dict] = []
            # 主体行
            items.append(self._make_item(
                order_id=order_id,
                product_id=main_pid,
                is_main=True,
            ))

            for _ in range(n_items - 1):
                # 60% 走配套,40% 走主分类
                if self.rng.random() < 0.6 and self.affinity.get(main_cat):
                    # 选一个配套分类
                    tgt_list = self.affinity[main_cat]
                    tgt_cat = int(self.rng.choice([t[0] for t in tgt_list]))
                    aff_score = float([t[1] for t in tgt_list][int(np.argmax([t[0] == tgt_cat for t in tgt_list]))])
                    # 按 score 决定接受度(高 score 命中率高)
                    if self.rng.random() < aff_score:
                        cand = self._sample_product(cat_id=tgt_cat, n=1, exclude=exclude)
                        if cand:
                            items.append(self._make_item(order_id=order_id, product_id=cand[0], is_main=False))
                            exclude.add(cand[0])
                            continue
                # fallback:同主分类
                cand = self._sample_product(cat_id=main_cat, n=1, exclude=exclude)
                if cand:
                    items.append(self._make_item(order_id=order_id, product_id=cand[0], is_main=False))
                    exclude.add(cand[0])

            # 计算金额
            for it in items:
                pid = it["product_id"]
                if 1 <= pid <= self.pv.n:
                    unit_price = float(self.pv.sale_prices[pid - 1])
                else:
                    unit_price = 100.0
                qty = it["quantity"]
                line_amount = round(unit_price * qty, 2)
                # 折扣 0-15%
                discount = round(line_amount * float(self.rng.uniform(0, 0.15)), 2)
                actual_amount = round(line_amount - discount, 2)
                it["unit_price"] = round(unit_price, 2)
                it["line_amount"] = line_amount
                it["discount"] = discount
                it["actual_amount"] = actual_amount

            order_amount = round(sum(it["line_amount"] for it in items), 2)
            order_discount = round(sum(it["discount"] for it in items), 2)
            # 运费:满 99 包邮,否则 8-15
            freight = 0.0 if order_amount >= 99.0 else float(self.rng.uniform(8.0, 15.0))
            actual_amount_total = round(order_amount - order_discount + freight, 2)
            if actual_amount_total < 0:
                actual_amount_total = 0.0

            # 部分/全额退款订单,改 refund_status
            if status == "PARTIAL_REFUND":
                # 随机挑一个 item 标记为 REFUNDED
                if items:
                    items[int(self.rng.integers(0, len(items)))]["refund_status"] = "PARTIAL"
            elif status == "FULL_REFUND":
                for it in items:
                    it["refund_status"] = "FULL"

            order = {
                "order_id": order_id,
                "customer_id": cust["customer_id"],
                "order_status": status,
                "order_amount": order_amount,
                "actual_amount": actual_amount_total,
                "freight_amount": round(freight, 2),
                "discount_total": order_discount,
                "created_at": created.isoformat(sep=" "),
                "paid_at": paid.isoformat(sep=" ") if paid else None,
                "shipped_at": shipped.isoformat(sep=" ") if shipped else None,
                "completed_at": completed.isoformat(sep=" ") if completed else None,
            }

            yield order, items

    def _make_item(self, order_id: int, product_id: int, is_main: bool) -> Dict:
        if is_main:
            qty = int(self.rng.integers(1, 3))
        else:
            qty = int(self.rng.integers(1, 5))
        return {
            "order_id": order_id,
            "product_id": product_id,
            "quantity": qty,
            "unit_price": 0.0,
            "line_amount": 0.0,
            "discount": 0.0,
            "actual_amount": 0.0,
            "refund_status": "NONE",
        }


def generate_orders(
    spec: TierSpec,
    rng: np.random.Generator,
    customers: List[Dict],
    products_view: ProductsView,
    affinity_map: Dict[int, List[Tuple[int, float, str]]],
) -> Iterator[Tuple[Dict, List[Dict]]]:
    gen = OrderGenerator(
        spec=spec,
        products_view=products_view,
        customers=customers,
        affinity_map=affinity_map,
        seed=int(rng.integers(0, 2**31 - 1)),
    )
    yield from gen.generate()
