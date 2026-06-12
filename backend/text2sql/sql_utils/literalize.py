"""
共享 SQL 参数字面化工具。

把 :name 占位符替换成 SQL 字面量,统一三处实现:
  - backend.text2sql.orchestrator._try_retail_template
  - backend.text2sql.inference.rule_based_generator.RuleBasedGenerator
  - tests.retail_eval.harness._literal_sql

设计要点:
  - 按 key 长度倒序排,避免 :model 替换时误伤 :model_like
  - 字符串加单引号 + 双单引号转义
  - 数字/布尔/None 直接格式化

review 反馈:review #4 / #7 — 重复实现,改一处忘改另外两处会让 retail_template、
RuleBasedGenerator、harness 渲染出不同 SQL。
"""
from __future__ import annotations

from typing import Any, Dict


def literalize_params(sql: str, params: Dict[str, Any]) -> str:
    """
    把 SQL 里的 :name 占位符替换为字面量。

    字符串:'iPhone'  →  "'iPhone'"
    转义:  'O''Brien' (双单引号是 PG 标准)
    数字:  42 / 3.14
    None:  NULL
    bool:  TRUE / FALSE
    """
    if not params:
        return sql
    final = sql
    for k, v in sorted(params.items(), key=lambda kv: -len(kv[0])):
        placeholder = f":{k}"
        if isinstance(v, bool):
            literal = "TRUE" if v else "FALSE"
        elif v is None:
            literal = "NULL"
        elif isinstance(v, (int, float)):
            literal = str(v)
        else:
            escaped = str(v).replace("'", "''")
            literal = f"'{escaped}'"
        final = final.replace(placeholder, literal)
    return final
