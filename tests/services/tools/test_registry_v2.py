import asyncio
from backend.services.tools.registry_v2 import ToolRegistryV2, registry_v2


def test_registry_v2_invokes_record_and_returns_event():
    reg = ToolRegistryV2()
    class T:
        name = "hello"
        description = "demo"
        parameters = {"type": "object", "properties": {"x": {"type": "integer"}}}
        async def execute(self, x: int) -> int:
            return x + 1
    reg.register(T())
    out = asyncio.run(reg.invoke("hello", {"x": 7}, session_id="s1", trace_id="t1"))
    assert out == "8" or "8" in out  # output_excerpt is string
    events = reg.drain_events()
    assert len(events) == 1
    assert events[0].status == "ok"


def test_registry_v2_unknown_tool_returns_error_event():
    reg = ToolRegistryV2()
    out = asyncio.run(reg.invoke("nope", {}, session_id="s"))
    assert "未找到" in out
    events = reg.drain_events()
    assert len(events) == 1 and events[0].status == "not_found"