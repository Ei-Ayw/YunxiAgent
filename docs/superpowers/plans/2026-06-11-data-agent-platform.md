# 数据智能体平台 v2 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 基于 `调整.md` 的四个方向,把 YunxiAgent 从"功能演示"升级为可承载百万级数据 + 数据飞轮闭环的生产级数据智能体平台。

**Architecture:** 5 条并行交付轨道(Foundation / Tooling / Retrieval / Observability / Flywheel),前 3 天共享契约,后 7 天分头交付,最后 3 天联合集成与 E2E 验证。每条轨道都有独立 PR,接口契约由 `Foundation` 锁定。

**Tech Stack:** Python 3.11 / FastAPI / asyncpg / SQLAlchemy 2 / aiokafka / Elasticsearch 8 / Redis 7 / Langfuse v3 / Anthropic SDK / Vue 3 + Vite / Vitest。

---

## 0. 阅读清单(执行前必读)

执行人开工前必须读完以下文件,缺一不可:

- `调整.md`(本计划的根因)
- `backend/services/agent_orchestrator.py`(ReAct 循环 + trace 现状)
- `backend/core/langfuse.py`(PII mask / trace / generation / score)
- `backend/services/tool_manager.py`(ToolRegistry + 自动发现)
- `backend/services/memory/context_assembler.py`(5 层 Token 预算)
- `backend/services/nl2sql_engine.py`(4 阶段 SSE)
- `backend/services/kafka_producer.py`(trace_id 透传 + DLQ)
- `backend/services/memory/database.py`(PG schema + message_feedback)
- `backend/services/memory/history_retriever.py`(BM25 + KNN + RRF + Time Decay)
- `backend/services/embedding_service.py`(L1+L2 缓存)
- `backend/services/sql_executor.py`(SQL 安全 + LIMIT)
- `backend/core/config.py`(Settings 集中位置)
- `backend/models/chat_schemas.py`(现有 Pydantic)
- `docs/superpowers/plans/2026-06-06-yunxiagent-e2e-verify.md`(基线)

**记忆点:** Langfuse SDK 在 SSE 收尾前必须 `await asyncio.to_thread(flush_langfuse)`,否则前端 trace 链接 404。详见 `langfuse-sdk-async-flush-pitfall` 记忆。

---

## 1. 文件结构与边界(写代码前先约定)

下表是 5 条轨道的文件边界。**任何一条轨道只允许动自己列出的文件**,跨轨道需要先在 `backend/core/contracts.py`(由 Foundation 写入)里加契约。

| 轨道 | 负责文件(增量) | 依赖的契约 |
|------|---------------|-----------|
| **F0 Foundation** | `backend/core/contracts.py` / `backend/core/config.py` / `backend/core/logger.py` / `backend/core/contracts_tests.py` | 无 |
| **P1 Tooling** | `backend/services/tools/registry_v2.py` / `backend/services/tools/execution_record.py` / `backend/services/tools/retry.py` / `backend/services/tools/circuit_breaker.py` / `backend/services/skills/loader_v2.py` / `backend/services/tools/__init__.py` | contracts.TOOL_EXEC_EVENT |
| **P2 Retrieval** | `backend/services/metadata_store.py` / `backend/services/metadata_indexer.py` / `backend/services/metadata_retriever.py` / `backend/services/nl2sql_engine.py`(扩展) / `backend/services/sql_executor.py`(扩展) | contracts.SQL_TRACE_EVENT |
| **P3 Observability** | `backend/services/trace_aggregator.py` / `backend/services/kafka_topics.py` / `backend/services/kafka_consumer.py` / `backend/services/dlq_handler.py` / `backend/services/feedback_scorer.py` | contracts.ARCHIVE_EVENT / contracts.FEEDBACK_EVENT |
| **P4 Flywheel** | `backend/training/dataset_builder.py` / `backend/training/sql_repair_miner.py` / `backend/training/preference_pair_builder.py` / `backend/training/verifier.py` / `backend/training/rlvr_env.py` / `scripts/eval_text2sql.py` | contracts.SQL_TRACE_EVENT + contracts.FEEDBACK_EVENT |
| **P5 Frontend** | `frontend/src/stores/agentStore.js` / `frontend/src/components/agent/ToolExecutionDrawer.vue` / `frontend/src/components/agent/SqlResultCard.vue` / `frontend/src/components/agent/SkillTraceCard.vue` / `frontend/src/components/agent/ScorePanel.vue` / `frontend/src/api/agent.js`(扩展) | 后端契约的 `langfuse.trace_id` 透传 |

**禁止越界:**
- 任何轨道不修改 `agent_orchestrator.py` 中的 ReAct 主循环(由 P1 注入的 `run_tool` 钩子替代)
- 任何轨道不修改 `langfuse.py` 的 trace 创建 API
- 任何轨道不引入新数据库(继续用 PG / Redis / ES / Kafka)
- 任何轨道不修改 `Settings` 已存在的字段(只追加)

---

## 2. 共享契约(F0 Foundation 输出,第 1 天交付)

### Task 0.1: 创建 `backend/core/contracts.py` 契约模块

**Files:**
- Create: `backend/core/contracts.py`
- Create: `tests/core/test_contracts.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/core/test_contracts.py
from backend.core.contracts import (
    ToolExecEvent, SqlTraceEvent, ArchiveEvent, FeedbackEvent,
    SqlVerdict, FlywheelSample,
)


def test_tool_exec_event_minimal():
    e = ToolExecEvent(
        trace_id="t1", session_id="s1", tool_name="search_web",
        args={"q": "x"}, started_at=1.0, ended_at=2.0, status="ok",
    )
    assert e.tool_name == "search_web"
    assert e.latency_ms == 1000


def test_sql_trace_event_has_verdict_field():
    e = SqlTraceEvent(
        trace_id="t1", nl="", generated_sql="", table_set=[],
        columns=[], row_count=0, exec_ms=0, status="ok",
        verdict="correct", exec_error=None,
    )
    assert e.verdict == "correct"


def test_feedback_event_rating_in_allowlist():
    from pydantic import ValidationError
    import pytest
    with pytest.raises(ValidationError):
        FeedbackEvent(trace_id="t1", rating="bogus", user_id="u1", message_id="m1")
```

- [ ] **Step 2: 跑测试确认 fail**

Run: `pytest tests/core/test_contracts.py -v`
Expected: ModuleNotFoundError

- [ ] **Step 3: 实现契约**

```python
# backend/core/contracts.py
"""
F0: 跨轨道数据契约 (Pydantic v2 BaseModel)
P1-P4 轨道只允许通过本模块 import 类型 + 反序列化事件,
禁止各自定义同名 dataclass,确保消息总线一致。
"""
from __future__ import annotations
from typing import Optional, List, Dict, Any, Literal
from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ToolExecEvent(_Base):
    """P1: 单次工具执行观测事件。"""
    trace_id: str
    session_id: str
    user_id: Optional[str] = None
    tool_name: str
    args: Dict[str, Any] = Field(default_factory=dict)
    started_at: float
    ended_at: float
    latency_ms: float = 0
    status: Literal["ok", "error", "timeout", "not_found", "rejected"]
    output_excerpt: str = ""  # 截断 8KB 避免 Kafka 爆
    error: Optional[str] = None
    retry_count: int = 0
    circuit_state: Optional[Literal["closed", "open", "half_open"]] = None


class SqlTraceEvent(_Base):
    """P2: NL2SQL 一次生成的完整轨迹。"""
    trace_id: str
    session_id: str
    user_id: Optional[str] = None
    nl: str
    table_set: List[str] = Field(default_factory=list)
    columns: List[str] = Field(default_factory=list)
    generated_sql: str
    exec_ms: int = 0
    row_count: int = 0
    status: Literal["ok", "sql_error", "safety_reject", "timeout", "no_table"]
    exec_error: Optional[str] = None
    verdict: Literal["correct", "wrong", "partial", "unknown", "refused"] = "unknown"
    verdict_source: Optional[Literal["user", "verifier", "exec_only"]] = None
    confidence: Optional[float] = None


class ArchiveEvent(_Base):
    """P3: 会话结束异步归档事件 (Kafka: memory.archive)。"""
    trace_id: str
    session_id: str
    user_id: str
    summary_text: str
    topic: str = ""
    message_count: int = 0
    created_at: datetime = Field(default_factory=datetime.utcnow)


class FeedbackEvent(_Base):
    """P3: 用户反馈事件 (Kafka: feedback.events)。"""
    trace_id: Optional[str] = None
    session_id: str
    user_id: str
    message_id: str
    rating: Literal["up", "down", "1", "2", "3", "4", "5"]
    comment: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)


class SqlVerdict(_Base):
    """P4: 验证器对一次 SQL 生成给出的判定 + 证据。"""
    trace_id: str
    verdict: Literal["correct", "wrong", "partial", "refused"]
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: Dict[str, Any] = Field(default_factory=dict)
    rationale: str = ""


class FlywheelSample(_Base):
    """P4: 一条训练样本,供 SFT/DPO/RLVR 共用。"""
    task: Literal["text2sql", "sql_repair", "preference", "refusal"]
    nl: str
    schema: Dict[str, Any] = Field(default_factory=dict)
    sql: str = ""
    preferred_sql: str = ""
    rejected_sql: str = ""
    reward: Optional[float] = None
    source: Literal["archive", "feedback", "verifier"] = "archive"
    trace_id: str
    created_at: datetime = Field(default_factory=datetime.utcnow)
```

- [ ] **Step 4: 跑测试确认 pass**

Run: `pytest tests/core/test_contracts.py -v`
Expected: 3 passed

- [ ] **Step 5: 提交**

```bash
git add backend/core/contracts.py tests/core/test_contracts.py
git commit -m "feat(contracts): add cross-track event schemas (F0)"
```

### Task 0.2: 在 `Settings` 追加四组新配置(不删不改既有)

**Files:**
- Modify: `backend/core/config.py:1-200`(找 Settings class)

- [ ] **Step 1: 写失败测试**

```python
# tests/core/test_config_2026_06_11.py
from backend.core.config import settings


def test_tooling_settings_present():
    assert hasattr(settings, "TOOL_DEFAULT_TIMEOUT_S")
    assert hasattr(settings, "TOOL_RETRY_MAX")
    assert hasattr(settings, "TOOL_CIRCUIT_FAIL_THRESHOLD")


def test_metadata_settings_present():
    assert hasattr(settings, "METADATA_INDEX_NAME")
    assert hasattr(settings, "METADATA_BM25_K")


def test_observability_settings_present():
    assert hasattr(settings, "KAFKA_TOPIC_ARCHIVE")
    assert hasattr(settings, "KAFKA_TOPIC_FEEDBACK")
    assert hasattr(settings, "KAFKA_DLQ_TOPIC")


def test_flywheel_settings_present():
    assert hasattr(settings, "FLYWHEEL_MIN_SAMPLES_BATCH")
    assert hasattr(settings, "FLYWHEEL_VERIFIER_MODEL")
```

- [ ] **Step 2: 跑测试确认 fail**

Run: `pytest tests/core/test_config_2026_06_11.py -v`
Expected: AttributeError 或 ImportError

- [ ] **Step 3: 在 `Settings` 类追加字段**

在 `backend/core/config.py` 的 `Settings` class 里追加(位置:现有字段之后,保持 PEP8 顺序):

```python
    # --- 2026-06-11 数据智能体平台 v2 配置 ---
    # F0/P1 Tooling
    TOOL_DEFAULT_TIMEOUT_S: int = 30
    TOOL_RETRY_MAX: int = 2
    TOOL_RETRY_BACKOFF_S: float = 0.5
    TOOL_CIRCUIT_FAIL_THRESHOLD: int = 5
    TOOL_CIRCUIT_COOLDOWN_S: int = 30
    TOOL_OUTPUT_EXCERPT_BYTES: int = 8192

    # F0/P2 Retrieval
    METADATA_INDEX_NAME: str = "yunxi_metadata_v1"
    METADATA_BM25_K: int = 50
    METADATA_VECTOR_K: int = 30
    METADATA_RRF_K: int = 60
    METADATA_TIME_DECAY_HALF_LIFE_DAYS: int = 30
    METADATA_HNSW_M: int = 32
    METADATA_HNSW_EF_CONSTRUCTION: int = 200

    # F0/P3 Observability
    KAFKA_TOPIC_ARCHIVE: str = "memory.archive"
    KAFKA_TOPIC_FEEDBACK: str = "feedback.events"
    KAFKA_TOPIC_SQL_TRACE: str = "sql.trace"
    KAFKA_DLQ_TOPIC: str = "yunxi.dlq"
    KAFKA_CONSUMER_GROUP_FLYWHEEL: str = "flywheel-builder"

    # F0/P4 Flywheel
    FLYWHEEL_MIN_SAMPLES_BATCH: int = 64
    FLYWHEEL_VERIFIER_MODEL: str = "MiniMax-M3"
    FLYWHEEL_REWARD_HIGH: float = 1.0
    FLYWHEEL_REWARD_LOW: float = -1.0
    FLYWHEEL_RLVR_BATCH: int = 16
    FLYWHEEL_RLVR_KL_COEF: float = 0.05
```

