"""
P9: Prompt 构建器 + 静态 few-shot。

- PromptBuilder:组合 system_prompt + mschema_text + few-shot + 用户问题
- FEW_SHOT_EXAMPLES:静态兜底(数据库查不到 verified 时用)
- SQL_GENERATION_TEMPLATE:用户问题 + 输出格式约束
"""
from __future__ import annotations

from backend.text2sql.prompts.builder import (
    FEW_SHOT_EXAMPLES,
    PROMPT_MAX_MSCHEMA_CHARS,
    PROMPT_MAX_FEW_SHOT,
    PromptBuilder,
    SQL_GENERATION_TEMPLATE,
    SYSTEM_PROMPT,
)

__all__ = [
    "PromptBuilder",
    "SYSTEM_PROMPT",
    "SQL_GENERATION_TEMPLATE",
    "FEW_SHOT_EXAMPLES",
    "PROMPT_MAX_MSCHEMA_CHARS",
    "PROMPT_MAX_FEW_SHOT",
]
