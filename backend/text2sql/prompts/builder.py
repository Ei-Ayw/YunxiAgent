"""
P9: PromptBuilder — 给 MLX 3B 4-bit 喂的 prompt。

结构:
  [SYSTEM]
    1) 角色 + 输出格式
    2) 安全约束(只读 SELECT/WITH,禁写)
    3) Schema 忠实原则(只能引用提供的表/字段)
    4) 业务规则(指标/默认过滤/LIMIT/禁 SELECT *)
    5) 失败兜底(CANNOT_GENERATE_SQL)
  [M-SCHEMA]
    mschema_text(P8 产,已限 6000 chars)
  [FEW-SHOT]
    1-3 条(优先 verified_query 查,查不到用静态兜底)
  [USER]
    原问题 + 输出格式约束

长度裁剪:
  - mschema_text:max 6000 chars(超截)
  - few-shot:max 3 条,每条 sql 200 chars
  - 总 prompt 不做硬限 — 3B 4-bit ctx 通常 4-8k tokens,够用
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from backend.core.logger import logger
from backend.text2sql.prompts.feishot import FEW_SHOT_EXAMPLES
from backend.text2sql.retrieval.context import QueryContext


# ============== 常量 ==============

# 截断阈值
PROMPT_MAX_MSCHEMA_CHARS: int = 6000
PROMPT_MAX_FEW_SHOT: int = 3
PROMPT_MAX_FEWSHOT_SQL_CHARS: int = 200

# ============== System Prompt ==============

SYSTEM_PROMPT: str = """你是 PostgreSQL 专家。请仅根据提供的 M-Schema 生成只读 SELECT/WITH 查询,严格遵守规则:

1. 只允许 SELECT 或 WITH 开头的查询。
2. 禁止任何写操作:INSERT / UPDATE / DELETE / MERGE / DROP / ALTER / CREATE / TRUNCATE / GRANT / REVOKE。
3. 只能引用 M-Schema 中明确给出的表与字段;不要猜测不存在的列。
4. 业务指标(如 GMV、客单价)走对应字段/视图,不要重新组合。
5. 默认过滤:未指定时间范围时不加日期过滤;状态未指定时不加 status 过滤。
6. 聚合/明细查询外层包 LIMIT 100,严禁返回超过 100 行。
7. 严禁 SELECT *;明确列出需要的列名。
8. 严禁解释、Markdown、代码块围栏;直接输出 SQL。
9. 若信息不足或问题无法用提供的 schema 表示,只输出一行:CANNOT_GENERATE_SQL
"""

# ============== User 模板 ==============

SQL_GENERATION_TEMPLATE: str = """# M-Schema
{mschema}

# 业务表 Join 提示
{join_hint}

# 参考样例
{few_shot}

# 用户问题
{question}

# 输出
仅输出 SQL(或 CANNOT_GENERATE_SQL)。不要解释。"""


# ============== Builder ==============


class PromptBuilder:
    """
    把 QueryContext + 用户问题 → 完整 prompt。

    缓存:同 question 短窗内复用(避免 1 轮对话里多次 build),可选。
    """

    def __init__(self, few_shot_fallback: Optional[List[Dict[str, Any]]] = None) -> None:
        self._few_shot_fallback = few_shot_fallback or FEW_SHOT_EXAMPLES
        self._cache: Dict[str, str] = {}
        self._cache_max = 32

    def build(
        self,
        query_context: QueryContext,
        question: Optional[str] = None,
    ) -> str:
        """
        主入口。

        Args:
            query_context: P8 产出
            question: 用户问题(默认取 query_context.original_question)

        Returns:
            完整 prompt 字符串
        """
        q = question or query_context.original_question or ""
        if not q:
            return ""

        cache_key = self._cache_key(query_context, q)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        mschema = self._truncate_mschema(query_context.mschema_text or "")
        join_hint = self._format_join_hint(query_context)
        few_shot_block = self._format_few_shot(query_context, q)

        prompt = SQL_GENERATION_TEMPLATE.format(
            mschema=mschema,
            join_hint=join_hint,
            few_shot=few_shot_block,
            question=q,
        )

        # 简单 LRU 截断
        if len(self._cache) >= self._cache_max:
            # 弹掉最早插入(简化版 — 不是真 LRU,但够用)
            try:
                first_key = next(iter(self._cache))
                self._cache.pop(first_key, None)
            except StopIteration:
                pass
        self._cache[cache_key] = prompt

        return prompt

    # ==================================================================
    # 内部:截断 / 拼接
    # ==================================================================

    @staticmethod
    def _cache_key(qc: QueryContext, question: str) -> str:
        # 简化:mschema 长度 + question — 同问题同 schema 走缓存
        return f"{len(qc.mschema_text or '')}::{len(qc.matched_entities)}::{question}"

    @staticmethod
    def _truncate_mschema(text: str) -> str:
        if len(text) <= PROMPT_MAX_MSCHEMA_CHARS:
            return text
        truncated = text[: PROMPT_MAX_MSCHEMA_CHARS - 50]
        return truncated + "\n...(mschema 截断,后续字段省略)"

    @staticmethod
    def _format_join_hint(qc: QueryContext) -> str:
        """从 join_path 拼一段简短的 join 提示(放 prompt 增强模型)。"""
        jp = qc.join_path
        if not jp or not jp.joins:
            return "(无特殊 join 提示)"
        lines: List[str] = []
        for j in jp.joins[:8]:  # 最多 8 条
            lines.append(
                f"- {j.from_table}.{j.from_column} = {j.to_table}.{j.to_column}"
            )
        if jp.unreachable_tables:
            lines.append(f"注意:不可达表 {jp.unreachable_tables}")
        return "\n".join(lines)

    def _format_few_shot(self, qc: QueryContext, question: str) -> str:
        """
        few-shot 段:
          1) 查 verified_query(intent 相同 + 相似)— 简化:先返 None
          2) 查不到 → 用静态 FEW_SHOT_EXAMPLES
          3) 截到 3 条 × 200 chars

        实际项目里 verified_query 表的相似度检索可在 P9 后续迭代接入,本节先
        用静态兜底 + 留扩展点(_fetch_verified_examples)。
        """
        verified = self._fetch_verified_examples(qc, question)
        examples = verified if verified else self._few_shot_fallback

        # 截到 top-3
        examples = examples[:PROMPT_MAX_FEW_SHOT]
        if not examples:
            return "(无参考样例)"

        blocks: List[str] = []
        for i, ex in enumerate(examples, 1):
            q = (ex.get("question") or "").strip()
            sql = (ex.get("sql") or "").strip()
            if len(sql) > PROMPT_MAX_FEWSHOT_SQL_CHARS:
                sql = sql[: PROMPT_MAX_FEWSHOT_SQL_CHARS] + "..."
            blocks.append(f"## 样例 {i}\n问题:{q}\nSQL:\n{sql}")
        return "\n\n".join(blocks)

    def _fetch_verified_examples(
        self, qc: QueryContext, question: str
    ) -> List[Dict[str, Any]]:
        """
        从 verified_query 表查相似样例。

        默认实现:返空(由静态 few-shot 兜底)。
        可在 P9.1 接入向量相似度或按 intent_code 匹配。
        """
        return []
