"""
P7: 商品关联矩阵(购物篮)

设计:
  - 硬编码 30-50 条关联规则(主类别 → 配套类别)
  - 每条规则带 affinity_score(0~1)和 relation_type
  - 订单生成时:先抽主商品 → 按规则找配套类别 → 在配套类别内按热度选品
"""
from __future__ import annotations

from typing import Dict, List, Tuple

from .config import CATEGORY_SPECS


# relation_type 取值:ACCESSORY(配件) / BUNDLE(套装) / REPLACEMENT(耗材) / FREQUENT_BUY(高频复购)
# format: (source_category_id, target_category_id, affinity_score, relation_type)
_AFFINITY_RULES: List[Tuple[int, int, float, str]] = [
    # 手机数码(1) → 自身子配件(用「其他」类别代理 + 服装/家居小件)
    (1, 4, 0.60, "ACCESSORY"),   # 手机 → 家居(手机壳/支架放家居)
    (1, 1, 0.40, "ACCESSORY"),   # 手机 → 手机数码(耳机/充电器)
    (1, 7, 0.20, "ACCESSORY"),   # 手机 → 食品(配件套餐搭食品小样)

    # 电脑办公(2) → 电脑办公(鼠标/电脑包/扩展坞)
    (2, 2, 0.70, "ACCESSORY"),
    (2, 4, 0.30, "BUNDLE"),      # 电脑 → 家居(电脑桌/椅)

    # 家用电器(3) → 家电 + 耗材
    (3, 3, 0.50, "REPLACEMENT"),  # 家电 → 家电(滤芯/配件)
    (3, 7, 0.15, "BUNDLE"),       # 家电 → 食品(小家电搭食材)

    # 家居家装(4) → 家居 + 装饰
    (4, 4, 0.80, "BUNDLE"),
    (4, 6, 0.20, "BUNDLE"),       # 家居 → 美妆(配套香薰/摆件)

    # 服装鞋包(5) → 服装鞋包 + 美妆
    (5, 5, 0.70, "BUNDLE"),       # 服装 → 服装(套装搭配)
    (5, 6, 0.30, "BUNDLE"),       # 服装 → 美妆(穿搭)

    # 美妆个护(6) → 美妆 + 美容仪器(归到家电)
    (6, 6, 0.80, "FREQUENT_BUY"),
    (6, 3, 0.20, "BUNDLE"),       # 美妆 → 家电(美容仪)

    # 食品饮料(7) → 食品 + 家电
    (7, 7, 0.85, "FREQUENT_BUY"),  # 食品 → 食品(复购)
    (7, 3, 0.15, "BUNDLE"),        # 食品 → 家电(咖啡机搭咖啡豆)

    # 运动户外(8) → 运动 + 服装
    (8, 8, 0.70, "BUNDLE"),
    (8, 5, 0.30, "BUNDLE"),       # 运动 → 服装(运动服)

    # 母婴用品(9) → 母婴 + 食品 + 服装
    (9, 9, 0.70, "FREQUENT_BUY"),
    (9, 7, 0.20, "FREQUENT_BUY"),  # 母婴 → 食品(奶粉)
    (9, 5, 0.10, "BUNDLE"),         # 母婴 → 服装(婴儿服)

    # 其他(10) → 混合
    (10, 10, 0.60, "BUNDLE"),
    (10, 4, 0.40, "BUNDLE"),
]


# ============= 公开 API =============
def get_affinity(category_id: int) -> List[Tuple[int, float, str]]:
    """返回某类别对应的关联列表 [(target_category_id, score, relation_type), ...]"""
    return [
        (tgt, score, rel)
        for (src, tgt, score, rel) in _AFFINITY_RULES
        if src == category_id
    ]


def get_all_rules() -> List[Tuple[int, int, float, str]]:
    """返回所有关联规则(用于落表/校验)"""
    return list(_AFFINITY_RULES)


def has_accessory_relation(source: int, target: int) -> bool:
    """两个类别是否在关联矩阵中"""
    for (s, t, _score, _rel) in _AFFINITY_RULES:
        if s == source and t == target:
            return True
    return False


def category_id_to_name(cat_id: int) -> str:
    for c in CATEGORY_SPECS:
        if c.category_id == cat_id:
            return c.name
    return f"未知({cat_id})"