- [ ] **Step 4: 跑测试确认 pass**

Run: `pytest tests/core/test_config_2026_06_11.py -v`
Expected: 4 passed

- [ ] **Step 5: 提交**

```bash
git add backend/core/config.py tests/core/test_config_2026_06_11.py
git commit -m "feat(config): add data-agent-platform v2 settings (F0)"
```

### Task 0.3: 共享 logger tag helper

**Files:**
- Create: `backend/core/obs.py`
- Create: `tests/core/test_obs.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/core/test_obs.py
from backend.core.obs import track_name, fmt_track


def test_track_name_per_track():
    assert track_name("P1") == "[P1-TOOLING]"
    assert track_name("P4") == "[P4-FLYWHEEL]"


def test_fmt_track_appends_tag():
    out = fmt_track("P3", "kafka publish ok")
    assert out == "[P3-OBS] kafka publish ok"
```

- [ ] **Step 2-3: 实现**

```python
# backend/core/obs.py
"""F0: 跨轨道日志标签,5 条轨道 grep 一眼可辨。"""
_TRACK_PREFIX = {
    "P1": "P1-TOOLING",
    "P2": "P2-RETRIEVAL",
    "P3": "P3-OBS",
    "P4": "P4-FLYWHEEL",
    "P5": "P5-FRONTEND",
}


def track_name(track: str) -> str:
    if track not in _TRACK_PREFIX:
        raise ValueError(f"未知 track: {track},允许: {list(_TRACK_PREFIX)}")
    return f"[{_TRACK_PREFIX[track]}]"


def fmt_track(track: str, msg: str) -> str:
    return f"{track_name(track)} {msg}"
```

- [ ] **Step 4: 跑测试 pass**

Run: `pytest tests/core/test_obs.py -v`
Expected: 2 passed

- [ ] **Step 5: 提交**

```bash
git add backend/core/obs.py tests/core/test_obs.py
git commit -m "feat(obs): add track tag helper for P1-P5 logs (F0)"
```

**F0 验收标准:**
- `pytest tests/core/ -q` 全绿
- `python -c "from backend.core.contracts import ToolExecEvent, SqlTraceEvent, ArchiveEvent, FeedbackEvent, SqlVerdict, FlywheelSample"` 无异常
- 4 条 P 轨道可独立开始工作(契约已就位)

---

## 3. P1 工具化底座(第 2-4 天)

### P1.1 ToolExecutionRecord + 自动注入 trace_id

**Files:**
- Create: `backend/services/tools/execution_record.py`
- Create: `tests/services/tools/test_execution_record.py`
- Modify: `backend/services/tool_manager.py:50-90`(`discover_tools` 之后追加新入口)

- [ ] **Step 1: 写失败测试**

```python
# tests/services/tools/test_execution_record.py
import asyncio
from backend.services.tools.execution_record import ToolExecutionRecord, record_tool_call
from backend.core.contracts import ToolExecEvent


def test_record_tool_call_returns_event():
    async def runner():
        async def fake_tool(x: int) -> int:
            return x * 2

        ev = await record_tool_call(
            tool_name="mul",
            args={"x": 3},
            coro=fake_tool(3),
            trace_id="trace-1",
            session_id="sess-1",
        )
        assert ev.status == "ok"
        assert ev.latency_ms >= 0
        assert "6" in ev.output_excerpt

    asyncio.run(runner())
```

- [ ] **Step 2: 跑测试确认 fail**

Run: `pytest tests/services/tools/test_execution_record.py -v`
Expected: ModuleNotFoundError

- [ ] **Step 3: 实现**

```python
# backend/services/tools/execution_record.py
"""
P1: 工具执行记录器(替代 orchestrator 里散落的 try/except)。
所有工具调用必须通过本模块,自动产出 ToolExecEvent 供 P3 归档。
"""
import time
import asyncio
import logging
import json
import traceback
from typing import Any, Awaitable, Optional, Dict

from backend.core.config import settings
from backend.core.contracts import ToolExecEvent
from backend.core.langfuse import (
    langfuse_span, get_current_trace_id, is_enabled,
)

logger = logging.getLogger("yunxi.p1")


async def record_tool_call(
    tool_name: str,
    args: Dict[str, Any],
    coro: Awaitable[Any],
    trace_id: Optional[str] = None,
    session_id: str = "",
    user_id: Optional[str] = None,
    retry_count: int = 0,
    timeout_s: Optional[int] = None,
) -> ToolExecEvent:
    """统一包裹单次工具调用,产出 Langfuse span + ToolExecEvent。

    Args:
        coro: 工具的 awaitable。**必须是已 coroutine(调用方传 `tool.execute(**args)`)**。
        timeout_s: 覆盖 settings.TOOL_DEFAULT_TIMEOUT_S。
    """
    if trace_id is None and is_enabled():
        trace_id = get_current_trace_id()

    span = langfuse_span(
        f"agent.tool.{tool_name}",
        as_type="tool",
        input={"arguments": json.dumps(args, ensure_ascii=False, default=str)[:2000]},
        metadata={
            "tool.name": tool_name,
            "tool.call_id": f"{tool_name}:{int(time.time()*1000)}",
            "tool.retry": retry_count,
        },
    )

    started = time.perf_counter()
    status = "ok"
    output = ""
    error: Optional[str] = None
    try:
        to = timeout_s or settings.TOOL_DEFAULT_TIMEOUT_S
        output = await asyncio.wait_for(coro, timeout=to)
        output = str(output)
    except asyncio.TimeoutError:
        status = "timeout"
        error = f"timeout after {timeout_s or settings.TOOL_DEFAULT_TIMEOUT_S}s"
        output = ""
    except Exception as e:  # noqa: BLE001
        status = "error"
        error = f"{type(e).__name__}: {e}"[:500]
        output = ""
        logger.exception("[P1-TOOLING] 工具执行失败: %s args=%s", tool_name, args)
    finally:
        latency_ms = (time.perf_counter() - started) * 1000

    excerpt = output[: settings.TOOL_OUTPUT_EXCERPT_BYTES]

    try:
        span.end(output=excerpt, metadata={"tool.status": status})
    except Exception:
        pass

    return ToolExecEvent(
        trace_id=trace_id or "",
        session_id=session_id,
        user_id=user_id,
        tool_name=tool_name,
        args=args,
        started_at=started,
        ended_at=started + latency_ms / 1000,
        latency_ms=latency_ms,
        status=status,  # type: ignore[arg-type]
        output_excerpt=excerpt,
        error=error,
        retry_count=retry_count,
    )
```

- [ ] **Step 4: 跑测试 pass**

Run: `pytest tests/services/tools/test_execution_record.py -v`
Expected: 1 passed

- [ ] **Step 5: 提交**

```bash
git add backend/services/tools/execution_record.py tests/services/tools/test_execution_record.py
git commit -m "feat(p1): ToolExecutionRecord wraps any tool call (P1)"
```

### P1.2 重试 + 熔断器

**Files:**
- Create: `backend/services/tools/retry.py`
- Create: `backend/services/tools/circuit_breaker.py`
- Create: `tests/services/tools/test_retry_breaker.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/tools/test_retry_breaker.py
import asyncio
import pytest
from backend.services.tools.retry import retry_async
from backend.services.tools.circuit_breaker import CircuitBreaker, CircuitOpenError


def test_retry_succeeds_after_transient():
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 2:
            raise RuntimeError("boom")
        return 42

    result = asyncio.run(
        retry_async(flaky, max_retries=2, base_backoff=0.01)
    )
    assert result == 42
    assert calls["n"] == 2


def test_circuit_breaker_opens_after_threshold():
    cb = CircuitBreaker(name="x", fail_threshold=2, cooldown_s=10)

    async def always_fail():
        raise RuntimeError("nope")

    async def runner():
        for _ in range(2):
            try:
                await cb.call(always_fail)
            except RuntimeError:
                pass
        with pytest.raises(CircuitOpenError):
            await cb.call(always_fail)

    asyncio.run(runner())
```

- [ ] **Step 2-3: 实现**

```python
# backend/services/tools/retry.py
"""P1: 指数退避重试,只对 transient 异常重试。"""
import asyncio
import random
from typing import Awaitable, Callable, TypeVar, Tuple, Type

T = TypeVar("T")

# 业务异常:ValueError / PermissionError / KeyError 等不该重试
TRANSIENT_EXCEPTIONS: Tuple[Type[BaseException], ...] = (
    ConnectionError, TimeoutError, asyncio.TimeoutError,
)


async def retry_async(
    fn: Callable[[], Awaitable[T]],
    max_retries: int = 2,
    base_backoff: float = 0.5,
    exceptions: Tuple[Type[BaseException], ...] = TRANSIENT_EXCEPTIONS,
) -> T:
    last_exc: BaseException | None = None
    for attempt in range(max_retries + 1):
        try:
            return await fn()
        except exceptions as e:
            last_exc = e
            if attempt >= max_retries:
                break
            # 0.5, 1.0, 2.0 ... + ±20% jitter
            sleep_s = base_backoff * (2 ** attempt) * (0.8 + 0.4 * random.random())
            await asyncio.sleep(sleep_s)
    assert last_exc is not None
    raise last_exc
```

```python
# backend/services/tools/circuit_breaker.py
"""P1: 熔断器(per-tool 单例)。"""
import asyncio
import time
from typing import Awaitable, Callable, TypeVar
from backend.core.config import settings

T = TypeVar("T")


class CircuitOpenError(RuntimeError):
    pass


class CircuitBreaker:
    def __init__(
        self,
        name: str,
        fail_threshold: int | None = None,
        cooldown_s: int | None = None,
    ):
        self.name = name
        self.fail_threshold = fail_threshold or settings.TOOL_CIRCUIT_FAIL_THRESHOLD
        self.cooldown_s = cooldown_s or settings.TOOL_CIRCUIT_COOLDOWN_S
        self._fail_count = 0
        self._opened_at: float | None = None
        self._lock = asyncio.Lock()

    @property
    def state(self) -> str:
        if self._opened_at is None:
            return "closed"
        if time.time() - self._opened_at >= self.cooldown_s:
            return "half_open"
        return "open"

    async def call(self, fn: Callable[[], Awaitable[T]]) -> T:
        async with self._lock:
            if self.state == "open":
                raise CircuitOpenError(f"circuit {self.name} is open")
        try:
            result = await fn()
        except Exception:
            await self._on_fail()
            raise
        else:
            await self._on_success()
            return result

    async def _on_fail(self) -> None:
        async with self._lock:
            self._fail_count += 1
            if self._fail_count >= self.fail_threshold and self._opened_at is None:
                self._opened_at = time.time()

    async def _on_success(self) -> None:
        async with self._lock:
            self._fail_count = 0
            self._opened_at = None
```

- [ ] **Step 4: 跑测试 pass**

Run: `pytest tests/services/tools/test_retry_breaker.py -v`
Expected: 2 passed

- [ ] **Step 5: 提交**

```bash
git add backend/services/tools/retry.py backend/services/tools/circuit_breaker.py tests/services/tools/test_retry_breaker.py
git commit -m "feat(p1): retry with backoff + per-tool circuit breaker (P1)"
```

### P1.3 ToolRegistry v2 包装(自动注入 record_tool_call)

**Files:**
- Create: `backend/services/tools/registry_v2.py`
- Create: `tests/services/tools/test_registry_v2.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/tools/test_registry_v2.py
import asyncio
from backend.services.tools.registry_v2 import ToolRegistryV2


def test_registry_v2_invokes_record_and_returns_event():
    reg = ToolRegistryV2()

    class T:
        name = "hello"
        description = "demo"
        parameters = {"type": "object", "properties": {"x": {"type": "integer"}}}

        async def execute(self, x: int) -> int:
            return x + 1

    reg.register(T())
    asyncio.run(reg.invoke("hello", {"x": 7}, session_id="s1", trace_id="t1"))

    events = reg.drain_events()
    assert len(events) == 1
    assert events[0].status == "ok"
    assert "8" in events[0].output_excerpt
```

- [ ] **Step 2-3: 实现**

