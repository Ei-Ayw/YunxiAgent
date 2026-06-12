from __future__ import annotations
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.domains.retail.presets import (
    routing_text,
    linking_text,
    generating_text,
    low_confidence_text,
    refuse_text,
    timeout_text,
    answer_text,
    format_top_k_answer,
)


def test_routing_text():
    t = routing_text()
    assert "理解" in t or "正在" in t


def test_linking_text():
    assert "匹配" in linking_text() or "商品" in linking_text()


def test_generating_text():
    assert "生成" in generating_text() or "查询" in generating_text()


def test_low_confidence_text():
    t = low_confidence_text("iPhone 15 Pro 销量")
    assert "是想" in t or "?" in t or "？" in t
    assert "iPhone 15 Pro 销量" in t


def test_refuse_text():
    t = refuse_text()
    assert "抱歉" in t or "无法" in t or "不能" in t


def test_timeout_text():
    t = timeout_text()
    assert "超时" in t or "缩小" in t


def test_format_top_k_answer():
    rows = [
        {"product_name": "iPhone 15 Pro", "sold_qty": 12389},
        {"product_name": "华为 Mate 60 Pro", "sold_qty": 9872},
    ]
    t = format_top_k_answer(rows, metric="销量", k=2, time_note="最近三个月")
    assert "iPhone 15 Pro" in t
    assert "12,389" in t or "12389" in t
    assert "最近三个月" in t
    assert "1." in t and "2." in t
    # 口径标注
    assert "已支付" in t or "口径" in t


def test_answer_text():
    t = answer_text("iPhone 15 Pro 当前售价 ¥8999")
    assert "iPhone 15 Pro" in t
