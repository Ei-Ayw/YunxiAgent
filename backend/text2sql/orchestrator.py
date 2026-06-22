"""
P10: QueryOrchestrator — 串行状态机(顶层 P10 状态机)。

状态:
  正常: RECEIVED → NORMALIZED → ENTITY_LINKED → SCHEMA_RETRIEVED →
        GRAPH_PLANNED → SQL_GENERATED → SQL_VALIDATED → QUERY_EXECUTED →
        RESULT_VALIDATED → ANSWER_RENDERED
  异常: NEED_CLARIFICATION / SQL_REJECTED / SQL_EXECUTION_FAILED /
        QUERY_TIMEOUT / NO_RESULT / SYSTEM_ERROR

关键设计:
  - 状态机串行(单 await 链);阶段内可并发但本期简化
  - 一次修复:SqlGlotValidator 或 ExplainChecker 失败 → 调 generator 重试一次
  - 模板通道不出修复(template SQL 直接校验/执行)
  - 降级:任何阶段异常都进对应 error state,不让服务挂

Py3.9 兼容:全 Optional[X]
"""
from __future__ import annotations

import re
import time
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.core.config import settings
from backend.core.logger import logger
from backend.text2sql.executors.readonly_executor import (
    ReadOnlyExecutor,
    ReadOnlyResult,
    ReadOnlyExecutionError,
    readonly_executor,
)
from backend.text2sql.guard.sqlglot_validator import (
    SqlGlotValidator,
    ValidationResult,
)
from backend.text2sql.guard.explain_checker import (
    ExplainChecker,
    ExplainResult,
)
from backend.text2sql.inference import (
    get_generator,
    SqlExtractor,
    MockGenerator,
    RuleBasedGenerator,
)
from backend.text2sql.intent.render import TemplateRenderer
from backend.text2sql.intent.router import IntentRouter, RoutingResult
from backend.text2sql.observability.kafka_emitter import KafkaEmitter
from backend.text2sql.observability.metrics import t2sql_metrics
from backend.text2sql.observability.query_logger import QueryLogger
from backend.text2sql.prompts.builder import PromptBuilder
from backend.text2sql.retrieval.context import QueryContext
from backend.text2sql.validation.response_renderer import (
    RenderedResponse,
    ResponseRenderer,
)
from backend.text2sql.validation.result_validator import (
    ResultValidator,
    ValidatorVerdict,
    ErrorClassifier,
)


# ============== 状态枚举 ==============


class State(str, Enum):
    """P10 状态机状态。"""

    RECEIVED = "RECEIVED"
    NORMALIZED = "NORMALIZED"
    ENTITY_LINKED = "ENTITY_LINKED"
    SCHEMA_RETRIEVED = "SCHEMA_RETRIEVED"
    GRAPH_PLANNED = "GRAPH_PLANNED"
    SQL_GENERATED = "SQL_GENERATED"
    SQL_VALIDATED = "SQL_VALIDATED"
    QUERY_EXECUTED = "QUERY_EXECUTED"
    RESULT_VALIDATED = "RESULT_VALIDATED"
    ANSWER_RENDERED = "ANSWER_RENDERED"

    NEED_CLARIFICATION = "NEED_CLARIFICATION"
    SQL_REJECTED = "SQL_REJECTED"
    SQL_EXECUTION_FAILED = "SQL_EXECUTION_FAILED"
    QUERY_TIMEOUT = "QUERY_TIMEOUT"
    NO_RESULT = "NO_RESULT"
    SYSTEM_ERROR = "SYSTEM_ERROR"


# ============== QueryOrchestratorResult ==============


