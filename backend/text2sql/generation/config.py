"""
P7: 规模档位 + 全局参数

四档:TINY(单元测试) / DEV(日常开发) / STAGING(演示压测) / FULL(全量验收)
同 Schema 同规则,只改行数 + 比例系数。

约束:
  - Py3.9 兼容(用 Optional / dataclasses.field,不用 X | Y)
  - 不在模块顶层创建 asyncio.Lock 等需要 loop 的对象
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Dict, Optional, List


# ============= 固定 seed,保证可复现 =============
SEED: int = 42


class GenerationTier(str, enum.Enum):
    """数据规模档位"""
    TINY = "TINY"
    DEV = "DEV"
    STAGING = "STAGING"
    FULL = "FULL"


@dataclass
class TierSpec:
    """单档规模参数"""
    # 主体量
    products: int
    customers: int
    orders: int
    order_items: int             # 订单明细总数(target,实际由 orders × avg_n 决定)
    inventory_rows: int          # inventory 联合主键行数
    price_history: int           # 历史价格行数
    aliases: int                 # 商品别名行数
    reviews: int                 # 评论行数
    refunds: int                 # 退款行数
    daily_agg_days: int          # 日聚合表覆盖天数(近 N 天)

    # 衍生规模
    warehouses: int = 300        # 仓库总数
    brands: int = 10000          # 品牌池
    categories: int = 2000       # 分类池
    suppliers: int = 30000       # 供应商池

    # 批大小
    product_batch: int = 5000
    customer_batch: int = 5000
    order_batch: int = 2000
    inventory_batch: int = 10000
    alias_batch: int = 10000


# ============= 档位规格 =============
TIER_SPECS: Dict[GenerationTier, TierSpec] = {
    # 单元测试(1000 条烟囱测试)
    GenerationTier.TINY: TierSpec(
        products=10_000,
        customers=5_000,
        orders=20_000,
        order_items=80_000,
        inventory_rows=10_000,
        price_history=20_000,
        aliases=20_000,
        reviews=10_000,
        refunds=500,
        daily_agg_days=90,
        warehouses=50,
        brands=500,
        categories=200,
        suppliers=1000,
        product_batch=2_000,
        customer_batch=2_000,
        order_batch=1_000,
        inventory_batch=5_000,
        alias_batch=5_000,
    ),
    # 日常开发(CI / 本机默认)
    GenerationTier.DEV: TierSpec(
        products=100_000,
        customers=30_000,
        orders=300_000,
        order_items=1_200_000,
        inventory_rows=300_000,
        price_history=500_000,
        aliases=300_000,
        reviews=200_000,
        refunds=10_000,
        daily_agg_days=365,
        warehouses=300,
        brands=10_000,
        categories=2_000,
        suppliers=30_000,
        product_batch=5_000,
        customer_batch=5_000,
        order_batch=2_000,
        inventory_batch=10_000,
        alias_batch=10_000,
    ),
    # 演示 / 压测
    GenerationTier.STAGING: TierSpec(
        products=300_000,
        customers=100_000,
        orders=1_000_000,
        order_items=4_000_000,
        inventory_rows=1_000_000,
        price_history=2_000_000,
        aliases=1_000_000,
        reviews=800_000,
        refunds=50_000,
        daily_agg_days=540,
        warehouses=400,
        brands=15_000,
        categories=2_500,
        suppliers=50_000,
        product_batch=10_000,
        customer_batch=10_000,
        order_batch=5_000,
        inventory_batch=20_000,
        alias_batch=20_000,
    ),
    # 全量验收(切档生成,验收后切回 DEV)
    GenerationTier.FULL: TierSpec(
        products=1_000_000,
        customers=300_000,
        orders=3_000_000,
        order_items=12_000_000,
        inventory_rows=3_500_000,
        price_history=8_000_000,
        aliases=3_000_000,
        reviews=3_000_000,
        refunds=200_000,
        daily_agg_days=730,
        warehouses=500,
        brands=20_000,
        categories=3_000,
        suppliers=80_000,
        product_batch=20_000,
        customer_batch=20_000,
        order_batch=10_000,
        inventory_batch=50_000,
        alias_batch=50_000,
    ),
}


# ============= 全局分类池(占比决定数量) =============
@dataclass
class CategorySpec:
    category_id: int
    name: str
    weight: float                # 占比权重(归一化)
    has_phone_feature: bool = False
    color_options: List[str] = field(default_factory=list)
    storage_options: List[str] = field(default_factory=list)
    ram_options: List[str] = field(default_factory=list)
    size_options: List[str] = field(default_factory=list)


CATEGORY_SPECS: List[CategorySpec] = [
    CategorySpec(1, "手机数码", 0.20, has_phone_feature=True,
                 color_options=["星空黑", "冰川银", "日出金", "海岛蓝", "薄荷绿", "珊瑚紫"],
                 storage_options=["64GB", "128GB", "256GB", "512GB", "1TB"],
                 ram_options=["6GB", "8GB", "12GB", "16GB", "18GB"]),
    CategorySpec(2, "电脑办公", 0.15, has_phone_feature=False,
                 color_options=["深空灰", "月光银", "暗夜黑", "云母白"],
                 storage_options=["256GB", "512GB", "1TB", "2TB"],
                 ram_options=["8GB", "16GB", "32GB", "64GB"],
                 size_options=["13.3寸", "14寸", "15.6寸", "16寸"]),
    CategorySpec(3, "家用电器", 0.15, has_phone_feature=False,
                 color_options=["极地白", "钛金灰", "曜石黑", "香槟金"],
                 size_options=["小", "中", "大", "超大"]),
    CategorySpec(4, "家居家装", 0.12, has_phone_feature=False,
                 color_options=["原木色", "胡桃色", "烟灰色", "雾霾蓝", "米白色"],
                 size_options=["S", "M", "L", "XL"]),
    CategorySpec(5, "服装鞋包", 0.12, has_phone_feature=False,
                 color_options=["黑色", "白色", "灰色", "藏蓝", "驼色", "酒红"],
                 size_options=["XS", "S", "M", "L", "XL", "XXL"]),
    CategorySpec(6, "美妆个护", 0.08, has_phone_feature=False,
                 color_options=["自然色", "亮肤色", "小麦色"],
                 size_options=["30ml", "50ml", "100ml", "200ml", "300ml"]),
    CategorySpec(7, "食品饮料", 0.08, has_phone_feature=False,
                 size_options=["100g", "250g", "500g", "1kg", "2kg", "5kg"]),
    CategorySpec(8, "运动户外", 0.05, has_phone_feature=False,
                 color_options=["荧光黄", "海浪蓝", "岩灰", "碳黑", "活力橙"],
                 size_options=["S", "M", "L", "XL"]),
    CategorySpec(9, "母婴用品", 0.03, has_phone_feature=False,
                 color_options=["粉色", "蓝色", "米白", "鹅黄"],
                 size_options=["新生儿", "0-3M", "3-6M", "6-12M", "1-3Y", "3-6Y"]),
    CategorySpec(10, "其他", 0.02, has_phone_feature=False,
                 color_options=["标准色"],
                 size_options=["标准"]),
]


# ============= 价格区间(cny) =============
PRICE_RANGES: Dict[int, tuple] = {
    1: (500.0, 15000.0),     # 手机数码
    2: (2000.0, 30000.0),    # 电脑办公
    3: (300.0, 30000.0),     # 家用电器
    4: (50.0, 5000.0),       # 家居家装
    5: (30.0, 3000.0),       # 服装鞋包
    6: (20.0, 2000.0),       # 美妆个护
    7: (5.0, 1000.0),        # 食品饮料
    8: (50.0, 5000.0),       # 运动户外
    9: (30.0, 2000.0),       # 母婴用品
    10: (10.0, 500.0),       # 其他
}


# ============= 客户分层(占比) =============
CUSTOMER_TIERS = [
    ("NEW", 0.35),            # 新客
    ("NORMAL", 0.45),         # 普通
    ("ACTIVE", 0.15),         # 活跃
    ("HIGH_VALUE", 0.04),     # 高价值
    ("WHOLESALE", 0.01),      # 批发
]


# ============= 订单状态分布 =============
ORDER_STATUS_DIST = [
    ("COMPLETED", 0.70),
    ("SHIPPED", 0.08),
    ("PAID", 0.08),
    ("CREATED", 0.03),
    ("CANCELLED", 0.06),
    ("PARTIAL_REFUND", 0.02),
    ("FULL_REFUND", 0.03),
]


# ============= 日内时段分布(订单 created_at 小时) =============
HOURLY_DIST = [
    (0, 1), (1, 1), (2, 1), (3, 1), (4, 1), (5, 1),     # 00-06 5%
    (6, 3), (7, 3), (8, 3), (9, 3),                      # 06-10 12%
    (10, 4), (11, 5), (12, 7), (13, 6),                 # 10-14 22%
    (14, 5), (15, 5), (16, 5), (17, 5),                 # 14-18 20%
    (18, 7), (19, 9), (20, 9), (21, 7), (22, 5),        # 18-23 37%
    (23, 4),                                                # 23-24 4%
]


# ============= 订单商品数分布 =============
ORDER_ITEM_COUNT_DIST = [
    (1, 0.30), (2, 0.22), (3, 0.16), (4, 0.11),
    (5, 0.08), (6, 0.04), (7, 0.03), (8, 0.02), (9, 0.01), (10, 0.01),
    # 11+ 一律 0.03,内部按 11-20 均匀分
]
ORDER_ITEM_TAIL_PROB = 0.03
ORDER_ITEM_TAIL_MIN = 11
ORDER_ITEM_TAIL_MAX = 20


# ============= 库存状态分布 =============
INVENTORY_STATUS_DIST = [
    ("NORMAL", 0.72),
    ("LOW", 0.12),
    ("OUT", 0.05),
    ("PRESALE", 0.03),
    ("OFFLINE", 0.05),
    ("OVERSTOCK", 0.03),
]


# ============= 退款状态机 =============
REFUND_STATUS_DIST = [
    ("REFUNDED", 0.85),
    ("APPROVED", 0.05),
    ("APPLIED", 0.04),
    ("REJECTED", 0.03),
    ("RETURNING", 0.02),
    ("CLOSED", 0.01),
]


# ============= 仓库类型 =============
WAREHOUSE_TYPES = ["CENTRAL", "REGIONAL", "CITY", "FRONT", "RETURN"]


# ============= 时间窗口(订单 created_at 范围) =============
ORDER_TIME_RANGE_DAYS = 365  # 默认近一年,聚合表按此范围生成


# ============= 别名类型 =============
ALIAS_TYPES = ["OFFICIAL", "NORMALIZED", "RULE_GENERATED", "TYPO_GENERATED", "MANUAL"]


def get_spec(tier: GenerationTier) -> TierSpec:
    """便捷获取档位规格"""
    return TIER_SPECS[tier]


def category_name(cat_id: int) -> str:
    for c in CATEGORY_SPECS:
        if c.category_id == cat_id:
            return c.name
    return "其他"


# ============== 零售域时间锚点(供 P13 retail 域使用) ==============
RETAIL_TIME_ANCHOR_ISO: str = "2026-06-12"
RETAIL_LIST_AT_RANGE_DAYS: int = 1825  # 过去 5 年
