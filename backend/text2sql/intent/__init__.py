"""
P9: 意图路由 + SQL 模板 + 槽位提取。

- IntentRouter:question + QueryContext → RoutingResult(template / model)
- SqlTemplateRegistry:从内存 + sql_template 表加载 20+ 模板签名
- SlotExtractor:从 question + matched_entities 提槽位
- TemplateRenderer:TemplateSignature + ExtractedSlots → SQL
"""
from __future__ import annotations

from backend.text2sql.intent.router import (
    IntentRouter,
    RoutingResult,
)
from backend.text2sql.intent.slots import ExtractedSlots, SlotExtractor
from backend.text2sql.intent.templates import (
    TEMPLATE_SIGNATURES,
    SqlTemplateRegistry,
    TemplateSignature,
    template_registry,
)
from backend.text2sql.intent.render import TemplateRenderer, render_template

__all__ = [
    "IntentRouter",
    "RoutingResult",
    "ExtractedSlots",
    "SlotExtractor",
    "TEMPLATE_SIGNATURES",
    "TemplateSignature",
    "SqlTemplateRegistry",
    "template_registry",
    "TemplateRenderer",
    "render_template",
]
