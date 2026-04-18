"""
模块: search_providers.searx

功能描述: SearX/SearXNG 实例的搜索 Provider。
通过 httpx 调用公共 SearX 实例的 JSON API，作为 DDG 被限频时的 fallback。
支持多实例轮询：任一实例成功即返回，全部失败才抛出最后一次异常。
安全：启动时过滤指向私网/回环的 URL；HTTP 层禁止跟随重定向以防 SSRF。
"""
import ipaddress
from typing import List
from urllib.parse import urlparse

from backend.core.config import settings
from backend.core.logger import logger
from backend.services.tools.search_providers.base import (
    SearchProvider,
    SearchResult,
)

try:
    import httpx
    _HTTPX_IMPORT_OK = True
except ImportError:
    httpx = None  # type: ignore[assignment]
    _HTTPX_IMPORT_OK = False


def _is_safe_url(url: str) -> bool:
    """拒绝非 http(s)、以及字面量私网/回环/链路本地/保留段 IP，缓解 SSRF。
    对域名不做 DNS 解析（由网络层/运维策略把关）。"""
    try:
        p = urlparse(url)
    except ValueError:
        return False
    if p.scheme not in ("http", "https"):
        return False
    if not p.hostname:
        return False
    try:
        addr = ipaddress.ip_address(p.hostname)
    except ValueError:
        return True  # 非 IP 字面量（域名），交由网络层策略
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


class SearXProvider(SearchProvider):
    """通过 SearX 公共实例的 JSON API 进行搜索，支持多实例轮询"""

    # 单实例超时 5s；3 实例总计最坏 15s，与 OVERALL_TIMEOUT_SEC 对齐
    REQUEST_TIMEOUT = 5.0

    def __init__(self) -> None:
        self._urls: List[str] = self._parse_urls_safely()
        # 懒加载：在首次 search 调用时创建，避免模块导入时就建连接池
        self._client: "httpx.AsyncClient | None" = None

    @staticmethod
    def _parse_urls_safely() -> List[str]:
        raw = getattr(settings, "SEARX_BASE_URLS", "") or ""
        urls: List[str] = []
        for u in raw.split(";"):
            u = u.strip().rstrip("/")
            if not u:
                continue
            if not _is_safe_url(u):
                logger.warning(f"[searx] 拒绝不安全的实例 URL: {u}（非 http(s)/私网/回环）")
                continue
            urls.append(u)
        return urls

    def _get_client(self) -> "httpx.AsyncClient":
        """惰性取共享 httpx 客户端，复用连接池避免每次建 TCP+TLS。"""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self.REQUEST_TIMEOUT,
                follow_redirects=False,  # 阻断 "302 到内网 IP" 这类重定向式 SSRF
                headers={"User-Agent": "yunxiAgent/1.0 (+web_search)"},
            )
        return self._client

    @property
    def name(self) -> str:
        return "searx"

    def is_available(self) -> bool:
        return _HTTPX_IMPORT_OK and bool(self._urls)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def search(self, query: str, max_results: int) -> List[SearchResult]:
        client = self._get_client()
        last_err: Exception | None = None

        for base_url in self._urls:
            endpoint = f"{base_url}/search"
            params = {"q": query, "format": "json"}
            try:
                logger.info(f"[searx] 尝试实例: {base_url}")
                resp = await client.get(endpoint, params=params)
                resp.raise_for_status()

                # 部分 SearX 实例被 Cloudflare 拦截会返 200 + HTML，必须提前识别
                content_type = resp.headers.get("content-type", "").lower()
                if "json" not in content_type:
                    raise ValueError(
                        f"非 JSON 响应 (content-type={content_type or 'missing'})，疑似被反爬页面拦截"
                    )
                data = resp.json()
            except Exception as e:
                last_err = e
                logger.warning(f"[searx] 实例 {base_url} 调用失败: {e}")
                continue

            if not isinstance(data, dict):
                last_err = ValueError(f"SearX 响应根节点非 dict: {type(data).__name__}")
                logger.warning(f"[searx] 实例 {base_url} 响应结构异常: {last_err}")
                continue

            # 防御 API 返回 {"results": null} 或字段缺失导致的 TypeError
            raw_results = (data.get("results") or [])[:max_results]
            return [
                SearchResult(
                    title=(item.get("title") or ""),
                    url=(item.get("url") or ""),
                    snippet=(item.get("content") or ""),
                    provider="searx",
                )
                for item in raw_results
                if isinstance(item, dict)
            ]

        if last_err:
            raise last_err from last_err
        return []
