"""
Langfuse 烟雾测试：绕过 FastAPI / DB / Redis，单独验证 SDK 接入是否通畅。

用法: source .venv/bin/activate && python tmp/langfuse_smoke_test.py
"""
import sys
import os
import time
from pathlib import Path

# 让 backend.* 导入能工作
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# 先禁用 lifespan 用的全局 logger 干扰
import logging
logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")

from backend.core import langfuse
from backend.core.logger import logger

logger.info("=" * 60)
logger.info("Langfuse 烟雾测试")
logger.info("=" * 60)

# 1. 初始化
langfuse.init_langfuse()
logger.info(f"is_enabled() = {langfuse.is_enabled()}")

if not langfuse.is_enabled():
    logger.error("Langfuse 未启用，请检查 .env 里 LANGFUSE_* 三件套")
    sys.exit(1)

# 2. 走一次完整链路：trace → generation → span
with langfuse.langfuse_trace(
    "smoke.test",
    session_id="smoke-session-001",
    user_id="smoke-user-001",
    metadata={"test.type": "smoke", "test.run_id": "001"},
) as trace:
    # 顶级 trace 的 metadata 写入
    trace.update(metadata={"trace.step": "1/2"})

    # 模拟一次 LLM generation
    gen = langfuse.langfuse_generation(
        trace,
        name="smoke.llm.call",
        model="glm-4-flash",
        input={"prompt_chars": 12, "messages_count": 1},
        metadata={"agent.turn": 1},
    )
    time.sleep(0.1)
    gen.set_usage(prompt_tokens=42, completion_tokens=128, cost_yuan=0.000105)
    gen.set_metadata(llm_status="success", llm_duration_ms=102, llm_first_token_ms=38)
    gen.end(output="这是 Langfuse 烟雾测试的输出", metadata={"llm.tool_calls.count": 0})

    # 模拟一个子 span
    sp = langfuse.langfuse_span(trace, "smoke.tool.call", input={"tool": "web_search"})
    time.sleep(0.05)
    sp.set_metadata(tool_status="success")
    sp.end(output="tool result 摘要", metadata={"duration_ms": 51})

    trace.update(metadata={"trace.step": "2/2"}, output="smoke test 完成")

# 3. record_llm_call 测试（不在 @observe 内，应该只算 cost，不上报 usage）
cost = langfuse.record_llm_call(
    model="glm-4-flash",
    prompt_tokens=10,
    completion_tokens=20,
    first_token_s=0.05,
    total_s=0.2,
    status="success",
)
logger.info(f"record_llm_call 计算的 cost: {cost} 元")

# 4. flush + 等待服务端确认
logger.info("flush 缓冲...")
langfuse.flush_langfuse()
time.sleep(2)  # 等异步 export

logger.info("=" * 60)
logger.info("✅ 烟雾测试完成，去 Langfuse Cloud 检查：")
logger.info("   https://jp.cloud.langfuse.com → 项目 'yunxi-agent' → Traces")
logger.info("   应该看到 1 个 trace 'smoke.test'，含 1 个 generation + 1 个 span")
logger.info("=" * 60)
