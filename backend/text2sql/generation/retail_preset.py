"""
零售域数据生成预设:1M 商品 + 5M 订单 + 50K 客户 + 1.46M 预聚合行。

不重写现有 generation/* 生成器,只暴露"用 FULL 档 + 零售域特定种子" 的入口。
时间锚点 2026-06-12, list_at 在 [2021-06-12, 2026-06-11] 均匀分布。

环境变量:
  T2SQL_GEN_SCALE = retail_1M | demo   (默认 demo = TINY)
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from backend.text2sql.generation.config import GenerationTier, TIER_SPECS, SEED


@dataclass(frozen=True)
class RetailPreset:
    """零售域数据规模预设。"""
    products: int
    customers: int
    orders: int
    order_items: int
    inventory_rows: int
    daily_agg_rows: int                # 730 天 × 2000 SKU 抽样
    brands: int
    categories: int
    warehouses: int
    time_anchor_iso: str               # "2026-06-12"
    seed: int = SEED
    tier: Optional[GenerationTier] = None  # 映射到现有 TIER


# 1M 规模预设 = FULL 档 + 业务时间锚点 + spec 目标值覆盖
# spec 要求: products=1M, customers=50K, orders=5M, order_items=15M, daily_agg=1.46M
# FULL tier:  products=1M, customers=300K, orders=3M, order_items=12M
# → 覆盖 customers/orders/order_items/daily_agg_rows
RETAIL_PRESET_FULL: RetailPreset = RetailPreset(
    products=1_000_000,
    customers=50_000,
    orders=5_000_000,
    order_items=15_000_000,
    inventory_rows=3_500_000,         # from FULL tier
    daily_agg_rows=1_460_000,         # 730 × 2000
    brands=20_000,                    # from FULL tier
    categories=3_000,                 # from FULL tier
    warehouses=500,                   # from FULL tier
    time_anchor_iso="2026-06-12",
    seed=SEED,
    tier=GenerationTier.FULL,
)


def build_retail_preset(scale: str = "demo") -> RetailPreset:
    """scale 路由: 'retail_1M' → FULL, 其他 → TINY。"""
    s = (scale or "demo").lower()
    if s == "retail_1m":
        return RETAIL_PRESET_FULL
    # demo / dev / staging / full / 其它 全部走 TINY
    spec = TIER_SPECS[GenerationTier.TINY]
    return RetailPreset(
        products=spec.products,
        customers=spec.customers,
        orders=spec.orders,
        order_items=spec.order_items,
        inventory_rows=spec.inventory_rows,
        daily_agg_rows=spec.daily_agg_days * 2_000,
        brands=spec.brands,
        categories=spec.categories,
        warehouses=spec.warehouses,
        time_anchor_iso="2026-06-12",
        seed=SEED,
        tier=GenerationTier.TINY,
    )


def env_scale() -> str:
    """从环境变量读 scale(给 orchestrator 用)。"""
    return os.environ.get("T2SQL_GEN_SCALE", "demo").lower()
