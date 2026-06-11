"""
P4: LLM-as-judge 验证 SQL 输出。

输出协议(强制):
  verdict: correct | wrong | partial | refused
  confidence: 0.0-1.0
  rationale: <一行理由>
"""
import logging
import re
from typing import Dict, Any

from backend.core.config import settings
from backend.core.contracts import SqlVerdict
from backend.core.obs import fmt_track

logger = logging.getLogger("yunxi.p4")


_ALLOWED = {"correct", "wrong", "partial", "refused", "unknown"}


def parse_verifier_output(text: str) -> Dict[str, Any]:
    v_match = re.search(r"verdict:\s*(\w+)", text, flags=re.IGNORECASE)
    c_match = re.search(r"confidence:\s*([0-9.]+)", text)
    r_match = re.search(r"rationale:\s*(.+)", text)

    verdict = v_match.group(1).lower() if v_match else "unknown"
    if verdict not in _ALLOWED:
        verdict = "unknown"
    try:
        conf = float(c_match.group(1)) if c_match else 0.5
    except ValueError:
        conf = 0.5
    conf = max(0.0, min(1.0, conf))
    rationale = r_match.group(1).strip() if r_match else ""
    return {"verdict": verdict, "confidence": conf, "rationale": rationale}


async def verify_sql(llm_provider, nl: str, sql: str, sample_rows: str) -> SqlVerdict:
    """调 LLM 判定,trace_id 由调用方填。"""
    prompt = (
        "请评估以下 SQL 是否正确回答了自然语言问题。\n"
        f"问题: {nl}\n"
        f"SQL: {sql}\n"
        f"样例结果(前 5 行):\n{sample_rows[:1000]}\n\n"
        "请严格按格式输出:\nverdict: <correct|wrong|partial|refused>\n"
        "confidence: <0.0-1.0>\nrationale: <一行理由>"
    )
    try:
        resp = await llm_provider.complete(prompt, model=settings.FLYWHEEL_VERIFIER_MODEL)
        parsed = parse_verifier_output(resp if isinstance(resp, str) else resp.get("content", ""))
        return SqlVerdict(
            trace_id="",
            verdict=parsed["verdict"],  # type: ignore[arg-type]
            confidence=parsed["confidence"],
            rationale=parsed["rationale"],
        )
    except Exception as e:
        logger.warning(fmt_track("P4", f"verifier 失败: {e}"))
        return SqlVerdict(trace_id="", verdict="unknown", confidence=0.0,
                          rationale=f"verifier_error: {e}"[:200])
