"""
模块: langfuse

功能描述: Langfuse LLM 可观测性集成（Cloud SaaS 客户端）。

启用条件: LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_HOST 三个环境变量
全部设置时启用；任一缺失则进入 no-op 模式（所有 API 静默返回，零开销）。

设计:
- observe(name=...)          装饰器（import 时基于 env 决定真假，限非 async generator）
- langfuse_trace(name=...)    顶级 trace 上下文（async generator 友好）
- langfuse_span(trace, name)  子 span（手工 end()）
- langfuse_generation(...)    LLM 调用 generation（手工 end()）
- record_llm_call(...)        计算花费 + 上报当前 observation
- PRICE_TABLE / estimate_tokens  从 llm_metrics.py 迁来
"""
import os
import time
from contextlib import contextmanager
from typing import Optional, Dict, Any

from backend.core.config import settings
from backend.core.logger import logger


# ---------------------------------------------------------------------------
# 价格表（从 llm_metrics.py 迁移而来），元 / 1M tokens
# ---------------------------------------------------------------------------
PRICE_TABLE: Dict[str, tuple] = {
    "glm-4.7-flash": (0.0, 0.0),      # 限时免费
    "glm-4.7": (2.0, 8.0),
    "glm-4-plus": (5.0, 5.0),
    "glm-4-long": (1.0, 1.0),
    "glm-4-air": (0.5, 0.5),
    "embedding-3": (0.5, 0.0),
    "_default": (1.0, 2.0),           # 未知模型保守估值
}


def _unit_price(model: str) -> tuple:
    return PRICE_TABLE.get(model, PRICE_TABLE["_default"])