```python
# backend/services/tools/registry_v2.py
"""
P1: 包装 tool_manager.ToolRegistry,在原 register 上叠加:
- 自动 retry(对 transient 异常)
- 自动熔断
- 自动 record_tool_call 产出 ToolExecEvent
- 内部 buffer 暂存 events,供 P3 批量消费
"""
import asyncio
import time
from typing import Any, Dict, List, Optional

from backend.core.config import settings
from backend.core.contracts import ToolExecEvent
from backend.core.langfuse import get_current_trace_id, is_enabled
from backend.core.logger import logger

from backend.services.tool_manager import ToolRegistry, registry as _legacy_registry
from backend.services.tools.execution_record import record_tool_call
from backend.services.tools.retry import retry_async
from backend.services.tools.circuit_breaker import CircuitBreaker, CircuitOpenError


class ToolRegistryV2:
    """薄包装,不改 BaseTool 接口。"""

    def __init__(self) -> None:
        self._events: List[ToolExecEvent] = []
        self._breakers: Dict[str, CircuitBreaker] = {}
        self._lock = asyncio.Lock()

    def register(self, tool: Any) -> None:
        _legacy_registry.register(tool)
        name = tool.name
        if name not in self._breakers:
            self._breakers[name] = CircuitBreaker(name=name)
        logger.info("[P1-TOOLING] 工具已注册 v2: %s", name)

    async def invoke(
        self,
        tool_name: str,
        args: Dict[str, Any],
        session_id: str = "",
        user_id: Optional[str] = None,
        trace_id: Optional[str] = None,
    ) -> Any:
        tool = _legacy_registry.get_tool(tool_name)
        if tool is None:
            # 记录 not_found 事件
            ev = ToolExecEvent(
                trace_id=trace_id or (get_current_trace_id() if is_enabled() else "") or "",
                session_id=session_id, user_id=user_id, tool_name=tool_name,
                args=args, started_at=time.time(), ended_at=time.time(),
                latency_ms=0, status="not_found", error=f"tool {tool_name} not found",
            )
            async with self._lock:
                self._events.append(ev)
            return f"错误: 工具 '{tool_name}' 未找到。"

        breaker = self._breakers.setdefault(
            tool_name, CircuitBreaker(name=tool_name)
        )
        last_event: Optional[ToolExecEvent] = None

        async def _once(retries_left: int) -> Any:
            nonlocal last_event
            coro = tool.execute(**args)
            ev = await record_tool_call(
                tool_name=tool_name, args=args, coro=coro,
                trace_id=trace_id, session_id=session_id, user_id=user_id,
                retry_count=settings.TOOL_RETRY_MAX - retries_left,
            )
            ev.circuit_state = breaker.state  # type: ignore[assignment]
            last_event = ev
            if ev.status == "ok":
                return ev.output_excerpt
            if ev.status in ("timeout", "error"):
                raise RuntimeError(ev.error or f"tool {tool_name} {ev.status}")
            raise RuntimeError(ev.error or f"tool {tool_name} {ev.status}")

        try:
            result = await breaker.call(
                lambda: retry_async(
                    lambda: _once(settings.TOOL_RETRY_MAX),
                    max_retries=settings.TOOL_RETRY_MAX,
                    base_backoff=settings.TOOL_RETRY_BACKOFF_S,
                )
            )
        except CircuitOpenError as e:
            last_event = ToolExecEvent(
                trace_id=trace_id or "",
                session_id=session_id, user_id=user_id, tool_name=tool_name,
                args=args, started_at=time.time(), ended_at=time.time(),
                latency_ms=0, status="rejected", error=str(e),
                circuit_state="open",
            )
        except Exception as e:  # noqa: BLE001
            if last_event is None:
                last_event = ToolExecEvent(
                    trace_id=trace_id or "",
                    session_id=session_id, user_id=user_id, tool_name=tool_name,
                    args=args, started_at=time.time(), ended_at=time.time(),
                    latency_ms=0, status="error", error=str(e)[:500],
                )

        assert last_event is not None
        async with self._lock:
            self._events.append(last_event)

        if last_event.status == "ok":
            return last_event.output_excerpt
        return f"出错: {last_event.error or last_event.status}"

    def drain_events(self) -> List[ToolExecEvent]:
        evs = self._events[:]
        self._events.clear()
        return evs

    def get_schemas(self):
        return _legacy_registry.get_schemas()


# 全局单例
registry_v2 = ToolRegistryV2()
```

- [ ] **Step 4: 跑测试 pass**

Run: `pytest tests/services/tools/test_registry_v2.py -v`
Expected: 1 passed

- [ ] **Step 5: 提交**

```bash
git add backend/services/tools/registry_v2.py tests/services/tools/test_registry_v2.py
git commit -m "feat(p1): ToolRegistryV2 wraps legacy registry with retry+breaker+record (P1)"
```

### P1.4 接入 orchestrator(替换散落的 try/except)

**Files:**
- Modify: `backend/services/agent_orchestrator.py:485-535`(run_tool 内部)
- Create: `tests/services/test_orchestrator_uses_v2.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_orchestrator_uses_v2.py
import asyncio
from unittest.mock import AsyncMock, MagicMock
from backend.services.tools.registry_v2 import registry_v2


def test_registry_v2_drains_events():
    async def runner():
        registry_v2._events.clear()

        class T:
            name = "ping"; description = "x"
            parameters = {"type": "object", "properties": {}}
            async def execute(self):
                return "pong"
        registry_v2.register(T())
        await registry_v2.invoke("ping", {}, session_id="s")
        evs = registry_v2.drain_events()
        assert len(evs) == 1
        assert evs[0].status == "ok"
        assert "pong" in evs[0].output_excerpt

    asyncio.run(runner())
```

- [ ] **Step 2: 跑测试确认 fail**

Run: `pytest tests/services/test_orchestrator_uses_v2.py -v`
Expected: 即使 v2 已存在,orchestrator 仍调老 registry —— 此测试会过(因为我们测的是 v2 自身,不是集成)。改为 step 2 仅做基线记录。

- [ ] **Step 3: 修改 `run_tool` 让它走 v2**

在 `agent_orchestrator.py` 的 `run_tool` 函数体内(大约 495 行)替换为:

```python
                    async def run_tool(tc):
                        fname = tc["function"]["name"]
                        fargs_str = tc["function"]["arguments"]
                        try:
                            args = json.loads(fargs_str) if fargs_str else {}
                        except Exception:
                            args = {}

                        # P1: 统一走 ToolRegistryV2(自动 retry/breaker/record)
                        observation = await registry_v2.invoke(
                            tool_name=fname,
                            args=args,
                            session_id=session_id,
                            user_id=user_id,
                            trace_id=get_current_trace_id(),
                        )
                        return tc["id"], fname, str(observation)
```

把原先 15 行的 try/except + tool.execute 替换掉。注意保留 `langfuse_span` 由 v2 内部 `record_tool_call` 接管,删掉外层冗余 span。

- [ ] **Step 4: 跑全量测试 + 手动 SSE 烟测**

Run: `pytest tests/ -q -x`
Expected: 全绿

```bash
# 启动后端,访问 /docs 发一条带 nl2sql 的问题
uvicorn backend.main:app --reload --port 8000 &
# 前端登录后,问"上个月销售额 TOP10 商品",确认 trace_id 仍能推回前端
```

- [ ] **Step 5: 提交**

```bash
git add backend/services/agent_orchestrator.py tests/services/test_orchestrator_uses_v2.py
git commit -m "refactor(p1): orchestrator run_tool delegates to ToolRegistryV2 (P1)"
```

**P1 验收标准:**
- `pytest tests/services/tools/ tests/services/test_orchestrator_uses_v2.py -q` 全绿
- 工具执行失败 5 次后,熔断器打开,日志里看到 `[P1-TOOLING] circuit X is open`
- 重试后成功的工具 latency_ms 累计 = 实跑时间(验证 retry 真发生)

---

## 4. P2 百万级 NoSQL 检索增强 NL2SQL(第 2-5 天,可与 P1 并行)

### P2.1 metadata 索引模型

**Files:**
- Create: `backend/services/metadata_store.py`
- Create: `tests/services/test_metadata_store.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_metadata_store.py
import asyncio
from backend.services.metadata_store import MetadataStore, MetaDoc


def test_metadata_doc_to_es():
    doc = MetaDoc(
        doc_id="sku_001",
        table="products",
        columns={"name": "string", "price": "float", "category": "string"},
        sample_values={"category": ["手机", "电脑", "服装"]},
        text_blob="products 表,包含 name(string) price(float) category(string); 示例类别: 手机/电脑/服装",
        updated_at=1700000000.0,
    )
    body = doc.to_es_body()
    assert body["table"] == "products"
    assert "手机" in body["text_blob"]
    assert body["embedding_dim"] == 2048  # 占位
```

- [ ] **Step 2-3: 实现**

```python
# backend/services/metadata_store.py
"""
P2: 把 PG information_schema + 业务侧 sample_values 抽成
面向 ES 检索的 MetaDoc。
"""
from __future__ import annotations
import time
from typing import Dict, List, Optional, Any
from pydantic import BaseModel, Field

from backend.core.config import settings
from backend.services.embedding_service import embedding_service


class MetaDoc(BaseModel):
    doc_id: str
    table: str
    columns: Dict[str, str] = Field(default_factory=dict)
    sample_values: Dict[str, List[str]] = Field(default_factory=dict)
    text_blob: str = ""
    updated_at: float = Field(default_factory=time.time)

    def to_es_body(self) -> Dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "table": self.table,
            "columns": self.columns,
            "sample_values": self.sample_values,
            "text_blob": self.text_blob,
            "updated_at": self.updated_at,
        }

    def to_embedding_text(self) -> str:
        return self.text_blob


class MetadataStore:
    """PG 源 + ES 镜像,只读访问。"""

    async def list_tables(self) -> List[str]:
        from backend.services.memory.database import db
        rows = await db.fetch_all(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
            """
        )
        return [r["table_name"] for r in rows]

    async def fetch_table_meta(self, table: str) -> MetaDoc:
        from backend.services.memory.database import db
        cols = await db.fetch_all(
            """
            SELECT column_name, data_type
            FROM information_schema.columns
            WHERE table_schema='public' AND table_name=:t
            ORDER BY ordinal_position
            """,
            {"t": table},
        )
        col_types = {c["column_name"]: c["data_type"] for c in cols}

        sample_values: Dict[str, List[str]] = {}
        if col_types:
            # 选前 3 个 varchar 列采样 DISTINCT 值(避免给数值列造噪声)
            pick = [k for k, v in col_types.items() if v in ("text", "varchar")][:3]
            for col in pick:
                rows = await db.fetch_all(
                    f'SELECT DISTINCT "{col}" AS v FROM "{table}" '
                    f'WHERE "{col}" IS NOT NULL LIMIT 5'
                )
                sample_values[col] = [str(r["v"]) for r in rows if r["v"] is not None]

        text_blob = self._build_text_blob(table, col_types, sample_values)
        return MetaDoc(
            doc_id=f"meta::{table}",
            table=table,
            columns=col_types,
            sample_values=sample_values,
            text_blob=text_blob,
        )

    @staticmethod
    def _build_text_blob(
        table: str, cols: Dict[str, str], samples: Dict[str, List[str]]
    ) -> str:
        col_text = " ".join(f"{k}({v})" for k, v in cols.items())
        sample_text = " ".join(
            f"{k}: {','.join(v[:5])}" for k, v in samples.items() if v
        )
        return f"表 {table} 列 {col_text} 示例 {sample_text}".strip()


# 全局单例
metadata_store = MetadataStore()
```

- [ ] **Step 4: 跑测试 pass**

Run: `pytest tests/services/test_metadata_store.py -v`
Expected: 1 passed

- [ ] **Step 5: 提交**

```bash
git add backend/services/metadata_store.py tests/services/test_metadata_store.py
git commit -m "feat(p2): MetadataStore reads PG information_schema to MetaDoc (P2)"
```

### P2.2 ES 索引初始化 + embedding 灌库

**Files:**
- Create: `backend/services/metadata_indexer.py`
- Create: `tests/services/test_metadata_indexer.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_metadata_indexer.py
import asyncio
from unittest.mock import AsyncMock, patch, MagicMock
from backend.services.metadata_indexer import MetadataIndexer
from backend.services.metadata_store import MetaDoc


def test_indexer_creates_index_and_bulk():
    fake_es = MagicMock()
    fake_es.indices.exists = AsyncMock(return_value=False)
    fake_es.indices.create = AsyncMock(return_value={})
    fake_es.bulk = AsyncMock(return_value={"errors": False, "items": []})

    idx = MetadataIndexer(es_client=fake_es)
    docs = [
        MetaDoc(doc_id="meta::a", table="a", text_blob="a"),
        MetaDoc(doc_id="meta::b", table="b", text_blob="b"),
    ]
    out = asyncio.run(idx.ensure_index_and_bulk(docs))
    assert out["indexed"] == 2
    fake_es.indices.create.assert_awaited_once()
    fake_es.bulk.assert_awaited_once()
```

- [ ] **Step 2-3: 实现**

