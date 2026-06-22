"""
P7: 库存 + 库存流水生成器

仓库约 300-500 个(本期 spec.warehouses 控制),5 类:中心/区域/城市/前置/退货
商品按 (分类, 仓库距离) 分配库存,高销量商品多仓多备货

inventory 状态分布:正常 72% / 低库存 12% / 缺货 5% / 预售 3% / 下架 5% / 积压 3%
inventory_transaction 类型:
  PURCHASE_IN / SALE_LOCK / SALE_OUT / CANCEL_RELEASE / RETURN_IN /
  TRANSFER_IN / TRANSFER_OUT / STOCK_ADJUST
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, Iterator, List, Optional, Tuple

import numpy as np

from .config import (
    TierSpec,
    WAREHOUSE_TYPES,
    INVENTORY_STATUS_DIST,
)
from .rng import make_rng, weighted_choice


# 仓库区域分配
_REGION_CITIES = [
    ("华北", ["北京", "天津", "石家庄", "太原", "呼和浩特"]),
    ("华东", ["上海", "南京", "杭州", "苏州", "宁波", "合肥"]),
    ("华南", ["广州", "深圳", "东莞", "佛山", "南宁", "海口"]),
    ("华中", ["武汉", "长沙", "郑州", "南昌"]),
    ("西南", ["成都", "重庆", "昆明", "贵阳", "拉萨"]),
    ("西北", ["西安", "兰州", "西宁", "乌鲁木齐", "银川"]),
    ("东北", ["沈阳", "长春", "哈尔滨", "大连"]),
]


def _make_warehouses(n: int) -> List[Dict]:
    """生成 n 个仓库(按区域 + 类型 + 城市)"""
    rng = np.random.default_rng(20251111)
    rows = []
    for i in range(1, n + 1):
        region, cities = _REGION_CITIES[i % len(_REGION_CITIES)]
        city = cities[i // len(_REGION_CITIES) % len(cities)]
        wh_type = WAREHOUSE_TYPES[i % len(WAREHOUSE_TYPES)]
        rows.append({
            "warehouse_id": i,
            "warehouse_code": f"WH-{i:05d}",
            "warehouse_name": f"{city}-{wh_type}-{i:03d}号仓",
            "warehouse_type": wh_type,
            "region": region,
            "city": city,
            "enabled": True,
        })
    return rows


class InventoryGenerator:
    def __init__(self, spec: TierSpec, seed: int = 42):
        self.spec = spec
        self.rng = make_rng(seed, stream_id=4)
        self.warehouses = _make_warehouses(spec.warehouses)
        self._status_choices = [s[0] for s in INVENTORY_STATUS_DIST]
        self._status_weights = np.array([s[1] for s in INVENTORY_STATUS_DIST], dtype=np.float64)
        # 流水类型(等概率)
        self._tx_types = ["PURCHASE_IN", "SALE_LOCK", "SALE_OUT",
                          "CANCEL_RELEASE", "RETURN_IN",
                          "TRANSFER_IN", "TRANSFER_OUT", "STOCK_ADJUST"]

    def generate_static(
        self,
        n_products: int,
        n_rows: int,
    ) -> Iterator[Dict]:
        """
        生成 inventory 行(部分商品多仓多行,凑够 n_rows)
        yield dict 包含 inventory 表字段
        """
        # 热门商品多仓,冷门少仓
        # n_products 平均 warehouses_per_product = n_rows / n_products
        wh_ids = np.array([w["warehouse_id"] for w in self.warehouses], dtype=np.int64)
        n_warehouses = len(wh_ids)

        # 决定每个商品分到几个仓(Zipf 1-5,热门多分)
        avg_per = max(1, n_rows // n_products)
        # 直接循环
        target = n_rows
        seen = set()
        # 用确定性方法:按商品 id 顺序分配仓库
        produced = 0
        for pid in range(1, n_products + 1):
            # 该商品分配 1-5 个仓
            n_warehouse = min(n_warehouses, int(self.rng.integers(1, max(2, avg_per + 2))))
            # 避免重复
            chosen = self.rng.choice(wh_ids, size=min(n_warehouse, n_warehouses), replace=False)
            for wh in chosen:
                if produced >= target:
                    return
                key = (int(wh), pid)
                if key in seen:
                    continue
                seen.add(key)
                # 状态
                status = weighted_choice(self.rng, self._status_choices, self._status_weights.tolist())
                # 数量
                if status == "OUT":
                    avail = 0
                    locked = 0
                elif status == "LOW":
                    avail = int(self.rng.integers(0, 30))
                    locked = int(self.rng.integers(0, 5))
                elif status == "PRESALE":
                    avail = 0
                    locked = 0
                elif status == "OFFLINE":
                    avail = int(self.rng.integers(0, 200))
                    locked = 0
                elif status == "OVERSTOCK":
                    avail = int(self.rng.integers(500, 3000))
                    locked = int(self.rng.integers(0, 100))
                else:  # NORMAL
                    avail = int(self.rng.integers(50, 1000))
                    locked = int(self.rng.integers(0, 50))
                in_transit = int(self.rng.integers(0, 200))
                safety = max(10, avail // 10)
                reorder = max(safety, avail // 5)
                maximum = max(avail * 3, 500)

                yield {
                    "warehouse_id": int(wh),
                    "product_id": pid,
                    "available_quantity": int(avail),
                    "locked_quantity": int(locked),
                    "in_transit_quantity": int(in_transit),
                    "safety_stock": int(safety),
                    "reorder_point": int(reorder),
                    "maximum_stock": int(maximum),
                    "status": status,
                    "updated_at": (datetime(2026, 6, 1) - timedelta(days=int(self.rng.integers(0, 90)))),  # P9 修复:datetime 对象
                }
                produced += 1

    def generate_transactions(
        self,
        orders: List[Tuple[Dict, List[Dict]]],
        max_tx: int = 200_000,
    ) -> Iterator[Dict]:
        """
        从订单推导库存流水(每个 order_item 一条 SALE_LOCK + 一条 SALE_OUT)
        yield inventory_transaction 行
        """
        produced = 0
        for order, items in orders:
            if produced >= max_tx:
                return
            paid_at = order.get("paid_at") or order.get("created_at")
            shipped_at = order.get("shipped_at") or paid_at
            completed_at = order.get("completed_at") or shipped_at
            # 假设默认仓库 1(中心仓)
            wh = 1
            for it in items:
                qty = int(it["quantity"])
                pid = int(it["product_id"])
                # SALE_LOCK
                yield {
                    "warehouse_id": wh,
                    "product_id": pid,
                    "transaction_type": "SALE_LOCK",
                    "quantity_change": -qty,
                    "ref_type": "order",
                    "ref_id": str(order.get("order_id", "")),
                    "occurred_at": paid_at,
                }
                produced += 1
                if produced >= max_tx:
                    return
                # SALE_OUT
                if shipped_at:
                    yield {
                        "warehouse_id": wh,
                        "product_id": pid,
                        "transaction_type": "SALE_OUT",
                        "quantity_change": -qty,
                        "ref_type": "order",
                        "ref_id": str(order.get("order_id", "")),
                        "occurred_at": shipped_at,
                    }
                    produced += 1
                    if produced >= max_tx:
                        return
                # COMPLETED → 终止
                if order.get("order_status") == "CANCELLED":
                    yield {
                        "warehouse_id": wh,
                        "product_id": pid,
                        "transaction_type": "CANCEL_RELEASE",
                        "quantity_change": +qty,
                        "ref_type": "order",
                        "ref_id": str(order.get("order_id", "")),
                        "occurred_at": paid_at,
                    }
                    produced += 1
                    if produced >= max_tx:
                        return


def generate_inventory_static(
    spec: TierSpec,
    rng: np.random.Generator,
    n_products: int,
) -> Iterator[Dict]:
    gen = InventoryGenerator(spec, seed=int(rng.integers(0, 2**31 - 1)))
    yield from gen.generate_static(n_products=n_products, n_rows=spec.inventory_rows)


def generate_inventory_transactions(
    spec: TierSpec,
    rng: np.random.Generator,
    orders: List[Tuple[Dict, List[Dict]]],
    max_tx: int = 200_000,
) -> Iterator[Dict]:
    gen = InventoryGenerator(spec, seed=int(rng.integers(0, 2**31 - 1)))
    yield from gen.generate_transactions(orders=orders, max_tx=max_tx)
