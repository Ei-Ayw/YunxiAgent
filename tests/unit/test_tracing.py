"""
Tracing 初始化单测 (C-7)。

只验证 setup_tracing 的幂等性与 OTEL_ENABLED 开关行为，
不触发真实的 OTLP 导出 (无 Jaeger 时也能跑)。
"""
import pytest
from unittest.mock import patch

from backend.core import tracing


def test_setup_tracing_disabled():
    """OTEL_ENABLED=False → 直接 no-op，不 import OTLP exporter"""
    # 重置幂等标志
    tracing._tracer_initialized = False

    with patch.object(tracing.settings, "OTEL_ENABLED", False):
        tracing.setup_tracing(app=None)

    assert tracing._tracer_initialized is True


def test_setup_tracing_idempotent():
    """多次调用只生效一次"""
    tracing._tracer_initialized = False

    with patch.object(tracing.settings, "OTEL_ENABLED", False):
        tracing.setup_tracing(app=None)
        tracing.setup_tracing(app=None)
        tracing.setup_tracing(app=None)

    assert tracing._tracer_initialized is True


def test_get_tracer_returns_obj():
    """get_tracer 不论是否初始化都返回可用对象"""
    t = tracing.get_tracer("test")
    assert t is not None
    # 应支持 start_as_current_span 上下文管理器
    with t.start_as_current_span("sanity"):
        pass