def estimate_tokens(text: str) -> int:
    """智谱 SDK 不返回 usage 时的兜底估算。中文字符约 1.5 token，按字符/2 估。"""
    if not text:
        return 0
    return max(1, len(text) // 2)


# ---------------------------------------------------------------------------
# 客户端（延迟到 lifespan 启动时 init）
# ---------------------------------------------------------------------------
_ENABLED = False
_client = None


def init_langfuse() -> None:
    """lifespan 启动时调用：初始化 Langfuse 客户端。"""
    global _ENABLED, _client
    if not (settings.LANGFUSE_PUBLIC_KEY and settings.LANGFUSE_SECRET_KEY and settings.LANGFUSE_HOST):
        logger.info("Langfuse 未配置 (LANGFUSE_* 缺失)，进入 no-op 模式")
        _ENABLED = False
        return
    try:
        from langfuse import Langfuse
        _client = Langfuse(
            public_key=settings.LANGFUSE_PUBLIC_KEY,
            secret_key=settings.LANGFUSE_SECRET_KEY,
            host=settings.LANGFUSE_HOST,
        )
        _ENABLED = True
        logger.info(f"Langfuse 已启用: host={settings.LANGFUSE_HOST}")
    except Exception as e:
        logger.warning(f"Langfuse 初始化失败: {e}，降级 no-op")
        _ENABLED = False


def flush_langfuse() -> None:
    """lifespan 关闭时调用：flush 缓冲的 trace 到服务端。"""
    if not _ENABLED or _client is None:
        return
    try:
        _client.flush()
    except Exception as e:
        logger.warning(f"Langfuse flush 失败: {e}")


def is_enabled() -> bool:
    return _ENABLED


# ---------------------------------------------------------------------------
# observe 装饰器（import 时基于 env 决定真假）
# 仅适用于普通 def / async def，不适用于 async generator（后者用 langfuse_trace 上下文）
# ---------------------------------------------------------------------------
_RAW_KEYS_PRESENT = bool(
    os.getenv("LANGFUSE_PUBLIC_KEY")
    and os.getenv("LANGFUSE_SECRET_KEY")
    and os.getenv("LANGFUSE_HOST")
)


def _noop_observe(name=None, **kwargs):
    def decorator(func):
        return func
    return decorator


try:
    if _RAW_KEYS_PRESENT:
        from langfuse import observe as observe  # noqa: F401
    else:
        observe = _noop_observe
except ImportError:
    observe = _noop_observe


# ---------------------------------------------------------------------------
# Trace / Span / Generation —— 适用于 async generator 场景
# ---------------------------------------------------------------------------
class _NoOpHandle:
    """Langfuse 禁用或调用失败时的占位对象，所有方法都是 no-op。"""
    def update(self, **kwargs): pass
    def end(self, **kwargs): pass
    def set_metadata(self, **kwargs): pass
    def set_output(self, output): pass
    def set_usage(self, **kwargs): pass


@contextmanager
def langfuse_trace(name: str, session_id: Optional[str] = None, user_id: Optional[str] = None, metadata: Optional[Dict[str, Any]] = None):
    """
    顶级 trace 上下文管理器。

    - 启用: 创建 Langfuse trace，yield 真实 trace 对象；with 块退出时不强制 end
      （Langfuse SDK 在 flush 时自动管理 trace 生命周期）
    - 禁用: yield _NoOpHandle

    用法 (async generator 友好):
        async def handle():
            with langfuse_trace("agent.chat", session_id=..., user_id=...) as trace:
                llm = langfuse_generation(trace, "llm.call", model=...)
                try:
                    # ... 业务逻辑 ...
                    yield chunk
                finally:
                    llm.end(output=text, usage=...)
    """
    if not _ENABLED or _client is None:
        yield _NoOpHandle()
        return
    try:
        trace = _client.trace(name=name, session_id=session_id, user_id=user_id, metadata=metadata or {})
        yield trace
    except Exception as e:
        logger.debug(f"langfuse_trace 异常: {e}")
        yield _NoOpHandle()


def langfuse_span(parent, name: str, input=None, metadata: Optional[Dict[str, Any]] = None):
    """
    创建子 span。需显式 .end(output=..., metadata=...)。
    parent: trace 或上级 span。
    """
    if not _ENABLED or parent is None:
        return _NoOpHandle()
    try:
        span = parent.span(name=name, input=input, metadata=metadata or {})
        _wrap_lifecycle(span)
        return span
    except Exception as e:
        logger.debug(f"langfuse_span 创建失败: {e}")
        return _NoOpHandle()


def langfuse_generation(parent, name: str, model: str, input=None, metadata: Optional[Dict[str, Any]] = None):
    """
    创建 LLM generation（langfuse 专用于 LLM 调用的对象，支持 model + usage）。
    需显式 .end(output=..., usage=..., metadata=...)。
    """
    if not _ENABLED or parent is None:
        return _NoOpHandle()
    try:
        gen = parent.generation(name=name, model=model, input=input, metadata=metadata or {})
        _wrap_lifecycle(gen)
        return gen
    except Exception as e:
        logger.debug(f"langfuse_generation 创建失败: {e}")
        return _NoOpHandle()


def _wrap_lifecycle(obj):
    """给真实 langfuse span/generation 加 set_metadata / set_output / set_usage 便捷方法。"""
    obj.set_metadata = lambda **kw: _safe_update(obj, metadata=kw)
    obj.set_output = lambda output: _safe_update(obj, output=output)

    def _set_usage(prompt_tokens: int = 0, completion_tokens: int = 0, cost_yuan: float = None):
        try:
            usage_kwargs = {
                "input": prompt_tokens,
                "output": completion_tokens,
                "total": prompt_tokens + completion_tokens,
            }
            if cost_yuan is not None:
                usage_kwargs["unit"] = "TOKENS"
                usage_kwargs["total_cost"] = cost_yuan
            obj.update(usage_details=usage_kwargs)
        except TypeError:
            # 旧版 langfuse 不接 usage_details，回退到 usage
            try:
                obj.update(usage={
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                })
            except Exception:
                pass
    obj.set_usage = _set_usage


def _safe_update(obj, **kwargs):
    try:
        obj.update(**kwargs)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# LLM call 辅助（也可在非 trace 场景下被调用，no-op 时只算 cost）
# ---------------------------------------------------------------------------
def record_llm_call(
    model: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    first_token_s: float = 0.0,
    total_s: float = 0.0,
    status: str = "success",
) -> float:
    """
    计算并返回本次 LLM 调用花费（元）。
    当 Langfuse 启用且当前有 active observation（@observe 装饰的函数内）时，
    会同时把元数据 + 用量写入该 observation。
    """
    p_rate, c_rate = _unit_price(model)
    cost = (prompt_tokens / 1e6) * p_rate + (completion_tokens / 1e6) * c_rate

    if _ENABLED:
        try:
            from langfuse import langfuse_context
            metadata = {
                "llm.model": model,
                "llm.first_token_ms": int(first_token_s * 1000),
                "llm.duration_ms": int(total_s * 1000),
                "llm.cost_yuan": round(cost, 6),
                "llm.status": status,
            }
            langfuse_context.update_current_observation(metadata=metadata)
            try:
                langfuse_context.update_current_observation(
                    usage_details={
                        "input": prompt_tokens,
                        "output": completion_tokens,
                        "total": prompt_tokens + completion_tokens,
                    }
                )
            except TypeError:
                try:
                    langfuse_context.update_current_observation(
                        usage={"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}
                    )
                except Exception:
                    pass
        except Exception as e:
            logger.debug(f"Langfuse record_llm_call 上报失败: {e}")

    return cost
