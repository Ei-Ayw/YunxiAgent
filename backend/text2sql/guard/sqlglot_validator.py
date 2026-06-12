"""
P10: SqlGlotValidator — SQL AST 安全校验。

校验流程(用 sqlglot AST 遍历):
  1. 解析: sqlglot.parse_one(sql, dialect='postgres') 失败 → syntax_error
  2. 语句类型:仅接受 Select / With,否则 forbidden_statement
  3. 多语句检测:分号分隔多语句 → multi_statement
  4. 表白名单:Select.find_all(sqlglot.exp.Table) → 必须在 BUSINESS_TABLES
  5. 列黑名单:password / id_card / credit_card / api_key
  6. 函数白名单:仅允许 COUNT/SUM/AVG/MIN/MAX/ROUND/COALESCE/DATE_TRUNC/EXTRACT/CAST/LOWER/UPPER/ILIKE/LIKE
  7. Join 条件:每个 Join 必须有 on / using
  8. LIMIT 保护:无 Limit → 自动追加 LIMIT 100
  9. 复杂度:Join 数 ≤ 6,子查询 ≤ 3,GroupBy 字段数 ≤ 20
  10. 无 SELECT *:含 Star 在 projections 且不是 count(*) → select_star

输出:ValidationResult
"""
from __future__ import annotations

import re
from typing import Any, List, Optional, Set

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logger import logger
from backend.text2sql.schemas.business_tables import BUSINESS_TABLES


# ============== 常量 ==============

# 允许的函数白名单(全大写)
_ALLOWED_FUNCTIONS: Set[str] = {
    "COUNT",
    "SUM",
    "AVG",
    "MIN",
    "MAX",
    "ROUND",
    "COALESCE",
    "DATE_TRUNC",
    "EXTRACT",
    "CAST",
    "LOWER",
    "UPPER",
    "ILIKE",
    "LIKE",
    "NULLIF",
    "GREATEST",
    "LEAST",
    "ABS",
    "LENGTH",
    "SUBSTRING",
    "CONCAT",
    "REPLACE",
    "TRIM",
    "NOW",
    "CURRENT_DATE",
    "CURRENT_TIMESTAMP",
    "DATE",
    "INTERVAL",
}

# 敏感列黑名单(命中即拒绝)
_SENSITIVE_COLUMNS: Set[str] = {
    "password",
    "id_card",
    "credit_card",
    "api_key",
    "secret",
    "token",
    "private_key",
}

# 复杂度上限
_MAX_JOINS = 6
_MAX_SUBQUERY_DEPTH = 3
_MAX_GROUPBY_COLS = 20
_DEFAULT_LIMIT = 100
_MAX_LIMIT = 1000


# ============== ValidationResult ==============