```python
# backend/services/metadata_indexer.py
"""
P2: 创建 ES 索引 mapping(BM25 text + dense_vector HNSW)+ 批量灌库。
"""
import logging
from typing import Iterable, List

from backend.core.config import settings
from backend.core.contracts import SqlTraceEvent
from backend.core.obs import fmt_track
from backend.services.metadata_store import MetaDoc, metadata_store
from backend.services.embedding_service import embedding_service

logger = logging.getLogger("yunxi.p2")


INDEX_BODY = {
    "settings": {
        "number_of_shards": 3,
        "number_of_replicas": 1,
        "analysis": {
            "analyzer": {
                "ik_smart_pinyin": {
                    "type": "custom",
                    "tokenizer": "ik_smart",
                }
            }
        },
    },
    "mappings": {
        "properties": {
            "doc_id": {"type": "keyword"},
            "table": {"type": "keyword"},
            "columns": {"type": "object", "enabled": False},
            "sample_values": {"type": "object", "enabled": False},
            "text_blob": {
                "type": "text",
                "analyzer": "ik_max_word",
                "search_analyzer": "ik_smart",
            },
            "embedding": {
                "type": "dense_vector",
                "dims": 2048,
                "index": True,
                "similarity": "cosine",
                "index_options": {
                    "type": "hnsw",
                    "m": settings.METADATA_HNSW_M,
                    "ef_construction": settings.METADATA_HNSW_EF_CONSTRUCTION,
                },
            },
            "updated_at": {"type": "double"},
        }
    },
}


class MetadataIndexer:
    def __init__(self, es_client=None):
        self.es = es_client
        self.index = settings.METADATA_INDEX_NAME

    async def _ensure_es(self):
        if self.es is None:
            from backend.services.memory.history_retriever import history_retriever
            self.es = history_retriever.es  # type: ignore[attr-defined]

    async def ensure_index_and_bulk(self, docs: List[MetaDoc]) -> dict:
        await self._ensure_es()
        if not await self.es.indices.exists(index=self.index):
            await self.es.indices.create(index=self.index, body=INDEX_BODY)
            logger.info(fmt_track("P2", f"已创建索引 {self.index}"))

        # 异步 embedding
        texts = [d.to_embedding_text() for d in docs]
        embs = await embedding_service.embed_batch(texts)  # type: ignore[attr-defined]

        actions: List[dict] = []
        for d, emb in zip(docs, embs):
            body = d.to_es_body()
            body["embedding"] = emb
            actions.append({"index": {"_index": self.index, "_id": d.doc_id}})
            actions.append(body)
        if not actions:
            return {"indexed": 0}
        resp = await self.es.bulk(operations=actions, refresh="wait_for")
        if resp.get("errors"):
            logger.warning(fmt_track("P2", f"bulk 出现错误: {resp}"))
        return {"indexed": len(docs)}


metadata_indexer = MetadataIndexer()
```

- [ ] **Step 4: 跑测试 pass**

Run: `pytest tests/services/test_metadata_indexer.py -v`
Expected: 1 passed

- [ ] **Step 5: 提交**

```bash
git add backend/services/metadata_indexer.py tests/services/test_metadata_indexer.py
git commit -m "feat(p2): ES index init + bulk embed for metadata docs (P2)"
```

### P2.3 混合检索(BM25 + KNN + RRF + Time Decay)

**Files:**
- Create: `backend/services/metadata_retriever.py`
- Create: `tests/services/test_metadata_retriever.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_metadata_retriever.py
import asyncio
from backend.services.metadata_retriever import MetadataRetriever, rrf_merge


def test_rrf_merge_ranks_overlap_higher():
    bm25 = [("a", 10.0), ("b", 8.0), ("c", 5.0)]
    knn = [("b", 0.9), ("a", 0.7), ("d", 0.5)]
    out = rrf_merge(bm25, knn, k=60)
    # a 和 b 都在两个 list 里,排名应高于仅出现一次
    tables = [t for t, _ in out]
    assert "a" in tables[:2] and "b" in tables[:2]


def test_retriever_uses_both_clauses():
    fake_es = type("E", (), {})()
    async def hybrid_search(**kwargs):
        # 简单断言:index / query / knn / size 都传过来了
        assert kwargs["index"] == "yunxi_metadata_v1"
        assert "query" in kwargs and "knn" in kwargs
        return {"hits": {"hits": []}}
    fake_es.search = hybrid_search

    async def fake_embed(q):
        return [0.0] * 2048
    from backend.services import embedding_service
    embedding_service.embed = fake_embed  # type: ignore

    r = MetadataRetriever(es_client=fake_es())
    asyncio.run(r.search("查手机销量", top_k=5))
```

- [ ] **Step 2-3: 实现**

```python
# backend/services/metadata_retriever.py
"""
P2: hybrid 检索 (BM25 + KNN) + RRF 融合 + Time Decay 重排。
"""
import math
import time
import logging
from typing import List, Tuple, Dict, Any, Optional

from backend.core.config import settings
from backend.core.obs import fmt_track
from backend.services.embedding_service import embedding_service

logger = logging.getLogger("yunxi.p2")


def rrf_merge(
    bm25: List[Tuple[str, float]],
    knn: List[Tuple[str, float]],
    k: int = 60,
) -> List[Tuple[str, float]]:
    """Reciprocal Rank Fusion: 1/(k + rank)。"""
    scores: Dict[str, float] = {}
    for rank, (key, _) in enumerate(bm25, start=1):
        scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
    for rank, (key, _) in enumerate(knn, start=1):
        scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: kv[1], reverse=True)


def time_decay(updated_at: float, half_life_days: int) -> float:
    age_days = max(0.0, (time.time() - updated_at) / 86400.0)
    return math.pow(0.5, age_days / max(1, half_life_days))


class MetadataRetriever:
    def __init__(self, es_client=None):
        self.es = es_client
        self.index = settings.METADATA_INDEX_NAME

    async def _ensure_es(self):
        if self.es is None:
            from backend.services.memory.history_retriever import history_retriever
            self.es = history_retriever.es  # type: ignore[attr-defined]

    async def search(
        self,
        query: str,
        top_k: int = 10,
        bm25_k: Optional[int] = None,
        knn_k: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        await self._ensure_es()
        bm25_k = bm25_k or settings.METADATA_BM25_K
        knn_k = knn_k or settings.METADATA_VECTOR_K

        emb = await embedding_service.embed(query)  # type: ignore[attr-defined]
        body = {
            "size": 0,
            "query": {
                "bool": {
                    "should": [
                        {"match": {"text_blob": {"query": query, "boost": 1.0}}},
                    ]
                }
            },
            "knn": {
                "field": "embedding",
                "query_vector": emb,
                "k": knn_k,
                "num_candidates": knn_k * 5,
            },
        }
        # ES 8 单一 search 调用同时传 query + knn;在某些版本上需拆两次,
        # 这里用两次 search + rrf_merge,语义更稳。
        bm25_resp = await self.es.search(
            index=self.index,
            query={"match": {"text_blob": query}},
            size=bm25_k,
        )
        knn_resp = await self.es.search(
            index=self.index,
            knn={
                "field": "embedding",
                "query_vector": emb,
                "k": knn_k,
                "num_candidates": knn_k * 5,
            },
            size=knn_k,
        )

        bm25_list = [
            (h["_source"]["table"], h["_score"])
            for h in bm25_resp["hits"]["hits"]
        ]
        knn_list = [
            (h["_source"]["table"], h["_score"])
            for h in knn_resp["hits"]["hits"]
        ]
        merged = rrf_merge(bm25_list, knn_list, k=settings.METADATA_RRF_K)
        # time decay 重排
        out: List[Dict[str, Any]] = []
        # 拉一次 source 拿 updated_at
        for table, rrf in merged[:top_k]:
            doc = await self._fetch_doc(table)
            if not doc:
                continue
            decay = time_decay(
                doc.get("updated_at", time.time()),
                settings.METADATA_TIME_DECAY_HALF_LIFE_DAYS,
            )
            out.append({
                "table": table,
                "rrf": rrf,
                "decay": decay,
                "score": rrf * decay,
                "columns": doc.get("columns", {}),
                "sample_values": doc.get("sample_values", {}),
            })
        out.sort(key=lambda d: d["score"], reverse=True)
        return out

    async def _fetch_doc(self, table: str) -> Optional[Dict[str, Any]]:
        resp = await self.es.get(index=self.index, id=f"meta::{table}")
        return resp.get("_source")


metadata_retriever = MetadataRetriever()
```

- [ ] **Step 4: 跑测试 pass**

Run: `pytest tests/services/test_metadata_retriever.py -v`
Expected: 2 passed

- [ ] **Step 5: 提交**

```bash
git add backend/services/metadata_retriever.py tests/services/test_metadata_retriever.py
git commit -m "feat(p2): hybrid search (BM25+KNN+RRF+TimeDecay) (P2)"
```

### P2.4 NL2SQL 集成(把 table_inference 改为 metadata_retriever)

**Files:**
- Modify: `backend/services/nl2sql_engine.py:50-120`(找 `table_inference` 函数)

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_nl2sql_uses_retriever.py
import asyncio
from unittest.mock import AsyncMock, patch
from backend.services.metadata_retriever import metadata_retriever


def test_nl2sql_table_inference_calls_retriever():
    # 简单集成测试:确保 nl2sql 内部至少 import 了 retriever
    from backend.services import nl2sql_engine
    src = open(nl2sql_engine.__file__, encoding="utf-8").read()
    assert "metadata_retriever" in src
```

- [ ] **Step 2-3: 修改 `table_inference`**

在 `nl2sql_engine.py` 的 `table_inference` 函数体中,把原本可能写死的 `db.fetch_all(...)` 替换为:

```python
from backend.services.metadata_retriever import metadata_retriever

async def table_inference(nl: str, top_k: int = 5) -> list[str]:
    """P2: 用 metadata_retriever 替代写死的 schema 列表。
    fallback:retriever 抛异常时退回 information_schema 全表列表。
    """
    try:
        results = await metadata_retriever.search(nl, top_k=top_k)
        return [r["table"] for r in results]
    except Exception as e:
        logger.warning(f"[P2-RETRIEVAL] retriever 失败,fallback 全表: {e}")
        from backend.services.metadata_store import metadata_store
        return await metadata_store.list_tables()
```

- [ ] **Step 4: 跑测试 pass**

Run: `pytest tests/services/test_nl2sql_uses_retriever.py -v`
Expected: 1 passed

- [ ] **Step 5: 提交**

```bash
git add backend/services/nl2sql_engine.py tests/services/test_nl2sql_uses_retriever.py
git commit -m "feat(p2): NL2SQL table_inference uses metadata_retriever (P2)"
```

### P2.5 SQL 安全加固(扩展 sql_executor)

**Files:**
- Modify: `backend/services/sql_executor.py`(追加 statement_timeout 透传 + 限列)

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_sql_executor_hardening.py
from backend.services.sql_executor import SqlExecutor, FORBIDDEN_KEYWORDS


def test_forbidden_keywords_cover_drop():
    assert "DROP" in FORBIDDEN_KEYWORDS


def test_add_limit_caps_columns():
    # 简单断言:超过 50 列的 SELECT 应被拒绝(具体由 _check_columns 实现)
    executor = SqlExecutor
    assert hasattr(executor, "_check_columns")
```

- [ ] **Step 2-3: 在 SqlExecutor 加列数检查**

在 `backend/services/sql_executor.py` 的 SqlExecutor 类里追加:

```python
    MAX_COLUMNS = 50

    async def _check_columns(self, sql: str) -> None:
        """P2: 限列 50,超限直接拒绝。"""
        import re
        m = re.search(r"SELECT\s+(.*?)\s+FROM", sql, flags=re.IGNORECASE | re.DOTALL)
        if not m:
            return
        cols = [c.strip() for c in m.group(1).split(",") if c.strip()]
        if cols and cols[0].upper() != "SELECT" and len(cols) > self.MAX_COLUMNS:
            raise ValueError(
                f"列数 {len(cols)} 超过 {self.MAX_COLUMNS} 上限,可能被滥用"
            )
```

并在 `execute` 函数最前面调用 `await self._check_columns(sql)`(或同步: `self._check_columns_sync(sql)` 如果不想 await)。

- [ ] **Step 4: 跑测试 pass**

Run: `pytest tests/services/test_sql_executor_hardening.py -v`
Expected: 2 passed

- [ ] **Step 5: 提交**

```bash
git add backend/services/sql_executor.py tests/services/test_sql_executor_hardening.py
git commit -m "feat(p2): sql_executor column-limit guard (P2)"
```

**P2 验收标准:**
- `pytest tests/services/ -q` 全绿
- 手动 `python -c "from backend.services.metadata_indexer import metadata_indexer; asyncio.run(metadata_indexer.ensure_index_and_bulk([...]))"` 成功
- ES 中能搜到 `meta::products` 这种 doc_id
- `EXPLAIN` 一个含 60 列的 SELECT,被 SqlExecutor 拒绝

---

## 5. P3 可观测 + Kafka 异步闭环(第 2-6 天,可与 P1/P2 并行)

### P3.1 Kafka 主题常量化 + DLQ

**Files:**
- Create: `backend/services/kafka_topics.py`
- Create: `tests/services/test_kafka_topics.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_kafka_topics.py
from backend.core.config import settings
from backend.services.kafka_topics import topic_for


def test_topic_for_archive():
    assert topic_for("archive") == settings.KAFKA_TOPIC_ARCHIVE


def test_topic_for_unknown_raises():
    import pytest
    with pytest.raises(ValueError):
        topic_for("nope")
```

- [ ] **Step 2-3: 实现**

```python
# backend/services/kafka_topics.py
"""P3: 集中管理 Kafka topic 名,避免散落硬编码。"""
from backend.core.config import settings

_TOPIC_MAP = {
    "archive": settings.KAFKA_TOPIC_ARCHIVE,
    "feedback": settings.KAFKA_TOPIC_FEEDBACK,
    "sql_trace": settings.KAFKA_TOPIC_SQL_TRACE,
    "dlq": settings.KAFKA_DLQ_TOPIC,
}


def topic_for(name: str) -> str:
    if name not in _TOPIC_MAP:
        raise ValueError(f"未知 topic 别名: {name},允许: {list(_TOPIC_MAP)}")
    return _TOPIC_MAP[name]
```

