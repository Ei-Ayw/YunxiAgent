"""
模块: search_tools

功能描述: 联网搜索技能编排器。
按 SEARCH_PROVIDERS_ORDER 配置依次尝试多家搜索源，任意一家成功即返回；
全部失败时给出统一的友好错误文案。
"""
import time
from typing import List

from backend.core.config import settings
from backend.core.interfaces.base_tool import BaseTool
from backend.core.logger import logger
from backend.services.tool_manager import registry
from backend.services.tools.search_providers import (
    PROVIDER_REGISTRY,
    SearchProvider,
    SearchResult,
)

MAX_RESULTS_LIMIT = 20


class WebSearchTool(BaseTool):
    """多源轮换的联网搜索工具"""

    def __init__(self) -> None:
        self._providers: List[SearchProvider] = self._build_providers()
        if not self._providers:
            logger.warning("未启用任何联网搜索 Provider，web_search 将始终返回失败")

    @staticmethod
    def _build_providers() -> List[SearchProvider]:
        order = [p.strip().lower() for p in settings.SEARCH_PROVIDERS_ORDER.split(",") if p.strip()]
        providers: List[SearchProvider] = []
        for key in order:
            cls = PROVIDER_REGISTRY.get(key)
            if cls is None:
                logger.warning(f"未知的搜索 Provider 名称: {key}，已忽略")
                continue
            instance = cls()
            if not instance.is_available():
                logger.info(f"Provider [{key}] 不可用（依赖或配置缺失），已跳过")
                continue
            providers.append(instance)
        logger.info(f"联网搜索启用顺序: {[p.name for p in providers]}")
        return providers

    @property
    def name(self) -> str:
        return "web_search"

    @property
    def description(self) -> str:
        return "执行联网搜索（多源自动轮换）。当需要查询实时新闻、最新技术文档或模型知识库之外的信息时调用。"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "搜索关键词或短语",
                },
                "max_results": {
                    "type": "integer",
                    "description": "返回的结果数量 (默认 5)",
                    "default": 5,
                },
            },
            "required": ["query"],
        }

    async def execute(self, **kwargs) -> str:
        query = (kwargs.get("query") or "").strip()
        raw_max = kwargs.get("max_results", 5)

        if not query:
            return "错误: 请提供搜索关键词。"

        try:
            max_results = int(raw_max)
        except (TypeError, ValueError):
            return "错误: max_results 必须为正整数。"
        if max_results < 1:
            return "错误: max_results 必须为正整数。"
        if max_results > MAX_RESULTS_LIMIT:
            logger.info(f"max_results={max_results} 超过上限 {MAX_RESULTS_LIMIT}，已截断")
            max_results = MAX_RESULTS_LIMIT

        if not self._providers:
            return "搜索失败: 未配置可用的搜索源，请检查 SEARCH_PROVIDERS_ORDER。"

        any_provider_responded = False
        for provider in self._providers:
            started = time.perf_counter()
            try:
                results = await provider.search(query, max_results)
            except Exception as e:
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                logger.warning(
                    f"[{provider.name}] 搜索失败 ({elapsed_ms}ms): {e}，尝试下一个源",
                    exc_info=True,
                )
                continue

            elapsed_ms = int((time.perf_counter() - started) * 1000)
            any_provider_responded = True
            if not results:
                logger.info(f"[{provider.name}] 查询无结果 ({elapsed_ms}ms)，尝试下一个源")
                continue

            logger.info(f"[{provider.name}] 命中 {len(results)} 条结果 ({elapsed_ms}ms)")
            return self._format_results(results)

        if any_provider_responded:
            return "未找到相关搜索结果。"
        return "搜索失败: 联网搜索暂时不可用，我可以基于已有知识先帮您分析，或稍后再试。"

    @staticmethod
    def _format_results(results: List[SearchResult]) -> str:
        blocks = [
            f"标题: {r.title}\n链接: {r.url}\n摘要: {r.snippet}\n"
            for r in results
        ]
        return "\n---\n".join(blocks)


registry.register(WebSearchTool())
