"""
E2E: 核心链路冒烟测试。
- 验证 P1 工具执行事件。
- 验证 contracts 形状稳定性。
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch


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