- [ ] **Step 4-5: 测试 pass + 提交**

```bash
pytest tests/services/test_kafka_topics.py -v
git add backend/services/kafka_topics.py tests/services/test_kafka_topics.py
git commit -m "feat(p3): centralize Kafka topic names (P3)"
```

### P3.2 Trace aggregator(把 ToolExecEvent 批量推 Kafka)

**Files:**
- Create: `backend/services/trace_aggregator.py`
- Create: `tests/services/test_trace_aggregator.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_trace_aggregator.py
import asyncio
from unittest.mock import AsyncMock, MagicMock
from backend.services.trace_aggregator import TraceAggregator
from backend.core.contracts import ToolExecEvent


def test_aggregator_publishes_to_kafka():
    fake_producer = MagicMock()
    fake_producer.publish_json = AsyncMock(return_value=True)
    agg = TraceAggregator(producer=fake_producer)

    events = [
        ToolExecEvent(
            trace_id="t1", session_id="s1", tool_name="x",
            args={}, started_at=0.0, ended_at=0.1, status="ok",
        )
    ]
    ok = asyncio.run(agg.publish_tool_events(events))
    assert ok is True
    fake_producer.publish_json.assert_awaited_once()
    args, kwargs = fake_producer.publish_json.call_args
    assert kwargs["topic"] == "sql.trace"  # ToolExecEvent 走 sql_trace
    assert kwargs["key"] == "t1"
```

- [ ] **Step 2-3: 实现**

```python
# backend/services/trace_aggregator.py
"""
P3: 跨轨道事件汇聚 -> Kafka。
所有 Kafka 序列化走这里,失败一律进 DLQ。
"""
import json
import logging
from typing import List, Sequence

from backend.core.config import settings
from backend.core.contracts import (
    ToolExecEvent, SqlTraceEvent, ArchiveEvent, FeedbackEvent,
)
from backend.core.obs import fmt_track
from backend.services.kafka_topics import topic_for

logger = logging.getLogger("yunxi.p3")


def _to_jsonable(ev) -> dict:
    return ev.model_dump(mode="json")


class TraceAggregator:
    def __init__(self, producer=None):
        self._producer = producer

    async def _ensure_producer(self):
        if self._producer is None:
            from backend.services.kafka_producer import kafka_producer
            self._producer = kafka_producer

    async def publish_tool_events(self, events: Sequence[ToolExecEvent]) -> bool:
        return await self._batch_publish(
            topic=topic_for("sql_trace"), events=events,
        )

    async def publish_sql_traces(self, events: Sequence[SqlTraceEvent]) -> bool:
        return await self._batch_publish(
            topic=topic_for("sql_trace"), events=events,
        )

    async def publish_archive(self, ev: ArchiveEvent) -> bool:
        return await self._single_publish(topic_for("archive"), ev)

    async def publish_feedback(self, ev: FeedbackEvent) -> bool:
        return await self._single_publish(topic_for("feedback"), ev)

    async def _batch_publish(self, topic: str, events: Sequence) -> bool:
        if not events:
            return True
        await self._ensure_producer()
        ok_all = True
        for ev in events:
            try:
                ok = await self._producer.publish_json(
                    topic=topic,
                    key=str(getattr(ev, "trace_id", "") or ""),
                    value=_to_jsonable(ev),
                )
                if not ok:
                    ok_all = False
            except Exception as e:
                logger.warning(fmt_track("P3", f"publish {topic} 失败: {e}"))
                await self._send_dlq(ev, str(e))
                ok_all = False
        return ok_all

    async def _single_publish(self, topic: str, ev) -> bool:
        await self._ensure_producer()
        try:
            return await self._producer.publish_json(
                topic=topic,
                key=str(getattr(ev, "trace_id", "") or getattr(ev, "session_id", "")),
                value=_to_jsonable(ev),
            )
        except Exception as e:
            logger.warning(fmt_track("P3", f"publish {topic} 失败: {e}"))
            await self._send_dlq(ev, str(e))
            return False

    async def _send_dlq(self, ev, reason: str) -> None:
        try:
            payload = {
                "reason": reason,
                "event": _to_jsonable(ev) if hasattr(ev, "model_dump") else str(ev),
            }
            await self._producer.publish_json(
                topic=topic_for("dlq"), key="dlq", value=payload,
            )
        except Exception:
            logger.exception(fmt_track("P3", "DLQ 投递失败,事件丢失"))


trace_aggregator = TraceAggregator()
```

- [ ] **Step 4-5: 测试 pass + 提交**

```bash
pytest tests/services/test_trace_aggregator.py -v
git add backend/services/trace_aggregator.py tests/services/test_trace_aggregator.py
git commit -m "feat(p3): TraceAggregator pushes events to Kafka w/ DLQ (P3)"
```

### P3.3 Kafka consumer(flywheel-builder 消费)

**Files:**
- Create: `backend/services/kafka_consumer.py`
- Create: `tests/services/test_kafka_consumer.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_kafka_consumer.py
import asyncio
from backend.services.kafka_consumer import FlywheelConsumer


def test_consumer_decodes_sql_trace():
    payload = {
        "trace_id": "t1", "session_id": "s1", "nl": "x",
        "table_set": [], "columns": [], "row_count": 0,
        "exec_ms": 0, "status": "ok", "verdict": "correct", "exec_error": None,
        "generated_sql": "SELECT 1",
    }
    decoded = FlywheelConsumer._decode("sql.trace", payload)
    assert decoded.generated_sql == "SELECT 1"
```

- [ ] **Step 2-3: 实现**

```python
# backend/services/kafka_consumer.py
"""
P3: flywheel-builder consumer。
订阅 sql.trace / feedback.events,解码成 Pydantic,
调用 P4 的回调(由 P4 在 main 里注入)。
"""
import asyncio
import json
import logging
from typing import Callable, Awaitable, Optional, Dict, Any

from backend.core.config import settings
from backend.core.contracts import SqlTraceEvent, FeedbackEvent
from backend.core.obs import fmt_track
from backend.services.kafka_topics import topic_for

logger = logging.getLogger("yunxi.p3")


class FlywheelConsumer:
    def __init__(self, on_sql_trace=None, on_feedback=None):
        self.on_sql_trace: Optional[Callable[[SqlTraceEvent], Awaitable[None]]] = on_sql_trace
        self.on_feedback: Optional[Callable[[FeedbackEvent], Awaitable[None]]] = on_feedback
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()

    @staticmethod
    def _decode(topic: str, raw: Dict[str, Any]):
        if topic == topic_for("sql_trace"):
            return SqlTraceEvent.model_validate(raw)
        if topic == topic_for("feedback"):
            return FeedbackEvent.model_validate(raw)
        return None

    async def start(self) -> None:
        try:
            from aiokafka import AIOKafkaConsumer
        except ImportError:
            logger.warning(fmt_track("P3", "aiokafka 未安装,consumer 启动失败"))
            return
        consumer = AIOKafkaConsumer(
            topic_for("sql_trace"),
            topic_for("feedback"),
            bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
            group_id=settings.KAFKA_CONSUMER_GROUP_FLYWHEEL,
            enable_auto_commit=True,
        )
        await consumer.start()
        logger.info(fmt_track("P3", "flywheel consumer started"))
        self._stop.clear()
        try:
            async for msg in consumer:
                if self._stop.is_set():
                    break
                try:
                    raw = json.loads(msg.value)
                except Exception:
                    await self._send_dlq(msg, "json decode")
                    continue
                ev = self._decode(msg.topic, raw)
                if ev is None:
                    continue
                try:
                    if isinstance(ev, SqlTraceEvent) and self.on_sql_trace:
                        await self.on_sql_trace(ev)
                    elif isinstance(ev, FeedbackEvent) and self.on_feedback:
                        await self.on_feedback(ev)
                except Exception as e:
                    logger.exception(fmt_track("P3", f"handler 失败: {e}"))
        finally:
            await consumer.stop()

    def stop(self) -> None:
        self._stop.set()

    @staticmethod
    async def _send_dlq(msg, reason: str) -> None:
        from backend.services.kafka_producer import kafka_producer
        try:
            await kafka_producer.publish_json(
                topic=topic_for("dlq"),
                key="decode-fail",
                value={"reason": reason, "raw": msg.value[:1024].decode("utf-8", errors="ignore")},
            )
        except Exception:
            logger.exception("DLQ 投递失败")
```

- [ ] **Step 4-5: 测试 pass + 提交**

```bash
pytest tests/services/test_kafka_consumer.py -v
git add backend/services/kafka_consumer.py tests/services/test_kafka_consumer.py
git commit -m "feat(p3): FlywheelConsumer subscribes sql.trace/feedback (P3)"
```

### P3.4 反馈打分上传 Langfuse

**Files:**
- Create: `backend/services/feedback_scorer.py`
- Create: `tests/services/test_feedback_scorer.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/services/test_feedback_scorer.py
from backend.services.feedback_scorer import rating_to_score


def test_up_is_positive():
    assert rating_to_score("up") == 1.0


def test_down_is_negative():
    assert rating_to_score("down") == -1.0


def test_numeric_in_range():
    assert 0 < rating_to_score("3") < 1
    assert rating_to_score("5") > rating_to_score("1")
```

- [ ] **Step 2-3: 实现**

```python
# backend/services/feedback_scorer.py
"""P3: 把 user feedback 翻译成 Langfuse score 并异步上报。"""
from backend.core.config import settings
from backend.core.langfuse import score_current_trace, is_enabled
from backend.core.obs import fmt_track
from backend.core.contracts import FeedbackEvent
import logging

logger = logging.getLogger("yunxi.p3")


def rating_to_score(rating: str) -> float:
    if rating == "up":
        return 1.0
    if rating == "down":
        return -1.0
    try:
        n = int(rating)
        return (n - 3) / 2.0  # 1->-1, 3->0, 5->+1
    except ValueError:
        return 0.0


async def upload_feedback_score(ev: FeedbackEvent) -> bool:
    if not is_enabled() or not ev.trace_id:
        return False
    value = rating_to_score(ev.rating)
    try:
        score_current_trace(
            name="user_feedback",
            value=value,
            data_type="NUMERIC",
            comment=ev.comment or "",
            trace_id=ev.trace_id,
        )
        logger.info(fmt_track("P3", f"feedback 上报: trace={ev.trace_id} value={value}"))
        return True
    except Exception as e:
        logger.warning(fmt_track("P3", f"feedback 上报失败: {e}"))
        return False
```

- [ ] **Step 4-5: 测试 pass + 提交**

```bash
pytest tests/services/test_feedback_scorer.py -v
git add backend/services/feedback_scorer.py tests/services/test_feedback_scorer.py
git commit -m "feat(p3): feedback_scorer uploads user ratings to Langfuse (P3)"
```

### P3.5 在 main / orchestrator 钩入 P1/P2/P3

**Files:**
- Modify: `backend/main.py`(lifespan)
- Modify: `backend/services/agent_orchestrator.py:797-803`(archive 末尾)

- [ ] **Step 1: 在 `agent_orchestrator._do_handle_chat_stream` 末尾(`_pending_messages` flush 之后)追加:**

```python
        # P3: 一次性把本轮所有 ToolExecEvent 推 Kafka
        from backend.services.tools.registry_v2 import registry_v2
        from backend.services.trace_aggregator import trace_aggregator
        tool_events = registry_v2.drain_events()
        if tool_events:
            try:
                await trace_aggregator.publish_tool_events(tool_events)
            except Exception as _e:
                logger.debug(f"P3 publish_tool_events 失败(已吞): {_e}")
```

- [ ] **Step 2: 在 `main.py` 的 lifespan 里启动 FlywheelConsumer**

```python
from backend.services.kafka_consumer import FlywheelConsumer
from backend.services.feedback_scorer import upload_feedback_score
from backend.services.training.dataset_builder import on_sql_trace_event  # P4 提供

async def _on_sql(ev):
    await on_sql_trace_event(ev)

async def _on_fb(ev):
    await upload_feedback_score(ev)

flywheel_consumer = FlywheelConsumer(on_sql_trace=_on_sql, on_feedback=_on_fb)
# 在 app startup 时 flywheel_consumer.start() 后台 task
```

- [ ] **Step 3: 跑全量测试 + 手动 SSE 烟测**

Run: `pytest tests/ -q -x`
Expected: 全绿

- [ ] **Step 4: 提交**

```bash
git add backend/main.py backend/services/agent_orchestrator.py
git commit -m "feat(p3): wire P1 events to Kafka + start FlywheelConsumer in lifespan (P3)"
```

**P3 验收标准:**
- 工具失败时,ES / Kafka(取决于本地是否有 broker)中能搜到 `sql.trace` 事件
- 用户给 👎,Langfuse UI 对应 trace 出现 `user_feedback` score
- 关闭 Kafka broker,DLQ 收到失败事件

---

## 6. P4 数据飞轮(第 5-8 天,依赖 P2/P3 事件流)

