"""零售域词典:品牌/型号/单位/订单状态 + 归一化(中文数字/编辑距离/大小写)。"""
from __future__ import annotations

import re
from enum import Enum
from typing import List, Optional, Tuple

from backend.text2sql.domains.retail.config import retail_config


# ============== 中文数字 → 阿拉伯数字 ==============
_CN_DIGITS = {
    "零": 0, "一": 1, "二": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
    "两": 2,
}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}


def _cn_to_int(s: str) -> Optional[int]:
    """'十四' → 14, '二十三' → 23, '五百' → 500。失败 → None。"""
    if not s:
        return None
    # 纯阿拉伯数字快速路径
    if s.isdigit():
        return int(s)
    result = 0
    current_digit = 0
    has_unit = False
    for ch in s:
        if ch in _CN_DIGITS:
            current_digit = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if current_digit == 0:
                current_digit = 1
            result += current_digit * unit
            current_digit = 0
            has_unit = True
        else:
            return None
    result += current_digit
    return result if has_unit or s in _CN_DIGITS else None


# ============== 品牌别名 ==============
_BRAND_ALIASES = {
    # 中文 → 规范中文(已存在的)
    "联想": "联想", "Lenovo": "联想", "lenovo": "联想", "LENOVO": "联想",
    "苹果": "苹果", "Apple": "苹果", "apple": "苹果", "APPLE": "苹果", "iPhone": "苹果",
    "华为": "华为", "Huawei": "华为", "HUAWEI": "华为", "huawei": "华为",
    "小米": "小米", "Xiaomi": "小米", "xiaomi": "小米", "XIAOMI": "小米",
    "OPPO": "OPPO", "oppo": "OPPO", "Oppo": "OPPO",
    "vivo": "vivo", "Vivo": "vivo", "VIVO": "vivo",
    "三星": "三星", "Samsung": "三星", "samsung": "三星", "SAMSUNG": "三星",
    "荣耀": "荣耀", "Honor": "荣耀", "honor": "荣耀", "HONOR": "荣耀",
    "一加": "一加", "OnePlus": "一加", "oneplus": "一加",
    "realme": "realme", "Realme": "realme", "REALME": "realme",
    "红米": "红米", "Redmi": "红米", "redmi": "红米",
    # 电脑
    "戴尔": "戴尔", "Dell": "戴尔", "dell": "戴尔",
    "惠普": "惠普", "HP": "惠普", "hp": "惠普",
    "华硕": "华硕", "ASUS": "华硕", "asus": "华硕",
    "微软": "微软", "Microsoft": "微软", "Surface": "微软",
    # 家电
    "美的": "美的", "Midea": "美的",
    "格力": "格力", "Gree": "格力",
    "海尔": "海尔", "Haier": "海尔",
    "海信": "海信", "Hisense": "海信",
    "TCL": "TCL", "tcl": "TCL",
}


# ============== Levenshtein 距离(限长) ==============
def _levenshtein_le2(a: str, b: str) -> bool:
    """编辑距离 ≤ 2 返回 True(只对短字符串,避免 O(n²))。"""
    if abs(len(a) - len(b)) > 2:
        return False
    if a == b:
        return True
    # 单行 DP
    n, m = len(a), len(b)
    dp = list(range(m + 1))
    for i in range(1, n + 1):
        prev = dp[0]
        dp[0] = i
        for j in range(1, m + 1):
            cur = dp[j]
            cost = 0 if a[i - 1] == b[j - 1] else 1
            dp[j] = min(dp[j] + 1, dp[j - 1] + 1, prev + cost)
            prev = cur
    return dp[m] <= 2


# ============== 公开 API:品牌 ==============
def lookup_brand(name: str) -> Optional[str]:
    """品牌精确匹配(已在配置池里)→ 规范名,失败 → None。"""
    if name in retail_config.brands:
        return name
    return None


def alias_brand(name: str) -> Optional[str]:
    """品牌别名归一化:支持中英文、大小写、无别名 → None。

    P9 鲁棒性:大小写不敏感 — `iphone`/`IPHONE`/`iPhone` 都映射到 苹果。
    """
    if not name:
        return None
    # 精确匹配优先
    if name in _BRAND_ALIASES:
        return _BRAND_ALIASES[name]
    # 大小写归一化(latin 字符)
    lowered = name.lower()
    for k, v in _BRAND_ALIASES.items():
        if k.lower() == lowered:
            return v
    return None


