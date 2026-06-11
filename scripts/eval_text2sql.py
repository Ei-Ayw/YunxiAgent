"""
P4: 评测脚本:从 flywheel_samples 抽样,N 个样本,
跑 RlvrEnv.compute_reward,统计 pass@1 / refusal rate。
"""
import argparse
import asyncio
import json
import sys
from typing import List

from backend.services.memory.database import db
from backend.training.rlvr_env import RlvrEnv
from backend.core.contracts import FlywheelSample
from backend.core.obs import fmt_track


async def _load(limit: int) -> List[dict]:
    return await db.fetch_all(
        "SELECT * FROM flywheel_samples ORDER BY created_at DESC LIMIT :n",
        {"n": limit},
    )


async def _main(limit: int, dryrun: bool) -> int:
    env = RlvrEnv()
    if dryrun:
        # dryrun 模式不连 DB,直接演示脚本可执行
        print(f"DRYRUN: would eval up to {limit} samples (table: flywheel_samples)")
        return 0
    rows = await _load(limit)
    if not rows:
        print("no samples; run chat for a while first")
        return 0
    rewards = []
    refused = 0
    for r in rows:
        sample = FlywheelSample(
            task=r["task"], nl=r["nl"], schema=json.loads(r["schema_json"] or "{}"),
            sql=r["sql"] or "", preferred_sql=r["preferred_sql"] or "",
            rejected_sql=r["rejected_sql"] or "", trace_id=r["trace_id"],
        )
        reward = await env.compute_reward(
            sample, exec_result={"status": "ok", "row_count": 1},
        )
        rewards.append(reward)
        if r["sql"] and "拒答" in (r["sql"] or ""):
            refused += 1
    avg = sum(rewards) / len(rewards)
    print(json.dumps({
        "n": len(rewards),
        "avg_reward": round(avg, 4),
        "refusal_rate": round(refused / len(rewards), 4),
    }, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--dryrun", action="store_true")
    args = p.parse_args()
    return asyncio.run(_main(args.limit, args.dryrun))


if __name__ == "__main__":
    sys.exit(main())
