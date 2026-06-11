from backend.core.contracts import (
    ToolExecEvent, SqlTraceEvent, ArchiveEvent, FeedbackEvent,
    SqlVerdict, FlywheelSample,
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


def test_feedback_event_rating_in_allowlist():
    from pydantic import ValidationError
    import pytest
    with pytest.raises(ValidationError):
        FeedbackEvent(trace_id="t1", rating="bogus", user_id="u1", message_id="m1")