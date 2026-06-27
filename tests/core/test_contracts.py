from backend.core.contracts import (
    ToolExecEvent, SqlTraceEvent, SqlVerdict,
)


def test_tool_exec_event_minimal():
    e = ToolExecEvent(
        trace_id="t1", session_id="s1", tool_name="search_web",
        args={"q": "x"}, started_at=1.0, ended_at=2.0, latency_ms=1234.0, status="ok",
    )
    assert e.tool_name == "search_web"
    assert e.latency_ms == 1234.0


def test_sql_trace_event_has_verdict_field():
    e = SqlTraceEvent(
        trace_id="t1", session_id="s1", nl="", generated_sql="", table_set=[],
        columns=[], row_count=0, exec_ms=0, status="ok",
        verdict="correct", exec_error=None,
    )
    assert e.verdict == "correct"


def test_sql_verdict_confidence_bounds():
    """SqlVerdict confidence 必须在 [0, 1] 范围。"""
    from pydantic import ValidationError
    import pytest
    with pytest.raises(ValidationError):
        SqlVerdict(trace_id="t1", verdict="correct", confidence=1.5)
