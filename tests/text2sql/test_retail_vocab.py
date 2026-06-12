from __future__ import annotations
from datetime import date
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.domains.retail.config import (
    RetailConfig,
    TIME_ANCHOR,
    retail_config,
)


def test_time_anchor_is_pinned():
    """时间锚点必须硬编码 2026-06-12,避免相对时间在评测中漂移。"""
    assert TIME_ANCHOR == date(2026, 6, 12)
    assert retail_config.time_anchor == TIME_ANCHOR


def test_retail_config_loads_brands_and_models():
    """配置必须包含至少 50 个品牌 + 200 个型号。"""
    cfg = retail_config
    assert len(cfg.brands) >= 50
    assert len(cfg.models) >= 200
    # 必含品牌
    assert "联想" in cfg.brands
    assert "苹果" in cfg.brands
    # 必含型号
    assert "小新 14" in cfg.models
    assert "iPhone 15 Pro" in cfg.models


from backend.text2sql.domains.retail.vocab import (
    lookup_brand,
    alias_brand,
    match_model,
    models_for_brand,
    normalize_capacity,
    OrderStatus,
)


def test_lookup_brand_exact():
    assert lookup_brand("联想") == "联想"
    assert lookup_brand("苹果") == "苹果"


def test_lookup_brand_with_chinese_number():
    """小新十四 → 小新 14(中文数字归一化)。"""
    assert match_model("小新十四") == "小新 14"
    assert match_model("iPhone十五 Pro") == "iPhone 15 Pro"


def test_alias_brand_normalizes_case():
    """英文别名大小写归一化。"""
    assert alias_brand("lenovo") == "联想"
    assert alias_brand("LENOVO") == "联想"
    assert alias_brand("Huawei") == "华为"


def test_match_model_levenshtein():
    """编辑距离 ≤ 2 的拼写错误容忍。"""
    assert match_model("小星十四") == "小新 14"   # 1 个字错
    assert match_model("iPhon 15 Pro") == "iPhone 15 Pro"  # 少 1 字符


def test_normalize_capacity_chinese_number():
    """中文数字 + 单位归一化。"""
    value, comp, unit = normalize_capacity("五千毫安")
    assert value == 5000
    assert comp is None
    assert unit == "mAh"


def test_normalize_capacity_with_comparator():
    """比较词(以上/以下) → (value, comparator)。"""
    value, comp, unit = normalize_capacity("五千毫安以上")
    assert value == 5000
    assert comp == ">="
    assert unit == "mAh"


def test_order_status_all():
    assert "PAID" in OrderStatus.all()
    assert "COMPLETED" in OrderStatus.all()
    assert "REFUNDED" in OrderStatus.all()
