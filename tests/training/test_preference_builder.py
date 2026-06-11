from backend.training.preference_pair_builder import build_pair


def test_build_pair_up():
    p = build_pair(trace_id="t", rating="up", sql="SELECT 1",
                   counter_sql="SELECT 2")
    assert p["task"] == "preference"
    assert p["preferred_sql"] == "SELECT 1"
    assert p["rejected_sql"] == "SELECT 2"
    assert p["source"] == "feedback"


def test_build_pair_down_flips():
    p = build_pair(trace_id="t", rating="down", sql="SELECT 1",
                   counter_sql="SELECT 2")
    assert p["preferred_sql"] == "SELECT 2"
    assert p["rejected_sql"] == "SELECT 1"


def test_build_pair_no_counter_returns_empty():
    p = build_pair(trace_id="t", rating="up", sql="SELECT 1", counter_sql=None)
    assert p == {}
