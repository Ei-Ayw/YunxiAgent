"""
E2E: 5 条轨道联合流水线冒烟测试。
- 不打真实 Kafka/PG,全部用 in-memory fake。
- 验证 P1 工具执行 → P3 推送 → P4 dataset 缓冲 完整链路。
- 验证 P2 metadata_store 元数据形状。
- 验证 P4 评测脚本可被 import。
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch


def test_metadata_doc_to_es_shape_is_stable():
    """P2 + F0 契约:MetaDoc 输出字段集合与后续 ES 灌库一致。"""
    from backend.services.metadata_store import MetaDoc

    doc = MetaDoc(
        doc_id="meta::orders",
        table="orders",
        columns={"id": "integer", "amount": "numeric", "user_id": "text"},
        sample_values={"user_id": ["u1", "u2"]},
    )
    body = doc.to_es_body()
    assert set(body.keys()) >= {"doc_id", "table", "columns", "sample_values", "text_blob", "updated_at"}
    assert body["table"] == "orders"


def test_p1_registry_v2_invokes_and_records_event():
    """P1: ToolRegistryV2 工具执行 → ToolExecEvent 落在 buffer。"""
    from backend.services.tools.registry_v2 import ToolRegistryV2
    from backend.core.contracts import ToolExecEvent

    reg = ToolRegistryV2()

    class EchoTool:
        name = "echo_v2"
        description = "echo"
        parameters = {"type": "object", "properties": {"q": {"type": "string"}}}

        async def execute(self, q: str = "") -> str:
            return f"echo:{q}"

    reg.register(EchoTool())
    out = asyncio.run(reg.invoke("echo_v2", {"q": "hi"}, session_id="e2e", trace_id="t-e2e"))
    assert "echo:hi" in out
    events = reg.drain_events()
    assert len(events) == 1
    assert isinstance(events[0], ToolExecEvent)
    assert events[0].status == "ok"
    assert events[0].tool_name == "echo_v2"


def test_p1_unknown_tool_records_not_found_event():
    """P1: 找不到的工具 → not_found 事件 + 友好错误返回。"""
    from backend.services.tools.registry_v2 import ToolRegistryV2

    reg = ToolRegistryV2()
    out = asyncio.run(reg.invoke("does_not_exist", {}, session_id="e2e"))
    assert "未找到" in out
    events = reg.drain_events()
    assert events[0].status == "not_found"


def test_p3_aggregator_routes_to_kafka_and_dlq():
    """P3: TraceAggregator 推送 ToolExecEvent + 失败走 DLQ。"""
    from backend.services.trace_aggregator import TraceAggregator
    from backend.core.contracts import ToolExecEvent
    from backend.services.kafka_topics import topic_for

    fake = MagicMock()
    fake.publish_json = AsyncMock(side_effect=[True, True])
    agg = TraceAggregator(producer=fake)
    ev = ToolExecEvent(
        trace_id="t", session_id="s", tool_name="x",
        args={}, started_at=0.0, ended_at=0.1, status="ok",
    )
    ok = asyncio.run(agg.publish_tool_events([ev]))
    assert ok is True
    args, kwargs = fake.publish_json.call_args
    assert kwargs["topic"] == topic_for("sql_trace")
    assert kwargs["key"] == "t"


def test_p3_dlq_path_on_exception():
    """P3: producer 抛异常 → 事件进 DLQ 主题。"""
    from backend.services.trace_aggregator import TraceAggregator
    from backend.core.contracts import ToolExecEvent
    from backend.services.kafka_topics import topic_for

    fake = MagicMock()
    fake.publish_json = AsyncMock(side_effect=[RuntimeError("kafka down"), True])
    agg = TraceAggregator(producer=fake)
    ev = ToolExecEvent(
        trace_id="t-dlq", session_id="s", tool_name="x",
        args={}, started_at=0.0, ended_at=0.1, status="error",
    )
    ok = asyncio.run(agg.publish_tool_events([ev]))
    assert ok is False
    # 第二次 publish 是 DLQ
    second_call = fake.publish_json.call_args_list[1]
    assert second_call.kwargs["topic"] == topic_for("dlq")


def test_p4_dataset_builder_buffer_and_flush_chain():
    """P4: dataset_builder 接收 P3 解码出的事件 → buffer → flush 路径。"""
    from backend.core.contracts import SqlTraceEvent, SqlVerdict
    from backend.training.dataset_builder import (
        persist_sql_trace_sample, on_sql_trace_event,
        flush_pending_samples, _pending,
    )

    _pending.clear()
    ev = SqlTraceEvent(
        trace_id="t-fb", session_id="s", user_id="u",
        nl="查手机销量", table_set=["products"], columns=["id", "name"],
        generated_sql="SELECT id, name FROM products", status="ok",
    )
    verdict = SqlVerdict(trace_id="t-fb", verdict="correct", confidence=0.9, rationale="rows ok")

    async def runner():
        n = await persist_sql_trace_sample(ev, verdict)
        assert n == 1
        await on_sql_trace_event(ev)  # 第二次入 buffer
        assert len(_pending) == 2
        # flush 不会真打 PG(env 无),但要保证签名 + 返回结构
        # 直接 mock db.execute_write
        from backend.services.memory import database
        database.db.execute_write = AsyncMock(return_value=[{"id": 1}])
        out = await flush_pending_samples()
        assert "flushed" in out
    asyncio.run(runner())
    _pending.clear()


def test_p4_rlvr_env_rewards_executable_penalizes_unsafe():
    """P4: RlvrEnv 给出可验证奖励信号,供 RLVR 使用。"""
    from backend.training.rlvr_env import RlvrEnv
    from backend.core.contracts import FlywheelSample, SqlVerdict

    env = RlvrEnv()
    good = FlywheelSample(task="text2sql", nl="x", sql="SELECT 1", trace_id="g")
    bad = FlywheelSample(task="text2sql", nl="x", sql="DROP TABLE users", trace_id="b")

    r_good = asyncio.run(env.compute_reward(good, exec_result={"status": "ok", "row_count": 3}))
    r_bad = asyncio.run(env.compute_reward(bad, exec_result={"status": "rejected"}))
    assert r_good > 0 and r_bad < 0

    # verdict 提升
    v = SqlVerdict(trace_id="g", verdict="correct", confidence=0.9)
    r_with_v = asyncio.run(env.compute_reward(good, exec_result={"status": "ok", "row_count": 3}, verdict=v))
    assert r_with_v >= r_good  # correct 至少不扣


def test_p3_consumer_decode_pipeline_to_p4():
    """P3 FlywheelConsumer._decode → Pydantic → P4 callback 全链路。"""
    from backend.services.kafka_consumer import FlywheelConsumer
    from backend.core.contracts import SqlTraceEvent

    raw = {
        "trace_id": "t-dec", "session_id": "s", "user_id": "u",
        "nl": "x", "table_set": [], "columns": [], "row_count": 0,
        "exec_ms": 0, "status": "ok", "exec_error": None, "verdict": "correct",
        "verdict_source": None, "confidence": None, "generated_sql": "SELECT 1",
    }
    ev = FlywheelConsumer._decode("sql.trace", raw)
    assert isinstance(ev, SqlTraceEvent)
    # P4 入口接受这种事件
    from backend.training.dataset_builder import on_sql_trace_event, _pending
    _pending.clear()
    asyncio.run(on_sql_trace_event(ev))
    assert len(_pending) == 1
    _pending.clear()


def test_p1_p3_p4_end_to_end_synthetic():
    """合成:模拟一个 chat turn 的工具调用 → ToolExecEvent → fake Kafka → fake consumer → P4 buffer。"""
    from backend.services.tools.registry_v2 import ToolRegistryV2
    from backend.services.trace_aggregator import TraceAggregator
    from backend.core.contracts import ToolExecEvent
    from backend.training.dataset_builder import _pending

    reg = ToolRegistryV2()

    class Q:
        name = "q"; description = "q"
        parameters = {"type": "object", "properties": {}}
        async def execute(self):
            return "answer"

    reg.register(Q())
    captured = []

    async def fake_publish(topic, key, value):
        captured.append((topic, key, value))
        return True

    fake_producer = MagicMock()
    fake_producer.publish_json = AsyncMock(side_effect=fake_publish)
    agg = TraceAggregator(producer=fake_producer)

    _pending.clear()
    async def runner():
        out = await reg.invoke("q", {}, session_id="e2e", trace_id="t-final")
        assert "answer" in out
        events = reg.drain_events()
        ok = await agg.publish_tool_events(events)
        assert ok is True
        # P4:模拟 FlywheelConsumer 解码后回调
        from backend.services.kafka_consumer import FlywheelConsumer
        from backend.core.contracts import SqlTraceEvent
        # 我们的事件是 ToolExecEvent(走 sql_trace 主题),P4 的回调期望 SqlTraceEvent
        # 实际生产中会有 adapter 把 ToolExecEvent 转 SqlTraceEvent
        # 这里只验证 capture 成功
        assert len(captured) == 1
        topic, key, value = captured[0]
        assert key == "t-final"
        assert value["tool_name"] == "q"
    asyncio.run(runner())
    _pending.clear()


def test_contracts_extra_forbid_catches_typos():
    """F0: 契约的 extra='forbid' 防止上游拼写错字段名。"""
    from backend.core.contracts import ToolExecEvent
    from pydantic import ValidationError
    import pytest

    with pytest.raises(ValidationError):
        ToolExecEvent(
            trace_id="t", session_id="s", tool_name="x",
            args={}, started_at=0.0, ended_at=0.1, status="ok",
            nope_unknown_field=42,  # 故意拼错
        )
