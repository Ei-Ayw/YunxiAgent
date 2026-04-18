"""
模块: rag_tools

功能描述: 基于本地文档的 RAG (检索增强生成) 技能。
允许 Agent 检索项目目录下的文档、规范等知识，为用户提供准确的专业回答。
"""
import os
import glob
from typing import List, Dict, Any
from backend.core.interfaces.base_tool import BaseTool
from backend.services.tool_manager import registry
from backend.core.logger import logger


class KnowledgeBaseTool(BaseTool):
    """本地知识库检索工具"""

    @property
    def name(self) -> str:
        return "query_knowledge_base"

    @property
    def description(self) -> str:
        return "检索本地知识库文档。当涉及公司内部规范、项目文档或特定业务逻辑时调用此工具。"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "需要查询的关键词或问题描述",
                }
            },
            "required": ["query"],
        }

    async def execute(self, **kwargs) -> str:
        query = kwargs.get("query", "").lower()
        if not query:
            return "错误: 请提供查询内容。"

        # 定义知识库目录
        kb_path = "docs"
        if not os.path.exists(kb_path):
            return f"知识库目录 '{kb_path}' 不存在，请联系管理员建立知识库。"

        logger.info(f"检索知识库: {query}")
        
        # 简单检索逻辑: 关键字匹配 (未来可升级为向量检索)
        found_segments = []
        files = glob.glob(os.path.join(kb_path, "**/*.md"), recursive=True)
        files += glob.glob(os.path.join(kb_path, "**/*.txt"), recursive=True)

        for file_path in files:
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    content = f.read()
                    # 简单段落切分
                    paragraphs = content.split("\n\n")
                    for p in paragraphs:
                        if query in p.lower():
                            found_segments.append(f"来自 [{os.path.basename(file_path)}]:\n{p.strip()}")
            except Exception as e:
                logger.warning(f"读取文件 {file_path} 失败: {str(e)}")

        if not found_segments:
            return f"在知识库中未找到关于 '{query}' 的匹配项。"
            
        # 返回前 5 条匹配项
        return "\n---\n".join(found_segments[:5])


# 自动注册
registry.register(KnowledgeBaseTool())
