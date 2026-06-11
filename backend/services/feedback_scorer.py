"""P3: 把 user feedback 翻译成 Langfuse score 并异步上报。"""
import logging
from typing import Optional

from backend.core.config import settings
from backend.core.langfuse import score_current_trace, is_enabled
from backend.core.obs import fmt_track
from backend.core.contracts import FeedbackEvent

logger = logging.getLogger("yunxi.p3")


def rating_to_score(rating: str) -> float:
    """Map a user rating to a numeric score in [-1.0, +1.0].

    Rules:
      - "up"   -> +1.0
      - "down" -> -1.0
      - "1"-"5": linear map: (n - 3) / 2.0  ->  1->-1, 3->0, 5->+1
      - anything else -> 0.0
    """
    if rating == "up":
        return 1.0
    if rating == "down":
        return -1.0
    try:
        n = int(rating)
    except (ValueError, TypeError):
        return 0.0
    # Clamp to valid 1..5 range to keep the score bounded
    n = max(1, min(5, n))
    return (n - 3) / 2.0


async def upload_feedback_score(ev: FeedbackEvent) -> bool:
    """Upload a feedback event as a Langfuse score on the associated trace.

    Returns True if the score was uploaded, False if Langfuse is disabled, the
    event has no trace_id, or the upload raised.
    """
    if not is_enabled() or not ev.trace_id:
        return False
    value = rating_to_score(ev.rating)
    try:
        score_current_trace(
            name="user_feedback",
            value=value,
            data_type="NUMERIC",
            comment=ev.comment or "",
            trace_id=ev.trace_id,
        )
        logger.info(fmt_track("P3", f"feedback 上报: trace={ev.trace_id} value={value}"))
        return True
    except Exception as e:
        logger.warning(fmt_track("P3", f"feedback 上报失败: {e}"))
        return False
