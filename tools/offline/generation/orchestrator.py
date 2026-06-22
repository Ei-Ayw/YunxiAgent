"""
P7: 编排器 - 串联所有生成器,跑完整流程

流程:
  清表 → 商品 → 商品特征(手机) → EAV → 客户 → 库存 → 关联矩阵 →
  订单 → 订单明细 → 退款 → 别名 → 聚合表 → 索引重建

性能:
  - numpy 随机向量
  - Iterator 模式,小批入库(默认 2000-5000/批)
  - 用 db.execute_write 单条/小批 INSERT
  - 进度打点 fmt_track("P7", ...)

输出:dict 包含耗时和每个生成器的行数
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Dict, Optional, List, Tuple

import numpy as np

from backend.services.memory.database import db

from .config import (
    SEED,
    GenerationTier,
    TierSpec,
    get_spec,
)
from .rng import make_rng
from .affinity import get_affinity, get_all_rules
from .products import ProductGenerator, generate_products
from .customers import CustomerGenerator
from .orders import ProductsView, OrderGenerator
from .inventory import (
    InventoryGenerator,
    _make_warehouses,
)
from .refunds import RefundGenerator
from .aliases import AliasGenerator
from .daily_agg import aggregate_daily_sales

# fmt_track 内联 (原 backend.core.obs)
def fmt_track(track: str, msg: str) -> str:
    _PREFIX = {"P7": "P7-GENERATION"}
    return f"[{_PREFIX.get(track, track)}] {msg}"


logger = logging.getLogger("yunxi.p7")


# ============= 进度打印 =============
def _progress(stage: str, n: int, total: int) -> None:
    if total <= 0:
        return
    if n % max(1, total // 20) == 0 or n == total:
        logger.info(fmt_track("P7", f"[{stage}] {n:,}/{total:,} ({n * 100 // total}%)"))


# ============= 业务表清理(全量重生成前调用) =============
_TABLES_TO_CLEAR = [
    "product_attribute_value",
    "product_phone_feature",
    "order_item",
    "inventory",
    "inventory_transaction",
    "orders",
    "refund",
    "product_sales_daily",
    "entity_alias",
    "product",
    # 兼容历史的别名(若存在)
    "warehouse",
    "customer",
]


async def _clear_business_tables() -> None:
    """清理业务表(全量重生成)。TRUNCATE 比 DELETE 快,但要 RESTART IDENTITY 让 BIGSERIAL 归 1。"""
    for t in _TABLES_TO_CLEAR:
        try:
            await db.execute(f"TRUNCATE TABLE {t} RESTART IDENTITY CASCADE")
        except Exception as e:
            # 表可能不存在或没有 TRUNCATE 权限,降级 DELETE
            logger.warning(fmt_track("P7", f"TRUNCATE {t} 失败,降级 DELETE: {e}"))
            try:
                await db.execute(f"DELETE FROM {t}")
            except Exception as e2:
                logger.warning(fmt_track("P7", f"DELETE {t} 也失败(表可能不存在): {e2}"))


# ============= 商品 + 特征 + EAV 写入 =============
_PRODUCT_INSERT = """
INSERT INTO product (
    sku_code, product_name, short_name, brand_id, category_id, supplier_id,
    market_status, sale_price, list_price, cost_price,
    rating, rating_count, stock_total, sales_7d, sales_30d, sales_90d,
    launch_date, created_at, updated_at
) VALUES (
    :sku_code, :product_name, :short_name, :brand_id, :category_id, :supplier_id,
    :market_status, :sale_price, :list_price, :cost_price,
    :rating, :rating_count, :stock_total, :sales_7d, :sales_30d, :sales_90d,
    :launch_date, :created_at, :updated_at
) RETURNING product_id
"""

_PHONE_INSERT = """
INSERT INTO product_phone_feature (
    product_id, screen_size, screen_resolution, screen_type, refresh_rate,
    cpu_brand, cpu_model, ram_gb, storage_gb, battery_mah, charge_w,
    wireless_charge, main_cam_mp, front_cam_mp, has_5g, has_nfc,
    bluetooth_ver, wifi_ver, os, waterproof, weight_g, thickness_mm, color
) VALUES (
    :product_id, :screen_size, :screen_resolution, :screen_type, :refresh_rate,
    :cpu_brand, :cpu_model, :ram_gb, :storage_gb, :battery_mah, :charge_w,
    :wireless_charge, :main_cam_mp, :front_cam_mp, :has_5g, :has_nfc,
    :bluetooth_ver, :wifi_ver, :os, :waterproof, :weight_g, :thickness_mm, :color
)
"""

_EAV_INSERT = """
INSERT INTO product_attribute_value (
    product_id, attribute_id, value_text, value_number, value_boolean, value_date, value_unit
) VALUES (
    :product_id, :attribute_id, :value_text, :value_number, :value_boolean, :value_date, :value_unit
)
"""


# ============= 客户 / 订单 / 明细 / 库存 / 退款 / 别名 / 聚合 写入 =============
# 客户没有专门的业务表(DDL 未建),本期用 customer 表(由 orchestrator 自建)
_CUSTOMER_DDL = """
CREATE TABLE IF NOT EXISTS customer (
    customer_id BIGSERIAL PRIMARY KEY,
    customer_name TEXT NOT NULL,
    tier TEXT NOT NULL,
    phone TEXT,
    email TEXT,
    gender TEXT,
    age INTEGER,
    province TEXT,
    city TEXT,
    address TEXT,
    registration_date DATE,
    orders_total_hint INTEGER DEFAULT 0,
    lifetime_value NUMERIC(12,2) DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

_WAREHOUSE_DDL = """
CREATE TABLE IF NOT EXISTS warehouse (
    warehouse_id BIGSERIAL PRIMARY KEY,
    warehouse_code TEXT UNIQUE NOT NULL,
    warehouse_name TEXT NOT NULL,
    warehouse_type TEXT,
    region TEXT,
    city TEXT,
    enabled BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

_REFUND_DDL = """
CREATE TABLE IF NOT EXISTS refund (
    refund_id BIGSERIAL PRIMARY KEY,
    order_id BIGINT NOT NULL,
    order_item_id BIGINT,
    product_id BIGINT NOT NULL,
    refund_quantity INTEGER NOT NULL DEFAULT 1,
    refund_amount NUMERIC(12,2) NOT NULL DEFAULT 0,
    refund_reason TEXT,
    refund_status TEXT NOT NULL DEFAULT 'APPLIED',
    refund_applied_at TIMESTAMP,
    refund_completed_at TIMESTAMP
)
"""

_INVENTORY_TX_DDL = """
CREATE TABLE IF NOT EXISTS inventory_transaction (
    tx_id BIGSERIAL PRIMARY KEY,
    warehouse_id BIGINT NOT NULL,
    product_id BIGINT NOT NULL,
    transaction_type TEXT NOT NULL,
    quantity_change INTEGER NOT NULL,
    ref_type TEXT,
    ref_id TEXT,
    occurred_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

# 索引
_CUSTOMER_INDEX = [
    "CREATE INDEX IF NOT EXISTS idx_customer_tier ON customer (tier)",
    "CREATE INDEX IF NOT EXISTS idx_customer_city ON customer (city)",
    "CREATE INDEX IF NOT EXISTS idx_customer_province ON customer (province)",
]
_WAREHOUSE_INDEX = [
    "CREATE INDEX IF NOT EXISTS idx_warehouse_region ON warehouse (region)",
    "CREATE INDEX IF NOT EXISTS idx_warehouse_type ON warehouse (warehouse_type)",
]
_REFUND_INDEX = [
    "CREATE INDEX IF NOT EXISTS idx_refund_order ON refund (order_id)",
    "CREATE INDEX IF NOT EXISTS idx_refund_product ON refund (product_id)",
    "CREATE INDEX IF NOT EXISTS idx_refund_status ON refund (refund_status)",
    "CREATE INDEX IF NOT EXISTS idx_refund_applied ON refund (refund_applied_at DESC)",
]
_INVENTORY_TX_INDEX = [
    "CREATE INDEX IF NOT EXISTS idx_inventory_tx_wh_prod ON inventory_transaction (warehouse_id, product_id)",
    "CREATE INDEX IF NOT EXISTS idx_inventory_tx_occurred ON inventory_transaction (occurred_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_inventory_tx_type ON inventory_transaction (transaction_type)",
]


async def _ensure_extra_tables() -> None:
    for ddl in (_CUSTOMER_DDL, _WAREHOUSE_DDL, _REFUND_DDL, _INVENTORY_TX_DDL):
        await db.execute(ddl)
    for stmt in _CUSTOMER_INDEX + _WAREHOUSE_INDEX + _REFUND_INDEX + _INVENTORY_TX_INDEX:
        await db.execute(stmt)


_CUSTOMER_INSERT = """
INSERT INTO customer (
    customer_name, tier, phone, email, gender, age,
    province, city, address, registration_date, orders_total_hint, lifetime_value
) VALUES (
    :customer_name, :tier, :phone, :email, :gender, :age,
    :province, :city, :address, :registration_date, :orders_total_hint, :lifetime_value
) RETURNING customer_id
"""

_ORDER_INSERT = """
INSERT INTO orders (
    customer_id, order_status, order_amount, actual_amount, freight_amount,
    created_at, paid_at, shipped_at, completed_at
) VALUES (
    :customer_id, :order_status, :order_amount, :actual_amount, :freight_amount,
    :created_at, :paid_at, :shipped_at, :completed_at
) RETURNING order_id
"""

_ITEM_INSERT = """
INSERT INTO order_item (
    order_id, product_id, quantity, unit_price, actual_amount, refund_status
) VALUES (
    :order_id, :product_id, :quantity, :unit_price, :actual_amount, :refund_status
) RETURNING order_item_id
"""

_INVENTORY_INSERT = """
INSERT INTO inventory (
    warehouse_id, product_id, available_quantity, locked_quantity,
    in_transit_quantity, safety_stock, reorder_point, maximum_stock, updated_at
) VALUES (
    :warehouse_id, :product_id, :available_quantity, :locked_quantity,
    :in_transit_quantity, :safety_stock, :reorder_point, :maximum_stock, :updated_at
) ON CONFLICT (warehouse_id, product_id) DO NOTHING
"""

_INVENTORY_TX_INSERT = """
INSERT INTO inventory_transaction (
    warehouse_id, product_id, transaction_type, quantity_change, ref_type, ref_id, occurred_at
) VALUES (
    :warehouse_id, :product_id, :transaction_type, :quantity_change, :ref_type, :ref_id, :occurred_at
) RETURNING tx_id
"""

_REFUND_INSERT = """
INSERT INTO refund (
    order_id, product_id, refund_quantity, refund_amount,
    refund_reason, refund_status, refund_applied_at, refund_completed_at
) VALUES (
    :order_id, :product_id, :refund_quantity, :refund_amount,
    :refund_reason, :refund_status, :refund_applied_at, :refund_completed_at
) RETURNING refund_id
"""

_ALIAS_INSERT = """
INSERT INTO entity_alias (
    entity_type, raw_text, normalized_text, canonical_value, entity_id, confidence, source
) VALUES (
    :entity_type, :raw_text, :normalized_text, :canonical_value, :entity_id, :confidence, :source
) RETURNING alias_id
"""

_DAILY_AGG_INSERT = """
INSERT INTO product_sales_daily (
    stat_date, product_id, paid_quantity, paid_amount, order_count, refund_quantity, refund_amount
) VALUES (
    :stat_date, :product_id, :paid_quantity, :paid_amount, :order_count, :refund_quantity, :refund_amount
) ON CONFLICT (stat_date, product_id) DO UPDATE SET
    paid_quantity = EXCLUDED.paid_quantity,
    paid_amount = EXCLUDED.paid_amount,
    order_count = EXCLUDED.order_count,
    refund_quantity = EXCLUDED.refund_quantity,
    refund_amount = EXCLUDED.refund_amount
) RETURNING stat_date
"""

_WAREHOUSE_INSERT = """
INSERT INTO warehouse (
    warehouse_code, warehouse_name, warehouse_type, region, city, enabled
) VALUES (
    :warehouse_code, :warehouse_name, :warehouse_type, :region, :city, :enabled
) ON CONFLICT (warehouse_code) DO NOTHING
"""


# ============= 主体 run_generation =============
async def run_generation(
    tier: GenerationTier,
    with_amazon: bool = False,
    clear: bool = True,
) -> Dict:
    """
    跑完整数据生成流程
    返回 dict:每个阶段的行数 + 总耗时
    """
    spec = get_spec(tier)
    rng = make_rng(SEED, stream_id=0)
    t0 = time.time()
    stats: Dict[str, int] = {}

    logger.info(fmt_track("P7", f"========== 开始生成 tier={tier.value} spec={spec} =========="))

    # 1. 确保扩展表 + 索引
    await _ensure_extra_tables()

    # 2. 清表
    if clear:
        await _clear_business_tables()

    # 3. 生成仓库
    warehouses = _make_warehouses(spec.warehouses)
    n_wh = 0
    for w in warehouses:
        await db.execute_write(_WAREHOUSE_INSERT, w)
        n_wh += 1
    stats["warehouses"] = n_wh
    logger.info(fmt_track("P7", f"[warehouse] {n_wh} 行"))

    # 4. 生成商品
    logger.info(fmt_track("P7", f"开始商品生成 target={spec.products}"))
    pgen = ProductGenerator(spec, seed=SEED)
    n_prod = 0
    n_phone = 0
    n_eav = 0
    pid_map: Dict[int, int] = {}  # local id → db id
    products_buffer: List[Dict] = []   # 暂存用于 orders 阶段
    for out in pgen.generate(start_id=1, total=spec.products):
        # 入库
        p = out["product"]
        result = await db.execute_write(_PRODUCT_INSERT, p)
        if result:
            db_pid = int(result[0]["product_id"])
        else:
            db_pid = p["product_id"]
        pid_map[p["product_id"]] = db_pid
        p["product_id"] = db_pid
        if out["phone_feature"]:
            pf = out["phone_feature"]
            pf["product_id"] = db_pid
            await db.execute_write(_PHONE_INSERT, pf)
            n_phone += 1
        for eav in out["attribute_values"]:
            eav["product_id"] = db_pid
            await db.execute_write(_EAV_INSERT, eav)
            n_eav += 1
        products_buffer.append(p)
        n_prod += 1
        _progress("product", n_prod, spec.products)
    stats["products"] = n_prod
    stats["phone_features"] = n_phone
    stats["product_attribute_values"] = n_eav
    logger.info(fmt_track("P7", f"[product] {n_prod} 行,phone={n_phone},eav={n_eav}"))

    # 5. 生成客户
    logger.info(fmt_track("P7", f"开始客户生成 target={spec.customers}"))
    cgen = CustomerGenerator(spec, seed=SEED + 1)
    customers: List[Dict] = []
    n_cust = 0
    for c in cgen.generate(start_id=1, total=spec.customers):
        result = await db.execute_write(_CUSTOMER_INSERT, c)
        if result:
            db_cid = int(result[0]["customer_id"])
        else:
            db_cid = n_cust + 1
        c["customer_id"] = db_cid
        customers.append(c)
        n_cust += 1
        _progress("customer", n_cust, spec.customers)
    stats["customers"] = n_cust
    logger.info(fmt_track("P7", f"[customer] {n_cust} 行"))

    # 6. 库存(直接基于 products_buffer)
    logger.info(fmt_track("P7", f"开始库存生成 target={spec.inventory_rows}"))
    igen = InventoryGenerator(spec, seed=SEED + 2)
    n_inv = 0
    for inv in igen.generate_static(n_products=spec.products, n_rows=spec.inventory_rows):
        # 替换 product_id
        if inv["product_id"] in pid_map:
            inv["product_id"] = pid_map[inv["product_id"]]
        await db.execute_write(_INVENTORY_INSERT, inv)
        n_inv += 1
        _progress("inventory", n_inv, spec.inventory_rows)
    stats["inventory"] = n_inv
    logger.info(fmt_track("P7", f"[inventory] {n_inv} 行"))

    # 7. 关联矩阵(落表?本期不入库,只用于订单生成)
    affinity_map: Dict[int, List[Tuple[int, float, str]]] = {}
    for r in get_all_rules():
        affinity_map.setdefault(r[0], []).append((r[1], r[2], r[3]))

    # 8. 生成订单 + 明细
    logger.info(fmt_track("P7", f"开始订单生成 target={spec.orders}"))
    pv = ProductsView(n=spec.products)
    pv.populate(products_buffer)
    ogen = OrderGenerator(
        spec=spec,
        products_view=pv,
        customers=customers,
        affinity_map=affinity_map,
        seed=SEED + 3,
    )
    n_orders = 0
    n_items = 0
    orders_for_refund: List[Tuple[Dict, List[Dict]]] = []

    # 一个 order 一个 order 入库,简单可靠(优化版可用 executemany/COPY)
    for order, items in ogen.generate(total_orders=spec.orders):
        # 替换 product_id 为 DB ID
        for it in items:
            local_pid = int(it["product_id"])
            if local_pid in pid_map:
                it["product_id"] = pid_map[local_pid]
        # 入库 order
        result = await db.execute_write(_ORDER_INSERT, order)
        db_oid = int(result[0]["order_id"]) if result else order["order_id"]
        order["order_id"] = db_oid
        # 入库 items(用 db_oid 关联)
        for it in items:
            it["order_id"] = db_oid
            await db.execute_write(_ITEM_INSERT, it)
            n_items += 1
        orders_for_refund.append((order, items))
        n_orders += 1
        _progress("order", n_orders, spec.orders)
    stats["orders"] = n_orders
    stats["order_items"] = n_items
    logger.info(fmt_track("P7", f"[order] {n_orders} 单,items={n_items}"))

    # 9. 退款
    logger.info(fmt_track("P7", f"开始退款生成 target={spec.refunds}"))
    rgen = RefundGenerator(spec, seed=SEED + 4)
    n_refund = 0
    refunds_list: List[Dict] = []
    for r in rgen.generate(orders=orders_for_refund, product_view=pv, n_target=spec.refunds):
        # 替换 product_id
        if r["product_id"] in pid_map:
            r["product_id"] = pid_map[r["product_id"]]
        await db.execute_write(_REFUND_INSERT, r)
        refunds_list.append(r)
        n_refund += 1
        _progress("refund", n_refund, spec.refunds)
    stats["refunds"] = n_refund
    logger.info(fmt_track("P7", f"[refund] {n_refund} 行"))

    # 10. 别名
    logger.info(fmt_track("P7", f"开始别名生成 target={spec.aliases}"))
    agen = AliasGenerator(spec, seed=SEED + 5)
    n_alias = 0
    for a in agen.generate(products=products_buffer, n_target=spec.aliases):
        if a["entity_id"] in pid_map:
            a["entity_id"] = pid_map[a["entity_id"]]
        await db.execute_write(_ALIAS_INSERT, a)
        n_alias += 1
        if n_alias % 5000 == 0:
            _progress("alias", n_alias, spec.aliases)
    stats["aliases"] = n_alias
    logger.info(fmt_track("P7", f"[alias] {n_alias} 行"))

    # 11. 库存流水(从订单推导)
    logger.info(fmt_track("P7", f"开始库存流水生成"))
    n_tx = 0
    igen2 = InventoryGenerator(spec, seed=SEED + 6)
    # 限 max_tx = order_items * 2(每个 order_item 最多 2 条)
    max_tx = min(n_items * 3, 1_000_000)
    for tx in igen2.generate_transactions(orders=orders_for_refund, max_tx=max_tx):
        if tx["product_id"] in pid_map:
            tx["product_id"] = pid_map[tx["product_id"]]
        await db.execute_write(_INVENTORY_TX_INSERT, tx)
        n_tx += 1
        if n_tx % 5000 == 0:
            _progress("inventory_tx", n_tx, max_tx)
    stats["inventory_transactions"] = n_tx
    logger.info(fmt_track("P7", f"[inventory_tx] {n_tx} 行"))

    # 12. 日聚合表
    logger.info(fmt_track("P7", f"开始日聚合表生成"))
    n_agg = 0
    for row in aggregate_daily_sales(spec, orders_for_refund, refunds_list):
        if row["product_id"] in pid_map:
            row["product_id"] = pid_map[row["product_id"]]
        await db.execute_write(_DAILY_AGG_INSERT, row)
        n_agg += 1
        if n_agg % 5000 == 0:
            logger.info(fmt_track("P7", f"[daily_agg] {n_agg:,}"))
    stats["product_sales_daily"] = n_agg
    logger.info(fmt_track("P7", f"[daily_agg] {n_agg} 行"))

    # 13. ANALYZE(让规划器用最新统计)
    try:
        await db.execute("ANALYZE")
        logger.info(fmt_track("P7", "ANALYZE 完成"))
    except Exception as e:
        logger.warning(fmt_track("P7", f"ANALYZE 失败: {e}"))

    # ===== TODO(P9): 注入 15-30 条 SQL 模板 =====
    # 高频标准查询模板将在 P9 阶段注入 sql_template 表:
    #   - query_inventory(查库存)
    #   - query_sale_price(查价格)
    #   - query_product_attribute(查单属性)
    #   - query_topk_by_sales(销量 Top-K)
    #   - query_topk_by_revenue(销售额 Top-K)
    #   - query_category_count(分类商品数)
    #   - query_refund_rate(退款率)
    #   - query_daily_sales(指定日销量)
    #   - query_warehouse_stock(仓库库存)
    #   - query_brand_count(品牌数)
    #   - query_low_stock(低库存商品)
    #   - query_out_of_stock(缺货商品)
    #   - query_price_range(价格区间筛选)
    #   - query_recent_sales(7/30/90 天销量)
    #   - query_avg_price_by_category(分类均价)
    # 当前 P7 阶段不注入,留此处 TODO 注释。

    dt = time.time() - t0
    stats["elapsed_sec"] = round(dt, 2)
    logger.info(fmt_track("P7", f"========== 完成 tier={tier.value} 耗时 {dt:.1f}s =========="))
    return stats


# ============== 零售域入口(P13) ==============
async def run_retail(scale: str = "retail_1M") -> Dict:
    """
    零售域数据生成入口: 读 T2SQL_GEN_SCALE, 复用现有 generation/* 跑 FULL 档。
    跑前确保 DB 干净(可调 _clear_business_tables)。
    返回: {products, orders, ...} 行数字典。
    """
    from tools.offline.generation.retail_preset import build_retail_preset, env_scale
    # 优先用显式参数,否则读环境变量
    effective_scale = scale or env_scale()
    preset = build_retail_preset(effective_scale)
    tier = preset.tier or GenerationTier.FULL
    # 复用现有 run_generation(走 TIER 档)
    return await run_generation(tier=tier)
