"""
模块: search_tools

功能描述: 联网搜索工具（智谱 Web Search API）。
调用官方 /paas/v4/web_search 接口，返回结构化网页结果。
"""
import time
from typing import Any, Dict, List

from backend.core.config import settings
from backend.core.interfaces.base_tool import BaseTool
from backend.core.logger import logger
from backend.services.tool_manager import registry

try:
    import httpx
    _HTTPX_OK = True
except ImportError:
    httpx = None  # type: ignore[assignment]
    _HTTPX_OK = False


MAX_RESULTS_LIMIT = 50
QUERY_MAX_LEN = 70
TITLE_MAX_LEN = 200
SNIPPET_MAX_LEN = 500


class WebSearchTool(BaseTool):
    """智谱官方 Web Search 工具"""

    @property
    def name(self) -> str:
        return "web_search"

    @property
    def description(self) -> str:
        return "执行联网搜索（智谱 Web Search API）。适用于最新资讯、网页信息与时效性内容查询。"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "搜索关键词（兼容字段）",
                },
                "search_query": {
                    "type": "string",
                    "description": "搜索关键词（官方字段，建议不超过70字符）",
                },
                "max_results": {
                    "type": "integer",
                    "description": "返回结果数量（兼容字段，1-50）",
                    "default": 10,
                },
                "count": {
                    "type": "integer",
                    "description": "返回结果数量（官方字段，1-50）",
                    "default": 10,
                },
                "search_engine": {
                    "type": "string",
                    "description": "搜索引擎：search_std/search_pro/search_pro_sogou/search_pro_quark",
                    "default": "search_std",
                },
                "search_intent": {
                    "type": "boolean",
                    "description": "是否启用意图识别",
                    "default": False,
                },
                "search_domain_filter": {
                    "type": "string",
                    "description": "白名单域名过滤，如 www.example.com",
                },
                "search_recency_filter": {
                    "type": "string",
                    "description": "时间过滤：oneDay/oneWeek/oneMonth/oneYear/noLimit",
                    "default": "noLimit",
                },
                "content_size": {
                    "type": "string",
                    "description": "内容粒度：medium/high",
                    "default": "medium",
                },
                "request_id": {
                    "type": "string",
                    "description": "请求唯一标识",
                },
                "user_id": {
                    "type": "string",
                    "description": "终端用户ID（6-128字符）",
                },
            },
            "required": [],
        }

    async def execute(self, **kwargs) -> str:
        if not _HTTPX_OK:
            return "搜索失败: 缺少 httpx 依赖。"
        if not settings.ZHIPU_API_KEY:
            return "搜索失败: 未配置 ZHIPU_API_KEY。"

        query = str(kwargs.get("search_query") or kwargs.get("query") or "").strip()
        if not query:
            return "错误: 请提供搜索关键词。"
        if len(query) > QUERY_MAX_LEN:
            logger.info(f"web_search query 超长({len(query)})，已截断至 {QUERY_MAX_LEN}")
            query = query[:QUERY_MAX_LEN]

        raw_count = kwargs.get("count", kwargs.get("max_results", settings.ZHIPU_WEB_SEARCH_COUNT))
        try:
            count = int(raw_count)
        except (TypeError, ValueError):
            return "错误: count/max_results 必须为整数。"
        if count < 1:
            return "错误: count/max_results 必须 >= 1。"
        if count > MAX_RESULTS_LIMIT:
            count = MAX_RESULTS_LIMIT

        search_engine = str(kwargs.get("search_engine") or settings.ZHIPU_WEB_SEARCH_ENGINE).strip() or "search_std"
        search_intent = bool(kwargs.get("search_intent", settings.ZHIPU_WEB_SEARCH_INTENT))
        search_recency_filter = str(kwargs.get("search_recency_filter") or settings.ZHIPU_WEB_SEARCH_RECENCY_FILTER).strip()
        content_size = str(kwargs.get("content_size") or settings.ZHIPU_WEB_SEARCH_CONTENT_SIZE).strip()
        search_domain_filter = str(kwargs.get("search_domain_filter") or "").strip()

        payload: Dict[str, Any] = {
            "search_query": query,
            "search_engine": search_engine,
            "search_intent": search_intent,
            "count": count,
            "search_recency_filter": search_recency_filter,
            "content_size": content_size,
            "request_id": str(kwargs.get("request_id") or f"ws_{int(time.time() * 1000)}"),
        }
        if search_domain_filter:
            payload["search_domain_filter"] = search_domain_filter

        user_id = str(kwargs.get("user_id") or "").strip()
        if user_id and 6 <= len(user_id) <= 128:
            payload["user_id"] = user_id

        headers = {
            "Authorization": f"Bearer {settings.ZHIPU_API_KEY}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=settings.ZHIPU_WEB_SEARCH_TIMEOUT_SEC) as client:
                resp = await client.post(settings.ZHIPU_WEB_SEARCH_URL, headers=headers, json=payload)

            if resp.status_code >= 400:
                detail = ""
                try:
                    err = resp.json()
                    detail = (err.get("error") or {}).get("message") or err.get("message") or ""
                except Exception:
                    detail = resp.text[:200]
                return f"搜索失败: HTTP {resp.status_code}{(' - ' + detail) if detail else ''}"

            data = resp.json()
            return self._format_results(data)
        except Exception as e:
            logger.error(f"web_search 调用智谱接口异常: {e}", exc_info=True)
            return f"搜索失败: {e}"

    @staticmethod
    def _truncate(text: str, max_len: int) -> str:
        t = str(text or "")
        return t if len(t) <= max_len else (t[:max_len] + "…")

    @classmethod
    def _format_results(cls, data: Dict[str, Any]) -> str:
        intent_rows = data.get("search_intent") or []
        intent_line = ""
        if isinstance(intent_rows, list) and intent_rows:
            first = intent_rows[0] if isinstance(intent_rows[0], dict) else {}
            intent = first.get("intent") or ""
            keywords = first.get("keywords") or ""
            if intent or keywords:
                intent_line = f"意图: {intent or '-'} | 关键词: {keywords or '-'}"

        results = data.get("search_result") or []
        if not isinstance(results, list) or not results:
            return "未找到相关搜索结果。"

        blocks: List[str] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            title = cls._truncate(item.get("title") or "", TITLE_MAX_LEN)
            link = item.get("link") or ""
            snippet = cls._truncate(item.get("content") or "", SNIPPET_MAX_LEN)
            media = item.get("media") or ""
            publish_date = item.get("publish_date") or ""

            lines = [f"标题: {title}", f"链接: {link}", f"摘要: {snippet}"]
            if media:
                lines.append(f"站点: {media}")
            if publish_date:
                lines.append(f"发布时间: {publish_date}")
            blocks.append("\n".join(lines))

        if not blocks:
            return "未找到相关搜索结果。"

        if intent_line:
            return intent_line + "\n\n" + "\n---\n".join(blocks)
        return "\n---\n".join(blocks)


registry.register(WebSearchTool())
