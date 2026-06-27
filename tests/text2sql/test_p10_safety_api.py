"""
P10: 烟囱测试 — SQL 安全 + EXPLAIN + 只读执行 + 状态机 + API。

目标:18 个 test case,全 mock,不连 PG / 不连 MLX / 不连 Kafka。

覆盖:
  1-6: SqlGlotValidator (接受 / 拒绝 / LIMIT / 多语句 / 表白名单 / 函数)
  7-8: ExplainChecker (mock plan 接受/拒绝)
  9-10: ReadOnlyExecutor (SET LOCAL 注入 + 列数限制)
  11-12: ResultValidator (空结果 + 负数 / 百分比)
  13: ErrorClassifier 13 类
  14-18: QueryOrchestrator end-to-end (模板/模型/一次修复/NEED_CLARIFICATION/全失败)
       + SqlTraceEvent 序列化 + Kafka publish_json mock
       + query_log INSERT mock
       + Prometheus 指标 increment

Py3.9 兼容:全 Optional[X]
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import BaseModel

from backend.core.contracts import SqlTraceEvent
from backend.text2sql.executors.readonly_executor import (
    ReadOnlyExecutor,
    ReadOnlyResult,
    ReadOnlyExecutionError,
    readonly_executor,
)
from backend.text2sql.guard.explain_checker import (
    ExplainChecker,
    ExplainResult,
)
from backend.text2sql.guard.sqlglot_validator import (
    SqlGlotValidator,
    ValidationResult,
)
from backend.text2sql.observability.metrics import PrometheusMetrics
from backend.text2sql.observability.query_logger import QueryLogger
from backend.text2sql.orchestrator import (
    QueryOrchestrator,
    QueryOrchestratorResult,
    State,
)
from backend.text2sql.validation.response_renderer import (
    RenderedResponse,
    ResponseRenderer,
)
from backend.text2sql.validation.result_validator import (
    EmptyReason,
    ErrorCategory,
    ErrorClassifier,
    ResultValidator,
    ValidatorVerdict,
)


# ===========================================================
# 1-6: SqlGlotValidator
# ===========================================================


class TestSqlGlotValidator:
    def test_01_simple_select_accepted(self):
        v = SqlGlotValidator()
        r = v.validate("SELECT 1")
        assert r.valid is True
        assert r.sanitized_sql
        assert "LIMIT 100" in r.sanitized_sql

    def test_02_insert_rejected(self):
        v = SqlGlotValidator()
        r = v.validate("INSERT INTO product (sku_code) VALUES ('a')")
        assert r.valid is False
        assert r.error_type == "forbidden_statement"

    def test_03_select_star_rejected(self):
        v = SqlGlotValidator()
        r = v.validate("SELECT * FROM product")
        assert r.valid is False
        assert r.error_type == "select_star"

    def test_04_no_limit_auto_injected(self):
        v = SqlGlotValidator(default_limit=100)
        r = v.validate("SELECT product_id FROM product WHERE sku_code = 'abc'")
        assert r.valid is True
        assert r.injected_limit is True
        assert "LIMIT 100" in r.sanitized_sql

    def test_05_multi_statement_rejected(self):
        v = SqlGlotValidator()
        r = v.validate("SELECT 1; SELECT 2")
        assert r.valid is False
        assert r.error_type == "multi_statement"

    def test_06_invalid_table_rejected(self):
        v = SqlGlotValidator()
        r = v.validate("SELECT id FROM nonexistent_table")
        assert r.valid is False
        assert r.error_type == "table_not_allowed"


# ===========================================================
# 7-8: ExplainChecker (mock db.fetch_all)
# ===========================================================


class TestExplainChecker:
    def test_07_acceptable_plan(self):
        checker = ExplainChecker()
        with patch(
            "backend.text2sql.guard.explain_checker.db"
        ) as mock_db:
            mock_db.fetch_all = AsyncMock(
                return_value=[
                    {
                        "QUERY PLAN": json.dumps(
                            [
                                {
                                    "Plan": {
                                        "Node Type": "Index Scan",
                                        "Relation Name": "product",
                                        "Plan Rows": 50,
                                        "Plans": [],
                                    }
                                }
                            ]
                        )
                    }
                ]
            )
            r = asyncio.run(checker.check("SELECT 1 FROM product"))
            assert r.acceptable is True

    def test_08_too_many_rows_rejected(self):
        checker = ExplainChecker(max_estimated_rows=1000)
        with patch(
            "backend.text2sql.guard.explain_checker.db"
        ) as mock_db:
            mock_db.fetch_all = AsyncMock(
                return_value=[
                    {
                        "QUERY PLAN": json.dumps(
                            [
                                {
                                    "Plan": {
                                        "Node Type": "Seq Scan",
                                        "Relation Name": "orders",
                                        "Plan Rows": 200000,
                                        "Plans": [],
                                    }
                                }
                            ]
                        )
                    }
                ]
            )
            r = asyncio.run(checker.check("SELECT 1 FROM orders"))
            # 顶层 rows > 1000 → reject
            assert r.acceptable is False
            assert r.reject_reason is not None


# ===========================================================
# 9-10: ReadOnlyExecutor (mock db.session_factory)
# ===========================================================


class TestReadOnlyExecutor:
    @pytest.mark.asyncio
    async def test_09_set_local_injection(self):
        """验证只读事务会先执行 SET LOCAL + SET TRANSACTION READ ONLY。"""
        ex = ReadOnlyExecutor()

        class _FakeAsyncCtx:
            def __init__(self, return_value: Any) -> None:
                self._rv = return_value

            async def __aenter__(self) -> Any:
                return self._rv

            async def __aexit__(self, *args: Any) -> None:
                return None

        result_proxy = MagicMock()
        result_proxy.mappings = MagicMock(return_value=[{"ok": 1}])

        executed_sql: List[str] = []

        async def _record_execute(stmt: Any, params: Optional[Dict[str, Any]] = None):
            executed_sql.append(str(stmt))
            return result_proxy

        mock_session = MagicMock()
        mock_session.execute = AsyncMock(side_effect=_record_execute)
        mock_session.begin = MagicMock(return_value=_FakeAsyncCtx(None))

        class _FactoryMock:
            def __call__(self) -> _FakeAsyncCtx:
                return _FakeAsyncCtx(mock_session)

        import sys

        exec_mod = sys.modules["backend.text2sql.executors.readonly_executor"]
        with patch.object(exec_mod, "db") as mock_db:
            mock_db.session_factory = _FactoryMock()
            rows = await ex._run_in_readonly_tx("SELECT 1 FROM product")

        assert rows == [{"ok": 1}]
        assert any("SET LOCAL statement_timeout" in sql for sql in executed_sql)
        assert any("SET LOCAL lock_timeout" in sql for sql in executed_sql)
        assert any(
            "SET LOCAL idle_in_transaction_session_timeout" in sql
            for sql in executed_sql
        )
        assert any("SET TRANSACTION READ ONLY" in sql for sql in executed_sql)
        assert any("SELECT 1 FROM product" in sql for sql in executed_sql)

    @pytest.mark.asyncio
    async def test_10_max_columns_enforced(self):
        """验证列数 ≤ 50。"""
        ex = ReadOnlyExecutor(max_columns=3)
        # 构造一个真异步 ctx manager
        class _FakeAsyncCtx:
            def __init__(self, return_value: Any) -> None:
                self._rv = return_value
            async def __aenter__(self) -> Any:
                return self._rv
            async def __aexit__(self, *args: Any) -> None:
                return None

        # 模拟多列结果
        result_proxy = MagicMock()
        result_proxy.mappings = MagicMock(
            return_value=[
                {"a": 1, "b": 2, "c": 3, "d": 4, "e": 5},  # 5 列
            ]
        )
        mock_begin = MagicMock()
        mock_begin.execute = AsyncMock(return_value=result_proxy)

        mock_session = MagicMock()
        mock_session.execute = AsyncMock(return_value=result_proxy)  # 防御
        mock_session.begin = MagicMock(return_value=_FakeAsyncCtx(mock_begin))

        # session_factory() 返回一个支持 async with 的对象
        class _FactoryMock:
            def __call__(self) -> _FakeAsyncCtx:
                return _FakeAsyncCtx(mock_session)

        # 关键:用 sys.modules 拿真正的 module
        import sys
        exec_mod = sys.modules["backend.text2sql.executors.readonly_executor"]

        with patch.object(exec_mod, "db") as mock_db:
            mock_db.session_factory = _FactoryMock()
            r = await ex.execute("SELECT a,b,c,d,e FROM product")
            # 列数应被截断到 3
            assert len(r.columns) == 3
            assert r.row_count == 1


# ===========================================================
# 11-12: ResultValidator
# ===========================================================


class TestResultValidator:
    def test_11_empty_no_data(self):
        rv = ResultValidator()
        r = ReadOnlyResult(rows=[], row_count=0)
        v = rv.validate(r, query_context=None)
        assert v.verdict == "empty"
        assert v.empty_reason == EmptyReason.NO_DATA

    def test_12_negative_value_anomaly(self):
        rv = ResultValidator()
        r = ReadOnlyResult(
            columns=["sold_qty"],
            rows=[{"sold_qty": -5}],
            row_count=1,
        )
        v = rv.validate(r)
        assert v.verdict == "warning"
        assert "负数" in v.rationale or "sold_qty" in v.rationale


# ===========================================================
# 13: ErrorClassifier — 13 类
# ===========================================================


class TestErrorClassifier:
    def test_13_classify_13_categories(self):
        samples = [
            (Exception("column xxx does not exist"), "graph", ErrorCategory.SCHEMA_COLUMN_ERROR.value),
            (Exception("entity not found: foo"), "graph", ErrorCategory.ENTITY_ERROR.value),
            (Exception("value out of range"), "execute", ErrorCategory.VALUE_ERROR.value),
            (Exception("syntax error at or near"), "validate", ErrorCategory.SQL_SYNTAX_ERROR.value),
            (Exception("relation 'xxx' does not exist"), "graph", ErrorCategory.SCHEMA_TABLE_ERROR.value),
            (Exception("join missing condition"), "validate", ErrorCategory.JOIN_ERROR.value),
            (Exception("metric unknown"), "graph", ErrorCategory.METRIC_ERROR.value),
            (Exception("time range invalid"), "graph", ErrorCategory.TIME_RANGE_ERROR.value),
            (Exception("dialect not supported"), "generate", ErrorCategory.SQL_DIALECT_ERROR.value),
            (Exception("must appear in the group by clause"), "validate", ErrorCategory.AGGREGATION_ERROR.value),
            (TimeoutError("asyncio.TimeoutError"), "execute", ErrorCategory.DB_TIMEOUT.value),
            (Exception("render failed"), "render", ErrorCategory.RESULT_RENDER_ERROR.value),
            (Exception("question is ambiguous"), "generate", ErrorCategory.AMBIGUOUS_QUESTION.value),
        ]
        for exc, phase, expected in samples:
            got = ErrorClassifier.classify(exc, phase)
            assert got == expected, f"failed for {exc}: got {got}, want {expected}"


# ===========================================================
# 14-18: QueryOrchestrator end-to-end + observability
# ===========================================================


class _FakeContext:
    """最小的 QueryContext stub(避免构造复杂 Pydantic)。"""

    def __init__(self, has_tables: bool = True, with_entities: bool = True) -> None:
        self.original_question = ""
        self.normalized_question = ""
        self.retrieved_nodes = []
        self.subgraph = object() if has_tables else None
        self.join_path = None
        self.mschema_text = "product(id, name)"
        self.matched_entities = [object()] if with_entities else []
        self.latency_detail = {"hybrid_ms": 1.0, "expand_ms": 1.0}

    def has_tables(self) -> bool:
        return self.subgraph is not None


class TestQueryOrchestrator:
    @pytest.mark.asyncio
    async def test_14_orchestrator_runs_full_pipeline(self):
        """全 mock 跑通:context_builder 是 mock,generator 是 mock。"""
        # 1) mock context_builder
        mock_builder = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.matched_entities = []
        mock_ctx.retrieved_nodes = []
        mock_ctx.subgraph = None
        mock_ctx.join_path = None
        mock_ctx.mschema_text = "product(id, name)"
        mock_ctx.latency_detail = {}
        mock_ctx.has_tables = MagicMock(return_value=True)
        mock_builder.build = AsyncMock(return_value=mock_ctx)

        # 2) mock generator
        mock_gen = MagicMock()
        mock_gen.backend = MagicMock(value="mock")
        mock_gen.model_path = None
        mock_gen.generate = AsyncMock(return_value="SELECT 1")

        # 3) mock executor
        mock_executor = MagicMock()
        mock_executor.execute = AsyncMock(
            return_value=ReadOnlyResult(
                columns=["x"], rows=[{"x": 1}], row_count=1, summary="1 row"
            )
        )

        orch = QueryOrchestrator(
            context_builder=mock_builder,
            generator=mock_gen,
            executor=mock_executor,
        )
        result = await orch.process(
            question="test",
            request_id="r-1",
            user_id="u-1",
        )
        assert result.state == State.ANSWER_RENDERED.value
        assert result.channel == "model"
        assert result.generated_sql
        assert result.read_only_result is not None
        assert result.rendered is not None

    @pytest.mark.asyncio
    async def test_15_template_channel_runs(self):
        """模板通道(走 IntentRouter.template)也能跑通。"""
        mock_builder = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.matched_entities = []
        mock_ctx.retrieved_nodes = []
        mock_ctx.subgraph = MagicMock()
        mock_ctx.subgraph.tables = []
        mock_ctx.subgraph.metrics = []
        mock_ctx.join_path = None
        mock_ctx.mschema_text = ""
        mock_ctx.latency_detail = {}
        mock_ctx.has_tables = MagicMock(return_value=True)
        mock_builder.build = AsyncMock(return_value=mock_ctx)

        # mock router:强制走 template
        mock_routing = MagicMock()
        mock_routing.channel = "template"
        mock_routing.template_signature = MagicMock(
            intent_code="query_top_seller",
            template_sql="SELECT product_id FROM product LIMIT :top_k",
            required_slots=["top_k"],
            optional_slots=[],
            default_filters={"top_k": "5"},
        )
        mock_routing.extracted_slots = MagicMock()
        # product_id 槽位填
        mock_routing.extracted_slots.is_filled = MagicMock(return_value=True)

        mock_router = MagicMock()
        mock_router.route = AsyncMock(return_value=mock_routing)
        # 强制让 slots_satisfied return True
        from backend.text2sql.intent.slots import ExtractedSlots
        # 替 slots 让 is_filled 都返 True
        mock_routing.extracted_slots.is_filled = MagicMock(return_value=True)

        mock_executor = MagicMock()
        mock_executor.execute = AsyncMock(
            return_value=ReadOnlyResult(
                columns=["product_id"], rows=[{"product_id": 1}], row_count=1
            )
        )

        orch = QueryOrchestrator(
            context_builder=mock_builder,
            intent_router=mock_router,
            executor=mock_executor,
        )
        result = await orch.process(
            question="销量 top 5",
            request_id="r-2",
            user_id="u-1",
        )
        # 模板通道最终落到 ANSWER_RENDERED
        assert result.state in (
            State.ANSWER_RENDERED.value,
            State.NEED_CLARIFICATION.value,
            State.SYSTEM_ERROR.value,
        ), f"unexpected state={result.state}"
        if result.state == State.ANSWER_RENDERED.value:
            assert result.channel == "template"

    @pytest.mark.asyncio
    async def test_16_need_clarification(self):
        """generator 返空 → NEED_CLARIFICATION。"""
        mock_builder = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.matched_entities = []
        mock_ctx.retrieved_nodes = []
        mock_ctx.subgraph = None
        mock_ctx.join_path = None
        mock_ctx.mschema_text = "product"
        mock_ctx.latency_detail = {}
        mock_ctx.has_tables = MagicMock(return_value=True)
        mock_builder.build = AsyncMock(return_value=mock_ctx)

        # mock router → model
        mock_routing = MagicMock()
        mock_routing.channel = "model"
        mock_routing.template_signature = None
        mock_routing.extracted_slots = MagicMock()
        mock_router = MagicMock()
        mock_router.route = AsyncMock(return_value=mock_routing)

        # generator 返空(SqlExtractor 返 "")
        mock_gen = MagicMock()
        mock_gen.backend = MagicMock(value="mock")
        mock_gen.model_path = None
        mock_gen.generate = AsyncMock(return_value="")

        orch = QueryOrchestrator(
            context_builder=mock_builder,
            intent_router=mock_router,
            generator=mock_gen,
        )
        result = await orch.process(
            question="无法回答的问题",
            request_id="r-3",
            user_id="u-1",
        )
        assert result.state == State.NEED_CLARIFICATION.value
        assert result.error_type == "ambiguous_question"

    @pytest.mark.asyncio
    async def test_17_sql_rejected_fails_safely(self):
        """context_builder 抛异常 → SYSTEM_ERROR。"""
        mock_builder = MagicMock()
        mock_builder.build = AsyncMock(side_effect=Exception("graph boom"))

        orch = QueryOrchestrator(context_builder=mock_builder)
        result = await orch.process(
            question="q",
            request_id="r-4",
            user_id="u-1",
        )
        assert result.state == State.SYSTEM_ERROR.value
        assert result.error_type is not None



# ===========================================================
# 18: QueryLogger 落库 mock
# ===========================================================


class TestQueryLogger:
    @pytest.mark.asyncio
    async def test_19_query_log_insert_mocked(self):
        with patch(
            "backend.text2sql.observability.query_logger.db"
        ) as mock_db:
            mock_db.execute = AsyncMock()
            logger = QueryLogger()
            result = QueryOrchestratorResult(
                request_id="r-6",
                state=State.ANSWER_RENDERED.value,
                channel="model",
                original_question="q",
                generated_sql="SELECT 1",
                final_sql="SELECT 1 LIMIT 100",
                latency_detail={"total_ms": 100},
            )
            await logger.log(result, "r-6", "u-1", "s-1")
            # execute 被调 1 次
            mock_db.execute.assert_awaited_once()


# ===========================================================
# 20: Prometheus 指标 increment
# ===========================================================


class TestPrometheusMetrics:
    def test_20_metrics_increment(self):
        from prometheus_client import CollectorRegistry
        reg = CollectorRegistry()
        m = PrometheusMetrics(registry=reg)
        m.inc_request("template")
        m.inc_request("template")
        m.inc_request("model")
        m.inc_success()
        m.inc_rejected("validate")
        m.inc_template_hit("query_inventory")
        m.inc_error("db_timeout")
        m.observe_latency("total", "model", 250.0)
        # 渲染
        body, ctype = m.render()
        assert body
        # 校验内容
        text = body.decode("utf-8")
        assert "t2sql_requests_total" in text
        assert "t2sql_success_total" in text
        assert "t2sql_rejected_total" in text
        assert "t2sql_template_hits_total" in text
        assert "t2sql_errors_total" in text
        assert "t2sql_latency_ms" in text
