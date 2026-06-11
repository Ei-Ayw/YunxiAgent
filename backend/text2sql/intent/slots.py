"""
P9: SlotExtractor — 从 question + matched_entities 提槽位。

支持:
  - product_id / warehouse_id / brand_id / category_id
  - time_range:(start_date, end_date) tuple
  - top_k / metric_code / aggregation / sort_order

时间范围解析:
  - "上周" / "上个月" / "近 7 天" / "近 30 天" / "今天" / "昨天"
  - "2024-01-01 至 2024-01-31" / "2024-01-01 到 2024-01-31"
  - 解析失败 → None

Py3.9 兼容:全 Optional[X],无 PEP 604。
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logger import logger
from backend.text2sql.retrieval.context import MatchedEntity, QueryContext


# ============== 数据模型 ==============


class ExtractedSlots(BaseModel):
    """
    槽位提取结果 — 全部字段可空,但类型严。

    Pydantic v2:extra="forbid" + protected_namespaces=()
    """

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    product_id: Optional[int] = None
    product_name: Optional[str] = None
    warehouse_id: Optional[int] = None
    warehouse_name: Optional[str] = None
    brand_id: Optional[int] = None
    brand_name: Optional[str] = None
    category_id: Optional[int] = None
    category_name: Optional[str] = None

    # 时间范围 — 字符串而非 date,免去序列化问题
    time_range_start: Optional[str] = None  # YYYY-MM-DD
    time_range_end: Optional[str] = None  # YYYY-MM-DD

    top_k: Optional[int] = None  # top N,默认 None
    metric_code: Optional[str] = None  # e.g. "gmv" / "refund_rate"
    aggregation: Optional[str] = None  # e.g. "sum" / "count" / "avg"
    sort_order: Optional[str] = None  # "asc" / "desc"

    # 自由文本备用
    raw_time_phrase: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump(exclude_none=True)

    def is_filled(self, slot_name: str) -> bool:
        v = getattr(self, slot_name, None)
        return v is not None and v != ""


# ============== 提取器 ==============


# 数字提取(出现在 "商品 123" / "id: 5" 等场景)
_NUM_RE = re.compile(r"(?<!\d)(\d{1,12})(?!\d)")

# 时间关键词
_TODAY_KW = ["今天", "今日"]
_YESTERDAY_KW = ["昨天", "昨日"]
_LAST_7D_KW = ["近 7 天", "近7天", "最近 7 天", "最近7天", "过去 7 天", "过去7天", "7 天内", "7天内", "一周内", "一周"]
_LAST_30D_KW = ["近 30 天", "近30天", "最近 30 天", "最近30天", "过去 30 天", "过去30天", "30 天内", "30天内", "一个月"]
_LAST_WEEK_KW = ["上周", "上个星期", "上一周", "过去一周"]
_LAST_MONTH_KW = ["上个月", "上月", "上一个月", "过去一个月"]
_DATE_RANGE_RE = re.compile(
    r"(\d{4}[-/年]\d{1,2}[-/月]\d{1,2})\s*(?:至|到|—|–|-)\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2})"
)


def _today() -> date:
    return date.today()


def _parse_date(s: str) -> Optional[date]:
    s = s.strip().replace("年", "-").replace("月", "-").replace("日", "")
    s = s.replace("/", "-")
    parts = s.split("-")
    if len(parts) != 3:
        return None
    try:
        y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
        return date(y, m, d)
    except (ValueError, TypeError):
        return None


def _fmt(d: Optional[date]) -> Optional[str]:
    return d.isoformat() if d else None


class SlotExtractor:
    """
    槽位提取 — 无状态可 new。

    依赖:
      - question 文本
      - query_context.matched_entities(P8 产出)
    """

    def __init__(self, now: Optional[date] = None) -> None:
        # now 可注入,方便测试
        self._now = now

    async def extract(self, question: str, query_context: QueryContext) -> ExtractedSlots:
        """
        主入口。

        Returns:
            ExtractedSlots(全字段可空)
        """
        q = (question or query_context.original_question or "").strip()
        slots = ExtractedSlots()

        if not q:
            return slots

        # 1. 从 matched_entities 提
        for ent in query_context.matched_entities:
            self._fill_from_entity(slots, ent)

        # 2. 从文本数字提 product_id / warehouse_id 等
        self._fill_from_text_numbers(slots, q)

        # 3. 时间范围
        tr_start, tr_end, raw = self._parse_time_range(q)
        slots.time_range_start = tr_start
        slots.time_range_end = tr_end
        slots.raw_time_phrase = raw

        # 4. top_k
        slots.top_k = self._parse_top_k(q)

        # 5. sort_order
        slots.sort_order = self._parse_sort_order(q)

        # 6. metric_code / aggregation
        slots.metric_code = self._parse_metric(q)
        slots.aggregation = self._parse_aggregation(q)

        return slots

    # ==================================================================
    # 子方法
    # ==================================================================

    @staticmethod
    def _fill_from_entity(slots: ExtractedSlots, ent: MatchedEntity) -> None:
        et = (ent.entity_type or "").lower()
        raw = ent.raw_text or ""
        cid = ent.canonical_value or ""
        eid = ent.entity_id

        if et in ("product", "product_id"):
            slots.product_name = slots.product_name or raw
            if slots.product_id is None and eid is not None:
                slots.product_id = int(eid)
            elif slots.product_id is None and cid.isdigit():
                slots.product_id = int(cid)
        elif et in ("warehouse", "warehouse_id"):
            slots.warehouse_name = slots.warehouse_name or raw
            if slots.warehouse_id is None and eid is not None:
                slots.warehouse_id = int(eid)
            elif slots.warehouse_id is None and cid.isdigit():
                slots.warehouse_id = int(cid)
        elif et in ("brand", "brand_id"):
            slots.brand_name = slots.brand_name or raw
            if slots.brand_id is None and eid is not None:
                slots.brand_id = int(eid)
            elif slots.brand_id is None and cid.isdigit():
                slots.brand_id = int(cid)
        elif et in ("category", "category_id"):
            slots.category_name = slots.category_name or raw
            if slots.category_id is None and eid is not None:
                slots.category_id = int(eid)
            elif slots.category_id is None and cid.isdigit():
                slots.category_id = int(cid)

    @staticmethod
    def _fill_from_text_numbers(slots: ExtractedSlots, q: str) -> None:
        """从文本中提数字(不覆盖 matched_entities 已填的)。"""
        # 简单策略:第一个数字 → product_id(若未填)
        nums = _NUM_RE.findall(q)
        if not nums:
            return
        if slots.product_id is None and "商品" in q:
            try:
                slots.product_id = int(nums[0])
            except ValueError:
                pass
        if slots.warehouse_id is None and ("仓库" in q or "库" in q):
            try:
                slots.warehouse_id = int(nums[0])
            except ValueError:
                pass

    def _parse_time_range(
        self, q: str
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """
        解析时间范围 → (start, end, raw_phrase)。
        """
        today = self._now or _today()
        q_low = q.lower()

        # 1. 显式日期范围
        m = _DATE_RANGE_RE.search(q)
        if m:
            d1 = _parse_date(m.group(1))
            d2 = _parse_date(m.group(2))
            if d1 and d2:
                return _fmt(d1), _fmt(d2), m.group(0)

        # 2. 关键词
        if any(kw in q for kw in _TODAY_KW):
            return _fmt(today), _fmt(today), "今天"
        if any(kw in q for kw in _YESTERDAY_KW):
            y = today - timedelta(days=1)
            return _fmt(y), _fmt(y), "昨天"
        if any(kw in q for kw in _LAST_7D_KW):
            start = today - timedelta(days=7)
            return _fmt(start), _fmt(today), "近 7 天"
        if any(kw in q for kw in _LAST_30D_KW):
            start = today - timedelta(days=30)
            return _fmt(start), _fmt(today), "近 30 天"
        if any(kw in q for kw in _LAST_WEEK_KW):
            # 上周 = 上周一到上周日
            this_monday = today - timedelta(days=today.weekday())
            last_monday = this_monday - timedelta(days=7)
            last_sunday = this_monday - timedelta(days=1)
            return _fmt(last_monday), _fmt(last_sunday), "上周"
        if any(kw in q for kw in _LAST_MONTH_KW):
            # 上个月
            first_this_month = today.replace(day=1)
            last_month_last = first_this_month - timedelta(days=1)
            last_month_first = last_month_last.replace(day=1)
            return _fmt(last_month_first), _fmt(last_month_last), "上个月"

        return None, None, None

    @staticmethod
    def _parse_top_k(q: str) -> Optional[int]:
        m = re.search(r"[tT]op\s*(\d{1,3})", q)
        if m:
            try:
                v = int(m.group(1))
                return v if 1 <= v <= 1000 else None
            except ValueError:
                return None
        m = re.search(r"前\s*(\d{1,3})\s*[名个款条]", q)
        if m:
            try:
                v = int(m.group(1))
                return v if 1 <= v <= 1000 else None
            except ValueError:
                return None
        return None

    @staticmethod
    def _parse_sort_order(q: str) -> Optional[str]:
        if "升序" in q or "从低到高" in q or "从小到大" in q:
            return "asc"
        if "降序" in q or "从高到低" in q or "从大到小" in q or "最" in q:
            return "desc"
        return None

    @staticmethod
    def _parse_metric(q: str) -> Optional[str]:
        mapping = {
            "gmv": ["gmv", "GMV", "成交额", "销售额"],
            "refund_rate": ["退款率"],
            "aov": ["客单价", "aov"],
            "rating": ["评分", "均分", "平均分"],
        }
        for code, kws in mapping.items():
            for kw in kws:
                if kw in q:
                    return code
        return None

    @staticmethod
    def _parse_aggregation(q: str) -> Optional[str]:
        if "总数" in q or "有多少" in q or "几个" in q or "多少个" in q:
            return "count"
        if "平均" in q or "均值" in q:
            return "avg"
        if "总和" in q or "总额" in q or "一共" in q:
            return "sum"
        if "最大" in q or "最高" in q:
            return "max"
        if "最小" in q or "最低" in q:
            return "min"
        return None
