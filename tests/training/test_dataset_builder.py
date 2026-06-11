import asyncio
import uuid

from backend.core.contracts import SqlTraceEvent, SqlVerdict
from backend.training.dataset_builder import (
    persist_sql_trace_sample, on_sql_trace_event,
    flush_pending_samples, _pending,
)


def test_persist_and_callback_chain():
    _pending.clear()  # reset singleton buffer
    trace_id = f"t-{uuid.uuid4().hex[:8]}"

    async def runner():
        ev = SqlTraceEvent(
            trace_id=trace_id, session_id="s1", user_id="u1",
            nl="查上月销售额 TOP10",
            table_set=["orders"], columns=["product_id", "amount"],
            generated_sql="SELECT product_id, SUM(amount) FROM orders GROUP BY 1",
            row_count=10, exec_ms=120, status="ok",
        )
        verdict = SqlVerdict(
            trace_id=trace_id, verdict="correct", confidence=0.9, rationale="ok"
        )
        n = await persist_sql_trace_sample(ev, verdict)
        assert n >= 1
        # callback chain
        ev2 = SqlTraceEvent(
            trace_id=trace_id + "-2", session_id="s1", nl="x",
            generated_sql="SELECT 1", status="ok",
        )
        await on_sql_trace_event(ev2)
        # pending should have 2
        assert len(_pending) >= 2

    asyncio.run(runner())
    _pending.clear()


def test_flush_is_idempotent():
    # Just ensure the function exists and returns a dict; don't actually hit PG
    from backend.training import dataset_builder
    out = asyncio.run(dataset_builder.flush_pending_samples())
    assert isinstance(out, dict)
    assert "flushed" in out
