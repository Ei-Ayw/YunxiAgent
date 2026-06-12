from __future__ import annotations
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.domains.retail.templates import (
    RetailTemplate,
    match_template,
    render_to_sql,
    retail_templates,
    golden_dataset,
)


def test_retail_templates_count():
    """至少 10 个零售模板。"""
    assert len(retail_templates) >= 10


def test_match_template_price():
    """单品价格模板: iPhone 15 Pro 多少钱 → price。"""
    t = match_template("iPhone 15 Pro 多少钱")
    assert t is not None
    assert t.intent_code == "retail_query_price"


def test_match_template_inventory():
    t = match_template("iPhone 15 Pro 库存")
    assert t is not None
    assert t.intent_code == "retail_query_inventory"


def test_match_template_top_k_sales():
    t = match_template("最近三个月销量最高的 5 款手机")
    assert t is not None
    assert "top_k" in t.slots or "k" in t.slots


def test_match_template_no_match():
    """'今天天气' → None(不在零售域)。"""
    assert match_template("今天天气") is None


def test_render_to_sql_price():
    t = match_template("iPhone 15 Pro 多少钱")
    sql, params = render_to_sql(t, {"model": "iPhone 15 Pro"})
    assert "products" in sql.lower() or "product" in sql.lower()
    assert "price" in sql.lower()
    assert params.get("model") == "iPhone 15 Pro"


def test_render_to_sql_top_k_sales():
    t = match_template("最近三个月销量最高的 5 款手机")
    sql, params = render_to_sql(t, {"k": 5, "time_range_start": "2026-03-12", "time_range_end": "2026-06-12", "category": "手机"})
    assert "ORDER BY" in sql.upper()
    assert "LIMIT" in sql.upper()
    assert params.get("k") == 5


def test_golden_dataset_size():
    """评测题 ≥ 300。"""
    ds = list(golden_dataset())
    assert len(ds) >= 300
    # 每题必有 question + expected_sql + category
    for item in ds[:5]:
        assert "question" in item
        assert "expected_sql" in item
        assert "category" in item


def test_match_template_brand_compare():
    t = match_template("小米和华为 销量对比")
    assert t is not None
    assert t.intent_code == "retail_brand_compare"


def test_match_template_price_range():
    t = match_template("联想 笔记本 价格 5000 到 8000")
    assert t is not None
    assert t.intent_code == "retail_price_range"


def test_match_template_low_stock():
    t = match_template("哪些商品库存少于 10")
    assert t is not None
    assert t.intent_code == "retail_low_stock"


def test_golden_dataset_executable():
    """评测题的 expected_sql 至少语法合法(sqlglot.parse 不抛错)。"""
    import sqlglot
    ds = list(golden_dataset())
    for item in ds:
        try:
            sqlglot.parse_one(item["expected_sql"], dialect="postgres")
        except Exception as e:
            raise AssertionError(f"invalid SQL for {item['question']}: {item['expected_sql']}\n{e}")


def test_golden_dataset_diversity():
    """每个 category 占比 ≤ 35%。"""
    from collections import Counter
    ds = list(golden_dataset())
    counts = Counter(item["category"] for item in ds)
    total = len(ds)
    for cat, cnt in counts.items():
        assert cnt / total <= 0.35, f"category '{cat}' = {cnt}/{total} > 35%"
