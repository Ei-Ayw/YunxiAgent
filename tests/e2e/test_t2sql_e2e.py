"""
P12 验收 — Text-to-SQL 端到端集成测试。

策略:
  - 不连真 PG / 真 MLX / 真 Kafka,全用 mock(MagicMock / AsyncMock)
  - 7 个 test,覆盖状态机全链路:
      1) 模板通道
      2) 模型通道
      3) 一次修复
      4) NEED_CLARIFICATION
      5) SQL_REJECTED
      6) query_log 落库
      7) Kafka sql.trace 推送

Py3.9 兼容:全 Optional[X],用 `asyncio.run(...)` 包同步入口。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# 让 pytest 直接跑 `pytest tests/e2e/...` 也能 import backend
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.executors.readonly_executor import (
    ReadOnlyResult,
    ReadOnlyExecutionError,
)
from backend.text2sql.guard.explain_checker import (
    ExplainChecker,
    ExplainResult,
)
from backend.text2sql.guard.sqlglot_validator import (
    SqlGlotValidator,
    ValidationResult,
)
from backend.text2sql.intent.router import RoutingResult
from backend.text2sql.intent.slots import ExtractedSlots
from backend.text2sql.intent.templates import template_registry
from backend.text2sql.inference import MockGenerator
from backend.text2sql.observability.kafka_emitter import KafkaEmitter
from backend.text2sql.observability.query_logger import QueryLogger
from backend.text2sql.orchestrator import (
    QueryOrchestrator,
    QueryOrchestratorResult,
    State,
)
from backend.text2sql.retrieval.context import (
    MatchedEntity,
    QueryContext,
)
from backend.text2sql.retrieval.expander import (
    ColumnInfo,
    JoinEdge,
    Subgraph,
    TableInfo,
)
from backend.text2sql.retrieval.path_planner import JoinPath


# ============== 工厂函数 ==============


def _make_query_context(
    subgraph_tables: Optional[List[TableInfo]] = None,
    subgraph_metrics: Optional[List] = None,
    matched_entities: Optional[List[MatchedEntity]] = None,
) -> QueryContext:
    """构造 QueryContext 给 orchestrator 用。"""
    subgraph: Optional[Subgraph] = None
    if subgraph_tables is not None:
        subgraph = Subgraph(
            tables=subgraph_tables,
            metrics=subgraph_metrics or [],
            verified_sqls=[],
            join_edges=[],
        )
    return QueryContext(
        original_question="mock question",
        normalized_question="mock question",
        retrieved_nodes=[],
        subgraph=subgraph,
        join_path=JoinPath(steps=[]),
        mschema_text="-- mock mschema",
        matched_entities=matched_entities or [],
        latency_detail={"hybrid_ms": 1.0, "expand_ms": 1.0, "plan_ms": 1.0, "mschema_ms": 1.0},
    )


def _make_table(table_key: str, columns: List[str]) -> TableInfo:
    return TableInfo(
        table_key=table_key,
        table_name=table_key,
        description="",
        columns=[
            ColumnInfo(
                column_key=c,
                column_name=c,
                data_type="text",
                is_primary_key=(c == "id"),
            )
            for c in columns
        ],
    )


def _build_template_routing(intent_code: str = "query_inventory") -> RoutingResult:
    """构造命中模板的 RoutingResult。"""
    ts = template_registry.get(intent_code)
    assert ts is not None, f"模板 {intent_code} 未注册"

    # 用真实 ExtractedSlots,required slot 填对,is_filled 会自然返回 True
    # 不填 warehouse_id 避免模板 optional block 渲染 `warehouse.id`(warehouse 不在白名单)
    slots = ExtractedSlots(product_id=1)

    return RoutingResult(
        channel="template",
        template_signature=ts,
        extracted_slots=slots,
        reason=f"matched:{intent_code}",
        candidate_intents=[intent_code],
    )


def _build_model_routing() -> RoutingResult:
    """构造走 model 的 RoutingResult。"""
    slots = ExtractedSlots()  # 空,is_filled 会自然返回 False
    return RoutingResult(
        channel="model",
        template_signature=None,
        extracted_slots=slots,
        reason="slots_incomplete",
        candidate_intents=[],
    )


# ============== 1. 模板通道端到端 ==============


def test_template_channel_e2e() -> None:
    """Graph mock → IntentRouter 命中 template → 模板渲染 → SqlGlotValidator
    → ReadOnlyExecutor mock → ResultValidator → ANSWER_RENDERED, channel=template。
    """
    # Subgraph 包含 inventory 表
    table = _make_table("inventory", ["id", "product_id", "available_quantity"])
    qc = _make_query_context(
        subgraph_tables=[table],
        matched_entities=[MatchedEntity(entity_type="product", raw_text="iPhone 15", entity_id=1)],
    )

    mock_builder = MagicMock()
    mock_builder.build = AsyncMock(return_value=qc)

    mock_router = MagicMock()
    mock_router.route = AsyncMock(return_value=_build_template_routing("query_inventory"))

    # executor 返 1 行
    mock_executor = MagicMock()
    mock_executor.execute = AsyncMock(
        return_value=ReadOnlyResult(
            columns=["available_quantity"],
            rows=[{"available_quantity": 42}],
            row_count=1,
            execution_time_ms=3,
        )
    )

    orch = QueryOrchestrator(
        context_builder=mock_builder,
        intent_router=mock_router,
        executor=mock_executor,
    )

    result = asyncio.run(
        orch.process(question="iPhone 15 还有多少库存", request_id="req-1", user_id="u-1")
    )

    assert result.state == State.ANSWER_RENDERED.value, f"expected ANSWER_RENDERED, got {result.state}"
    assert result.channel == "template"
    assert result.final_sql.upper().startswith("SELECT")
    assert "inventory" in result.final_sql.lower()
    assert "LIMIT" in result.final_sql.upper()
    assert result.read_only_result is not None
    assert result.read_only_result.row_count == 1


# ============== 2. 模型通道端到端 ==============


def test_model_channel_e2e() -> None:
    """Graph mock 给 3 表 1 指标 → IntentRouter 走 model → MockGenerator
    返 valid SELECT → SqlExtractor → SqlGlotValidator → executor mock 返多行。
    """
    tables = [
        _make_table("product", ["id", "product_name", "brand_id"]),
        _make_table("orders", ["id", "user_id", "total_amount"]),
        _make_table("order_item", ["id", "order_id", "product_id", "quantity"]),
    ]
    qc = _make_query_context(subgraph_tables=tables)

    mock_builder = MagicMock()
    mock_builder.build = AsyncMock(return_value=qc)

    mock_router = MagicMock()
    mock_router.route = AsyncMock(return_value=_build_model_routing())

    # generator 返 " SELECT p.id, p.product_name FROM product p LIMIT 50 "
    mock_gen = MockGenerator(
        fixed_sql=" SELECT p.id, p.product_name FROM product p LIMIT 50 "
    )

    mock_executor = MagicMock()
    mock_executor.execute = AsyncMock(
        return_value=ReadOnlyResult(
            columns=["id", "product_name"],
            rows=[
                {"id": 1, "product_name": "iPhone 15"},
                {"id": 2, "product_name": "Galaxy S24"},
                {"id": 3, "product_name": "Pixel 8"},
            ],
            row_count=3,
        )
    )

    # 注入 mock prompt_builder
    mock_prompt_builder = MagicMock()
    mock_prompt_builder.build = MagicMock(return_value="SELECT 1 -- fake prompt")

    orch = QueryOrchestrator(
        context_builder=mock_builder,
        intent_router=mock_router,
        generator=mock_gen,
        executor=mock_executor,
        prompt_builder=mock_prompt_builder,
    )

    result = asyncio.run(
        orch.process(question="最近卖得好的手机", request_id="req-2", user_id="u-1")
    )

    assert result.channel == "model"
    assert result.state == State.ANSWER_RENDERED.value
    assert result.generated_sql.upper().startswith("SELECT")
    assert "product" in result.final_sql.lower()
    assert result.read_only_result is not None
    assert result.read_only_result.row_count == 3


# ============== 3. 一次修复端到端 ==============


def test_one_repair_e2e() -> None:
    """MockGenerator 第一次返 invalid SQL,第二次返 valid SQL → 验
    repair_attempt=1 + repair_ms > 0 + 最终 state=ANSWER_RENDERED。
    """
    tables = [_make_table("product", ["id", "product_name"])]
    qc = _make_query_context(subgraph_tables=tables)

    mock_builder = MagicMock()
    mock_builder.build = AsyncMock(return_value=qc)

    mock_router = MagicMock()
    mock_router.route = AsyncMock(return_value=_build_model_routing())

    # generator 第一次返带错误的 SQL(没 LIMIT,被 sqlglot 接受,explain 拒),
    # 第二次返 valid SQL(走修复路径)
    invalid_sql = "SELECT id, product_name FROM product p JOIN bogus_table b ON p.id = b.id"  # 表不在白名单
    valid_sql = "SELECT id, product_name FROM product LIMIT 50"

    mock_gen = MagicMock()
    mock_gen.backend = MagicMock(value="mock")
    mock_gen.model_path = None
    mock_gen.generate = AsyncMock(side_effect=[invalid_sql, valid_sql])

    mock_executor = MagicMock()
    mock_executor.execute = AsyncMock(
        return_value=ReadOnlyResult(columns=["id", "product_name"], rows=[{"id": 1, "product_name": "X"}], row_count=1)
    )

    # 注入一个返回 "fallback prompt" 的 prompt_builder(避免真实 builder 依赖 jp.joins 字段)
    mock_prompt_builder = MagicMock()
    mock_prompt_builder.build = MagicMock(return_value="SELECT 1 -- fake prompt")

    orch = QueryOrchestrator(
        context_builder=mock_builder,
        intent_router=mock_router,
        generator=mock_gen,
        executor=mock_executor,
        prompt_builder=mock_prompt_builder,
    )

    result = asyncio.run(
        orch.process(question="列出所有商品", request_id="req-3", user_id="u-1")
    )

    assert result.repair_attempt == 1, f"expected repair_attempt=1, got {result.repair_attempt}"
    assert (result.latency_detail or {}).get("repair_ms", 0) > 0
    assert result.state == State.ANSWER_RENDERED.value
    # 两次 generate 都被调
    assert mock_gen.generate.await_count == 2


# ============== 4. NEED_CLARIFICATION 端到端 ==============


def test_need_clarification_e2e() -> None:
    """Graph 返空 subgraph + generator 返空 → state=NEED_CLARIFICATION。
    """
    # Subgraph=None(扩展不到表),且 generator 返空字符串
    qc = _make_query_context(subgraph_tables=None)

    mock_builder = MagicMock()
    mock_builder.build = AsyncMock(return_value=qc)

    mock_router = MagicMock()
    # router 走 model 通道(但 generator 返空,触发 NEED_CLARIFICATION)
    model_routing = _build_model_routing()
    mock_router.route = AsyncMock(return_value=model_routing)

    # generator 返空 — SqlExtractor 返 "" → orchestrator 进 NEED_CLARIFICATION
    mock_gen = MagicMock()
    mock_gen.backend = MagicMock(value="mock")
    mock_gen.model_path = None
    mock_gen.generate = AsyncMock(return_value="")

    orch = QueryOrchestrator(
        context_builder=mock_builder,
        intent_router=mock_router,
        generator=mock_gen,
    )

    result = asyncio.run(
        orch.process(question="那个东西多少钱", request_id="req-4", user_id="u-1")
    )

    assert result.state == State.NEED_CLARIFICATION.value
    assert result.error_type == "ambiguous_question"


# ============== 5. 安全拒绝端到端 ==============


def test_safety_reject_e2e() -> None:
    """MockGenerator 返 SELECT * → SqlGlotValidator 拒(select_star)+ state=SQL_REJECTED。
    注:SqlExtractor 之前会过滤掉非 SELECT/WITH,所以用 SELECT * 走到 validator。
    """
    tables = [_make_table("product", ["id", "product_name"])]
    qc = _make_query_context(subgraph_tables=tables)

    mock_builder = MagicMock()
    mock_builder.build = AsyncMock(return_value=qc)

    mock_router = MagicMock()
    mock_router.route = AsyncMock(return_value=_build_model_routing())

    # generator 返 SELECT * — 会被 SqlGlotValidator 以 select_star 拒
    mock_gen = MagicMock()
    mock_gen.backend = MagicMock(value="mock")
    mock_gen.model_path = None
    mock_gen.generate = AsyncMock(return_value="SELECT * FROM product")

    orch = QueryOrchestrator(
        context_builder=mock_builder,
        intent_router=mock_router,
        generator=mock_gen,
    )

    result = asyncio.run(
        orch.process(question="列出所有商品的全部字段", request_id="req-5", user_id="u-1")
    )

    assert result.state == State.SQL_REJECTED.value
    assert result.error_type is not None


# ============== 6. query_log 落库 ==============


def test_query_log_persisted() -> None:
    """走完整链路后,验 query_log 表被 INSERT(mock db.execute 计数)。"""
    table = _make_table("inventory", ["id", "product_id", "available_quantity"])
    qc = _make_query_context(subgraph_tables=[table])

    mock_builder = MagicMock()
    mock_builder.build = AsyncMock(return_value=qc)

    mock_router = MagicMock()
    mock_router.route = AsyncMock(return_value=_build_template_routing("query_inventory"))

    mock_executor = MagicMock()
    mock_executor.execute = AsyncMock(
        return_value=ReadOnlyResult(columns=["available_quantity"], rows=[{"available_quantity": 10}], row_count=1)
    )

    with patch("backend.text2sql.observability.query_logger.db") as mock_db:
        mock_db.execute = AsyncMock()
        orch = QueryOrchestrator(
            context_builder=mock_builder,
            intent_router=mock_router,
            executor=mock_executor,
        )
        result = asyncio.run(
            orch.process(question="iPhone 15 库存", request_id="req-6", user_id="u-1")
        )
        assert result.state == State.ANSWER_RENDERED.value
        # db.execute 应被调 1 次(INSERT INTO query_log)
        mock_db.execute.assert_awaited_once()
        # 检查 SQL 含 INSERT INTO query_log
        call_args = mock_db.execute.await_args
        sql_text = call_args.args[0] if call_args.args else call_args.kwargs.get("sql", "")
        assert "INSERT INTO query_log" in sql_text


# ============== 7. Kafka sql.trace 推送 ==============


def test_kafka_trace_emitted() -> None:
    """走完整链路后,验 kafka_producer.publish_json 被调 1 次 +
    topic='sql.trace' + key=request_id。
    """
    table = _make_table("inventory", ["id", "product_id", "available_quantity"])
    qc = _make_query_context(subgraph_tables=[table])

    mock_builder = MagicMock()
    mock_builder.build = AsyncMock(return_value=qc)

    mock_router = MagicMock()
    mock_router.route = AsyncMock(return_value=_build_template_routing("query_inventory"))

    mock_executor = MagicMock()
    mock_executor.execute = AsyncMock(
        return_value=ReadOnlyResult(columns=["available_quantity"], rows=[{"available_quantity": 5}], row_count=1)
    )

    with patch("backend.text2sql.observability.kafka_emitter.kafka_producer") as mock_kafka:
        mock_kafka.publish_json = AsyncMock(return_value=True)
        orch = QueryOrchestrator(
            context_builder=mock_builder,
            intent_router=mock_router,
            executor=mock_executor,
        )
        result = asyncio.run(
            orch.process(question="iPhone 库存", request_id="req-7-trace", user_id="u-1")
        )
        assert result.state == State.ANSWER_RENDERED.value
        # kafka publish_json 至少 1 次
        assert mock_kafka.publish_json.await_count >= 1
        # 检查第一次调用的 topic + key
        first_call = mock_kafka.publish_json.await_args_list[0]
        kwargs = first_call.kwargs
        assert kwargs["topic"] == "sql.trace"
        assert kwargs["key"] == "req-7-trace"