# ============== 公开 API:型号 ==============
def _normalize_chinese_numbers(s: str) -> str:
    """'小新十四' → '小新 14', 'iPhone十五 Pro' → 'iPhone 15 Pro'。"""
    # 匹配中文数字(1-4 个汉字)
    pattern = re.compile(r"([零一二两三四五六七八九十百千万]{1,4})")

    def _replace(m: "re.Match[str]") -> str:
        n = _cn_to_int(m.group(1))
        return str(n) if n is not None else m.group(1)

    return pattern.sub(_replace, s)


def match_model(name: str) -> Optional[str]:
    """型号匹配:先中文数字归一化,再精确,再 Levenshtein。失败 → None。"""
    if not name:
        return None
    # 中文数字归一化
    normalized = _normalize_chinese_numbers(name)
    if normalized in retail_config.models:
        return normalized
    if name in retail_config.models:
        return name
    # 编辑距离
    for m in retail_config.models:
        if _levenshtein_le2(normalized, m):
            return m
    return None


def models_for_brand(brand: str) -> List[str]:
    """返回某品牌的所有型号(简化:只匹配型号名中以品牌开头的)。"""
    # 简化:返回所有包含品牌英文名/部分中文的型号
    # 实际生产应维护 brand→models 映射,这里用启发式
    brand_en = {
        "联想": ["小新", "YOGA", "ThinkPad", "ThinkBook", "拯救者", "ideapad", "扬天", "ThinkStation", "Legion"],
        "苹果": ["iPhone", "MacBook", "iPad"],
        "华为": ["Mate", "Pura", "nova", "MateBook"],
        "小米": ["小米", "Redmi"],
    }.get(brand, [])
    matched = []
    for m in retail_config.models:
        if any(prefix in m for prefix in brand_en):
            matched.append(m)
    return matched


# ============== 公开 API:单位 ==============
def normalize_capacity(s: str) -> Tuple[Optional[int], Optional[str], str]:
    """
    容量/数字归一化。
    例:'五千毫安' → (5000, None, 'mAh')
       '五千毫安以上' → (5000, '>=', 'mAh')
       '5kg' → (5, None, 'g')
    失败 → (None, None, '')
    """
    if not s:
        return None, None, ""
    # 比较词
    comp = None
    if "以上" in s:
        comp = ">="
        s = s.replace("以上", "")
    elif "以下" in s:
        comp = "<="
        s = s.replace("以下", "")
    elif "超过" in s:
        comp = ">"
        s = s.replace("超过", "")
    elif "小于" in s:
        comp = "<"
        s = s.replace("小于", "")

    # 单位映射
    unit_map = [
        ("毫安时", "mAh"), ("毫安", "mAh"),
        ("kg", "g"), ("千克", "g"), ("公斤", "g"),
        ("g", "g"), ("克", "g"),
        ("寸", "in"), ("英寸", "in"),
        ("L", "ml"), ("升", "ml"),
        ("ml", "ml"), ("毫升", "ml"),
        ("GB", "GB"), ("G", "GB"),
    ]
    unit = ""
    for cn, std in unit_map:
        if cn in s:
            unit = std
            s = s.replace(cn, "")
            break

    # 提取数字(中文 + 阿拉伯)
    cn_match = re.search(r"([零一二两三四五六七八九十百千万\d]+)", s)
    if not cn_match:
        return None, comp, unit
    n = _cn_to_int(cn_match.group(1))
    if n is None:
        return None, comp, unit

    # kg → g
    if unit == "g" and "kg" in s.lower():
        n *= 1000
    return n, comp, unit


# ============== 公开 API:订单状态 ==============
class OrderStatus(str, Enum):
    PENDING = "CREATED"
    PAID = "PAID"
    SHIPPED = "SHIPPED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    REFUNDED = "FULL_REFUND"
    PARTIAL_REFUND = "PARTIAL_REFUND"

    @classmethod
    def all(cls) -> List[str]:
        return [s.name for s in cls]