class QueryOrchestratorResult(BaseModel):
    """状态机最终结果。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    request_id: str
    state: str
    channel: str = ""  # template / model / need_clarification / chat
    chat_reply: Optional[str] = None
    original_question: str = ""
    normalized_question: str = ""
    matched_entities: List[Dict[str, Any]] = Field(default_factory=list)
    retrieved_nodes: List[Dict[str, Any]] = Field(default_factory=list)
    selected_tables: List[str] = Field(default_factory=list)
    selected_columns: List[str] = Field(default_factory=list)
    selected_metrics: List[str] = Field(default_factory=list)
    join_path: List[Dict[str, Any]] = Field(default_factory=list)
    generated_sql: str = ""
    final_sql: str = ""
    read_only_result: Optional[ReadOnlyResult] = None
    verdict: ValidatorVerdict = Field(
        default_factory=lambda: ValidatorVerdict(verdict="error", rationale="not run")
    )
    rendered: Optional[RenderedResponse] = None
    latency_detail: Dict[str, Any] = Field(default_factory=dict)
    error_type: Optional[str] = None
    error_message: Optional[str] = None
    graph_version: str = ""
    model_name: str = ""
    repair_attempt: int = 0


# ============== QueryOrchestrator ==============


class QueryOrchestrator:
    """
    顶层 P10 状态机。

    依赖(都可选,有默认):
      - context_builder : QueryContextBuilder
      - intent_router   : IntentRouter
      - template_renderer: TemplateRenderer
      - prompt_builder  : PromptBuilder
      - sql_extractor   : SqlExtractor
      - validator       : SqlGlotValidator
      - explain_checker : ExplainChecker
      - executor        : ReadOnlyExecutor
      - result_validator: ResultValidator
      - response_renderer: ResponseRenderer
      - query_logger    : QueryLogger
      - kafka_emitter   : KafkaEmitter
      - metrics         : PrometheusMetrics(默认全局 t2sql_metrics)
    """

    def __init__(
        self,
        context_builder: Optional[Any] = None,
        intent_router: Optional[IntentRouter] = None,
        template_renderer: Optional[TemplateRenderer] = None,
        prompt_builder: Optional[PromptBuilder] = None,
        sql_extractor: Optional[SqlExtractor] = None,
        validator: Optional[SqlGlotValidator] = None,
        explain_checker: Optional[ExplainChecker] = None,
        executor: Optional[ReadOnlyExecutor] = None,
        result_validator: Optional[ResultValidator] = None,
        response_renderer: Optional[ResponseRenderer] = None,
        query_logger: Optional[QueryLogger] = None,
        kafka_emitter: Optional[KafkaEmitter] = None,
        generator: Optional[Any] = None,
        skip_templates: bool = False,
    ) -> None:
        self.context_builder = context_builder
        self.intent_router = intent_router or IntentRouter()
        self.template_renderer = template_renderer or TemplateRenderer()
        self.prompt_builder = prompt_builder or PromptBuilder()
        self.sql_extractor = sql_extractor or SqlExtractor()
        self.validator = validator or SqlGlotValidator()
        self.explain_checker = explain_checker or ExplainChecker()
        self.executor = executor or readonly_executor
        self.result_validator = result_validator or ResultValidator()
        self.response_renderer = response_renderer or ResponseRenderer()
        self.query_logger = query_logger or QueryLogger()
        self.kafka_emitter = kafka_emitter or KafkaEmitter()
        self.metrics = t2sql_metrics
        # generator 工厂
        self._generator = generator  # may be None, lazy init
        self._skip_templates = skip_templates
        # P9-4: 多轮 session 上下文缓存 — key=session_id, value=last (channel, k, model, brand, ...)
        # 进程内 dict,重启即丢(可后续接 Redis);仅供 demo / 短会话使用
        self._session_context: Dict[str, Dict[str, Any]] = {}

    def _get_generator(self):
        if self._generator is None:
            try:
                self._generator = get_generator()
            except Exception as e:
                logger.warning(f"Orchestrator: get_generator 失败,降级 RuleBased: {e}")
                # P9-2 修复:不再降级 Mock(返 SELECT 1 无意义),改用 RuleBased(走通用模板)
                self._generator = RuleBasedGenerator()
        return self._generator

    # ==================================================================
    # 主入口
    # ==================================================================

    async def process(
        self,
        question: str,
        request_id: str,
        user_id: str,
        session_id: Optional[str] = None,
        domain: str = "general",
    ) -> QueryOrchestratorResult:
        """
        主入口 — 串行走完 7 步链路。
        """
        t_start = time.perf_counter()
        latency: Dict[str, float] = {}
        result = QueryOrchestratorResult(
            request_id=request_id,
            state=State.RECEIVED.value,
            original_question=question,
        )

        # P9-4 多轮 session 上下文:检测"再来 N 个" / "更便宜的"等短问,从上次 query 继承 slots
        question, carry_over = self._apply_carry_over(question, session_id, domain)
        if carry_over:
            result.matched_entities = [{"carry_over": carry_over}]

        # Stage 1: RECEIVED → NORMALIZED
        t0 = time.perf_counter()
        normalized = self._normalize(question)
        result.normalized_question = normalized
        result.state = State.NORMALIZED.value
        latency["normalize_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        # Stage 2: ENTITY_LINKED + SCHEMA_RETRIEVED + GRAPH_PLANNED
        t0 = time.perf_counter()
        query_context: Optional[QueryContext] = None
        if self.context_builder is not None:
            try:
                query_context = await self.context_builder.build(normalized, domain=domain)
                # P13: 零售域 patch — 注入 retail 域对象(vocab/semantics/templates)
                # review #8:统一改用 is_retail_domain,_VALID_DOMAINS 真成为单一可信清单
                from backend.text2sql.domains.retail.patch import is_retail_domain
                if is_retail_domain(domain) and query_context is not None:
                    try:
                        from backend.text2sql.domains.retail.patch import apply_retail_overrides
                        query_context = apply_retail_overrides(query_context)
                    except Exception as e:
                        logger.warning(f"Orchestrator: apply_retail_overrides 失败(降级 general): {e}")
                result.state = State.GRAPH_PLANNED.value
                if query_context.matched_entities:
                    result.matched_entities = [
                        e.model_dump() if hasattr(e, "model_dump") else dict(e)
                        for e in query_context.matched_entities
                    ]
                if query_context.retrieved_nodes:
                    result.retrieved_nodes = [
                        n.model_dump() if hasattr(n, "model_dump") else dict(n)
                        for n in query_context.retrieved_nodes
                    ]
                if query_context.subgraph is not None:
                    result.selected_tables = [
                        t.table_key for t in query_context.subgraph.tables
                    ]
                    cols: List[str] = []
                    for t in query_context.subgraph.tables:
                        for c in t.columns:
                            cols.append(f"{t.table_key}.{c.column_key}")
                    result.selected_columns = cols
                    result.selected_metrics = [
                        m.metric_code for m in query_context.subgraph.metrics
                    ]
                if query_context.join_path is not None:
                    result.join_path = [
                        step.model_dump() if hasattr(step, "model_dump") else dict(step)
                        for step in query_context.join_path.steps
                    ]
                # latency from context
                if query_context.latency_detail:
                    latency.update(query_context.latency_detail)
            except Exception as e:
                logger.exception(f"Orchestrator: context_builder 失败: {e}")
                result.error_type = ErrorClassifier.classify(e, "graph")
                result.error_message = str(e)[:300]
                result.state = State.SYSTEM_ERROR.value
                latency["graph_ms"] = round((time.perf_counter() - t0) * 1000, 2)
                result.latency_detail = latency
                latency["total_ms"] = round((time.perf_counter() - t_start) * 1000, 2)
                result.latency_detail = latency
                await self._on_finish(result, request_id, user_id, session_id)
                return result
        else:
            # 无 context_builder 时,retail 域仍需要最小 QueryContext(让 _try_retail_template 能挂载 retail_templates)
            # review #8:统一改用 is_retail_domain
            from backend.text2sql.domains.retail.patch import is_retail_domain
            if is_retail_domain(domain) and query_context is None:
                from backend.text2sql.retrieval.context import QueryContext
                from backend.text2sql.domains.retail.patch import apply_retail_overrides
                try:
                    query_context = QueryContext(
                        original_question=normalized,
                        normalized_question=normalized,
                        domain="retail",
                    )
                    query_context = apply_retail_overrides(query_context)
                    logger.info("Orchestrator: retail 域构建最小 QueryContext (无 context_builder 降级)")
                except Exception as e:
                    logger.warning(f"Orchestrator: 最小 retail context 构造失败: {e}")
                    query_context = None
            result.state = State.GRAPH_PLANNED.value
        latency["graph_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        # Stage 3: 意图路由 + SQL 生成
        t0 = time.perf_counter()
        try:
            generated_sql, channel, routing = await self._generate_sql(
                normalized, query_context, result
            )
            result.generated_sql = generated_sql
            result.channel = channel

            # Chat 通道: 闲聊/问候语，直接返回自然语言回复
            if channel == "chat":
                chat_reply = routing.chat_reply if routing else "你好！请问有什么可以帮你的吗？"
                result.chat_reply = chat_reply
                result.state = State.ANSWER_RENDERED.value
                # 用 RenderedResponse 模型，让前端正常展示 answer
                result.rendered = RenderedResponse(
                    text=chat_reply,
                    confidence=1.0,
                    sql_status="ok",
                )
                latency["generate_ms"] = round((time.perf_counter() - t0) * 1000, 2)
                latency["total_ms"] = round((time.perf_counter() - t_start) * 1000, 2)
                result.latency_detail = latency
                self.metrics.inc_request("chat")
                await self._on_finish(result, request_id, user_id, session_id)
                return result

            if channel == "template":
                intent = (routing.template_signature.intent_code if routing and routing.template_signature else "")
                self.metrics.inc_template_hit(intent)
            self.metrics.inc_request(channel)
        except Exception as e:
            logger.exception(f"Orchestrator: SQL 生成失败: {e}")
            result.error_type = ErrorClassifier.classify(e, "generate")
            result.error_message = str(e)[:300]
            result.state = State.SYSTEM_ERROR.value
            latency["generate_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            latency["total_ms"] = round((time.perf_counter() - t_start) * 1000, 2)
            result.latency_detail = latency
            self.metrics.inc_error(result.error_type or "unknown")
            await self._on_finish(result, request_id, user_id, session_id)
            return result

        latency["generate_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        if not generated_sql:
            result.state = State.NEED_CLARIFICATION.value
            result.error_type = "ambiguous_question"
            result.error_message = "无法生成 SQL(槽位不足或模型返 CANNOT_GENERATE_SQL)"
            latency["total_ms"] = round((time.perf_counter() - t_start) * 1000, 2)
            result.latency_detail = latency
            self.metrics.inc_rejected("generate")
            self.metrics.inc_error("ambiguous_question")
            await self._on_finish(result, request_id, user_id, session_id)
            return result

        result.state = State.SQL_GENERATED.value

        # Stage 4: SQL_VALIDATED + EXPLAIN
        t0 = time.perf_counter()
        validation, explain = await self._validate_and_explain(generated_sql, channel)
        result.latency_detail = latency  # 暂存
        latency["validate_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        if not validation.valid or not explain.acceptable:
            # 一次修复机会
            if channel == "model" and query_context is not None:
                t_fix = time.perf_counter()
                fixed_sql = await self._try_fix_sql(
                    normalized, query_context, generated_sql, validation, explain
                )
                latency["repair_ms"] = round((time.perf_counter() - t_fix) * 1000, 2)
                result.repair_attempt = 1
                if fixed_sql and fixed_sql != generated_sql:
                    validation2, explain2 = await self._validate_and_explain(fixed_sql, "model")
                    if validation2.valid and explain2.acceptable:
                        generated_sql = fixed_sql
                        result.generated_sql = fixed_sql
                        validation = validation2
                        explain = explain2
                    else:
                        result.state = State.SQL_REJECTED.value
                        result.error_type = (
                            validation2.error_type or explain2.reject_reason or "rejected_after_repair"
                        )
                        result.error_message = (
                            validation2.error_message or explain2.plan_summary
                        )
                        result.final_sql = fixed_sql
                        latency["total_ms"] = round((time.perf_counter() - t_start) * 1000, 2)
                        result.latency_detail = latency
                        self.metrics.inc_rejected("validate")
                        await self._on_finish(result, request_id, user_id, session_id)
                        return result
                else:
                    result.state = State.SQL_REJECTED.value
                    result.error_type = validation.error_type or explain.reject_reason or "rejected"
                    result.error_message = validation.error_message or explain.plan_summary
                    result.final_sql = generated_sql
                    latency["total_ms"] = round((time.perf_counter() - t_start) * 1000, 2)
                    result.latency_detail = latency
                    self.metrics.inc_rejected("validate")
                    await self._on_finish(result, request_id, user_id, session_id)
                    return result
            else:
                # 模板通道不修复
                result.state = State.SQL_REJECTED.value
                result.error_type = validation.error_type or explain.reject_reason or "rejected"
                result.error_message = validation.error_message or explain.plan_summary
                result.final_sql = generated_sql
                latency["total_ms"] = round((time.perf_counter() - t_start) * 1000, 2)
                result.latency_detail = latency
                self.metrics.inc_rejected("validate")
                await self._on_finish(result, request_id, user_id, session_id)
                return result

        result.state = State.SQL_VALIDATED.value
        result.final_sql = validation.sanitized_sql

        # Stage 5: QUERY_EXECUTED
        t0 = time.perf_counter()
        try:
            read_only_result = await self.executor.execute(validation.sanitized_sql)
            result.read_only_result = read_only_result
            result.state = State.QUERY_EXECUTED.value
        except ReadOnlyExecutionError as e:
            logger.warning(f"Orchestrator: 执行失败: {e}")
            result.error_type = e.error_type
            result.error_message = str(e)[:300]
            if "timeout" in e.error_type:
                result.state = State.QUERY_TIMEOUT.value
            else:
                result.state = State.SQL_EXECUTION_FAILED.value
            latency["execute_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            latency["total_ms"] = round((time.perf_counter() - t_start) * 1000, 2)
            result.latency_detail = latency
            self.metrics.inc_rejected("execute")
            self.metrics.inc_error(e.error_type)
            await self._on_finish(result, request_id, user_id, session_id)
            return result
        except Exception as e:
            logger.exception(f"Orchestrator: 执行异常: {e}")
            result.error_type = ErrorClassifier.classify(e, "execute")
            result.error_message = str(e)[:300]
            result.state = State.SQL_EXECUTION_FAILED.value
            latency["execute_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            latency["total_ms"] = round((time.perf_counter() - t_start) * 1000, 2)
            result.latency_detail = latency
            self.metrics.inc_error(result.error_type)
            await self._on_finish(result, request_id, user_id, session_id)
            return result

        latency["execute_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        # Stage 6: RESULT_VALIDATED
        t0 = time.perf_counter()
        verdict = self.result_validator.validate(read_only_result, query_context)
        result.verdict = verdict
        if verdict.verdict == "empty":
            result.state = State.NO_RESULT.value
        else:
            result.state = State.RESULT_VALIDATED.value
        latency["validate_result_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        # Stage 7: ANSWER_RENDERED
        t0 = time.perf_counter()
        try:
            sql_status = "executed" if verdict.verdict != "empty" else "no_table"
            rendered = self.response_renderer.render(
                normalized, read_only_result, verdict, channel=sql_status
            )
            result.rendered = rendered
            result.state = State.ANSWER_RENDERED.value
        except Exception as e:
            logger.exception(f"Orchestrator: 渲染失败: {e}")
            result.error_type = ErrorClassifier.classify(e, "render")
            result.error_message = str(e)[:300]
            result.state = State.SYSTEM_ERROR.value
        latency["render_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        latency["total_ms"] = round((time.perf_counter() - t_start) * 1000, 2)
        result.latency_detail = latency
        # 指标
        try:
            self.metrics.observe_latency("total", result.channel or "unknown", latency["total_ms"])
            self.metrics.observe_latency(
                "graph", result.channel or "unknown", latency.get("graph_ms", 0)
            )
            self.metrics.observe_latency(
                "generate", result.channel or "unknown", latency.get("generate_ms", 0)
            )
            self.metrics.observe_latency(
                "validate", result.channel or "unknown", latency.get("validate_ms", 0)
            )
            self.metrics.observe_latency(
                "execute", result.channel or "unknown", latency.get("execute_ms", 0)
            )
            if result.state == State.ANSWER_RENDERED.value:
                self.metrics.inc_success()
        except Exception:
            pass

        # 落 log + Kafka 异步可(本期同步)
        await self._on_finish(result, request_id, user_id, session_id)
        return result

    # ==================================================================
    # 阶段实现
    # ==================================================================

    @staticmethod
    def _normalize(question: str) -> str:
        if not question:
            return ""
        s = question.strip().replace("，", ",").replace("？", "?").replace("！", "!")
        s = " ".join(s.split())
        return s

    # ==================================================================
    # P9-4: 多轮 session 上下文
    # ==================================================================

    # 短问 → 携带模板(pattern, 上一轮的 slots 合并)
    _SHORT_FOLLOWUP_PATTERNS = [
        # "再来 5 个" / "再来 5 款" → 用 last.k=5,继承 category/time_phrase
        (re.compile(r"^再来\s*(\d+)\s*(?:个|款|名|件|台)?(?:商品)?$"), "carry_k"),
        # "再来" 无数字 → 用 last.k 或默认 5
        (re.compile(r"^再来(?:一些|几个)?$"), "carry_k_default"),
        # "更便宜的" → 翻转 ORDER BY 方向
        (re.compile(r"^(?:更|再)便宜(?:点|的|一些)?$"), "flip_to_asc"),
        # "更贵的"
        (re.compile(r"^(?:更|再)贵(?:点|的|一些)?$"), "flip_to_desc"),
        # "更热销" → 仍 top_k_sales
        (re.compile(r"^更(?:热|畅)销(?:的|一些)?$"), "keep"),
    ]

    def _apply_carry_over(
        self, question: str, session_id: Optional[str], domain: str
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """
        多轮 session 上下文:检测"再来 5 个"等短问,继承上次的 slots。

        Returns: (rewritten_question, carry_over_dict or None)
        """
        if not session_id:
            return question, None
        # review #8:统一改用 is_retail_domain
        from backend.text2sql.domains.retail.patch import is_retail_domain
        if not is_retail_domain(domain):
            return question, None
        last = self._session_context.get(session_id)
        if not last:
            return question, None
        q = question.strip()
        for pat, action in self._SHORT_FOLLOWUP_PATTERNS:
            m = pat.match(q)
            if not m:
                continue
            # 拼出一个完整的 question 让 retail 模板能再次命中
            if action == "carry_k":
                k = int(m.group(1))
                last_k = last.get("k", k)
                last_cat = last.get("category", "")
                last_time = last.get("time_phrase", "最近一个月")
                # 拼成"销量最高的 N 款 类别"形式
                intent_kind = last.get("intent", "top_sales")
                if intent_kind == "top_sales":
                    rewritten = f"最近{last_time}销量最高的{k}款{last_cat}".replace("款 ", "款").strip()
                elif intent_kind == "top_cheap":
                    rewritten = f"最便宜的{k}款{last_cat}".strip()
                elif intent_kind == "top_expensive":
                    rewritten = f"最贵的{k}款{last_cat}".strip()
                else:
                    rewritten = f"{last_time}销量最高的{k}款{last_cat}".strip()
                return rewritten, {"action": "carry_k", "k": k, "from": last}
            elif action == "carry_k_default":
                k = last.get("k", 5)
                last_cat = last.get("category", "")
                intent_kind = last.get("intent", "top_sales")
                if intent_kind == "top_cheap":
                    rewritten = f"最便宜的{k}款{last_cat}".strip()
                else:
                    rewritten = f"销量最高的{k}款{last_cat}".strip()
                return rewritten, {"action": "carry_k_default", "k": k, "from": last}
            elif action == "flip_to_asc":
                rewritten = f"最便宜的{last.get('k', 5)}款{last.get('category', '')}".strip()
                return rewritten, {"action": "flip_asc", "k": last.get('k', 5)}
            elif action == "flip_to_desc":
                rewritten = f"最贵的{last.get('k', 5)}款{last.get('category', '')}".strip()
                return rewritten, {"action": "flip_desc", "k": last.get('k', 5)}
        return question, None

    def _save_session_context(
        self, session_id: Optional[str], result: QueryOrchestratorResult
    ) -> None:
        """把本次 query 的关键 slots 存到 _session_context,供下次 carry-over 用。"""
        if not session_id:
            return
        if result.channel != "retail_template":
            return
        # 推断 intent 类别(top_sales / top_cheap / top_expensive / inventory / price)
        sql = (result.generated_sql or "").lower()
        ctx: Dict[str, Any] = {"ts": time.time()}
        if "sold_qty" in sql and "order by sold_qty" in sql:
            ctx["intent"] = "top_sales"
        elif "order by p.sale_price asc" in sql:
            ctx["intent"] = "top_cheap"
        elif "order by p.sale_price desc" in sql:
            ctx["intent"] = "top_expensive"
        elif "available_qty" in sql or "inventory" in sql:
            ctx["intent"] = "inventory"
        elif "sale_price" in sql:
            ctx["intent"] = "price"
        # 从 matched_entities 抽 category / k
        for e in (result.matched_entities or []):
            if isinstance(e, dict):
                if e.get("carry_over"):
                    continue
                if "category" in e:
                    ctx["category"] = e["category"]
                if "k" in e:
                    ctx["k"] = int(e["k"])
                if "time_phrase" in e:
                    ctx["time_phrase"] = e["time_phrase"]
        self._session_context[session_id] = ctx

    async def _generate_sql(
        self,
        question: str,
        query_context: Optional[QueryContext],
        result: QueryOrchestratorResult,
    ) -> tuple:
        """
        意图路由 + SQL 生成。
        Returns: (sql, channel, routing_result)
        """
        # 0) 闲聊/问候语检测: 优先级最高，不依赖任何 context
        from backend.text2sql.intent.router import CHAT_KEYWORDS, CHAT_REPLY, RoutingResult
        q_clean = question.strip().lower()
        for kw in CHAT_KEYWORDS:
            if q_clean == kw or q_clean.startswith(kw):
                return "", "chat", RoutingResult(
                    channel="chat",
                    chat_reply=CHAT_REPLY,
                    reason="chat_greeting",
                    candidate_intents=[],
                )

        # 1) P13 retail 域: 先看 retail 模板(直接调 match_template, 不走通用 IntentRouter)
        if not self._skip_templates:
            retail_routing = self._try_retail_template(question, query_context)
            if retail_routing is not None:
                return retail_routing

        # 2) 路由
        routing: Optional[RoutingResult] = None
        if query_context is not None and not self._skip_templates:
            try:
                routing = await self.intent_router.route(question, query_context)
            except Exception as e:
                logger.warning(f"Orchestrator: intent_router 失败(降级 model): {e}")
                routing = None

        # 2) Chat 通道: 闲聊/问候语，直接返回不生成 SQL
        if routing is not None and routing.channel == "chat":
            return "", "chat", routing

        # 3) 模板通道
        if not self._skip_templates and routing is not None and routing.channel == "template" and routing.template_signature is not None:
            try:
                sql_str, params = self.template_renderer.render(
                    routing.template_signature, routing.extracted_slots
                )
                # params 替换成命名占位符(sql_executor / db.fetch_all 走 :name)
                final = sql_str
                for k, v in (params or {}).items():
                    final = final.replace(f":{k}", str(v))
                return final, "template", routing
            except Exception as e:
                logger.warning(f"Orchestrator: template render 失败,降级 model: {e}")
                # 继续走 model

        # 3) model 通道
        if query_context is None:
            # 没 context — 直接调 mock
            gen = self._get_generator()
            raw = await gen.generate("SELECT 1 -- no context")
            sql = self.sql_extractor.extract(raw)
            return sql, "model", routing or self._empty_routing()

        try:
            prompt = self.prompt_builder.build(query_context, question)
        except Exception as e:
            logger.warning(f"Orchestrator: prompt_builder.build 失败(降级 raw): {e}")
            prompt = f"Question: {question}\nSchema: {query_context.mschema_text or '(empty)'}\nSQL:"

        gen = self._get_generator()
        # 记录 model 名
        result.model_name = (
            getattr(gen, "model_path", None) or "mock"
        )
        raw = await gen.generate(prompt)
        sql = self.sql_extractor.extract(raw)
        return sql, "model", routing or self._empty_routing()

    async def _validate_and_explain(
        self, sql: str, channel: str
    ) -> tuple:
        """
        SqlGlotValidator + ExplainChecker。
        模板通道(retail_template / template)跳过 EXPLAIN — 模板 SQL 已预审核,
        避免 plan_nested 等启发式误伤合法多表 JOIN。
        """
        validation = self.validator.validate(sql)
        if not validation.valid:
            return validation, ExplainResult(acceptable=False, reject_reason=validation.error_type or "rejected")
        if channel in ("retail_template", "template"):
            # 模板通道:EXPLAIN 跳过,标记为可接受
            return validation, ExplainResult(acceptable=True, plan_summary="template_skip_explain")
        explain = await self.explain_checker.check(validation.sanitized_sql)
        return validation, explain

    async def _try_fix_sql(
        self,
        question: str,
        query_context: QueryContext,
        original_sql: str,
        validation: ValidationResult,
        explain: ExplainResult,
    ) -> Optional[str]:
        """
        一次修复:用 generator 重试一次,prompt 末尾附错误信息。
        """
        try:
            err_msg = validation.error_message or explain.reject_reason or "unknown"
            fix_prompt = self.prompt_builder.build(query_context, question)
            fix_prompt += (
                f"\n\n# 上一次生成的 SQL 被拒绝:\n{original_sql}\n"
                f"# 拒绝原因:{err_msg}\n"
                f"# 请重新生成一个安全、可执行的 SQL。\n"
            )
            gen = self._get_generator()
            raw = await gen.generate(fix_prompt)
            return self.sql_extractor.extract(raw) or None
        except Exception as e:
            logger.warning(f"Orchestrator: _try_fix_sql 失败: {e}")
            return None

    @staticmethod
    def _empty_routing() -> RoutingResult:
        from backend.text2sql.intent.router import RoutingResult
        return RoutingResult(channel="model", reason="no_routing")

    def _try_retail_template(
        self, question: str, query_context: Optional[QueryContext]
    ) -> Optional[tuple]:
        """
        P13 retail 域: 直接调 domains/retail.templates.match_template。
        命中 → 渲染 SQL, 走 channel="template" + retail 路径 (调 T6 patch 注入的对象)。
        不命中或 ctx 不带 retail 增强 → 返回 None (降级到通用 IntentRouter)。
        """
        if query_context is None:
            return None
        # review #8:统一改用 is_retail_domain
        from backend.text2sql.domains.retail.patch import is_retail_domain
        if not is_retail_domain(getattr(query_context, "domain", None)):
            return None
        retail_templates_mod = getattr(query_context, "retail_templates", None)
        if retail_templates_mod is None:
            return None
        try:
            match_template = getattr(retail_templates_mod, "match_template", None)
            render_to_sql = getattr(retail_templates_mod, "render_to_sql", None)
            extract_slots = getattr(retail_templates_mod, "extract_slots", None)
            if match_template is None or render_to_sql is None:
                return None
            tpl = match_template(question)
            if tpl is None:
                return None
            slots = extract_slots(question) if extract_slots else {}
            sql_str, params = render_to_sql(tpl, slots=slots)
            # review #4/#7:统一改用共享 helper,避免 3 处实现漂移
            from backend.text2sql.sql_utils import literalize_params
            final = literalize_params(sql_str, params or {})
            from backend.text2sql.intent.router import RoutingResult
            return final, "retail_template", RoutingResult(
                channel="template",
                reason=f"retail:{tpl.intent_code}",
                candidate_intents=[tpl.intent_code],
            )
        except Exception as e:
            logger.warning(f"Orchestrator: retail 模板匹配失败(降级 model): {e}")
            return None

    # ==================================================================
    # 收尾
    # ==================================================================

    async def _on_finish(
        self,
        result: QueryOrchestratorResult,
        request_id: str,
        user_id: str,
        session_id: Optional[str],
    ) -> None:
        """落 log + Kafka + P9-4 session 缓存 — 失败不致命(各自 swallow)。"""
        try:
            await self.query_logger.log(result, request_id, user_id, session_id)
        except Exception:
            pass
        # P9-4: 保存本次 query 的关键 slot 给下次 carry-over
        try:
            self._save_session_context(session_id, result)
        except Exception:
            pass
        try:
            await self.kafka_emitter.emit_sql_trace(result, request_id, user_id, session_id)
        except Exception:
            pass


# 全局单例
query_orchestrator = QueryOrchestrator()
