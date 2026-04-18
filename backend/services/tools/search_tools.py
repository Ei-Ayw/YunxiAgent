"""
模块: search_tools

功能描述: 基于 DuckDuckGo 的联网搜索技能。
允许 Agent 实时检索互联网最新信息，弥补大模型知识截止时间的限制。
"""
from typing import List, Dict, Any
from duckduckgo_search import DDGS
from backend.core.interfaces.base_tool import BaseTool
from backend.services.tool_manager import registry
from backend.core.logger import logger


class DuckDuckGoSearchTool(BaseTool):
    """联网搜索工具"""

    @property
    def name(self) -> str:
        return "web_search"

    @property
    def description(self) -> str:
        return "执行 DuckDuckGo 联网搜索。当需要查询实时新闻、最新技术文档或模型知识库之外的信息时调用。"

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
                    "default": 5
                }
            },
            "required": ["query"],
        }

    async def execute(self, **kwargs) -> str:
        query = kwargs.get("query")
        max_results = kwargs.get("max_results", 5)
        
        if not query:
            return "错误: 请提供搜索关键词。"

        try:
            logger.info(f"执行联网搜索: {query}")
            results = []
            # DDGS 虽然是同步库，但在高并发下建议在线程池运行
            # 这里简单起见直接调用，后续可优化
            with DDGS() as ddgs:
                ddgs_gen = ddgs.text(query, max_results=max_results)
                for r in ddgs_gen:
                    results.append(f"标题: {r['title']}\n链接: {r['href']}\n摘要: {r['body']}\n")
            
            if not results:
                return "未找到相关搜索结果。"
                
            return "\n---\n".join(results)

        except Exception as e:
            logger.error(f"搜索过程出错: {str(e)}")
            return f"搜索失败: {str(e)}"


# 自动注册
registry.register(DuckDuckGoSearchTool())