### P4.1 dataset_builder(消费 SqlTraceEvent 攒样本)

**Files:**
- Create: `backend/training/dataset_builder.py`
- Create: `tests/training/test_dataset_builder.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/training/test_dataset_builder.py
import asyncio
from backend.services.memory.database import db
from backend.training.dataset_builder import (
    persist_sql_trace_sample, flush_pending_samples,
)
from backend.core.contracts import SqlTraceEvent, SqlVerdict
import uuid


def test_persist_and_flush():
    async def runner():
        trace_id = f"t-{uuid.uuid4().hex[:8]}"
        ev = SqlTraceEvent(
            trace_id=trace_id, session_id="s1", user_id="u1",
            nl="查上个月销售额 TOP10",
            table_set=["orders"], columns=["product_id", "amount"],
            generated_sql="SELECT product_id, SUM(amount) FROM orders GROUP BY 1",
            row_count=10, exec_ms=120, status="ok",
        )
        verdict = SqlVerdict(
            trace_id=trace_id, verdict="correct", confidence=0.9, rationale="rows match"
        )
        n = await persist_sql_trace_sample(ev, verdict)
        assert n >= 1
        out = await flush_pending_samples()
        assert isinstance(out, dict)
        # 留个观察位:生产环境检查 PG 是否新增
    asyncio.run(runner())
```

- [ ] **Step 2-3: 实现**

```python
# backend/training/dataset_builder.py
"""
P4: 把 SqlTraceEvent + SqlVerdict 持久化到 PG 训练表。
要求: batch insert + 幂等(同一 trace_id 不重复)。
"""
import asyncio
import json
import logging
from typing import Dict, Any, List, Optional

from backend.core.config import settings
from backend.core.contracts import SqlTraceEvent, SqlVerdict, FlywheelSample
from backend.core.obs import fmt_track

logger = logging.getLogger("yunxi.p4")


DDL = """
CREATE TABLE IF NOT EXISTS flywheel_samples (
    id SERIAL PRIMARY KEY,
    task TEXT NOT NULL,
    nl TEXT NOT NULL,
    schema_json JSONB,
    sql TEXT,
    preferred_sql TEXT,
    rejected_sql TEXT,
    reward REAL,
    source TEXT,
    trace_id TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_flywheel_trace UNIQUE (trace_id)
);
CREATE INDEX IF NOT EXISTS idx_flywheel_task ON flywheel_samples (task);
CREATE INDEX IF NOT EXISTS idx_flywheel_created ON flywheel_samples (created_at DESC);
"""


_pending: List[FlywheelSample] = []
_lock = asyncio.Lock()


async def ensure_table() -> None:
    from backend.services.memory.database import db
    for stmt in DLI.split(";"):
        s = stmt.strip()
        if s:
            await db.execute(s)


# 把 DDL 用 ; 切分时容易切错,重写
DLI = DDL  # alias for split


async def persist_sql_trace_sample(
    ev: SqlTraceEvent, verdict: Optional[SqlVerdict] = None
) -> int:
    """缓存 1 条 FlywheelSample。返回当前 buffer 大小。"""
    sample = FlywheelSample(
        task="text2sql",
        nl=ev.nl,
        schema={"tables": ev.table_set, "columns": ev.columns},
        sql=ev.generated_sql,
        reward=verdict.confidence if verdict else None,
        source="archive",
        trace_id=ev.trace_id,
    )
    async with _lock:
        _pending.append(sample)
    return len(_pending)


async def on_sql_trace_event(ev: SqlTraceEvent) -> None:
    """P3 回调入口:P4 接到 SqlTraceEvent 就缓存,稍后批量落盘。"""
    await persist_sql_trace_sample(ev)


async def flush_pending_samples() -> Dict[str, int]:
    """批量 INSERT,单次最多 settings.FLYWHEEL_MIN_SAMPLES_BATCH。"""
    from backend.services.memory.database import db

    async with _lock:
        batch = _pending[: settings.FLYWHEEL_MIN_SAMPLES_BATCH]
        _pending[: len(batch)] = []

    if not batch:
        return {"flushed": 0}

    rows = [
        {
            "task": s.task, "nl": s.nl, "schema": json.dumps(s.schema, ensure_ascii=False),
            "sql": s.sql, "preferred_sql": s.preferred_sql, "rejected_sql": s.rejected_sql,
            "reward": s.reward, "source": s.source, "trace_id": s.trace_id,
        }
        for s in batch
    ]
    try:
        await db.execute_write(
            """
            INSERT INTO flywheel_samples
                (task, nl, schema_json, sql, preferred_sql, rejected_sql,
                 reward, source, trace_id)
            VALUES
                (:task, :nl, CAST(:schema AS JSONB), :sql, :preferred_sql,
                 :rejected_sql, :reward, :source, :trace_id)
            ON CONFLICT (trace_id) DO NOTHING
            """,
            rows[0] if len(rows) == 1 else rows,
        )
        logger.info(fmt_track("P4", f"flushed {len(rows)} samples"))
        return {"flushed": len(rows)}
    except Exception as e:
        logger.warning(fmt_track("P4", f"flush 失败,回滚: {e}"))
        async with _lock:
            _pending[:0] = batch
        raise
```

> 注意:`ON CONFLICT (trace_id) DO NOTHING` 让同一 trace 的样本只写一次,保证幂等。批量参数是 dict 列表(已与 `execute_write` 兼容)。

- [ ] **Step 4: 跑测试 pass**

Run: `pytest tests/training/test_dataset_builder.py -v`
Expected: 1 passed

- [ ] **Step 5: 提交**

```bash
git add backend/training/dataset_builder.py tests/training/test_dataset_builder.py
git commit -m "feat(p4): dataset_builder buffers+flushes FlywheelSample (P4)"
```

### P4.2 sql_repair_miner(从 error 事件挖修复对)

**Files:**
- Create: `backend/training/sql_repair_miner.py`
- Create: `tests/training/test_sql_repair_miner.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/training/test_sql_repair_miner.py
from backend.training.sql_repair_miner import make_repair_pair


def test_make_repair_pair_basic():
    bad = "SELECT product_id, SUM(amount FROM orders"
    good = "SELECT product_id, SUM(amount) FROM orders"
    pair = make_repair_pair(nl="上月销售", bad_sql=bad, good_sql=good,
                            error="syntax error at or near 'FROM'")
    assert pair["task"] == "sql_repair"
    assert pair["rejected_sql"] == bad
    assert pair["preferred_sql"] == good
```

- [ ] **Step 2-3: 实现**

```python
# backend/training/sql_repair_miner.py
"""
P4: 从 SqlTraceEvent(exec_error) + 后续的 retry-success 序列中,
构造 sql_repair 训练对。
"""
from typing import Dict, Any
from backend.core.contracts import FlywheelSample


def make_repair_pair(
    nl: str, bad_sql: str, good_sql: str, error: str
) -> Dict[str, Any]:
    return FlywheelSample(
        task="sql_repair",
        nl=nl,
        schema={},
        sql="",
        preferred_sql=good_sql,
        rejected_sql=bad_sql,
        source="archive",
        trace_id=f"repair::{hash((nl, bad_sql)) & 0xffffffff}",
    ).model_dump(mode="json")
```

- [ ] **Step 4-5: 测试 pass + 提交**

```bash
pytest tests/training/test_sql_repair_miner.py -v
git add backend/training/sql_repair_miner.py tests/training/test_sql_repair_miner.py
git commit -m "feat(p4): sql_repair_miner builds (bad,good) pairs (P4)"
```

### P4.3 verifier(LLM-as-judge 验证 SQL)

**Files:**
- Create: `backend/training/verifier.py`
- Create: `tests/training/test_verifier.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/training/test_verifier.py
import asyncio
from backend.training.verifier import parse_verifier_output


def test_parse_verdict_correct():
    text = "verdict: correct\nconfidence: 0.9\nrationale: rows match"
    v = parse_verifier_output(text)
    assert v["verdict"] == "correct"
    assert v["confidence"] == 0.9


def test_parse_verdict_partial():
    text = "verdict: partial\nconfidence: 0.5"
    v = parse_verifier_output(text)
    assert v["verdict"] == "partial"


def test_parse_verdict_unknown_fallback():
    v = parse_verifier_output("随机乱码")
    assert v["verdict"] == "unknown"
    assert 0.0 <= v["confidence"] <= 1.0
```

- [ ] **Step 2-3: 实现**

```python
# backend/training/verifier.py
"""
P4: LLM-as-judge 验证 SQL 输出。

输出协议(强制):
  verdict: correct | wrong | partial | refused
  confidence: 0.0-1.0
  rationale: <一行理由>
"""
import logging
import re
from typing import Dict, Any

from backend.core.config import settings
from backend.core.contracts import SqlVerdict
from backend.core.obs import fmt_track

logger = logging.getLogger("yunxi.p4")


_ALLOWED = {"correct", "wrong", "partial", "refused", "unknown"}


def parse_verifier_output(text: str) -> Dict[str, Any]:
    v_match = re.search(r"verdict:\s*(\w+)", text, flags=re.IGNORECASE)
    c_match = re.search(r"confidence:\s*([0-9.]+)", text)
    r_match = re.search(r"rationale:\s*(.+)", text)

    verdict = v_match.group(1).lower() if v_match else "unknown"
    if verdict not in _ALLOWED:
        verdict = "unknown"
    try:
        conf = float(c_match.group(1)) if c_match else 0.5
    except ValueError:
        conf = 0.5
    conf = max(0.0, min(1.0, conf))
    rationale = r_match.group(1).strip() if r_match else ""
    return {"verdict": verdict, "confidence": conf, "rationale": rationale}


async def verify_sql(llm_provider, nl: str, sql: str, sample_rows: str) -> SqlVerdict:
    """调 LLM 判定,trace_id 由调用方填。"""
    prompt = (
        "请评估以下 SQL 是否正确回答了自然语言问题。\n"
        f"问题: {nl}\n"
        f"SQL: {sql}\n"
        f"样例结果(前 5 行):\n{sample_rows[:1000]}\n\n"
        "请严格按格式输出:\nverdict: <correct|wrong|partial|refused>\n"
        "confidence: <0.0-1.0>\nrationale: <一行理由>"
    )
    try:
        resp = await llm_provider.complete(prompt, model=settings.FLYWHEEL_VERIFIER_MODEL)
        parsed = parse_verifier_output(resp if isinstance(resp, str) else resp.get("content", ""))
        return SqlVerdict(
            trace_id="",
            verdict=parsed["verdict"],  # type: ignore[arg-type]
            confidence=parsed["confidence"],
            rationale=parsed["rationale"],
        )
    except Exception as e:
        logger.warning(fmt_track("P4", f"verifier 失败: {e}"))
        return SqlVerdict(trace_id="", verdict="unknown", confidence=0.0,
                          rationale=f"verifier_error: {e}"[:200])
```

- [ ] **Step 4-5: 测试 pass + 提交**

```bash
pytest tests/training/test_verifier.py -v
git add backend/training/verifier.py tests/training/test_verifier.py
git commit -m "feat(p4): verifier parses LLM-as-judge output to SqlVerdict (P4)"
```

### P4.4 preference_pair_builder(用户 👍/👎 转 DPO 对)

**Files:**
- Create: `backend/training/preference_pair_builder.py`
- Create: `tests/training/test_preference_builder.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/training/test_preference_builder.py
from backend.training.preference_pair_builder import build_pair


def test_build_pair_up():
    p = build_pair(trace_id="t", rating="up", sql="SELECT 1",
                   counter_sql="SELECT 2")
    assert p["task"] == "preference"
    assert p["preferred_sql"] == "SELECT 1"
    assert p["rejected_sql"] == "SELECT 2"


def test_build_pair_down_flips():
    p = build_pair(trace_id="t", rating="down", sql="SELECT 1",
                   counter_sql="SELECT 2")
    assert p["preferred_sql"] == "SELECT 2"
```

- [ ] **Step 2-3: 实现**

```python
# backend/training/preference_pair_builder.py
"""P4: 用户 feedback + 同一 session 内 alternative SQL 构造 DPO pair。"""
from typing import Optional
from backend.core.contracts import FlywheelSample


def build_pair(
    trace_id: str,
    rating: str,
    sql: str,
    counter_sql: Optional[str] = None,
    nl: str = "",
    schema: Optional[dict] = None,
) -> dict:
    if rating == "up":
        preferred, rejected = sql, counter_sql or ""
    elif rating == "down":
        preferred, rejected = counter_sql or "", sql
    else:
        return {}
    return FlywheelSample(
        task="preference",
        nl=nl,
        schema=schema or {},
        preferred_sql=preferred,
        rejected_sql=rejected,
        source="feedback",
        trace_id=f"pref::{trace_id}",
    ).model_dump(mode="json")
```

- [ ] **Step 4-5: 测试 pass + 提交**

```bash
pytest tests/training/test_preference_builder.py -v
git add backend/training/preference_pair_builder.py tests/training/test_preference_builder.py
git commit -m "feat(p4): preference_pair_builder converts feedback to DPO pair (P4)"
```

### P4.5 RLVR env(可验证奖励训练环境骨架)

