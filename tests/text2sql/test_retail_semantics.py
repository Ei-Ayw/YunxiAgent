from __future__ import annotations
from datetime import date, timedelta
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.domains.retail.semantics import (
    resolve_time_range,
    resolve_sales_metric,
    resolve_revenue_metric,
    resolve_inventory_metric,
    resolve_avg_order_value,
    MetricDef,
    TimeRange,
)


def test_resolve_time_range_last_3_months():
    """最近三个月 = 锚点往前 90 天(rolling,review #5 修复后随 today 滚动)。"""
    tr = resolve_time_range("最近三个月")
    assert isinstance(tr, TimeRange)
    assert tr.end == date.today()  # review #5: end 跟随 today()
    assert tr.start == date.today() - timedelta(days=90)
    assert tr.definition_note  # 非空


def test_resolve_time_range_last_month():
    """上月=自然月,review #5 后随 today() 滚动。"""
    tr = resolve_time_range("上月")
    today = date.today()
    first_this_month = today.replace(day=1)
    end_prev_month = first_this_month - timedelta(days=1)
    start_prev_month = end_prev_month.replace(day=1)
    assert tr.start == start_prev_month
    assert tr.end == end_prev_month


def test_resolve_time_range_this_quarter():
    """本季度=自然季度,review #5 后 end 跟随 today() 滚动。"""
    tr = resolve_time_range("本季度")
    today = date.today()
    q_start_month = ((today.month - 1) // 3) * 3 + 1
    assert tr.start == date(today.year, q_start_month, 1)
    assert tr.end == today


def test_resolve_time_range_30_days_rolling():
    tr = resolve_time_range("最近30天")
    assert tr.start == date.today() - timedelta(days=30)
    assert tr.end == date.today()
    assert "30 天" in tr.definition_note


def test_resolve_time_range_unknown_returns_none():
    assert resolve_time_range("很久以前") is None
    assert resolve_time_range("") is None


def test_resolve_sales_metric_default_caliber():
    """销量默认口径:已支付+已发货+已完成,不含退款/取消。"""
    m = resolve_sales_metric()
    assert isinstance(m, MetricDef)
    assert "order_item" in m.sql_expression.lower() or "oi" in m.sql_expression
    assert "已支付" in m.definition_note or "PAID" in m.definition_note
    # required_filters 必须包含状态过滤
    assert any("PAID" in f or "SHIPPED" in f or "COMPLETED" in f for f in m.required_filters)


def test_resolve_sales_metric_with_time_range():
    """销量 + 时间范围 → required_filters 含时间字段。"""
    tr = resolve_time_range("最近三个月")
    m = resolve_sales_metric(time_range=tr)
    assert any("2026" in f or "paid_at" in f.lower() for f in m.required_filters)


def test_resolve_revenue_metric():
    """销售额 = SUM(qty * unit_price),口径同销量。"""
    m = resolve_revenue_metric()
    assert m.name == "revenue"
    assert "unit_price" in m.sql_expression
    assert any("PAID" in f for f in m.required_filters)


def test_resolve_inventory_metric():
    """库存 = inventory.available_quantity(已在可售量里扣减预占)。"""
    m = resolve_inventory_metric()
    assert "inventory" in m.table.lower()
    assert "available_quantity" in m.sql_expression


def test_resolve_avg_order_value():
    """客单价 = AVG(orders.total),按 customer_id 分组。"""
    m = resolve_avg_order_value()
    assert m.name == "avg_order_value"
    assert "AVG" in m.sql_expression.upper()
    assert "orders" in m.table.lower()
    assert "customer" in m.definition_note
