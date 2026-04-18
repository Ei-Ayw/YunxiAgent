"""
模块: search_providers.ddg

功能描述: DuckDuckGo 搜索 Provider。
保留原有的指数退避重试逻辑，并将同步的 DDGS 调用通过 asyncio.to_thread
移出事件循环，避免阻塞其他协程。
"""
import asyncio
from typing import List

from backend.core.logger import logger
from backend.services.tools.search_providers.base import (
    RateLimitError,
    SearchProvider,
    SearchResult,
)

try:
    # 新包名（官方推荐），duckduckgo_search 已更名为 ddgs
    from ddgs import DDGS
    _DDG_IMPORT_OK = True
except ImportError:
    try:
        from duckduckgo_search import DDGS  # 向后兼容旧包名
        _DDG_IMPORT_OK = True
    except ImportError:
        DDGS = None  # type: ignore[assignment]
        _DDG_IMPORT_OK = False

# 优先使用官方异常类型做判断，比字符串匹配更稳健
try:
    from ddgs.exceptions import RatelimitException as _DDGRatelimitException
except ImportError:
    try:
        from duckduckgo_search.exceptions import RatelimitException as _DDGRatelimitException  # type: ignore
    except ImportError:
        _DDGRatelimitException = None  # type: ignore[assignment]


class DuckDuckGoProvider(SearchProvider):
    """基于 ddgs 库的搜索 Provider"""

    # 快速 fallback 策略：仅重试 1 次，最大额外等待 1s 后即让编排器切下一源
    MAX_ATTEMPTS = 2

    @property
    def name(self) -> str:
        return "ddg"

    def is_available(self) -> bool:
        return _DDG_IMPORT_OK

    async def search(self, query: str, max_results: int) -> List[SearchResult]:
        for attempt in range(self.MAX_ATTEMPTS):
            try:
                logger.info(
                    f"[ddg] 执行搜索 (第 {attempt + 1}/{self.MAX_ATTEMPTS} 次): {query!r}"
                )
                return await asyncio.to_thread(self._sync_search, query, max_results)
            except RateLimitError:
                if attempt < self.MAX_ATTEMPTS - 1:
                    wait_time = 2 ** attempt
                    logger.warning(f"[ddg] 触发频率限制，等待 {wait_time}s 后重试...")
                    await asyncio.sleep(wait_time)
                    continue
                raise
        # MAX_ATTEMPTS 为 0 时才会走到这里，保留为合法空返回
        return []

    @staticmethod
    def _sync_search(query: str, max_results: int) -> List[SearchResult]:
        """在线程池里执行的同步搜索逻辑"""
        try:
            results: List[SearchResult] = []
            with DDGS() as ddgs:
                for r in ddgs.text(query, max_results=max_results):
                    results.append(
                        SearchResult(
                            title=r.get("title", ""),
                            url=r.get("href", ""),
                            snippet=r.get("body", ""),
                            provider="ddg",
                        )
                    )
            return results
        except Exception as e:
            # 优先走类型判断
            if _DDGRatelimitException is not None and isinstance(e, _DDGRatelimitException):
                raise RateLimitError(str(e)) from e
            # 老包或未安装 exceptions 子模块时，退回窄字符串匹配（"ratelimit" 连写）
            msg = str(e)
            if "Ratelimit" in msg or "ratelimit" in msg.replace(" ", "").lower():
                raise RateLimitError(msg) from e
            raise
