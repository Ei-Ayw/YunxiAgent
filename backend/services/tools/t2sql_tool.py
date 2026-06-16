"""
模块: t2sql_tool

功能描述: Text-to-SQL 工具,让 Chat Agent (ReAct loop) 能直接调
后端 orchestrator 处理用户的数据查询请求,而不是退化成 web_search。

替代 chat 流里的 LLM "瞎调 web_search 搜商品价格"路径,真正的 SQL 走
orchestrator.process(question, domain="retail") 直出。
"""
import uuid
from typing import Any, Dict, List

from backend.core.interfaces.base_tool import BaseTool
from backend.core.logger import logger
from backend.services.tool_manager import registry


class T2SqlQueryTool(BaseTool):
    """
    把用户问句转成 SQL 并执行,返回结构化结果。
    - 命中 retail 模板:用 retail_templates 走 95% 模板通道
    - 不命中:降级通用 IntentRouter + TemplateRenderer
    - 命中但 SQL 校验/执行失败:返 verdict=error 状态,LLM 据此可重试
    """

    def __init__(self) -> None:
        self._name = "t2sql_query"
        self._description = (
            "查询业务数据库(商品/订单/客户/库存/退款/销售聚合)。"
            "输入自然语言中文问题,直接得到 SQL 执行结果(JSON: columns/rows/markdown_table)。"
            "**优先用这个工具查业务数据,不要用 web_search 搜产品价格/库存**。"
            "适合:商品价格、库存、销量排行、退款率、客户统计、价格区间、型号对比等。"
            "不适合:闲聊、文档检索(用其他工具)。"
        )
        self._parameters = {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "用户的自然语言查询,例:极光 Lite 2762 多少钱 / 销量最高的 5 款 / 退款率",
                },
                "domain": {
                    "type": "string",
                    "enum": ["retail"],
                    "description": "域路由。当前工具仅支持 retail=零售商品/订单/库存。",
                    "default": "retail",
                },
            },
            "required": ["question"],
        }

    async def execute(self, **kwargs) -> Any:
        """
        调 QueryOrchestrator.process(question, domain).
        返精简 dict: {state, channel, generated_sql, columns, rows, markdown_table, error}
        LLM 用 markdown_table 当做人类可读答案即可。
        """
        question = (kwargs.get("question") or "").strip()
        domain = kwargs.get("domain") or "retail"
        if not question:
            return {"error": "question 不能为空", "rows": [], "markdown_table": "(空)"}
        if domain != "retail":
            return {
                "error": "t2sql_query 当前仅支持 retail 域",
                "rows": [],
                "markdown_table": "(不支持的 domain)",
            }

        # 延迟 import 避免循环依赖
        try:
            from backend.text2sql.orchestrator import query_orchestrator
        except Exception as e:
            logger.exception("t2sql_tool: 引入 orchestrator 失败")
            return {"error": f"orchestrator 不可用: {e}", "rows": [], "markdown_table": "(错误)"}

        try:
            result = await query_orchestrator.process(
                question=question,
                request_id=f"t2sql-tool-{uuid.uuid4().hex[:12]}",
                user_id=None,
                session_id=None,
                domain=domain,
            )
        except Exception as e:
            logger.exception(f"t2sql_tool: orchestrator.process 异常: {e}")
            return {
                "error": f"orchestrator 异常: {e}",
                "rows": [],
                "markdown_table": "(执行错误)",
            }

        ror = getattr(result, "read_only_result", None) or {}
        if hasattr(ror, "model_dump"):
            ror = ror.model_dump()
        rows = ror.get("rows", []) if isinstance(ror, dict) else []
        columns = ror.get("columns", []) if isinstance(ror, dict) else []
        md = ror.get("markdown_table", "") if isinstance(ror, dict) else ""
        verdict_obj = getattr(result, "verdict", None)
        verdict = getattr(verdict_obj, "verdict", "") or (verdict_obj.get("verdict") if isinstance(verdict_obj, dict) else "") or ""
        return {
            "state": getattr(result, "state", "UNKNOWN"),
            "channel": getattr(result, "channel", "?"),
            "verdict": verdict,
            "generated_sql": getattr(result, "generated_sql", "")[:500],
            "columns": columns,
            "rows": rows[:50],  # 限 50 行给 LLM
            "row_count": ror.get("row_count", 0) if isinstance(ror, dict) else 0,
            "markdown_table": md[:2000] if md else "(无表格)",
            "error": getattr(result, "error_type", "") or "",
        }


# 模块级实例 + 注册(被 main.py lifespan 加载时即生效)
t2sql_query_tool = T2SqlQueryTool()
registry.register(t2sql_query_tool)
logger.info("[P13-RETAIL] 已注册工具: t2sql_query (Text-to-SQL 工具)")
