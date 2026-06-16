"""
测试 AgentOrchestrator._stream_t2sql_answer 的 8-stage trace 输出。

背景: P13 retail ChatBI 端到端,chat 路径会在 retail 域问题上走 T2SQL 旁路
(_stream_t2sql_answer),前端需要详细的 trace 时间轴来渲染"思考过程"。
本次改造要求该函数输出 8 个 stage 的 trace,跟 LLM 主路径帧结构对齐。

不依赖真实 PG/Redis —— 用 monkeypatch 替换 query_orchestrator.process
返一个伪造的 QueryOrchestratorResult。
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncGenerator, Dict, List

import pytest


# ---------------------------------------------------------------------------
# 假数据工厂
# ---------------------------------------------------------------------------


def _make_fake_result(channel: str = "retail_template", row_count: int = 1):
    """构造一个跟 backend.text2sql.orchestrator.QueryOrchestratorResult
    形状一致的 SimpleNamespace,够 _stream_t2sql_answer 取字段用。
    """
    from types import SimpleNamespace

    ror = SimpleNamespace(
        columns=["product_id", "product_name", "available_qty"],
        rows=[{
            "product_id": 1,
            "product_name": "极光 Lite 2762 大 曜石黑 尊享礼盒",
            "available_qty": 2812,
        }] if row_count > 0 else [],
        row_count=row_count,
        execution_time_ms=12,
        truncated=False,
        markdown_table="| product_id | ... |\n|---|---|\n| 1 | 极光 ... |",
        summary="命中 1 条",
    )

    def _ror_dump():
        return {
            "columns": ror.columns,
            "rows": ror.rows,
            "row_count": ror.row_count,
            "execution_time_ms": ror.execution_time_ms,
            "truncated": ror.truncated,
            "markdown_table": ror.markdown_table,
            "summary": ror.summary,
        }

    ror.model_dump = _ror_dump  # type: ignore[attr-defined]

    rendered = SimpleNamespace(
        text="查询结果:product_id=1, available_qty=2812件。",
        data={"sample": "ok"},
        confidence=0.95 if row_count > 0 else 0.0,
        sql_status="executed" if row_count > 0 else "no_table",
    )

    def _rendered_dump():
        return {
            "text": rendered.text,
            "data": rendered.data,
            "confidence": rendered.confidence,
            "sql_status": rendered.sql_status,
        }

    rendered.model_dump = _rendered_dump  # type: ignore[attr-defined]

    verdict = SimpleNamespace(
        verdict="ok" if row_count > 0 else "empty",
        confidence=0.95 if row_count > 0 else 0.8,
        rationale=f"校验通过:{row_count} 行 × 3 列" if row_count > 0 else "未匹配到业务实体或表",
    )
    return SimpleNamespace(
        request_id="fake-req",
        state="ANSWER_RENDERED",
        channel=channel,
        original_question="极光 Lite 2762 库存",
        normalized_question="极光 Lite 2762 库存",
        matched_entities=[],
        retrieved_nodes=[],
        selected_tables=[],
        selected_columns=[],
        selected_metrics=[],
        join_path=[],
        generated_sql=(
            "SELECT p.product_id, p.product_name, COALESCE(SUM(i.available_quantity), 0) "
            "AS available_qty\nFROM product p\nLEFT JOIN inventory i "
            "ON i.product_id = p.product_id\n"
            "WHERE p.short_name = '极光 Lite 2762'\nGROUP BY p.product_id, p.product_name\nLIMIT 100;"
        ),
        final_sql="",
        read_only_result=ror,
        verdict=verdict,
        rendered=rendered,
        latency_detail={
            "normalize_ms": 0.04,
            "graph_ms": 0.31,
            "generate_ms": 1.1,
            "validate_ms": 33.03,
            "execute_ms": 12.0,
            "validate_result_ms": 0.03,
            "render_ms": 0.01,
            "total_ms": 47.46,
        },
        error_type=None,
        error_message=None,
        graph_version="",
        model_name="",
        repair_attempt=0,
    )


class _FakeMemory:
    """接住 _stream_t2sql_answer 末尾的 add_messages_bulk,不真写。"""

    def __init__(self):
        self.calls: List[Dict[str, Any]] = []

    async def add_messages_bulk(self, *, user_id: str, session_id: str, msgs: List[Dict[str, Any]]):
        self.calls.append({"user_id": user_id, "session_id": session_id, "msgs": list(msgs)})


class _FakeOrchestrator:
    def __init__(self, result):
        self._result = result
        self.process_calls: List[Dict[str, Any]] = []

    async def process(self, **kwargs):
        self.process_calls.append(kwargs)
        return self._result


# ---------------------------------------------------------------------------
# 辅助:把 SSE 流收集成结构化 frames
# ---------------------------------------------------------------------------


async def _collect_frames(gen: AsyncGenerator[str, None]) -> List[Dict[str, Any]]:
    frames: List[Dict[str, Any]] = []
    async for raw in gen:
        if not raw.startswith("data: "):
            continue
        payload = raw[len("data: "):].rstrip("\n")
        if payload == "[DONE]":
            frames.append({"_done": True})
            continue
        try:
            frames.append(json.loads(payload))
        except json.JSONDecodeError:
            frames.append({"_raw": payload})
    return frames


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------


def _build_orchestrator(channel: str = "retail_template", row_count: int = 1):
    """构造一个带假依赖的 AgentOrchestrator(不走真实初始化)。"""
    from backend.services.agent_orchestrator import AgentOrchestrator

    fake_result = _make_fake_result(channel=channel, row_count=row_count)
    fake_orch = _FakeOrchestrator(fake_result)
    fake_mem = _FakeMemory()

    # 不调 __init__:直接挂属性,绕开 llm/memory/assembler 真实初始化
    inst = AgentOrchestrator.__new__(AgentOrchestrator)
    inst.memory = fake_mem  # type: ignore[attr-defined]
    inst.llm = None  # type: ignore[attr-defined]
    inst.assembler = None  # type: ignore[attr-defined]
    inst.retriever = None  # type: ignore[attr-defined]
    return inst, fake_orch, fake_mem, fake_result


@pytest.mark.asyncio
async def test_t2sql_bypass_emits_eight_stage_trace(monkeypatch):
    """核心契约: _stream_t2sql_answer 必须按序 yield 8 个 trace stage。"""
    inst, fake_orch, fake_mem, _ = _build_orchestrator()

    # 替换 query_orchestrator 模块内的 process
    import backend.text2sql.orchestrator as orch_mod

    async def fake_process(**kwargs):
        return await fake_orch.process(**kwargs)

    monkeypatch.setattr(orch_mod.query_orchestrator, "process", fake_process)

    frames = await _collect_frames(
        inst._stream_t2sql_answer(session_id="sess-test-1", prompt="极光 Lite 2762 库存", user_id="u-test")
    )

    # 抽 trace 帧,按 yield 顺序
    trace_frames = [f["trace"] for f in frames if "trace" in f and isinstance(f["trace"], dict) and "stage" in f["trace"]]
    stages = [t["stage"] for t in trace_frames]

    expected_stages = [
        "intent_classify",
        "slot_extract",
        "plan",
        "sql_generate",
        "sql_validate",
        "execute",
        "render",
        "reasoning_end",
    ]
    assert stages == expected_stages, f"trace 阶段顺序不对, 实际={stages}"


@pytest.mark.asyncio
async def test_t2sql_bypass_trace_frames_use_unified_shape(monkeypatch):
    """所有 trace 帧必须用统一的 round=1 / title="第 1 轮推理" 结构(对齐 LLM 路径)。"""
    inst, fake_orch, fake_mem, _ = _build_orchestrator()
    import backend.text2sql.orchestrator as orch_mod

    async def fake_process(**kwargs):
        return await fake_orch.process(**kwargs)

    monkeypatch.setattr(orch_mod.query_orchestrator, "process", fake_process)

    frames = await _collect_frames(
        inst._stream_t2sql_answer(session_id="sess-test-2", prompt="极光 Lite 2762 库存", user_id="u-test")
    )
    trace_frames = [f["trace"] for f in frames if "trace" in f and "stage" in f["trace"]]

    assert len(trace_frames) == 8
    for t in trace_frames:
        assert t["round"] == 1, f"stage={t['stage']} round != 1"
        assert t["title"] == "第 1 轮推理", f"stage={t['stage']} title != '第 1 轮推理'"
        assert t["status"] == "success"
        assert isinstance(t["content"], str) and t["content"]


@pytest.mark.asyncio
async def test_t2sql_bypass_render_frame_has_row_preview(monkeypatch):
    """render 帧必须含 样例行(前 N 条) + 列名(用户原话要求)。"""
    inst, fake_orch, fake_mem, _ = _build_orchestrator(row_count=1)
    import backend.text2sql.orchestrator as orch_mod

    async def fake_process(**kwargs):
        return await fake_orch.process(**kwargs)

    monkeypatch.setattr(orch_mod.query_orchestrator, "process", fake_process)

    frames = await _collect_frames(
        inst._stream_t2sql_answer(session_id="sess-test-3", prompt="极光 Lite 2762 库存", user_id="u-test")
    )
    render_frame = next(
        f["trace"] for f in frames if "trace" in f and f["trace"].get("stage") == "render"
    )
    payload = json.loads(render_frame["content"])

    # 用户原话: 加「一行预览」+「口径说明」入 render stage
    assert "样例行(前 3 条)" in payload
    preview = payload["样例行(前 3 条)"]
    assert "列" in preview and "行" in preview
    assert preview["列"] == ["product_id", "product_name", "available_qty"]
    assert preview["行"] == [{
        "product_id": 1,
        "product_name": "极光 Lite 2762 大 曜石黑 尊享礼盒",
        "available_qty": 2812,
    }]

    # 口径: 模板通道下 selected_metrics 为空,会兜底成"实时业务口径(零售模板通道)"
    assert payload["口径"] == ["实时业务口径(零售模板通道)"]
    # 数据源表: 从 SQL 反解出 product + inventory
    assert set(payload["数据源表"]) == {"product", "inventory"}


@pytest.mark.asyncio
async def test_t2sql_bypass_execute_frame_reports_row_count_and_tables(monkeypatch):
    """execute 帧要含 row_count / 耗时 / 命中表(从 SQL 反解)。"""
    inst, fake_orch, fake_mem, _ = _build_orchestrator(row_count=1)
    import backend.text2sql.orchestrator as orch_mod

    async def fake_process(**kwargs):
        return await fake_orch.process(**kwargs)

    monkeypatch.setattr(orch_mod.query_orchestrator, "process", fake_process)

    frames = await _collect_frames(
        inst._stream_t2sql_answer(session_id="sess-test-4", prompt="极光 Lite 2762 库存", user_id="u-test")
    )
    exec_frame = next(
        f["trace"] for f in frames if "trace" in f and f["trace"].get("stage") == "execute"
    )
    payload = json.loads(exec_frame["content"])
    assert payload["row_count"] == 1
    assert payload["耗时_ms"] >= 0
    assert set(payload["命中表"]) == {"product", "inventory"}


@pytest.mark.asyncio
async def test_t2sql_bypass_zero_row_render_preview_is_empty(monkeypatch):
    """0 行用例: render 帧的样例行必须为空,不报错; sql_status='no_table'。"""
    inst, fake_orch, fake_mem, _ = _build_orchestrator(row_count=0)
    import backend.text2sql.orchestrator as orch_mod

    async def fake_process(**kwargs):
        return await fake_orch.process(**kwargs)

    monkeypatch.setattr(orch_mod.query_orchestrator, "process", fake_process)

    frames = await _collect_frames(
        inst._stream_t2sql_answer(session_id="sess-test-5", prompt="ZZZ 不存在 999 库存", user_id="u-test")
    )
    render_frame = next(
        f["trace"] for f in frames if "trace" in f and f["trace"].get("stage") == "render"
    )
    payload = json.loads(render_frame["content"])
    # 0 行时,列名仍存在(从 SQL schema 推),但行内容空
    assert payload["样例行(前 3 条)"]["列"] == ["product_id", "product_name", "available_qty"]
    assert payload["样例行(前 3 条)"]["行"] == []
    assert payload["置信度"] == 0.0
    assert payload["sql_status"] == "no_table"

    # sql_validate 帧 verdict='empty'
    val_frame = next(
        f["trace"] for f in frames if "trace" in f and f["trace"].get("stage") == "sql_validate"
    )
    val_payload = json.loads(val_frame["content"])
    assert val_payload["verdict"] == "empty"


@pytest.mark.asyncio
async def test_t2sql_bypass_messages_persisted_to_memory(monkeypatch):
    """_push_trace 必须把每条 trace 也写入 pending_messages,落库时 8 条都在。"""
    inst, fake_orch, fake_mem, _ = _build_orchestrator()
    import backend.text2sql.orchestrator as orch_mod

    async def fake_process(**kwargs):
        return await fake_orch.process(**kwargs)

    monkeypatch.setattr(orch_mod.query_orchestrator, "process", fake_process)

    frames = await _collect_frames(
        inst._stream_t2sql_answer(session_id="sess-test-6", prompt="极光 Lite 2762 库存", user_id="u-test")
    )
    # 流跑完,add_messages_bulk 已被调用 1 次
    assert len(fake_mem.calls) == 1
    persisted = fake_mem.calls[0]["msgs"]

    # user / 8 trace / assistant = 10 条
    roles = [m["role"] for m in persisted]
    assert roles[0] == "user"
    assert roles[-1] == "assistant"
    trace_msgs = [m for m in persisted if m["role"] == "trace"]
    assert len(trace_msgs) == 8
    # 8 条 trace 的 name 必须严格按 stage 顺序
    assert [m["name"] for m in trace_msgs] == [
        "intent_classify",
        "slot_extract",
        "plan",
        "sql_generate",
        "sql_validate",
        "execute",
        "render",
        "reasoning_end",
    ]


@pytest.mark.asyncio
async def test_t2sql_bypass_final_metrics_frame(monkeypatch):
    """最后必须 yield 一次 metrics + 一次 content + [DONE]。"""
    inst, fake_orch, fake_mem, _ = _build_orchestrator()
    import backend.text2sql.orchestrator as orch_mod

    async def fake_process(**kwargs):
        return await fake_orch.process(**kwargs)

    monkeypatch.setattr(orch_mod.query_orchestrator, "process", fake_process)

    frames = await _collect_frames(
        inst._stream_t2sql_answer(session_id="sess-test-7", prompt="极光 Lite 2762 库存", user_id="u-test")
    )
    # 最后一帧必须是 [DONE]
    assert frames[-1] == {"_done": True}
    # metrics 必须出现
    metrics_frames = [f for f in frames if "metrics" in f]
    assert len(metrics_frames) == 1
    m = metrics_frames[0]["metrics"]
    assert m["channel"] == "retail_template"
    assert m["state"] == "ANSWER_RENDERED"
    assert m["latency"]["total_ms"] == 47.46
    # content 必须出现
    content_frames = [f for f in frames if "content" in f and "metrics" not in f]
    assert len(content_frames) == 1
    assert "2812" in content_frames[0]["content"]
