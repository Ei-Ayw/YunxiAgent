import asyncio
from backend.training.rlvr_env import RlvrEnv
from backend.core.contracts import FlywheelSample


def test_rlvr_env_rewards_executable_sql():
    env = RlvrEnv()
    sample = FlywheelSample(task="text2sql", nl="x", sql="SELECT 1", trace_id="t1")
    reward = asyncio.run(env.compute_reward(sample, exec_result={"status": "ok", "row_count": 1}))
    assert reward > 0


def test_rlvr_env_penalizes_unsafe_sql():
    env = RlvrEnv()
    sample = FlywheelSample(task="text2sql", nl="x", sql="DROP TABLE users", trace_id="t2")
    reward = asyncio.run(env.compute_reward(sample, exec_result={"status": "rejected"}))
    assert reward < 0


def test_rlvr_env_zero_row_ok():
    env = RlvrEnv()
    sample = FlywheelSample(task="text2sql", nl="x", sql="SELECT 1", trace_id="t3")
    reward = asyncio.run(env.compute_reward(sample, exec_result={"status": "ok", "row_count": 0}))
    # status=ok, row=0 -> 0.5 (positive)
    assert reward == 0.5


def test_rlvr_env_verdict_correct_boosts():
    env = RlvrEnv()
    sample = FlywheelSample(task="text2sql", nl="x", sql="SELECT 1", trace_id="t4")
    from backend.core.contracts import SqlVerdict
    v = SqlVerdict(trace_id="t4", verdict="correct", confidence=0.9, rationale="ok")
    r = asyncio.run(env.compute_reward(sample, exec_result={"status": "ok", "row_count": 1}, verdict=v))
    # base=1.0, correct -> min(base*1.2, 1.0) = 1.0
    assert r == 1.0
