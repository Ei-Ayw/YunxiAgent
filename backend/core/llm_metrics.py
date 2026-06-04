"""
模块: llm_metrics

功能描述: LLM 调用的 Prometheus 指标与成本追踪（C1）。

暴露 4 个 metrics，供 Grafana 面板与 Alertmanager 使用：
- llm_requests_total{model, status}          请求计数（success/error）
- llm_prompt_tokens_total{model}             累计 prompt tokens
- llm_completion_tokens_total{model}         累计 completion tokens
- llm_cost_yuan_total{model}                 累计花费（元）
- llm_first_token_seconds{model}             首 Token 延迟 histogram
- llm_request_duration_seconds{model}        整轮请求耗时 histogram

价格表以智谱 2026-04 官方定价为准，后续可按需更新。
"""
from prometheus_client import Counter, Histogram

LLM_REQUESTS = Counter(
    "llm_requests_total",
    "LLM 请求数",
    ["model", "status"],
)
LLM_PROMPT_TOKENS = Counter(
    "llm_prompt_tokens_total",
    "LLM prompt tokens 累计",
    ["model"],
)
LLM_COMPLETION_TOKENS = Counter(
    "llm_completion_tokens_total",
    "LLM completion tokens 累计",
    ["model"],
)
LLM_COST_YUAN = Counter(
    "llm_cost_yuan_total",
    "LLM 累计花费（人民币元）",
    ["model"],
)
LLM_FIRST_TOKEN_SECONDS = Histogram(
    "llm_first_token_seconds",
    "LLM 首 Token 延迟",
    ["model"],
    buckets=(0.1, 0.3, 0.5, 1.0, 2.0, 3.0, 5.0, 10.0),
)
LLM_REQUEST_DURATION = Histogram(
    "llm_request_duration_seconds",
    "LLM 整轮请求耗时",
    ["model"],
    buckets=(0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0),
)


# 智谱官方价格（元 / 1M tokens），(prompt_rate, completion_rate)
# 参考：https://open.bigmodel.cn/pricing (2026-04 最新核对)
PRICE_TABLE: dict[str, tuple[float, float]] = {
    "glm-4.7-flash": (0.0, 0.0),      # 限时免费
    "glm-4.7": (2.0, 8.0),            # 基础档计价 (Context<32k, Output<0.2k)
    "glm-4-plus": (5.0, 5.0),         # 最新调价：输入输出同价
    "glm-4-long": (1.0, 1.0),
    "glm-4-air": (0.5, 0.5),          # 对应最新的 GLM-4-Air-250414
    "embedding-3": (0.5, 0.0),
    "_default": (1.0, 2.0),           # 未知模型保守估值
}


def _unit_price(model: str) -> tuple[float, float]:
    """返回 (prompt_rate, completion_rate) 每 1M tokens"""
    return PRICE_TABLE.get(model, PRICE_TABLE["_default"])


def record_llm_call(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    first_token_s: float,
    total_s: float,
    status: str = "success",
) -> float:
    """
    记录一次 LLM 调用，返回本次花费（元）。
    调用方可把返回值写入 OTel span 作为 cost 属性。
    """
    LLM_REQUESTS.labels(model=model, status=status).inc()

    p_rate, c_rate = _unit_price(model)
    cost = (prompt_tokens / 1e6) * p_rate + (completion_tokens / 1e6) * c_rate

    LLM_PROMPT_TOKENS.labels(model=model).inc(prompt_tokens)
    LLM_COMPLETION_TOKENS.labels(model=model).inc(completion_tokens)
    LLM_COST_YUAN.labels(model=model).inc(cost)

    if first_token_s > 0:
        LLM_FIRST_TOKEN_SECONDS.labels(model=model).observe(first_token_s)
    if total_s > 0:
        LLM_REQUEST_DURATION.labels(model=model).observe(total_s)

    return cost


def estimate_tokens(text: str) -> int:
    """
    智谱 SDK 不返回 usage 时的兜底估算。
    规则：中文字符约 1.5 token，英文单词约 1.3 token；近似按字符 /2 估。
    压测场景只需量级正确即可。
    """
    if not text:
        return 0
    return max(1, len(text) // 2)
