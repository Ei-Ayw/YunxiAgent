"""零售域业务语义:销量/销售额/库存/客单价/时间范围 + 口径标注。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import List, Optional, Tuple

from backend.text2sql.domains.retail.config import TIME_ANCHOR, retail_config
from backend.text2sql.domains.retail.vocab import OrderStatus


# ============== 数据类 ==============
@dataclass(frozen=True)
class TimeRange:
    """时间范围(闭区间)。"""
    start: date
    end: date
    definition_note: str = ""

    def as_tuple(self) -> Tuple[date, date]:
        return (self.start, self.end)


@dataclass(frozen=True)
class MetricDef:
    """业务指标定义:SQL 表达式 + 必要过滤 + 口径标注。"""
    name: str
    sql_expression: str              # 例: "SUM(oi.quantity)"
    table: str                       # 主表(产品侧)
    required_filters: List[str] = field(default_factory=list)
    definition_note: str = ""        # 例: "销量=已支付+已发货+已完成订单的 order_item.quantity 之和"


# ============== 时间范围解析 ==============
def resolve_time_range(expr: str) -> Optional[TimeRange]:
    """中文时间表达 → TimeRange(锚定 2026-06-12)。失败 → None。"""
    if not expr:
        return None
    e = expr.strip()
    anchor = TIME_ANCHOR

    # 自然月 / 季度 — review #5:基于 today() 计算,不再硬编码 2026 年
    if e in ("最近三个月", "近三个月", "近 3 个月"):
        return TimeRange(
            start=anchor - timedelta(days=90), end=anchor,
            definition_note="最近三个月=从锚点往前 90 天(滚动 90 天),非自然月",
        )
    if e in ("最近一个月", "近一个月", "近 1 个月"):
        return TimeRange(
            start=anchor - timedelta(days=30), end=anchor,
            definition_note="最近一个月=滚动 30 天",
        )
    if e == "上月":
        first_this_month = anchor.replace(day=1)
        end_prev_month = first_this_month - timedelta(days=1)
        start_prev_month = end_prev_month.replace(day=1)
        return TimeRange(
            start=start_prev_month, end=end_prev_month,
            definition_note="上月=自然月(锚点上月)",
        )
    if e in ("本月", "这个月"):
        return TimeRange(
            start=anchor.replace(day=1), end=anchor,
            definition_note="本月=自然月,截至锚点",
        )
    if e in ("本季度", "这个季度"):
        q_start_month = ((anchor.month - 1) // 3) * 3 + 1
        return TimeRange(
            start=date(anchor.year, q_start_month, 1), end=anchor,
            definition_note=f"本季度=自然季度(从 {q_start_month} 月 1 日到锚点)",
        )
    if e in ("上季度", "上个季度"):
        import calendar
        q_start_month = ((anchor.month - 1) // 3) * 3 + 1
        prev_q_start_month = q_start_month - 3
        prev_q_end_month = q_start_month - 1
        if prev_q_start_month < 1:
            return TimeRange(
                start=date(anchor.year - 1, 10, 1),
                end=date(anchor.year - 1, 12, 31),
                definition_note="上季度=上一年 Q4(锚点跨年)",
            )
        _, last_day = calendar.monthrange(anchor.year, prev_q_end_month)
        return TimeRange(
            start=date(anchor.year, prev_q_start_month, 1),
            end=date(anchor.year, prev_q_end_month, last_day),
            definition_note="上季度=自然季度(锚点上一季度)",
        )
    if e in ("最近7天", "近 7 天", "近一周"):
        return TimeRange(
            start=anchor - timedelta(days=7), end=anchor,
            definition_note="最近 7 天=滚动 7 天",
        )
    if e in ("最近30天", "近 30 天"):
        return TimeRange(
            start=anchor - timedelta(days=30), end=anchor,
            definition_note="最近 30 天=滚动 30 天",
        )
    if e in ("最近一年", "近一年"):
        return TimeRange(
            start=anchor - timedelta(days=365), end=anchor,
            definition_note="最近一年=滚动 365 天",
        )
    # 绝对日期:YYYY-MM-DD 至 YYYY-MM-DD
    m = re.match(r"(\d{4}-\d{2}-\d{2})\s*[至到\-]\s*(\d{4}-\d{2}-\d{2})", e)
    if m:
        try:
            return TimeRange(start=date.fromisoformat(m.group(1)), end=date.fromisoformat(m.group(2)),
                             definition_note="绝对日期范围")
        except ValueError:
            return None
    return None


# ============== 指标解析 ==============
def _build_paid_status_filter() -> str:
    return f"o.order_status IN ('PAID', 'SHIPPED', 'COMPLETED')"


def _build_time_filter(tr: Optional[TimeRange], time_col: str = "o.paid_at") -> str:
    if tr is None:
        return ""
    return f"{time_col} BETWEEN '{tr.start.isoformat()}' AND '{tr.end.isoformat()}'"


def resolve_sales_metric(time_range: Optional[TimeRange] = None) -> MetricDef:
    """
    销量 = SUM(oi.quantity), 过滤已支付+已发货+已完成, 不含退款/取消。
    """
    cfg = retail_config
    filters = [_build_paid_status_filter()]
    note = "销量=已支付+已发货+已完成订单的 order_item.quantity 之和,不含退款/CANCELLED"
    if time_range:
        tf = _build_time_filter(time_range)
        if tf:
            filters.append(tf)
            note += f";时间={time_range.definition_note}"
    return MetricDef(
        name="sales_qty",
        sql_expression="SUM(oi.quantity)",
        table=cfg.order_item_table,
        required_filters=filters,
        definition_note=note,
    )


def resolve_revenue_metric(time_range: Optional[TimeRange] = None) -> MetricDef:
    """
    销售额 = SUM(oi.quantity * oi.unit_price), 口径同销量。
    """
    cfg = retail_config
    filters = [_build_paid_status_filter()]
    note = "销售额=已支付+已发货+已完成订单的 order_item.quantity * unit_price 之和"
    if time_range:
        tf = _build_time_filter(time_range)
        if tf:
            filters.append(tf)
            note += f";时间={time_range.definition_note}"
    return MetricDef(
        name="revenue",
        sql_expression="SUM(oi.quantity * oi.unit_price)",
        table=cfg.order_item_table,
        required_filters=filters,
        definition_note=note,
    )


def resolve_inventory_metric() -> MetricDef:
    """库存 = inventory.available_quantity(已扣预占,不含在途)。"""
    cfg = retail_config
    return MetricDef(
        name="inventory_qty",
        sql_expression="COALESCE(SUM(i.available_quantity), 0)",
        table=cfg.inventory_table,
        required_filters=[],
        definition_note="库存=inventory.available_quantity 之和(已扣减预占,不含在途)",
    )


def resolve_avg_order_value() -> MetricDef:
    """客单价 = AVG(o.total),按 customer_id 分组。"""
    cfg = retail_config
    return MetricDef(
        name="avg_order_value",
        sql_expression="AVG(o.total)",
        table=cfg.order_table,
        required_filters=[_build_paid_status_filter().replace("o.", "")],
        definition_note="客单价=每个 customer 的已支付+已发货+已完成 orders.total 平均值",
    )
