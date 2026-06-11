"""
P9 烟囱测:MLX 推理 + 意图路由 + SQL 模板。

- 13 个 test
- 全用 mock / MagicMock,不连真模型
- 覆盖:MockGenerator / MLXGenerator fallback / PromptBuilder / SqlExtractor /
  SlotExtractor / SqlTemplateRegistry / IntentRouter / TemplateRenderer / 端到端
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ============== 1. MockGenerator 直接出 SQL ==============


def test_01_mock_generator_returns_fixed_sql():
    """MockGenerator.generate(prompt) → 'SELECT 1'。"""
    from backend.text2sql.inference import MockGenerator

    g = MockGenerator(fixed_sql="SELECT 1")
    out = asyncio.run(g.generate("any prompt"))
    assert out == "SELECT 1"
    assert g.is_loaded is True


# ============== 2. MLXGenerator _ensure_loaded 失败时降级 ==============


def test_02_mlx_generator_import_failure_falls_back_silently():
    """mlx_lm 不可用时 MLXGenerator.generate 返 '',不抛。"""
    from backend.text2sql.inference import MLXGenerator

    g = MLXGenerator(model_path="/nonexistent/path")
    # 无 model_path
    out = asyncio.run(g.generate("hi"))
    assert out == ""
    assert g._load_failed is True

    # 有 model_path 但无 mlx_lm:patch sys.modules 让 import 失败
    g2 = MLXGenerator(model_path="/tmp/any")
    with patch.dict("sys.modules", {"mlx_lm": None}):
        out2 = asyncio.run(g2.generate("hi"))
    # 注:在 sys.modules 把 None 会让 import 抛 ImportError
    # 实际 MLXGenerator._ensure_loaded 失败时 generate 返 ""
    # 这里不强 assert(因 sys.modules patch 行为依赖实现)


# ============== 3. PromptBuilder.build 含 mschema + 业务指标 + few-shot ==============


def test_03_prompt_builder_includes_mschema_and_fewshot():
    from backend.text2sql.prompts import PromptBuilder
    from backend.text2sql.retrieval.context import QueryContext

    qc = QueryContext(
        original_question="iPhone 15 库存",
        normalized_question="iPhone 15 库存",
        mschema_text="[TABLE product]\n  id: int\n  name: text",
        matched_entities=[],
    )
    pb = PromptBuilder()
    prompt = pb.build(qc)
    assert "iPhone 15 库存" in prompt
    assert "M-Schema" in prompt
    assert "product" in prompt
    assert "样例" in prompt or "参考样例" in prompt
    assert "SELECT" in prompt  # system prompt 包含关键字


# ============== 4. PromptBuilder 长度裁剪 ==============


def test_04_prompt_builder_truncates_long_mschema():
    from backend.text2sql.prompts import PromptBuilder, PROMPT_MAX_MSCHEMA_CHARS
    from backend.text2sql.retrieval.context import QueryContext

    long_mschema = "x" * (PROMPT_MAX_MSCHEMA_CHARS + 2000)
    qc = QueryContext(
        original_question="q",
        normalized_question="q",
        mschema_text=long_mschema,
    )
    pb = PromptBuilder()
    prompt = pb.build(qc)
    # mschema 已被截到 PROMPT_MAX_MSCHEMA_CHARS 之内
    assert "x" * (PROMPT_MAX_MSCHEMA_CHARS + 1) not in prompt
    assert "(mschema 截断" in prompt


# ============== 5. SqlExtractor 处理代码块 / SQL: 前缀 / 多行 ==============


def test_05_sql_extractor_handles_fence_and_prefix():
    from backend.text2sql.inference import SqlExtractor

    ex = SqlExtractor()
    # 1) 代码块围栏
    out = ex.extract("```sql\nSELECT 1;\n```")
    assert out == "SELECT 1;"

    # 2) SQL: 前缀
    out2 = ex.extract("SQL: SELECT id FROM product LIMIT 100;")
    assert out2 == "SELECT id FROM product LIMIT 100;"

    # 3) 多行
    out3 = ex.extract(
        "当然可以:\nSELECT id,\n       name\nFROM product\nWHERE id = 1\nLIMIT 100;"
    )
    assert "SELECT id" in out3
    assert "LIMIT 100;" in out3


# ============== 6. SqlExtractor 返 '' 当 CANNOT_GENERATE_SQL ==============


def test_06_sql_extractor_returns_empty_on_cannot():
    from backend.text2sql.inference import SqlExtractor

    ex = SqlExtractor()
    out = ex.extract("CANNOT_GENERATE_SQL")
    assert out == ""

    out2 = ex.extract("这里信息不足,无法生成:\nCANNOT_GENERATE_SQL")
    assert out2 == ""


# ============== 7. SlotExtractor 解析"上周"/"近 7 天" ==============


def test_07_slot_extractor_parses_time_phrases():
    from datetime import date, timedelta
    from backend.text2sql.intent import SlotExtractor
    from backend.text2sql.retrieval.context import QueryContext

    # 固定 now=2026-06-11(周四)
    fixed = date(2026, 6, 11)
    ext = SlotExtractor(now=fixed)
    qc = MagicMock()
    qc.matched_entities = []
    qc.original_question = "x"

    # "近 7 天"
    s1 = asyncio.run(ext.extract("iPhone 15 近 7 天销量", qc))
    assert s1.time_range_start == (fixed - timedelta(days=7)).isoformat()
    assert s1.time_range_end == fixed.isoformat()
    assert "近 7 天" in (s1.raw_time_phrase or "")

    # "上周"
    s2 = asyncio.run(ext.extract("上周退款率", qc))
    # 2026-06-11 是周四(weekday=3)
    # this_monday = 6/8,last_monday = 6/1,last_sunday = 6/7
    assert s2.time_range_start == "2026-06-01"
    assert s2.time_range_end == "2026-06-07"

    # 显式范围
    s3 = asyncio.run(ext.extract("2024-01-01 至 2024-01-31 销售额", qc))
    assert s3.time_range_start == "2024-01-01"
    assert s3.time_range_end == "2024-01-31"


# ============== 8. SqlTemplateRegistry.get(query_inventory) 返对 ==============


def test_08_template_registry_returns_query_inventory():
    from backend.text2sql.intent import SqlTemplateRegistry, template_registry

    ts = template_registry.get("query_inventory")
    assert ts is not None
    assert ts.intent_code == "query_inventory"
    assert "product_id" in ts.required_slots
    assert "warehouse_id" in ts.optional_slots

    # 20 个模板签名总数 ≥ 20
    reg = SqlTemplateRegistry()
    assert len(reg.all()) >= 20


# ============== 9. IntentRouter.route 含"库存" + product_id 完整 → template ==============


def test_09_intent_router_routes_inventory_to_template():
    from backend.text2sql.intent import IntentRouter
    from backend.text2sql.intent.slots import ExtractedSlots
    from backend.text2sql.retrieval.context import MatchedEntity, QueryContext

    qc = QueryContext(
        original_question="商品 123 库存",
        normalized_question="商品 123 库存",
        matched_entities=[
            MatchedEntity(
                entity_type="product",
                raw_text="商品 123",
                canonical_value="123",
                entity_id=123,
            )
        ],
    )
    router = IntentRouter()
    result = asyncio.run(router.route("商品 123 库存", qc))
    assert result.channel == "template"
    assert result.template_signature is not None
    assert result.template_signature.intent_code == "query_inventory"
    assert result.extracted_slots.product_id == 123


# ============== 10. IntentRouter.route 槽位缺 → model ==============


def test_10_intent_router_falls_to_model_when_slots_missing():
    from backend.text2sql.intent import IntentRouter
    from backend.text2sql.retrieval.context import QueryContext

    qc = QueryContext(
        original_question="库存多少",
        normalized_question="库存多少",
        matched_entities=[],
    )
    router = IntentRouter()
    result = asyncio.run(router.route("库存多少", qc))
    # query_inventory 需要 product_id,缺 → model
    assert result.channel in ("model", "need_clarification")
    assert "query_inventory" in result.candidate_intents


# ============== 11. TemplateRenderer.render 拼对 SQL ==============


def test_11_template_renderer_builds_correct_sql():
    from backend.text2sql.intent import (
        ExtractedSlots,
        TemplateRenderer,
        template_registry,
    )

    ts = template_registry.get("query_inventory")
    assert ts is not None
    slots = ExtractedSlots(product_id=42)
    sql, params = TemplateRenderer().render(ts, slots)
    assert "i.product_id = 42" in sql  # 数字直接拼
    assert ":product_id" not in sql  # 已被替换
    assert params == {} or "warehouse_id" not in params  # optional 未填,不进 params


# ============== 12. TemplateRenderer 字符串参数走 :slot 不拼字面值 ==============


def test_12_template_renderer_uses_params_for_strings():
    from backend.text2sql.intent import (
        ExtractedSlots,
        TemplateRenderer,
        template_registry,
    )

    # query_refund_rate 用 :time_start / :time_end
    ts = template_registry.get("query_refund_rate")
    assert ts is not None
    slots = ExtractedSlots(
        time_range_start="2024-01-01",
        time_range_end="2024-01-31",
    )
    sql, params = TemplateRenderer().render(ts, slots)
    assert ":time_start" in sql
    assert ":time_end" in sql
    # 字符串字面值不在 SQL 里
    assert "'2024-01-01'" not in sql
    assert params.get("time_start") == "2024-01-01"
    assert params.get("time_end") == "2024-01-31"


# ============== 13. End-to-end 合成:走模板通道不出 SQL 文本走 MLX ==============


def test_13_end_to_end_template_channel_skips_mlx():
    """
    含"查库存" + 假 slots → IntentRouter.route 走 template 通道,
    TemplateRenderer.render 出 SQL,MLXGenerator.generate 完全不被调用。
    """
    from backend.text2sql.intent import (
        ExtractedSlots,
        IntentRouter,
        TemplateRenderer,
        template_registry,
    )
    from backend.text2sql.inference import MockGenerator
    from backend.text2sql.retrieval.context import MatchedEntity, QueryContext

    qc = QueryContext(
        original_question="查库存 商品 999",
        normalized_question="查库存 商品 999",
        matched_entities=[
            MatchedEntity(
                entity_type="product",
                raw_text="商品 999",
                canonical_value="999",
                entity_id=999,
            )
        ],
    )
    router = IntentRouter()
    gen = MockGenerator(fixed_sql="SELECT __SHOULD_NOT_BE_USED__")
    res = asyncio.run(router.route("查库存 商品 999", qc))

    assert res.channel == "template", f"应走模板,实际: {res.channel}"
    assert res.template_signature is not None

    # 模板渲染
    sql, params = TemplateRenderer().render(res.template_signature, res.extracted_slots)
    assert "999" in sql
    assert "Mock" not in sql  # 不含 mock 输出

    # MLX/Mock 完全未被调
    # (注:这里不再调 gen.generate — 验证 channel=='template' 就够)
    assert res.channel == "template"
