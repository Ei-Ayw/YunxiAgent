"""
调试：检查 Langfuse SDK 实际收到的 session_id。
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import logging
logging.basicConfig(level=logging.DEBUG, format="%(levelname)s | %(message)s")

from backend.core import langfuse
from backend.core.logger import logger

langfuse.init_langfuse()
logger.info(f"is_enabled = {langfuse.is_enabled()}")

# 直接走 client 看 session_id 怎么走
from langfuse import Langfuse
client = Langfuse(
    public_key=langfuse.settings.LANGFUSE_PUBLIC_KEY,
    secret_key=langfuse.settings.LANGFUSE_SECRET_KEY,
    host=langfuse.settings.LANGFUSE_HOST,
)
logger.info(f"client type: {type(client).__name__}")
logger.info(f"host = {langfuse.settings.LANGFUSE_HOST}")

# 看 trace 方法签名
import inspect
sig = inspect.signature(client.trace)
logger.info(f"client.trace signature: {sig}")

# 创建测试 trace
trace = client.trace(
    name="debug.session_test",
    session_id="test-session-xxx",
    user_id="test-user-yyy",
    metadata={"test": "session_debug"},
)
logger.info(f"trace object type: {type(trace).__name__}")
logger.info(f"trace attributes: id={getattr(trace, 'id', None)} session_id={getattr(trace, 'session_id', None)} user_id={getattr(trace, 'user_id', None)}")

# 走 langfuse_trace 包装
logger.info("---- 通过 langfuse_trace 上下文 ----")
with langfuse.langfuse_trace(
    "debug.wrapped_session_test",
    session_id="test-session-zzz",
    user_id="test-user-www",
) as t:
    logger.info(f"wrapped trace type: {type(t).__name__}")
    logger.info(f"wrapped trace attributes: id={getattr(t, 'id', None)} session_id={getattr(t, 'session_id', None)} user_id={getattr(t, 'user_id', None)}")
    t.update(metadata={"step": "1"})

langfuse.flush_langfuse()
import time
time.sleep(3)
logger.info("DONE - 去 Langfuse 看 Traces，应该有 2 条带 session_id 的记录")
