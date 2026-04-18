"""
模块: search_providers

功能描述: 联网搜索 Provider 包入口，统一导出抽象接口与各具体实现。
"""
from backend.services.tools.search_providers.base import (
    RateLimitError,
    SearchProvider,
    SearchResult,
)
from backend.services.tools.search_providers.ddg import DuckDuckGoProvider
from backend.services.tools.search_providers.searx import SearXProvider

__all__ = [
    "RateLimitError",
    "SearchProvider",
    "SearchResult",
    "DuckDuckGoProvider",
    "SearXProvider",
]

PROVIDER_REGISTRY: dict[str, type[SearchProvider]] = {
    "ddg": DuckDuckGoProvider,
    "searx": SearXProvider,
}
