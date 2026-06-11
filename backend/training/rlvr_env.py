"""
P4: 可验证奖励 RL 环境。

奖励规则(简化、可扩展):
  +1.0  exec ok + row_count > 0
  +0.5  exec ok + 0 行(可能正确但空结果)
   0.0  exec error 但 SQL 语法可能正确(可修复)
  -1.0  unsafe / rejected / timeout

所有规则可被 verify_sql() 的 verdict 进一步调整:
  verdict=correct   -> reward * 1.2
  verdict=partial   -> reward * 0.5
  verdict=wrong     -> reward
  verdict=refused   -> max(reward, 0)  # 拒答不扣分
"""
import logging
import re
from typing import Dict, Any, Optional

from backend.core.config import settings
from backend.core.contracts import FlywheelSample, SqlVerdict
from backend.core.obs import fmt_track

logger = logging.getLogger("yunxi.p4")


_FORBIDDEN_DDL = re.compile(r"\b(DROP|TRUNCATE|ALTER|GRANT|REVOKE)\b", re.IGNORECASE)


class RlvrEnv:
    async def compute_reward(
        self,
        sample: FlywheelSample,
        exec_result: Dict[str, Any],
        verdict: Optional[SqlVerdict] = None,
    ) -> float:
        sql = sample.sql or sample.preferred_sql
        if _FORBIDDEN_DDL.search(sql):
            base = settings.FLYWHEEL_REWARD_LOW
        else:
            status = exec_result.get("status", "error")
            row_count = int(exec_result.get("row_count", 0) or 0)
            if status == "ok" and row_count > 0:
                base = settings.FLYWHEEL_REWARD_HIGH
            elif status == "ok" and row_count == 0:
                base = 0.5
            elif status in ("rejected", "timeout"):
                base = settings.FLYWHEEL_REWARD_LOW
            else:
                base = 0.0

        if verdict is None:
            return base
        if verdict.verdict == "correct":
            return min(base * 1.2, settings.FLYWHEEL_REWARD_HIGH)
        if verdict.verdict == "partial":
            return base * 0.5
        if verdict.verdict == "refused":
            return max(base, 0.0)
        return base
