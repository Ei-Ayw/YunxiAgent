"""
P9: IntentRouter — 把 question 路由到 template 通道或 model 通道。

策略:
  1. 提取 slots(SlotExtractor)
  2. 关键词启发式分类 → 候选 intent_code
  3. 候选在 registry 里 + required_slots 全部填了 → 走 template
  4. 否则 → 走 model(若该 intent.fallback_to_model=True)
  5. 都没命中 → 走 model(默认)

设计取舍:
  - 启发式分类要保守,宁可走 model(模型更灵活)也不要误分到 template
  - 模板命中后 P10 直接拿 SQL 跳到安全检查,不再调模型 → P95 ≤ 500ms
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logger import logger
from backend.text2sql.intent.slots import ExtractedSlots, SlotExtractor
from backend.text2sql.intent.templates import (
    SqlTemplateRegistry,
    TemplateSignature,
    template_registry,
)
from backend.text2sql.retrieval.context import QueryContext


# ============== RoutingResult ==============


# 闲聊/问候语关键词 — 不走 SQL 路径
CHAT_KEYWORDS = [
    "你好", "您好", "hello", "hi", "嗨", "在吗", "在不",
    "早上好", "下午好", "晚上好", "你好呀", "您好呀",
    "嗨喽", "哈喽", "hi~", "在", "有人吗", "在么",
]

CHAT_REPLY = "你好！我是智能数据助手，可以帮你查询商品价格、库存、销量等数据信息。请问有什么可以帮你的吗？"


class RoutingResult(BaseModel):
    """
    路由结果。

    channel:
      - "template":命中模板,template_signature 有值
      - "model":走模型通道
      - "need_clarification":槽位严重不足,无法用 model 生成有意义 SQL
      - "chat":闲聊/问候语,直接返回自然语言回复
    """

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    channel: str  # "template" | "model" | "need_clarification" | "chat"
    template_signature: Optional[TemplateSignature] = None
    extracted_slots: ExtractedSlots = Field(default_factory=ExtractedSlots)
    reason: str = ""
    candidate_intents: List[str] = Field(default_factory=list)
    chat_reply: str = ""


# ============== 关键词 → intent 映射 ==============

# 注意:顺序敏感 — 越具体越靠前
KEYWORD_INTENT_MAP: List[Tuple[str, List[str]]] = [
    ("query_inventory", ["库存", "还有多少", "现货", "余货"]),
    ("query_inventory_low", ["低库存", "库存不足", "缺货商品列表"]),
    ("query_out_of_stock_count", ["缺货多少", "断货", "无货商品"]),
    ("query_price", ["价格", "多少钱", "售价", "定价"]),
    ("query_attribute", ["属性", "规格", "参数"]),
    ("query_category_count", ["多少个品类", "品类数量", "分类数量"]),
    ("query_brand_count", ["多少个品牌", "品牌数量"]),
    ("query_top_seller", ["热销", "卖得最好", "销量第一", "top 卖", "top卖", "畅销"]),
    ("query_bottom_seller", ["滞销", "卖得最差", "销量最低", "卖不动"]),
    ("query_sales_30d", ["30 天销量", "30天销量", "近一个月销量", "月销量", "30 天 GMV", "30天销售额"]),
    ("query_sales_7d", ["7 天销量", "7天销量", "近一周销量", "周销量", "7 天 GMV", "近一周 GMV"]),
    ("query_refund_count", ["退款多少", "退款数量", "退了几单"]),
    ("query_refund_rate", ["退款率"]),
    ("query_order_count", ["订单数", "下了多少单", "成交多少单", "订单总量"]),
    ("query_average_order_value", ["客单价", "平均订单金额", "aov"]),
    ("query_rating", ["评分", "几星", "平均分", "好评率"]),
    ("query_review_count", ["评价数", "评论数", "多少条评价", "多少条评论"]),
    ("query_low_stock_products", ["库存告警", "补货"]),
    ("query_recent_orders", ["最近订单", "近期订单", "我的订单"]),
]


# ============== Router ==============


class IntentRouter:
    """
    意图路由器。

    依赖:
      - SlotExtractor:提槽位
      - SqlTemplateRegistry:模板查找
    """

    def __init__(
        self,
        slot_extractor: Optional[SlotExtractor] = None,
        registry: Optional[SqlTemplateRegistry] = None,
    ) -> None:
        self.slot_extractor = slot_extractor or SlotExtractor()
        self.registry = registry or template_registry

    async def route(
        self, question: str, query_context: QueryContext
    ) -> RoutingResult:
        """
        主入口。

        Returns:
            RoutingResult,channel ∈ {template, model, need_clarification, chat}
        """
        # 0. 闲聊/问候语检测 — 优先判断，避免走 SQL 路径
        q_clean = question.strip().lower()
        for kw in CHAT_KEYWORDS:
            if q_clean == kw or q_clean.startswith(kw):
                return RoutingResult(
                    channel="chat",
                    chat_reply=CHAT_REPLY,
                    reason="chat_greeting",
                    candidate_intents=[],
                )

        # 1. 提槽位
        slots = await self.slot_extractor.extract(question, query_context)

        # 2. 关键词分类
        candidates = self._classify(question)
        if not candidates:
            # 兜底走 model
            return RoutingResult(
                channel="model",
                extracted_slots=slots,
                reason="no_keyword_match",
                candidate_intents=[],
            )

        # 3. 验证每个候选(required_slots 是否全填)
        for intent_code in candidates:
            ts = self.registry.get(intent_code)
            if ts is None:
                continue
            if not self._slots_satisfied(ts, slots):
                # 缺槽位 — 试下一个候选
                continue
            # 命中
            return RoutingResult(
                channel="template",
                template_signature=ts,
                extracted_slots=slots,
                reason=f"matched:{intent_code}",
                candidate_intents=candidates,
            )

        # 4. 都没命中
        primary = candidates[0]
        ts = self.registry.get(primary)
        if ts is None or ts.fallback_to_model:
            return RoutingResult(
                channel="model",
                extracted_slots=slots,
                reason=f"slots_incomplete_for:{primary}",
                candidate_intents=candidates,
            )
        # 不降级 — 报 need_clarification
        return RoutingResult(
            channel="need_clarification",
            extracted_slots=slots,
            reason=f"need_clarification_for:{primary}",
            candidate_intents=candidates,
        )

    # ==================================================================
    # 内部
    # ==================================================================

    @staticmethod
    def _classify(question: str) -> List[str]:
        """
        关键词分类 — 保守策略,按匹配长度+优先级排序。

        Returns:候选 intent_code 列表(去重)
        """
        if not question:
            return []
        q = question.strip()
        q_low = q.lower()
        hits: List[Tuple[int, str]] = []  # (优先级, intent)
        for idx, (code, kws) in enumerate(KEYWORD_INTENT_MAP):
            for kw in kws:
                if kw in q or kw.lower() in q_low:
                    # 优先级:idx 越小越靠前(在 KEYWORD_INTENT_MAP 里更靠前)
                    hits.append((idx, code))
                    break  # 同一个 intent 多个 kw 也只算一次
        # 按 idx 升序(更具体的优先)
        hits.sort(key=lambda x: x[0])
        seen = set()
        out: List[str] = []
        for _, code in hits:
            if code in seen:
                continue
            seen.add(code)
            out.append(code)
        return out

    @staticmethod
    def _slots_satisfied(ts: TemplateSignature, slots: ExtractedSlots) -> bool:
        """
        检查模板的 required_slots 全部在 slots 里填了。
        """
        for r in ts.required_slots:
            if not slots.is_filled(r):
                return False
        return True