class ValidationResult(BaseModel):
    """校验结果。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    valid: bool
    sanitized_sql: str = ""
    error_type: Optional[str] = None
    error_message: Optional[str] = None
    injected_limit: bool = False
    warnings: List[str] = Field(default_factory=list)


# ============== SqlGlotValidator ==============


class SqlGlotValidator:
    """
    SQLGlot AST 安全校验器。

    设计原则:
      - 失败 fail-fast,返回第一个违规原因
      - 自动注入 LIMIT 100 保护(不视作失败)
      - 不连 DB,纯静态分析
    """

    def __init__(
        self,
        max_joins: int = _MAX_JOINS,
        max_subquery_depth: int = _MAX_SUBQUERY_DEPTH,
        max_groupby: int = _MAX_GROUPBY_COLS,
        default_limit: int = _DEFAULT_LIMIT,
        max_limit: int = _MAX_LIMIT,
        allowed_tables: Optional[Set[str]] = None,
        allowed_functions: Optional[Set[str]] = None,
    ) -> None:
        self.max_joins = max_joins
        self.max_subquery_depth = max_subquery_depth
        self.max_groupby = max_groupby
        self.default_limit = default_limit
        self.max_limit = max_limit
        self.allowed_tables = set(allowed_tables) if allowed_tables else set(BUSINESS_TABLES)
        self.allowed_functions = (
            set(allowed_functions) if allowed_functions else _ALLOWED_FUNCTIONS
        )

    def validate(self, sql: str) -> ValidationResult:
        """
        主入口。

        Returns:
            ValidationResult(valid=True) 表示通过;
            valid=False 时 error_type / error_message 必填。
        """
        if not sql or not sql.strip():
            return ValidationResult(
                valid=False, error_type="empty_sql", error_message="SQL 为空"
            )

        sql_clean = sql.strip().rstrip(";").strip()

        # 1) 多语句检测 — 在解析前先做
        if self._has_multi_statement(sql_clean):
            return ValidationResult(
                valid=False,
                error_type="multi_statement",
                error_message="禁止多语句(检测到分号分隔的多条 SQL)",
            )

        # 2) sqlglot 解析
        try:
            import sqlglot  # type: ignore
            from sqlglot import exp  # type: ignore

            tree = sqlglot.parse_one(sql_clean, dialect="postgres")
        except Exception as e:
            return ValidationResult(
                valid=False,
                error_type="syntax_error",
                error_message=f"SQL 解析失败: {str(e)[:300]}",
            )

        # 3) 语句类型 — 仅 Select / With
        if not isinstance(tree, (exp.Select, exp.Union)):
            return ValidationResult(
                valid=False,
                error_type="forbidden_statement",
                error_message=f"仅允许 SELECT/WITH 查询,实际: {type(tree).__name__}",
            )

        # 4) 表白名单
        table_check = self._check_tables(tree, exp)
        if not table_check[0]:
            return ValidationResult(
                valid=False,
                error_type="table_not_allowed",
                error_message=table_check[1],
            )

        # 5) 列黑名单
        col_check = self._check_columns(tree, exp)
        if not col_check[0]:
            return ValidationResult(
                valid=False,
                error_type="column_not_allowed",
                error_message=col_check[1],
            )

        # 6) 函数白名单
        func_check = self._check_functions(tree, exp)
        if not func_check[0]:
            return ValidationResult(
                valid=False,
                error_type="function_not_allowed",
                error_message=func_check[1],
            )

        # 7) Join 条件
        join_check = self._check_joins(tree, exp)
        if not join_check[0]:
            return ValidationResult(
                valid=False,
                error_type="join_missing_condition",
                error_message=join_check[1],
            )

        # 8) SELECT * 禁止
        star_check = self._check_select_star(tree, exp)
        if not star_check[0]:
            return ValidationResult(
                valid=False,
                error_type="select_star",
                error_message=star_check[1],
            )

        # 9) 复杂度 — Join 数
        join_count = len(list(tree.find_all(exp.Join)))
        if join_count > self.max_joins:
            return ValidationResult(
                valid=False,
                error_type="too_many_joins",
                error_message=f"Join 数 {join_count} > 上限 {self.max_joins}",
            )

        # 10) 子查询嵌套深度
        depth = self._max_subquery_depth(tree, exp)
        if depth > self.max_subquery_depth:
            return ValidationResult(
                valid=False,
                error_type="subquery_too_deep",
                error_message=f"子查询嵌套深度 {depth} > 上限 {self.max_subquery_depth}",
            )

        # 11) GroupBy 字段数
        group_count = self._group_by_count(tree, exp)
        if group_count > self.max_groupby:
            return ValidationResult(
                valid=False,
                error_type="too_many_groupby",
                error_message=f"GROUP BY 字段数 {group_count} > 上限 {self.max_groupby}",
            )

        # 12) LIMIT 保护
        injected = False
        warnings: List[str] = []
        tree, injected, warnings = self._enforce_limit(tree, exp)
        final_sql = tree.sql(dialect="postgres").rstrip(";").strip() + ";"

        return ValidationResult(
            valid=True,
            sanitized_sql=final_sql,
            injected_limit=injected,
            warnings=warnings,
        )

    # ==================================================================
    # 内部
    # ==================================================================

    @staticmethod
    def _has_multi_statement(sql: str) -> bool:
        """
        检测多语句 — 用 sqlglot 自己的方式或简单字符串分号扫描。

        注意:模型输出可能含分号,我们要的是「真正分号分隔的多条 SQL」,不是
        末尾分号。简单启发:去掉末尾分号后还有分号。
        """
        if not sql:
            return False
        # 去掉字符串里的分号
        stripped = re.sub(r"'[^']*'", "''", sql)
        if stripped.rstrip(";").strip().endswith(";"):
            return True
        # 去掉末尾分号后,内部还有分号
        body = stripped.rstrip(";").strip()
        return ";" in body

    def _check_tables(self, tree: Any, exp: Any) -> tuple:
        """表必须在 allowed_tables。"""
        tables = list(tree.find_all(exp.Table))
        for t in tables:
            tname = (t.name or "").lower()
            if not tname:
                continue
            if tname not in {x.lower() for x in self.allowed_tables}:
                return (False, f"表 '{tname}' 不在白名单中")
        return (True, "")

    def _check_columns(self, tree: Any, exp: Any) -> tuple:
        """列名黑名单 — 命中敏感字段即拒绝。"""
        for col in tree.find_all(exp.Column):
            name = (col.name or "").lower()
            if name in _SENSITIVE_COLUMNS:
                return (False, f"列 '{name}' 命中敏感黑名单")
        return (True, "")

    def _check_functions(self, tree: Any, exp: Any) -> tuple:
        """函数必须在 allowed_functions。"""
        # 抓所有 Func 节点(Anonymous 是 Func 子类,Sum/Count/Max/Min/Avg 也都是)
        # 非真函数的逻辑节点(And/Or/Not/EQ/Like 等)需要先过滤
        _LOGICAL_NODE_NAMES = {
            "AND", "OR", "NOT", "IS", "IN", "BETWEEN", "CASE", "WHEN", "THEN",
            "ELSE", "END", "EQ", "NEQ", "LT", "LTE", "GT", "GTE", "LIKE",
            "ILIKE", "ISNULL", "NOTNULL", "DISTINCT", "STAR", "ALIAS", "COLUMN",
            "IDENTIFIER", "LITERAL", "TABLE", "TABLEALIAS", "FROM", "WHERE",
            "SELECT", "GROUP", "ORDER", "LIMIT", "OFFSET", "JOIN", "UNION",
            "INTERSECT", "EXCEPT", "SUBQUERY", "HAVING", "WITH", "NEG",
        }
        for f in tree.find_all(exp.Func):
            # 优先用类名判断,避免 f.sql() 渲染整段表达式
            type_name = type(f).__name__.upper()
            if type_name in _LOGICAL_NODE_NAMES:
                continue
            # 再 fallback 到 sql 名(取第一个 token)
            sql_name = ""
            try:
                rendered = f.sql(dialect="postgres")
                sql_name = rendered.split("(")[0].strip().split()[0].upper() if "(" in rendered else rendered.strip().upper().split()[0]
            except Exception:
                pass
            if not sql_name:
                sql_name = type_name
            if sql_name in _LOGICAL_NODE_NAMES:
                continue
            if sql_name not in self.allowed_functions:
                return (False, f"函数 '{sql_name}' 不在白名单中")
        return (True, "")

    def _check_joins(self, tree: Any, exp: Any) -> tuple:
        """每个 Join 必须有 on / using。"""
        for j in tree.find_all(exp.Join):
            on = j.args.get("on")
            using = j.args.get("using")
            if on is None and using is None:
                # CROSS JOIN 是允许的(无 on);但 sqlglot 的 Join 用 kind 区分
                kind = (j.args.get("kind") or "").upper()
                if "CROSS" in kind:
                    continue
                return (False, f"Join 缺少 ON/USING 条件 (kind={kind or 'INNER'})")
        return (True, "")

    def _check_select_star(self, tree: Any, exp: Any) -> tuple:
        """禁止 SELECT * (在 projections)。"""
        # 找 select 的 expressions
        for select in [tree] + list(tree.find_all(exp.Select)):
            for proj in select.expressions:
                if isinstance(proj, exp.Star):
                    return (False, "禁止 SELECT *;请明确列出列名")
        return (True, "")

    @staticmethod
    def _max_subquery_depth(tree: Any, exp: Any) -> int:
        """
        计算子查询最大嵌套深度。
        简化:整棵树的 Select 数 - 1(顶层不算)
        """
        try:
            selects = list(tree.find_all(exp.Select))
            # 减去顶层
            depth = max(0, len(selects) - 1)
            return depth
        except Exception:
            return 0

    @staticmethod
    def _group_by_count(tree: Any, exp: Any) -> int:
        for select in [tree] + list(tree.find_all(exp.Select)):
            gb = select.args.get("group")
            if gb is not None:
                # exp.Group
                return len(list(gb.expressions or []))
        return 0

    def _enforce_limit(
        self, tree: Any, exp: Any
    ) -> tuple:
        """
        强制 LIMIT 保护。

        - 没有 LIMIT → 追加 LIMIT default_limit(injected=True)
        - 有 LIMIT 且 > max_limit → 截断到 max_limit
        """
        injected = False
        warnings: List[str] = []
        # 取顶层 Select(包含 With)
        target = tree
        if isinstance(tree, exp.Select):
            limit_expr = tree.args.get("limit")
            if limit_expr is None:
                tree.set("limit", exp.Limit(expression=exp.Literal.number(self.default_limit)))
                injected = True
            else:
                # 截断(可能 val 是 str 或 int)
                try:
                    raw = limit_expr.expression.this
                    val = int(str(raw))
                    if val > self.max_limit:
                        tree.set(
                            "limit",
                            exp.Limit(expression=exp.Literal.number(self.max_limit)),
                        )
                        warnings.append(
                            f"LIMIT {val} 超过上限 {self.max_limit},已截断"
                        )
                except Exception:
                    pass
        elif isinstance(tree, exp.Union):
            # UNION 的 LIMIT 在外层:先简单给一个 limit 到顶层 select
            for s in [tree.left, tree.right]:
                if isinstance(s, exp.Select) and s.args.get("limit") is None:
                    s.set("limit", exp.Limit(expression=exp.Literal.number(self.default_limit)))
                    injected = True

        return tree, injected, warnings
