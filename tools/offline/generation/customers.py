"""
P7: 客户生成器

分层:新客 35% / 普通 45% / 活跃 15% / 高价值 4% / 批发 1%
隐私:邮箱用 @yunxi-mock.cn;手机 13800000000-13800099999;地址到省市

参数 total_orders_target 用于让客户分层影响后续订单生成
(高价值/批发客户订单更多)
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Dict, Iterator, List, Optional

import numpy as np

from .config import (
    TierSpec,
    CUSTOMER_TIERS,
)
from .rng import make_rng, weighted_choice, zipf_weights


# ============= 隐私安全池 =============
# 中文姓氏 + 名字(不写真实姓名,只用于内部编号)
_SURNAMES = list("赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜")
_GIVEN_NAMES = list("伟芳娜秀英敏静丽强磊军洋勇艳杰娟涛明超秀兰霞平刚桂英文")
# 真实省份(用于地址到省市)
_PROVINCES = [
    ("北京", "北京"), ("上海", "上海"), ("天津", "天津"), ("重庆", "重庆"),
    ("广东", "广州"), ("广东", "深圳"), ("广东", "东莞"), ("广东", "佛山"),
    ("江苏", "南京"), ("江苏", "苏州"), ("江苏", "无锡"), ("浙江", "杭州"), ("浙江", "宁波"),
    ("山东", "济南"), ("山东", "青岛"), ("福建", "厦门"), ("福建", "福州"),
    ("四川", "成都"), ("湖北", "武汉"), ("湖南", "长沙"), ("河南", "郑州"),
    ("河北", "石家庄"), ("山西", "太原"), ("辽宁", "沈阳"), ("吉林", "长春"),
    ("黑龙江", "哈尔滨"), ("陕西", "西安"), ("甘肃", "兰州"), ("青海", "西宁"),
    ("安徽", "合肥"), ("江西", "南昌"), ("广西", "南宁"), ("云南", "昆明"),
    ("贵州", "贵阳"), ("海南", "海口"), ("内蒙古", "呼和浩特"), ("新疆", "乌鲁木齐"),
    ("宁夏", "银川"), ("西藏", "拉萨"),
]


def _make_chinese_name(rng: np.random.Generator) -> str:
    s = rng.choice(_SURNAMES)
    g_len = int(rng.integers(1, 3))
    g = "".join(rng.choice(list(_GIVEN_NAMES), size=g_len, replace=False))
    return s + g


def _make_phone(rng: np.random.Generator) -> str:
    """13800000000-13800099999 不可真实拨通的 mock 段"""
    return f"1380{int(rng.integers(0, 10)):01d}{int(rng.integers(0, 10000)):04d}"


def _make_email(customer_id: int) -> str:
    return f"user{customer_id:08d}@yunxi-mock.cn"


# 客户分层 → 订单数(累计)经验值
# 比例 = 客户数占比 / 订单数占比(批发 1% 客户做 10% 订单,新客 35% 客户做 8% 订单)
_TIER_ORDER_FACTOR = {
    "NEW": 0.25,         # 少单
    "NORMAL": 1.0,
    "ACTIVE": 2.5,
    "HIGH_VALUE": 5.0,
    "WHOLESALE": 12.0,
}


class CustomerGenerator:
    def __init__(self, spec: TierSpec, seed: int = 42):
        self.spec = spec
        self.rng = make_rng(seed, stream_id=2)
        self._tier_choices = [t[0] for t in CUSTOMER_TIERS]
        self._tier_weights = np.array([t[1] for t in CUSTOMER_TIERS], dtype=np.float64)
        # 省份池(供 _make_address 用)
        self._PROVINCES = _PROVINCES

    def _pick_tier(self) -> str:
        return weighted_choice(self.rng, self._tier_choices, self._tier_weights.tolist())

    def _make_address(self) -> Dict[str, str]:
        prov, city = self._PROVINCES[int(self.rng.integers(0, len(_PROVINCES)))]
        return {"province": prov, "city": city}

    def _registration_date(self):
        # P9 修复:返 date 对象(非 str),asyncpg 才能直接绑定到 date 列
        base = date(2024, 1, 1)
        d = base + timedelta(days=int(self.rng.integers(0, 880)))
        return d

    def generate(
        self,
        start_id: int = 1,
        total: Optional[int] = None,
    ) -> Iterator[Dict]:
        n = total if total is not None else self.spec.customers
        for i in range(n):
            cid = start_id + i
            tier = self._pick_tier()
            reg_date = self._registration_date()
            order_factor = _TIER_ORDER_FACTOR[tier]

            address = self._make_address()
            name = _make_chinese_name(self.rng)
            phone = _make_phone(self.rng)
            email = _make_email(cid)

            # 性别概率
            gender = "M" if self.rng.random() < 0.5 else "F"
            # 年龄 18-65
            age = int(self.rng.integers(18, 65))
            # 历史累计订单数(决定订单分配的池子)
            # 用一个泊松近似(分层因子 × 均值),批发特别高
            base_orders = 3 if tier == "NEW" else 8
            orders_total = int(self.rng.poisson(base_orders * order_factor))

            yield {
                "customer_id": cid,
                "customer_name": name,
                "tier": tier,
                "phone": phone,
                "email": email,
                "gender": gender,
                "age": age,
                "province": address["province"],
                "city": address["city"],
                "address": f"{address['province']}{address['city']}某区某路{int(self.rng.integers(1, 9999))}号",
                "registration_date": reg_date,
                "orders_total_hint": orders_total,
                "lifetime_value": round(float(orders_total * self.rng.uniform(100, 5000)), 2),
            }


def generate_customers(
    spec: TierSpec,
    rng: np.random.Generator,
    total_orders_target: Optional[int] = None,
) -> Iterator[Dict]:
    gen = CustomerGenerator(spec, seed=int(rng.integers(0, 2**31 - 1)))
    yield from gen.generate()
