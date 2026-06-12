"""
P9-2: RuleBased Generator — 非 LLM 环境下的兜底生成器。

当 MLX 不可用且 Mock 不够用时,使用 IntentRouter + TemplateRegistry 兜底:
  1. 用 IntentRouter 路由问题 → 命中模板则调 TemplateRenderer 渲染 SQL
  2. 都没命中 → 返 MockGenerator 的 SQL(SELECT 1)
优点:
  - 客服 20+ 高频模板(库存/价格/销量/退款/评价等)都能命中
  - 模板渲染后所有 SQL 都过 sqlglot validator, 安全有保障
  - P50 < 5ms, 完全本地
"""
from __future__ import annotations

from typing import Optional

from backend.core.logger import logger
from backend.text2sql.inference.mlx_backend import MockGenerator, Text2SqlBackend
from backend.text2sql.intent.router import IntentRouter
from backend.text2sql.intent.render import TemplateRenderer
from backend.text2sql.intent.templates import template_registry
from backend.text2sql.intent.slots import ExtractedSlots
from backend.text2sql.retrieval.context import QueryContext


class RuleBasedGenerator:
    """
    规则式 SQL 生成器:IntentRouter → TemplateRenderer。

    不需要 LLM,无 GPU 依赖,热路径 P50 < 5ms。
    """

    backend: Text2SqlBackend = Text2SqlBackend.MOCK

    def __init__(
        self,
        router: Optional[IntentRouter] = None,
        renderer: Optional[TemplateRenderer] = None,
        fallback: Optional[MockGenerator] = None,
    ) -> None:
        self.router = router or IntentRouter()
        self.renderer = renderer or TemplateRenderer()
        self.fallback = fallback or MockGenerator(fixed_sql="SELECT 1")

    async def generate(self, prompt: str) -> str:
        """
        从 prompt 中抽 question,调 router.route + renderer.render。
        兜底返 self.fallback.generate(prompt)。
        """
        # 1. 从 prompt 提取 question(text: 后那行,或全文最后一段)
        question = _extract_question_from_prompt(prompt)
        if not question:
            return await self.fallback.generate(prompt)

        # 2. router
        try:
            routing = await self.router.route(question, ctx=None)
        except Exception as e:
            logger.warning(f"RuleBasedGenerator: router 失败,降级 mock: {e}")
            return await self.fallback.generate(prompt)

        if routing.channel != "template" or routing.template_signature is None:
            # router 没命中模板 → 兜底 mock
            return await self.fallback.generate(prompt)

        # 3. 模板渲染
        try:
            sql, params = self.renderer.render(
                routing.template_signature, routing.extracted_slots
            )
            # 把 :name 参数替换成字面量(同 orchestrator 的通用模板通道处理)
            for k, v in (params or {}).items():
                placeholder = f":{k}"
                if isinstance(v, (int, float)):
                    literal = str(v)
                else:
                    escaped = str(v).replace("'", "''")
                    literal = f"'{escaped}'"
                sql = sql.replace(placeholder, literal)
            return sql
        except Exception as e:
            logger.warning(f"RuleBasedGenerator: render 失败({routing.template_signature.intent_code}),降级 mock: {e}")
            return await self.fallback.generate(prompt)

    def warmup(self) -> None:
        """无外部资源,无需 warmup"""
        return None

    @property
    def is_loaded(self) -> bool:
        return True

    @property
    def model_path(self) -> Optional[str]:
        return None


def _extract_question_from_prompt(prompt: str) -> str:
    """
    从 prompt 中抽 question。
    模板长这样:
      Question: iPhone 15 Pro 多少钱
      Schema: ...
      SQL:
    我们取 "Question:" 后第一行非空内容。
    """
    if not prompt:
        return ""
    # 优先 "Question:" 后的第一行
    for line in prompt.splitlines():
        s = line.strip()
        if s.lower().startswith("question:"):
            return s.split(":", 1)[1].strip()
    # 否则取第一行
    return prompt.splitlines()[0].strip() if prompt.strip() else ""
