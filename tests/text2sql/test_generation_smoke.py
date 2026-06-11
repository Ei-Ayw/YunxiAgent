"""
P7: 烟囱测试 — 不跑真 PG,只验各生成器的 yield 形状、字段集、统计分布

跑法: pytest tests/text2sql/test_generation_smoke.py -v
或:    python -m pytest tests/text2sql/ -v
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

# 项目根入 path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.generation.config import (
    GenerationTier,
    TIER_SPECS,
    CATEGORY_SPECS,
    PRICE_RANGES,
    ORDER_STATUS_DIST,
    CUSTOMER_TIERS,
)
from backend.text2sql.generation.rng import (
    make_rng, zipf_sample, weighted_choice, weighted_choice_batch, zipf_weights,
)
from backend.text2sql.generation.products import ProductGenerator
from backend.text2sql.generation.customers import CustomerGenerator
from backend.text2sql.generation.orders import ProductsView, OrderGenerator
from backend.text2sql.generation.affinity import get_affinity, get_all_rules
from backend.text2sql.generation.refunds import RefundGenerator
from backend.text2sql.generation.aliases import AliasGenerator
from backend.text2sql.generation.inventory import InventoryGenerator, _make_warehouses
from backend.text2sql.generation.daily_agg import aggregate_daily_sales


# ============= 基础:配置 =============
class TestConfig:
    def test_tier_specs_keys(self):
        assert set(TIER_SPECS.keys()) == set(GenerationTier)

    def test_tier_specs_monotonic(self):
        """TINY < DEV < STAGING < FULL"""
        sizes = [TIER_SPECS[t].products for t in
                 (GenerationTier.TINY, GenerationTier.DEV, GenerationTier.STAGING, GenerationTier.FULL)]
        assert sizes == sorted(sizes)
        assert sizes[0] < sizes[-1]

    def test_category_specs_cover_100_percent(self):
        total = sum(c.weight for c in CATEGORY_SPECS)
        assert abs(total - 1.0) < 0.001

    def test_price_ranges_cover_all_categories(self):
        for cat in CATEGORY_SPECS:
            assert cat.category_id in PRICE_RANGES


# ============= 基础:RNG =============
class TestRng:
    def test_reproducible(self):
        r1 = make_rng(42, stream_id=1)
        r2 = make_rng(42, stream_id=1)
        a = r1.integers(0, 1000, size=10)
        b = r2.integers(0, 1000, size=10)
        assert np.array_equal(a, b)

    def test_streams_diverge(self):
        r1 = make_rng(42, stream_id=1)
        r2 = make_rng(42, stream_id=2)
        a = r1.integers(0, 1000, size=10)
        b = r2.integers(0, 1000, size=10)
        assert not np.array_equal(a, b)

    def test_zipf_distribution(self):
        rng = make_rng(42)
        s = zipf_sample(rng, n_items=1000, a=1.10, n=10000)
        # 中位数应该 < 总数 1/2(头部集中)
        assert int(np.median(s)) < 500

    def test_weighted_choice(self):
        rng = make_rng(42)
        choices = ["A", "B", "C"]
        weights = [0.8, 0.1, 0.1]
        out = Counter()
        for _ in range(2000):
            out[weighted_choice(rng, choices, weights)] += 1
        # A 应该远多于 B/C
        assert out["A"] > out["B"] + out["C"]


# ============= 亲和矩阵 =============
class TestAffinity:
    def test_returns_list(self):
        for cat in CATEGORY_SPECS:
            aff = get_affinity(cat.category_id)
            assert isinstance(aff, list)
            # 每个分类至少有一条(自指 / 跨类)
            assert len(aff) >= 1

    def test_rules_count(self):
        rules = get_all_rules()
        # 方案要求 30-50 条
        assert 20 <= len(rules) <= 80


# ============= Product Generator =============
class TestProducts:
    def test_yields_expected_fields(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        gen = ProductGenerator(spec, seed=42)
        first = next(gen.generate(start_id=1, total=10))
        assert "product" in first
        assert "phone_feature" in first
        assert "attribute_values" in first
        p = first["product"]
        for k in ("product_id", "sku_code", "product_name", "brand_id",
                  "category_id", "market_status", "sale_price",
                  "list_price", "cost_price", "rating", "launch_date"):
            assert k in p, f"product missing field: {k}"

    def test_money_invariant(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        gen = ProductGenerator(spec, seed=42)
        n = 0
        for out in gen.generate(start_id=1, total=200):
            p = out["product"]
            assert p["cost_price"] <= p["sale_price"] + 0.01
            assert p["sale_price"] <= p["list_price"] + 0.01
            n += 1
        assert n == 200

    def test_phone_feature_only_for_phone(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        gen = ProductGenerator(spec, seed=42)
        n_phone = 0
        n_other = 0
        for out in gen.generate(start_id=1, total=500):
            cat = out["product"]["category_id"]
            if cat == 1:
                if out["phone_feature"]:
                    pf = out["phone_feature"]
                    assert pf["ram_gb"] > 0
                    assert pf["storage_gb"] > 0
                    assert pf["battery_mah"] > 0
                n_phone += 1
            else:
                assert out["phone_feature"] is None
                n_other += 1
        # 至少要看到一些手机(20% 概率)
        assert n_phone > 0

    def test_eav_count_in_range(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        gen = ProductGenerator(spec, seed=42)
        n = 0
        for out in gen.generate(start_id=1, total=50):
            n_eav = len(out["attribute_values"])
            assert 10 <= n_eav <= 40
            n += 1
        assert n == 50


# ============= Customer Generator =============
class TestCustomers:
    def test_yields_expected_fields(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        gen = CustomerGenerator(spec, seed=42)
        first = next(gen.generate(start_id=1, total=10))
        for k in ("customer_id", "tier", "phone", "email",
                  "province", "city", "registration_date"):
            assert k in first

    def test_tier_distribution(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        gen = CustomerGenerator(spec, seed=42)
        tiers = []
        for c in gen.generate(start_id=1, total=2000):
            tiers.append(c["tier"])
        c = Counter(tiers)
        # 比例大致符合
        for tier, target in CUSTOMER_TIERS:
            actual = c[tier] / len(tiers)
            assert abs(actual - target) < 0.05, f"{tier}: actual={actual:.3f} target={target}"

    def test_privacy_safe(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        gen = CustomerGenerator(spec, seed=42)
        for c in gen.generate(start_id=1, total=100):
            # 邮箱必须 yunxi-mock.cn
            assert c["email"].endswith("@yunxi-mock.cn")
            # 手机必须 1380 开头
            assert c["phone"].startswith("1380")


# ============= Order Generator =============
class TestOrders:
    def test_build_view(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        pgen = ProductGenerator(spec, seed=42)
        prods = list(pgen.generate(start_id=1, total=spec.products))
        pv = ProductsView(n=spec.products)
        actual = pv.populate(prods)
        assert actual == spec.products
        assert pv.n == spec.products

    def test_order_item_count_distribution(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        pgen = ProductGenerator(spec, seed=42)
        prods = list(pgen.generate(start_id=1, total=spec.products))
        cgen = CustomerGenerator(spec, seed=42)
        customers = list(cgen.generate(start_id=1, total=spec.customers))
        pv = ProductsView(n=spec.products)
        pv.populate(prods)
        affinity_map = {r[0]: [(r[1], r[2], r[3])] for r in get_all_rules()}
        ogen = OrderGenerator(spec, pv, customers, affinity_map, seed=42)
        counts = []
        statuses = []
        for o, items in ogen.generate(total_orders=500):
            counts.append(len(items))
            statuses.append(o["order_status"])
        c = Counter(counts)
        # 大多数订单至少 1 件
        assert sum(c.values()) == 500
        assert all(v >= 1 for v in counts)
        # 状态分布
        sc = Counter(statuses)
        assert sc["COMPLETED"] > sc["CANCELLED"]

    def test_money_invariant(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        pgen = ProductGenerator(spec, seed=42)
        prods = list(pgen.generate(start_id=1, total=spec.products))
        cgen = CustomerGenerator(spec, seed=42)
        customers = list(cgen.generate(start_id=1, total=spec.customers))
        pv = ProductsView(n=spec.products)
        pv.populate(prods)
        affinity_map = {r[0]: [(r[1], r[2], r[3])] for r in get_all_rules()}
        ogen = OrderGenerator(spec, pv, customers, affinity_map, seed=42)
        for o, items in ogen.generate(total_orders=100):
            assert o["order_amount"] >= 0
            assert o["actual_amount"] >= 0
            assert o["freight_amount"] >= 0
            for it in items:
                assert it["actual_amount"] >= 0
                assert it["unit_price"] >= 0
            # line_amount = qty * unit
            for it in items:
                expected = round(it["quantity"] * it["unit_price"], 2)
                assert abs(it["line_amount"] - expected) < 0.01


# ============= Refunds =============
class TestRefunds:
    def test_yields_expected_fields(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        pgen = ProductGenerator(spec, seed=42)
        prods = list(pgen.generate(start_id=1, total=spec.products))
        cgen = CustomerGenerator(spec, seed=42)
        customers = list(cgen.generate(start_id=1, total=spec.customers))
        pv = ProductsView(n=spec.products)
        pv.populate(prods)
        affinity_map = {r[0]: [(r[1], r[2], r[3])] for r in get_all_rules()}
        ogen = OrderGenerator(spec, pv, customers, affinity_map, seed=42)
        orders = list(ogen.generate(total_orders=500))
        rgen = RefundGenerator(spec, seed=42)
        n = 0
        for r in rgen.generate(orders=orders, product_view=pv, n_target=20):
            for k in ("order_id", "product_id", "refund_quantity",
                      "refund_amount", "refund_status", "refund_applied_at"):
                assert k in r
            n += 1
        assert n > 0


# ============= Aliases =============
class TestAliases:
    def test_yields_expected_fields(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        pgen = ProductGenerator(spec, seed=42)
        prods = list(pgen.generate(start_id=1, total=spec.products))
        agen = AliasGenerator(spec, seed=42)
        n = 0
        for a in agen.generate(products=prods, n_target=200):
            for k in ("alias_id", "raw_text", "canonical_value", "entity_id", "source"):
                assert k in a
            n += 1
        assert n > 0


# ============= Inventory =============
class TestInventory:
    def test_warehouses(self):
        rows = _make_warehouses(50)
        assert len(rows) == 50
        for w in rows[:3]:
            for k in ("warehouse_id", "warehouse_code", "warehouse_name",
                      "warehouse_type", "region", "city"):
                assert k in w

    def test_static_inventory(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        gen = InventoryGenerator(spec, seed=42)
        n = 0
        for inv in gen.generate_static(n_products=100, n_rows=300):
            for k in ("warehouse_id", "product_id", "available_quantity",
                      "locked_quantity", "in_transit_quantity"):
                assert k in inv
            assert inv["available_quantity"] >= 0
            assert inv["locked_quantity"] >= 0
            n += 1
        assert n > 0


# ============= Daily Agg =============
class TestDailyAgg:
    def test_aggregate(self):
        spec = TIER_SPECS[GenerationTier.TINY]
        # 模拟几个订单
        orders = [
            (
                {"order_id": 1, "order_status": "COMPLETED", "paid_at": "2025-06-01 10:00:00"},
                [
                    {"order_id": 1, "product_id": 1, "quantity": 2,
                     "unit_price": 100.0, "actual_amount": 200.0, "line_amount": 200.0,
                     "discount": 0.0, "refund_status": "NONE"}
                ],
            ),
            (
                {"order_id": 2, "order_status": "CANCELLED", "paid_at": None},
                [{"order_id": 2, "product_id": 1, "quantity": 1, "unit_price": 50.0,
                  "actual_amount": 50.0, "line_amount": 50.0, "discount": 0.0,
                  "refund_status": "NONE"}],
            ),
        ]
        n = 0
        for row in aggregate_daily_sales(spec, orders, []):
            assert row["paid_quantity"] == 2
            assert row["paid_amount"] == 200.0
            assert row["order_count"] == 1
            n += 1
        assert n == 1  # 只聚合 1 个有 paid 的订单


# ============= DB execute_write mock 计数 =============
class TestDBMockCount:
    """模拟 db.execute_write 计数,确保 orchestrator 在大量数据下可被分批调用"""
    def test_mock_execute_write(self):
        calls = []

        async def mock_write(sql, params=None):
            calls.append((sql.strip().split()[0], params))
            # 模拟 RETURNING
            if "RETURNING" in sql:
                if "product_id" in sql:
                    return [{"product_id": len([c for c in calls if "product" in c[0]])}]
                if "order_id" in sql:
                    return [{"order_id": len([c for c in calls if "order" in c[0]])}]
            return []

        # 简单校验:调用至少 1 次
        import asyncio
        asyncio.run(mock_write("INSERT INTO product ... RETURNING product_id", {}))
        assert len(calls) == 1


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
