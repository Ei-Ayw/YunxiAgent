"""
P10: PrometheusMetrics — Prometheus 指标。

指标清单:
  Counters:
    - t2sql_requests_total{channel}
    - t2sql_success_total
    - t2sql_rejected_total{stage}
    - t2sql_template_hits_total{intent}
    - t2sql_errors_total{error_type}
  Histograms:
    - t2sql_latency_ms{stage, channel}

Py3.9 兼容:全 Optional[X]
"""
from __future__ import annotations

from typing import Optional

from prometheus_client import (
    Counter,
    Histogram,
    CollectorRegistry,
    generate_latest,
    CONTENT_TYPE_LATEST,
)


# ============== PrometheusMetrics ==============


class PrometheusMetrics:
    """Prometheus 指标封装 — 单例。"""

    def __init__(self, registry: Optional[CollectorRegistry] = None) -> None:
        self.registry = registry
        kw = {"registry": registry} if registry is not None else {}

        # Counters
        self.requests_total = Counter(
            "t2sql_requests_total",
            "Text-to-SQL 请求总数",
            ["channel"],
            **kw,
        )
        self.success_total = Counter(
            "t2sql_success_total",
            "Text-to-SQL 成功执行总数",
            **kw,
        )
        self.rejected_total = Counter(
            "t2sql_rejected_total",
            "Text-to-SQL 被拒绝总数",
            ["stage"],
            **kw,
        )
        self.template_hits_total = Counter(
            "t2sql_template_hits_total",
            "模板命中总数",
            ["intent"],
            **kw,
        )
        self.errors_total = Counter(
            "t2sql_errors_total",
            "Text-to-SQL 错误总数",
            ["error_type"],
            **kw,
        )

        # Histograms
        self.latency_ms = Histogram(
            "t2sql_latency_ms",
            "Text-to-SQL 各阶段耗时 ms",
            ["stage", "channel"],
            buckets=(10, 50, 100, 200, 400, 800, 1600, 3200, 6400, 12800),
            **kw,
        )

    # ==================================================================
    # 计数便捷方法
    # ==================================================================

    def inc_request(self, channel: str) -> None:
        try:
            self.requests_total.labels(channel=channel or "unknown").inc()
        except Exception:
            pass

    def inc_success(self) -> None:
        try:
            self.success_total.inc()
        except Exception:
            pass

    def inc_rejected(self, stage: str) -> None:
        try:
            self.rejected_total.labels(stage=stage or "unknown").inc()
        except Exception:
            pass

    def inc_template_hit(self, intent: str) -> None:
        try:
            self.template_hits_total.labels(intent=intent or "unknown").inc()
        except Exception:
            pass

    def inc_error(self, error_type: str) -> None:
        try:
            self.errors_total.labels(error_type=error_type or "unknown").inc()
        except Exception:
            pass

    def observe_latency(self, stage: str, channel: str, ms: float) -> None:
        try:
            self.latency_ms.labels(
                stage=stage or "unknown", channel=channel or "unknown"
            ).observe(float(ms))
        except Exception:
            pass

    # ==================================================================
    # 导出
    # ==================================================================

    def render(self) -> tuple:
        """
        返 (body_bytes, content_type) — 供 FastAPI /metrics 用。
        """
        try:
            body = generate_latest(self.registry) if self.registry else generate_latest()
        except Exception:
            # fallback:用 default registry
            body = generate_latest()
        return body, CONTENT_TYPE_LATEST


# 全局单例(默认 registry,生产环境若多 worker 需 multiprocess_mode)
t2sql_metrics = PrometheusMetrics()
