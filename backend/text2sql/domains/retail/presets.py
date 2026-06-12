"""
零售域 SSE 文案 + 拒答模板 + 业务结果格式化。

文案原则:
  - 中文,简洁,带 emoji 是允许的
  - 口径必须显式标注(销量/时间)
  - 拒答/低置信度要友好,不暴露 SQL
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional


# ============== 阶段文案 ==============
def routing_text() -> str:
    return "正在理解您的问题..."


def linking_text() -> str:
    return "正在匹配商品信息..."


def generating_text() -> str:
    return "正在生成查询..."


# ============== 拒答/低置信度 ==============
def low_confidence_text(clarify: str) -> str:
    return f"您是想问 \"{clarify}\" 吗?"


def refuse_text() -> str:
    return "抱歉,我暂时无法回答这个问题,试试换个问法?"


def timeout_text() -> str:
    return "查询超时,请缩小范围后重试(eg: 加时间/品牌/品类过滤)。"


# ============== 业务结果格式化 ==============
_CALIBER_NOTES = {
    "销量": "口径:已支付+已发货+已完成订单,不含退款/CANCELLED",
    "销售额": "口径:已支付+已发货+已完成订单的 order_item.quantity * unit_price 之和",
    "库存": "口径:inventory.available_quantity 之和(已扣预占)",
    "客单价": "口径:每个 customer 的已支付+已发货+已完成 orders.total 平均值",
}


def format_top_k_answer(
    rows: List[Dict[str, Any]],
    metric: str = "销量",
    k: int = 10,
    time_note: str = "",
) -> str:
    """Top-K 类问题格式化: 1. xxx - 12389 台。"""
    if not rows:
        return f"未找到符合条件的{metric}数据。"
    lines = [f"{time_note + ' ' if time_note else ''}{metric}最高的 {min(k, len(rows))} 个:"]
    for i, row in enumerate(rows[:k], 1):
        name = row.get("product_name") or row.get("brand_name") or row.get("customer_name") or f"#{i}"
        if "sold_qty" in row:
            lines.append(f"{i}. {name} - {int(row['sold_qty']):,} 台")
        elif "revenue" in row:
            lines.append(f"{i}. {name} - ¥{float(row['revenue']):,.0f}")
        elif "avg_total" in row:
            lines.append(f"{i}. {name} - ¥{float(row['avg_total']):,.0f}")
        elif "qty" in row:
            lines.append(f"{i}. {name} - {int(row['qty']):,}")
        elif "price" in row:
            lines.append(f"{i}. {name} - ¥{float(row['price']):,.0f}")
        else:
            lines.append(f"{i}. {name}")
    note = _CALIBER_NOTES.get(metric, "")
    if note:
        lines.append(f"({note})")
    return "\n".join(lines)


def answer_text(answer: str) -> str:
    """单值答案/通用回答。"""
    return answer
