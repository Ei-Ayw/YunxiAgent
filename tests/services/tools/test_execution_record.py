import asyncio
from backend.services.tools.execution_record import record_tool_call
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
        assert ev.tool_name == "mul"

    asyncio.run(runner())


def test_record_tool_call_timeout_marks_status():
    import asyncio
    async def runner():
        async def slow():
            await asyncio.sleep(10)
            return "x"
        ev = await record_tool_call(
            tool_name="slow", args={}, coro=slow(),
            trace_id="t", session_id="s", timeout_s=1,
        )
        assert ev.status == "timeout"
        assert "timeout" in (ev.error or "").lower()
    asyncio.run(runner())