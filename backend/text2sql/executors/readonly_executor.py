"""
P10: ReadOnlyExecutor — 安全只读 SQL 执行器。

安全措施:
  - 关键词黑名单(DML/DDL 拦截)
  - 起始关键词白名单(SELECT/WITH)
  - 多语句检测(禁止 ; 分隔)
  - SET LOCAL statement_timeout / lock_timeout / idle_in_transaction_session_timeout
  - SET TRANSACTION READ ONLY
  - 行数/列数上限保护
  - PG 错误分类

设计原则:
  - 自包含,不依赖外部 sql_executor
  - 失败时 throw ReadOnlyExecutionError(error_type)
  - Py3.9 兼容: 全 Optional[X]
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logger import logger
from backend.services.memory.database import db


# ============== 常量 ==============

FORBIDDEN_KEYWORDS = frozenset({
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE",
    "TRUNCATE", "GRANT", "REVOKE", "EXECUTE", "CALL",
    "COPY", "VACUUM", "REINDEX", "CLUSTER",
})

ALLOWED_START_KEYWORDS = frozenset({"SELECT", "WITH"})

_DEFAULT_STATEMENT_TIMEOUT_MS = 800
_DEFAULT_LOCK_TIMEOUT_MS = 100
_DEFAULT_IDLE_IN_TX_TIMEOUT_MS = 1000
_MAX_ROWS = 100
_MAX_COLUMNS = 50


# ============== ReadOnlyResult ==============


class ReadOnlyResult(BaseModel):
    """只读执行器结果(对前端友好的简化版)。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    columns: List[str] = Field(default_factory=list)
    rows: List[Dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    execution_time_ms: int = 0
    truncated: bool = False
    markdown_table: str = ""
    summary: str = ""


# ============== 异常 ==============


class ReadOnlyExecutionError(Exception):
    """ReadOnlyExecutor 异常。"""

    def __init__(self, message: str, error_type: str = "execution_error") -> None:
        super().__init__(message)
        self.error_type = error_type


# ============== ReadOnlyExecutor ==============


class ReadOnlyExecutor:
    """
    安全只读 SQL 执行器。

    特性:
      1) SQL 黑名单 + 白名单 + 多语句检测
      2) 事务内 SET LOCAL ... + SET TRANSACTION READ ONLY
      3) 行数上限 100, 列数上限 50
      4) 输出结构化 Pydantic
    """

    MAX_COLUMNS = 50

    def __init__(
        self,
        max_rows: int = _MAX_ROWS,
        max_columns: int = _MAX_COLUMNS,
        statement_timeout_ms: int = _DEFAULT_STATEMENT_TIMEOUT_MS,
        lock_timeout_ms: int = _DEFAULT_LOCK_TIMEOUT_MS,
        idle_in_tx_timeout_ms: int = _DEFAULT_IDLE_IN_TX_TIMEOUT_MS,
    ) -> None:
        self.max_rows = max_rows
        self.max_columns = max_columns
        self.statement_timeout_ms = statement_timeout_ms
        self.lock_timeout_ms = lock_timeout_ms
        self.idle_in_tx_timeout_ms = idle_in_tx_timeout_ms

    # ==================================================================
    # SQL 安全校验 (原 sql_executor 逻辑内联)
    # ==================================================================

    @staticmethod
    def _strip_comments(sql: str) -> str:
        """去掉 SQL 中的单行(-- )和多行(/* */)注释。"""
        sql = re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)
        sql = re.sub(r"--.*$", "", sql, flags=re.MULTILINE)
        return sql

    def _check_columns(self, sql: str) -> None:
        """列数超 MAX_COLUMNS 拒绝,防止被滥用做全表导出。"""
        m = re.search(r"SELECT\s+(.*?)\s+FROM", sql, flags=re.IGNORECASE | re.DOTALL)
        if not m:
            return
        cols_raw = m.group(1).strip()
        if cols_raw == "*":
            return
        cols = [c.strip() for c in cols_raw.split(",") if c.strip()]
        if len(cols) > self.MAX_COLUMNS:
            raise ReadOnlyExecutionError(
                f"列数 {len(cols)} 超过 {self.MAX_COLUMNS} 上限,可能被滥用",
                error_type="too_many_columns",
            )

    def _validate_sql(self, sql: str) -> str:
        """
        SQL 安全校验:
        1. 关键词黑名单
        2. 起始关键词白名单
        3. 多语句检测（禁止 ; 分隔的多条 SQL）
        """
        sql_trimmed = sql.strip()

        if not sql_trimmed:
            raise ReadOnlyExecutionError("SQL 为空", error_type="empty_sql")

        # 多语句检测
        stripped_for_semicolon = sql_trimmed.rstrip(";").strip()
        if ";" in stripped_for_semicolon:
            raise ReadOnlyExecutionError(
                "禁止多语句执行(检测到分号分隔的多条 SQL)",
                error_type="multi_statement",
            )

        # 起始关键词白名单
        first_word = sql_trimmed.split()[0].upper()
        if first_word not in ALLOWED_START_KEYWORDS:
            raise ReadOnlyExecutionError(
                f"只允许 SELECT 或 WITH 查询,检测到起始关键词: {first_word}",
                error_type="forbidden_start_keyword",
            )

        # 关键词黑名单
        sql_no_comments = self._strip_comments(sql_trimmed)
        tokens = re.findall(r"[a-zA-Z_]+", sql_no_comments)
        for token in tokens:
            if token.upper() in FORBIDDEN_KEYWORDS:
                raise ReadOnlyExecutionError(
                    f"禁止的关键词: {token.upper()}",
                    error_type="forbidden_keyword",
                )

        return sql_trimmed

    # ==================================================================
    # 主入口
    # ==================================================================

    async def execute(self, sql: str) -> ReadOnlyResult:
        """
        主入口。

        :param sql: 待执行的 SQL
        :return: ReadOnlyResult
        :raises ReadOnlyExecutionError: 失败时
        """
        if not sql or not sql.strip():
            raise ReadOnlyExecutionError("SQL 为空", error_type="empty_sql")

        sql_clean = sql.strip().rstrip(";").strip()

        # 1) 列数硬上限校验
        self._check_columns(sql_clean)

        # 2) 安全校验(黑名单/白名单/多语句)
        safe_sql = self._validate_sql(sql_clean)

        # 3) LIMIT 保护
        final_sql = self._add_limit(safe_sql)

        # 4) 执行
        logger.info(f"ReadOnlyExecutor: 执行 {final_sql[:200]}...")
        t0 = time.perf_counter()
        try:
            rows = await self._run_in_readonly_tx(final_sql)
        except Exception as e:
            error_msg = str(e)
            logger.warning(f"ReadOnlyExecutor: 查询失败: {error_msg[:200]}")
            error_type = self._classify_error(error_msg)
            raise ReadOnlyExecutionError(
                f"SQL 执行失败: {error_msg[:500]}",
                error_type=error_type,
            ) from e
        elapsed_ms = int((time.perf_counter() - t0) * 1000)

        # 5) 空结果
        if not rows:
            return ReadOnlyResult(
                columns=[],
                rows=[],
                row_count=0,
                execution_time_ms=elapsed_ms,
                truncated=False,
                markdown_table="",
                summary="查询结果为空,没有找到匹配的数据。",
            )

        # 6) 列数保护
        columns = list(rows[0].keys())
        if len(columns) > self.max_columns:
            columns = columns[: self.max_columns]
            logger.warning(
                f"ReadOnlyExecutor: 列数 {len(rows[0].keys())} 超过上限 {self.max_columns}, 截断"
            )

        # 7) 行数保护
        truncated = len(rows) > self.max_rows
        if truncated:
            rows = rows[: self.max_rows]

        # 8) 转 List[dict]
        row_dicts: List[Dict[str, Any]] = []
        for r in rows:
            row_dicts.append({c: r.get(c) for c in columns})

        # 9) 渲染 markdown / summary
        markdown = self._format_markdown(columns, row_dicts, truncated)
        summary = self._generate_summary(columns, row_dicts, elapsed_ms, truncated)

        return ReadOnlyResult(
            columns=columns,
            rows=row_dicts,
            row_count=len(row_dicts),
            execution_time_ms=elapsed_ms,
            truncated=truncated,
            markdown_table=markdown,
            summary=summary,
        )

    # ==================================================================
    # 内部
    # ==================================================================

    def _add_limit(self, sql: str) -> str:
        """追加 LIMIT 保护(若没有)。"""
        sql_upper = sql.upper().rstrip(";").strip()
        if "LIMIT" in sql_upper:
            m = re.search(r"LIMIT\s+(\d+)", sql_upper)
            if m and int(m.group(1)) > self.max_rows:
                sql = re.sub(
                    r"LIMIT\s+\d+",
                    f"LIMIT {self.max_rows}",
                    sql,
                    flags=re.IGNORECASE,
                )
            return sql
        return f"{sql.rstrip(';')} LIMIT {self.max_rows}"

    async def _run_in_readonly_tx(self, sql: str) -> List[Dict[str, Any]]:
        """
        在事务内先后跑 SET LOCAL + SET TRANSACTION READ ONLY + 业务 SQL。
        事务结束自动 commit,SET LOCAL 跟着失效。
        """
        from sqlalchemy import text as _sql_text

        async with db.session_factory() as session:
            async with session.begin():
                await session.execute(
                    _sql_text(
                        f"SET LOCAL statement_timeout = '{self.statement_timeout_ms}ms'"
                    )
                )
                await session.execute(
                    _sql_text(
                        f"SET LOCAL lock_timeout = '{self.lock_timeout_ms}ms'"
                    )
                )
                await session.execute(
                    _sql_text(
                        f"SET LOCAL idle_in_transaction_session_timeout = "
                        f"'{self.idle_in_tx_timeout_ms}ms'"
                    )
                )
                await session.execute(_sql_text("SET TRANSACTION READ ONLY"))
                result = await session.execute(_sql_text(sql), {})
                return [dict(row) for row in result.mappings()]

    @staticmethod
    def _classify_error(error_msg: str) -> str:
        """根据 PG 错误信息分类。"""
        m = error_msg.lower()
        if "timeout" in m or "canceling statement" in m:
            return "db_timeout"
        if "permission denied" in m:
            return "permission_denied"
        if "syntax error" in m or "parse error" in m:
            return "sql_syntax_error"
        if "does not exist" in m and "column" in m:
            return "schema_column_error"
        if "does not exist" in m and "relation" in m:
            return "schema_table_error"
        if "division by zero" in m:
            return "value_error"
        return "execution_failed"

    @staticmethod
    def _format_markdown(
        columns: List[str],
        rows: List[Dict[str, Any]],
        truncated: bool,
        max_display_rows: int = 50,
    ) -> str:
        if not columns or not rows:
            return ""
        display = rows[:max_display_rows]
        header = "| " + " | ".join(str(c) for c in columns) + " |"
        sep = "| " + " | ".join("---" for _ in columns) + " |"
        lines = [header, sep]
        for r in display:
            cells = []
            for col in columns:
                v = r.get(col)
                if v is None:
                    cells.append("NULL")
                elif isinstance(v, float):
                    cells.append(f"{v:.2f}")
                else:
                    cells.append(str(v))
            lines.append("| " + " | ".join(cells) + " |")
        if truncated or len(rows) > max_display_rows:
            omitted = len(rows) - len(display)
            lines.append(f"\n> 仅显示前 {len(display)} 行,共 {len(rows)} 行结果")
        return "\n".join(lines)

    @staticmethod
    def _generate_summary(
        columns: List[str],
        rows: List[Dict[str, Any]],
        elapsed_ms: int,
        truncated: bool,
    ) -> str:
        if not rows:
            return "查询结果为空。"
        rc = len(rows)
        cc = len(columns)
        col_names = ", ".join(columns[:8])
        if cc > 8:
            col_names += f" 等 {cc} 个字段"
        parts = [f"查询返回 {rc} 行 × {cc} 列数据"]
        if truncated:
            parts.append("(结果已截断)")
        parts.append(f"耗时 {elapsed_ms}ms")
        parts.append(f"涉及字段: {col_names}")
        if rc >= 1 and cc >= 1:
            for col in columns:
                vals = []
                for r in rows:
                    v = r.get(col)
                    if v is not None and isinstance(v, (int, float)):
                        vals.append(v)
                if len(vals) >= 2:
                    mn, mx = min(vals), max(vals)
                    avg = round(sum(vals) / len(vals), 2)
                    parts.append(f"{col}: 最小={mn}, 最大={mx}, 平均={avg}")
        return "。".join(parts) + "。"


# 全局单例
readonly_executor = ReadOnlyExecutor()