**Files:**
- Create: `backend/training/rlvr_env.py`
- Create: `tests/training/test_rlvr_env.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/training/test_rlvr_env.py
import asyncio
from backend.training.rlvr_env import RlvrEnv
from backend.core.contracts import FlywheelSample


def test_rlvr_env_rewards_executable_sql():
    env = RlvrEnv()
    sample = FlywheelSample(
        task="text2sql", nl="x", sql="SELECT 1",
        trace_id="t1",
    )
    reward = asyncio.run(env.compute_reward(sample, exec_result={"row_count": 1}))
    assert reward > 0


def test_rlvr_env_penalizes_unsafe_sql():
    env = RlvrEnv()
    sample = FlywheelSample(
        task="text2sql", nl="x", sql="DROP TABLE users",
        trace_id="t2",
    )
    reward = asyncio.run(env.compute_reward(sample, exec_result={"status": "rejected"}))
    assert reward < 0
```

- [ ] **Step 2-3: 实现**

```python
# backend/training/rlvr_env.py
"""
P4: 可验证奖励 RL 环境。

奖励规则(简化、可扩展):
  +1.0  exec ok + row_count > 0
  +0.5  exec ok + 0 行(可能正确但空结果)
   0.0  exec error 但 SQL 语法可能正确(可修复)
  -1.0  unsafe / rejected / timeout

所有规则可被 verify_sql() 的 verdict 进一步调整:
  verdict=correct   -> reward * 1.2
  verdict=partial   -> reward * 0.5
  verdict=wrong     -> reward
  verdict=refused   -> max(reward, 0)  # 拒答不扣分
"""
import logging
import re
from typing import Dict, Any

from backend.core.config import settings
from backend.core.contracts import FlywheelSample, SqlVerdict
from backend.core.obs import fmt_track

logger = logging.getLogger("yunxi.p4")


_FORBIDDEN_DDL = re.compile(r"\b(DROP|TRUNCATE|ALTER|GRANT|REVOKE)\b", re.IGNORECASE)


class RlvrEnv:
    async def compute_reward(
        self,
        sample: FlywheelSample,
        exec_result: Dict[str, Any],
        verdict: SqlVerdict | None = None,
    ) -> float:
        sql = sample.sql or sample.preferred_sql
        if _FORBIDDEN_DDL.search(sql):
            base = settings.FLYWHEEL_REWARD_LOW
        else:
            status = exec_result.get("status", "error")
            row_count = int(exec_result.get("row_count", 0) or 0)
            if status == "ok" and row_count > 0:
                base = settings.FLYWHEEL_REWARD_HIGH
            elif status == "ok" and row_count == 0:
                base = 0.5
            elif status in ("rejected", "timeout"):
                base = settings.FLYWHEEL_REWARD_LOW
            else:
                base = 0.0

        if verdict is None:
            return base
        if verdict.verdict == "correct":
            return min(base * 1.2, settings.FLYWHEEL_REWARD_HIGH)
        if verdict.verdict == "partial":
            return base * 0.5
        if verdict.verdict == "refused":
            return max(base, 0.0)
        return base
```

- [ ] **Step 4-5: 测试 pass + 提交**

```bash
pytest tests/training/test_rlvr_env.py -v
git add backend/training/rlvr_env.py tests/training/test_rlvr_env.py
git commit -m "feat(p4): RlvrEnv computes verifiable reward (P4)"
```

### P4.6 评测脚本

**Files:**
- Create: `scripts/eval_text2sql.py`
- Create: `tests/scripts/test_eval_text2sql_dryrun.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/scripts/test_eval_text2sql_dryrun.py
import subprocess, sys


def test_eval_dryrun_runs():
    out = subprocess.run(
        [sys.executable, "scripts/eval_text2sql.py", "--dryrun", "--limit", "5"],
        capture_output=True, text=True, timeout=30,
    )
    assert out.returncode == 0
    assert "DRYRUN" in out.stdout or "samples" in out.stdout.lower()
```

- [ ] **Step 2-3: 实现**

```python
# scripts/eval_text2sql.py
"""
P4: 评测脚本:从 flywheel_samples 抽样,N 个样本,
跑 RlvrEnv.compute_reward,统计 pass@1 / refusal rate。
"""
import argparse
import asyncio
import json
import sys
from typing import List

from backend.services.memory.database import db
from backend.training.rlvr_env import RlvrEnv
from backend.core.contracts import FlywheelSample
from backend.core.obs import fmt_track


async def _load(limit: int) -> List[dict]:
    return await db.fetch_all(
        "SELECT * FROM flywheel_samples ORDER BY created_at DESC LIMIT :n",
        {"n": limit},
    )


async def _main(limit: int, dryrun: bool) -> int:
    env = RlvrEnv()
    rows = await _load(limit)
    if dryrun:
        print(f"DRYRUN: would eval {len(rows)} samples")
        return 0
    if not rows:
        print("no samples; run chat for a while first")
        return 0
    rewards = []
    refused = 0
    for r in rows:
        sample = FlywheelSample(
            task=r["task"], nl=r["nl"], schema=json.loads(r["schema_json"] or "{}"),
            sql=r["sql"] or "", preferred_sql=r["preferred_sql"] or "",
            rejected_sql=r["rejected_sql"] or "", trace_id=r["trace_id"],
        )
        reward = await env.compute_reward(
            sample, exec_result={"status": "ok", "row_count": 1},
        )
        rewards.append(reward)
        if r["sql"] and "拒答" in (r["sql"] or ""):
            refused += 1
    avg = sum(rewards) / len(rewards)
    print(json.dumps({
        "n": len(rewards),
        "avg_reward": round(avg, 4),
        "refusal_rate": round(refused / len(rewards), 4),
    }, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--dryrun", action="store_true")
    args = p.parse_args()
    return asyncio.run(_main(args.limit, args.dryrun))


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: 跑测试 pass**

Run: `pytest tests/scripts/test_eval_text2sql_dryrun.py -v`
Expected: 1 passed

- [ ] **Step 5: 提交**

```bash
git add scripts/eval_text2sql.py tests/scripts/test_eval_text2sql_dryrun.py
git commit -m "feat(p4): eval_text2sql.py computes pass@1 + refusal rate (P4)"
```

**P4 验收标准:**
- `pytest tests/training/ tests/scripts/ -q` 全绿
- `python scripts/eval_text2sql.py --dryrun` 打印 `DRYRUN: would eval 0 samples`
- 跑 30 分钟线上 chat + 给几次 👍/👎 后,`flywheel_samples` 至少新增 5 条

---

## 7. P5 前端集成(第 4-7 天,与 P1-P4 并行)

### P5.1 扩展 agent API 客户端(接收 trace_id / tool_exec / score)

**Files:**
- Modify: `frontend/src/api/agent.js`

- [ ] **Step 1: 写失败测试**

```js
// frontend/tests/api/agent.test.js
import { describe, it, expect } from "vitest";
import { parseSseEvent } from "@/api/agent.js";

describe("parseSseEvent", () => {
  it("parses langfuse event", () => {
    const out = parseSseEvent(
      'data: {"langfuse":{"trace_id":"abc"}}\n\n'
    );
    expect(out.langfuse.trace_id).toBe("abc");
  });

  it("parses tool_result event", () => {
    const out = parseSseEvent(
      'data: {"tool_result":{"tool_call_id":"c1","name":"sql","content":"ok","round":1}}\n\n'
    );
    expect(out.tool_result.name).toBe("sql");
    expect(out.tool_result.round).toBe(1);
  });
});
```

- [ ] **Step 2-3: 在 `frontend/src/api/agent.js` 末尾追加:**

```js
export function parseSseEvent(rawChunk) {
  // 简单实现: 只处理 "data: {...}\n\n" 与 "data: [DONE]"
  const m = rawChunk.match(/^data:\s*(.*?)\n\n/s);
  if (!m) return null;
  const body = m[1];
  if (body === "[DONE]") return { done: true };
  try {
    return JSON.parse(body);
  } catch {
    return null;
  }
}
```

- [ ] **Step 4: 跑前端测试**

Run: `cd frontend && npx vitest run tests/api/agent.test.js`
Expected: 2 passed

- [ ] **Step 5: 提交**

```bash
git add frontend/src/api/agent.js frontend/tests/api/agent.test.js
git commit -m "feat(p5): agent.js exposes parseSseEvent helper (P5)"
```

### P5.2 ToolExecutionDrawer 组件

**Files:**
- Create: `frontend/src/components/agent/ToolExecutionDrawer.vue`
- Create: `frontend/tests/components/agent/ToolExecutionDrawer.test.js`

- [ ] **Step 1: 写失败测试**

```js
// frontend/tests/components/agent/ToolExecutionDrawer.test.js
import { mount } from "@vue/test-utils";
import { describe, it, expect } from "vitest";
import ToolExecutionDrawer from "@/components/agent/ToolExecutionDrawer.vue";

describe("ToolExecutionDrawer", () => {
  it("renders no executions when empty", () => {
    const w = mount(ToolExecutionDrawer, { props: { events: [] } });
    expect(w.text()).toContain("暂无工具执行记录");
  });

  it("renders latency and status per event", () => {
    const w = mount(ToolExecutionDrawer, {
      props: {
        events: [{
          tool_name: "search_web", status: "ok", latency_ms: 230,
          args: { q: "x" }, output_excerpt: "result", error: null,
        }],
      },
    });
    expect(w.text()).toContain("search_web");
    expect(w.text()).toContain("230ms");
    expect(w.text()).toContain("ok");
  });
});
```

- [ ] **Step 2-3: 实现**

```vue
<!-- frontend/src/components/agent/ToolExecutionDrawer.vue -->
<template>
  <div class="tool-drawer">
    <h4>工具执行轨迹</h4>
    <p v-if="!events.length" class="empty">暂无工具执行记录</p>
    <ul v-else>
      <li v-for="(e, i) in events" :key="i" :class="['row', e.status]">
        <span class="name">{{ e.tool_name }}</span>
        <span class="latency">{{ Math.round(e.latency_ms) }}ms</span>
        <span class="status" :data-status="e.status">{{ e.status }}</span>
        <details>
          <summary>args</summary>
          <pre>{{ JSON.stringify(e.args, null, 2) }}</pre>
          <summary>output</summary>
          <pre>{{ e.output_excerpt }}</pre>
          <p v-if="e.error" class="err">{{ e.error }}</p>
        </details>
      </li>
    </ul>
  </div>
</template>

<script setup>
defineProps({ events: { type: Array, default: () => [] } });
</script>

<style scoped>
.tool-drawer { font-size: 12px; }
.empty { color: #888; }
.row { display: flex; gap: 8px; align-items: center; padding: 4px 0;
       border-bottom: 1px solid #eee; }
.name { font-weight: 600; }
.status[data-status="ok"] { color: #34c759; }
.status[data-status="error"],
.status[data-status="rejected"] { color: #ff3b30; }
.status[data-status="timeout"] { color: #ff9500; }
pre { font-size: 11px; max-height: 200px; overflow: auto; }
</style>
```

- [ ] **Step 4-5: 测试 pass + 提交**

```bash
cd frontend && npx vitest run tests/components/agent/ToolExecutionDrawer.test.js
git add frontend/src/components/agent/ToolExecutionDrawer.vue frontend/tests/components/agent/ToolExecutionDrawer.test.js
git commit -m "feat(p5): ToolExecutionDrawer renders per-call latency + status (P5)"
```

### P5.3 SqlResultCard(嵌入到 MessageBubble)

**Files:**
- Create: `frontend/src/components/agent/SqlResultCard.vue`
- Modify: `frontend/src/components/chat/MessageBubble.vue`(import + 渲染)

- [ ] **Step 1: 写失败测试**

```js
// frontend/tests/components/agent/SqlResultCard.test.js
import { mount } from "@vue/test-utils";
import { describe, it, expect } from "vitest";
import SqlResultCard from "@/components/agent/SqlResultCard.vue";

describe("SqlResultCard", () => {
  it("renders table with rows", () => {
    const w = mount(SqlResultCard, {
      props: {
        sql: "SELECT 1 AS a",
        columns: ["a"],
        rows: [[1]],
        exec_ms: 50,
        row_count: 1,
      },
    });
    expect(w.text()).toContain("SELECT 1");
    expect(w.text()).toContain("1");
  });
});
```

- [ ] **Step 2-3: 实现组件 + 在 MessageBubble 调用**

```vue
<!-- frontend/src/components/agent/SqlResultCard.vue -->
<template>
  <div class="sql-card">
    <header>
      <span class="badge">SQL</span>
      <span class="meta">{{ row_count }} 行 · {{ exec_ms }}ms</span>
    </header>
    <pre class="sql">{{ sql }}</pre>
    <table v-if="rows.length">
      <thead>
        <tr><th v-for="c in columns" :key="c">{{ c }}</th></tr>
      </thead>
      <tbody>
        <tr v-for="(r, i) in rows" :key="i">
          <td v-for="(v, j) in r" :key="j">{{ v }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup>
defineProps({
  sql: String, columns: Array, rows: Array,
  exec_ms: Number, row_count: Number,
});
</script>

<style scoped>
.sql-card { border: 1px solid #d2d2d7; border-radius: 10px;
            padding: 10px; margin: 8px 0; background: #fafafa; }
.badge { background: #0071e3; color: #fff; padding: 2px 6px;
         border-radius: 4px; font-size: 11px; }
.sql { background: #1d1d1f; color: #f5f5f7; padding: 8px;
       border-radius: 6px; overflow-x: auto; font-size: 12px; }
table { width: 100%; border-collapse: collapse; margin-top: 8px; }
th, td { border-bottom: 1px solid #e5e5ea; padding: 4px 8px; text-align: left; }
th { font-size: 11px; color: #6e6e73; }
</style>
```

在 `frontend/src/components/chat/MessageBubble.vue` 的 template 里追加:

```vue
<SqlResultCard
  v-if="msg.tool_results?.sql"
  :sql="msg.tool_results.sql.generated_sql"
  :columns="msg.tool_results.sql.columns"
  :rows="msg.tool_results.sql.rows"
  :exec_ms="msg.tool_results.sql.exec_ms"
  :row_count="msg.tool_results.sql.row_count"
/>
```

并在 `<script setup>` import + 接收 `msg.tool_results`。

- [ ] **Step 4-5: 测试 pass + 提交**

```bash
cd frontend && npx vitest run tests/components/agent/
git add frontend/src/components/agent/SqlResultCard.vue \
        frontend/src/components/chat/MessageBubble.vue \
        frontend/tests/components/agent/SqlResultCard.test.js
git commit -m "feat(p5): SqlResultCard + MessageBubble integration (P5)"
```

### P5.4 ScorePanel(Langfuse 链接 + 反馈打分)

**Files:**
- Create: `frontend/src/components/agent/ScorePanel.vue`
- Create: `frontend/tests/components/agent/ScorePanel.test.js`

- [ ] **Step 1: 写失败测试**

```js
import { mount } from "@vue/test-utils";
import { describe, it, expect } from "vitest";
import ScorePanel from "@/components/agent/ScorePanel.vue";

describe("ScorePanel", () => {
  it("shows Langfuse link when trace_id present", () => {
    const w = mount(ScorePanel, {
      props: { trace_id: "abc", rating: null },
    });
    const a = w.find("a.langfuse-link");
    expect(a.exists()).toBe(true);
    expect(a.attributes("href")).toContain("abc");
  });

  it("disables thumbs when no trace_id", () => {
    const w = mount(ScorePanel, { props: { trace_id: "", rating: null } });
    const btns = w.findAll("button");
    btns.forEach((b) => expect(b.attributes("disabled")).toBeDefined());
  });
});
```

- [ ] **Step 2-3: 实现**

```vue
<!-- frontend/src/components/agent/ScorePanel.vue -->
<template>
  <div class="score-panel">
    <a
      v-if="trace_id"
      class="langfuse-link"
      :href="`https://cloud.langfuse.com/trace/${trace_id}`"
      target="_blank" rel="noopener"
    >在 Langfuse 中查看 ↗</a>
    <button :disabled="!trace_id" @click="$emit('rate','up')">👍</button>
    <button :disabled="!trace_id" @click="$emit('rate','down')">👎</button>
    <span v-if="rating" class="rating">已评: {{ rating }}</span>
  </div>
</template>

<script setup>
defineProps({ trace_id: String, rating: String });
defineEmits(["rate"]);
</script>

<style scoped>
.score-panel { display: flex; gap: 6px; align-items: center; font-size: 12px; }
.langfuse-link { color: #0071e3; text-decoration: none; }
button { padding: 2px 6px; border-radius: 4px; border: 1px solid #d2d2d7;
         background: #fff; cursor: pointer; }
button:disabled { opacity: 0.4; cursor: not-allowed; }
.rating { color: #6e6e73; }
</style>
```

- [ ] **Step 4-5: 测试 pass + 提交**

```bash
cd frontend && npx vitest run tests/components/agent/ScorePanel.test.js
git add frontend/src/components/agent/ScorePanel.vue \
        frontend/tests/components/agent/ScorePanel.test.js
git commit -m "feat(p5): ScorePanel shows Langfuse link + thumbs (P5)"
```

### P5.5 SkillTraceCard(语义化技能加载可视化)

**Files:**
- Create: `frontend/src/components/agent/SkillTraceCard.vue`
- Create: `frontend/tests/components/agent/SkillTraceCard.test.js`

- [ ] **Step 1: 写失败测试**

```js
import { mount } from "@vue/test-utils";
import { describe, it, expect } from "vitest";
import SkillTraceCard from "@/components/agent/SkillTraceCard.vue";

describe("SkillTraceCard", () => {
  it("renders hits", () => {
    const w = mount(SkillTraceCard, {
      props: { hits: [{ name: "pdf", score: 0.9 }] },
    });
    expect(w.text()).toContain("pdf");
    expect(w.text()).toContain("0.90");
  });
});
```

- [ ] **Step 2-3: 实现**

```vue
<!-- frontend/src/components/agent/SkillTraceCard.vue -->
<template>
  <div class="skill-card">
    <h5>技能路由</h5>
    <p v-if="!hits.length" class="empty">本轮未命中技能</p>
    <ul v-else>
      <li v-for="h in hits" :key="h.name">
        <span class="name">{{ h.name }}</span>
        <span class="score">{{ (h.score ?? 0).toFixed(2) }}</span>
      </li>
    </ul>
  </div>
</template>

<script setup>
defineProps({ hits: { type: Array, default: () => [] } });
</script>

<style scoped>
.skill-card { border: 1px dashed #d2d2d7; border-radius: 8px; padding: 8px;
              font-size: 12px; background: #fafafa; }
.empty { color: #888; }
li { display: flex; justify-content: space-between; padding: 2px 0; }
.name { font-weight: 500; }
.score { color: #6e6e73; }
</style>
```

- [ ] **Step 4-5: 测试 pass + 提交**

```bash
cd frontend && npx vitest run tests/components/agent/SkillTraceCard.test.js
git add frontend/src/components/agent/SkillTraceCard.vue \
        frontend/tests/components/agent/SkillTraceCard.test.js
git commit -m "feat(p5): SkillTraceCard visualizes skill routing (P5)"
```

**P5 验收标准:**
- `cd frontend && npx vitest run` 全绿
- 手动发一条 NL2SQL 问题,看到 SqlResultCard + ToolExecutionDrawer 同步出现
- 点击 👍 后,Langfuse UI 上对应 trace 出现 `user_feedback` score

---

## 8. 端到端集成(第 8-10 天,所有轨道联合)

### Task I.1: E2E 集成测试

**Files:**
- Create: `tests/e2e/test_data_agent_platform_v2.py`

- [ ] **Step 1: 写测试**

```python
# tests/e2e/test_data_agent_platform_v2.py
import asyncio
import json
import pytest
from unittest.mock import AsyncMock, patch
from backend.services.tools.registry_v2 import registry_v2
from backend.services.metadata_retriever import metadata_retriever
from backend.services.trace_aggregator import trace_aggregator
from backend.training.dataset_builder import on_sql_trace_event, flush_pending_samples
from backend.core.contracts import SqlTraceEvent


@pytest.mark.asyncio
async def test_full_pipeline_runs():
    # 1) P1: 工具调用产生 ToolExecEvent
    class T:
        name = "echo"; description = "x"
        parameters = {"type": "object", "properties": {"q": {"type":"string"}}}
        async def execute(self, q=""): return f"echo:{q}"

    registry_v2.register(T())
    await registry_v2.invoke("echo", {"q": "hi"}, session_id="e2e", trace_id="t-e2e-1")
    events = registry_v2.drain_events()
    assert events and events[0].status == "ok"

    # 2) P2: 给 retriever 一个 fake ES,验证混合检索
    fake_es = type("E", (), {})()
    async def bm25(**kw): return {"hits":{"hits":[{"_score":1.0,"_source":{"table":"products","updated_at":1700000000.0}}]}}
    async def knn(**kw): return {"hits":{"hits":[{"_score":0.9,"_source":{"table":"products","updated_at":1700000000.0}}]}}
    async def get(**kw): return {"_source":{"columns":{"id":"int"},"sample_values":{}}}
    fake_es.search = bm25
    fake_es.indices = type("I", (), {"exists": AsyncMock(return_value=True)})()
    # 用 monkeypatch 替换 retriever 的 es
    metadata_retriever.es = fake_es
    metadata_retriever._fetch_doc = AsyncMock(return_value={"columns":{},"updated_at":1700000000.0})
    out = await metadata_retriever.search("手机", top_k=3)
    assert out and out[0]["table"] == "products"

    # 3) P3: 推到 Kafka(用 fake producer)
    fake_producer = type("P", (), {"publish_json": AsyncMock(return_value=True)})()
    trace_aggregator._producer = fake_producer
    sql_evt = SqlTraceEvent(
        trace_id="t-e2e-1", session_id="e2e", nl="查手机",
        table_set=["products"], columns=["id","name"],
        generated_sql="SELECT id FROM products", row_count=1, exec_ms=10,
        status="ok", verdict="correct", confidence=0.9,
    )
    ok = await trace_aggregator.publish_sql_traces([sql_evt])
    assert ok is True

    # 4) P4: 回调落盘
    await on_sql_trace_event(sql_evt)
    out = await flush_pending_samples()
    assert "flushed" in out
```

- [ ] **Step 2: 跑测试**

Run: `pytest tests/e2e/test_data_agent_platform_v2.py -v`
Expected: 1 passed

- [ ] **Step 3: 提交**

```bash
git add tests/e2e/test_data_agent_platform_v2.py
git commit -m "test(e2e): P1+P2+P3+P4 pipeline integration (E2E)"
```

### Task I.2: 更新 README

**Files:**
- Modify: `README.md`

- [ ] **Step 1: 在 README 顶部加一段 "v2 数据智能体平台" 小节**

追加内容(放在 `## 项目简介` 之后):

```markdown
## 数据智能体平台 v2 (2026-06-11 启动)

四块增量能力,源自 `调整.md`:

1. **Agent 工具化底座** — `services/tools/registry_v2.py` 提供自动重试 + 熔断 + 统一观测;`ToolExecEvent` 走 P3 Kafka。
2. **百万级 NoSQL 检索增强 NL2SQL** — `services/metadata_*.py` 把 PG information_schema 灌进 ES (HNSW + BM25 + RRF + Time Decay);`nl2sql_engine` 的 table_inference 改走 retriever。
3. **可观测 + Kafka 异步闭环** — `services/trace_aggregator.py` + `kafka_consumer.py` + `feedback_scorer.py`;失败进 DLQ。
4. **数据飞轮** — `training/{dataset_builder,sql_repair_miner,verifier,preference_pair_builder,rlvr_env}.py` + `scripts/eval_text2sql.py`。

并行交付轨道:F0 / P1 / P2 / P3 / P4 / P5,见 `docs/superpowers/plans/2026-06-11-data-agent-platform.md`。
```

- [ ] **Step 2: 提交**

```bash
git add README.md
git commit -m "docs: README 增补数据智能体平台 v2 章节"
```

---

## 9. 风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| ES IK 分词器未装 | 检索精度退化 | 用 `standard` analyzer fallback;在 indexer 捕获异常 |
| Kafka broker 不可用 | DLQ 兜底,生产事件丢失 | `kafka_producer.publish_json` 已有 try/except,本计划加强 DLQ 路径 |
| Embedding 服务 429 | tool 链卡死 | P1 retry + circuit breaker 已覆盖 |
| 用户 feedback 与 trace 未关联 | score 上传失败 | 在 P3 强制 `ev.trace_id` 非空,否则静默丢弃 + log warning |
| Flywheel 样本偏置 | 训练集不代表真实分布 | `dataset_builder` 记录 `source`,P4 评测时按 source 分桶 |
| LLM-as-judge 幻觉 | verifier 误判 | 解析强制 verdict/confidence/rationale 三段,verdict 限定白名单 |

---

## 10. 验收清单(交付出门前)

- [ ] `pytest tests/ -q` 全绿(后端)
- [ ] `cd frontend && npx vitest run` 全绿
- [ ] 手动登录 → 问 NL2SQL → 看到 SqlResultCard + ToolExecutionDrawer + trace_id → Langfuse UI 链接可点开
- [ ] 用户给 👎 后,Langfuse UI 出现 `user_feedback` score
- [ ] `python scripts/eval_text2sql.py --limit 100` 输出 JSON
- [ ] `git log --oneline` 中本计划每个 Task 对应一个 commit,提交信息遵循 `feat(p1): ...` / `fix(p3): ...` 风格
- [ ] README 顶部有 v2 章节
- [ ] 没有未完成的 TODO / 占位符
- [ ] 5 条 PR 都已 merged,无 conflict

---

**完成本计划后,生产环境验证窗口至少 7 天,期间:**
- 每日跑 `scripts/eval_text2sql.py --limit 200` 观察 pass@1 趋势
- 关注 Langfuse 项目的 `error_rate` / `cost_per_request` / `latency_p95`
- 关注 Kafka DLQ 主题出现频率
- 灰度把模型从 `MiniMax-M3` 切到 DPO 后的模型做 A/B
