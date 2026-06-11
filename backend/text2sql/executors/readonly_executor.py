"""
P10: ReadOnlyExecutor — 强化只读执行器(包装 sql_executor)。

强化点(在 sql_executor 已有黑名单基础上):
  - SET LOCAL statement_timeout / lock_timeout / idle_in_transaction_session_timeout
  - SET TRANSACTION READ ONLY
  - 单条 SQL 用 `SET LOCAL ... ; {sql}` 在单次 db.execute 中执行
  - 行数 ≤ 100(本模块更严格,sql_executor 默认 1000)
  - 列数 ≤ 50(沿用 _check_columns)
  - 单行数字自动 min/max/avg(沿用 summary 生成)

设计原则:
  - 包装, 不重写 sql_executor
  - 失败时 throw ReadOnlyExecutionError(error_type)
  - Py3.9 兼容: 全 Optional[X]
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logger import logger
from backend.services.memory.database import db
from backend.services.sql_executor import sql_executor, SQLExecutionError


# ============== 常量 ==============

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
    强化只读执行器。

    与 sql_executor 的差异:
      1) 单次执行包 SET LOCAL ... SET TRANSACTION READ ONLY,确保只读
      2) 行数上限更低(100 vs 1000)
      3) 输出结构化 Pydantic
    """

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

    async def execute(self, sql: str) -> ReadOnlyResult:
        """
        主入口。

        :param sql: 已通过 SqlGlotValidator 校验的 SQL
        :return: ReadOnlyResult
        :raises ReadOnlyExecutionError: 失败时
        """
        if not sql or not sql.strip():
            raise ReadOnlyExecutionError("SQL 为空", error_type="empty_sql")

        sql_clean = sql.strip().rstrip(";").strip()

        # 1) 复用 sql_executor 的 _validate_sql 做黑名单二次校验
        try:
            safe_sql = sql_executor._validate_sql(sql_clean)  # noqa: SLF001
        except SQLExecutionError as e:
            raise ReadOnlyExecutionError(str(e), error_type=e.error_type) from e

        # 2) LIMIT 保护(sql_executor 内部也有,这里再追加一道)
        final_sql = self._add_limit(safe_sql)

        # 3) 执行
        #    asyncpg 不支持 multi-statement prepared statement —
        #    用 db.session_factory 开一个事务,先后跑 SET LOCAL + 查询,
        #    事务结束自动 commit/rollback。事务结束 SET LOCAL 自动失效。
        logger.info(f"ReadOnlyExecutor: 执行 {final_sql[:200]}...")
        t0 = time.perf_counter()
        try:
            rows = await self._run_in_readonly_tx(final_sql)
        except Exception as e:
            error_msg = str(e)
            logger.warning(f"ReadOnlyExecutor: 查询失败: {error_msg[:200]}")
            # 解析 PG 错误码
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
            # 检查是否过大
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

    def _wrap_with_safety(self, sql: str) -> str:
        """
        用 SET LOCAL + SET TRANSACTION READ ONLY 包裹单条 SQL(供 _run_in_readonly_tx 用)。

        注意:SET LOCAL 只在当前事务内有效,asyncpg 走 text(query) 单语句,
        本身不在事务里 — 但 SET TRANSACTION READ ONLY 仍能在 auto-commit 下生效。
        """
        parts = [
            f"SET LOCAL statement_timeout = '{self.statement_timeout_ms}ms'",
            f"SET LOCAL lock_timeout = '{self.lock_timeout_ms}ms'",
            f"SET LOCAL idle_in_transaction_session_timeout = '{self.idle_in_tx_timeout_ms}ms'",
            "SET TRANSACTION READ ONLY",
            sql.rstrip(";").strip(),
        ]
        return ";\n".join(parts) + ";"

    async def _run_in_readonly_tx(self, sql: str) -> List[Dict[str, Any]]:
        """
        在事务内先后跑 SET LOCAL + SET TRANSACTION READ ONLY + 业务 SQL。

        asyncpg prepared statement 不支持多语句,所以用事务包装。
        事务结束自动 commit,SET LOCAL 跟着失效 — 干净。
        """
        from sqlalchemy import text as _sql_text

        # 用 session_factory 开一个事务
        async with db.session_factory() as session:
            async with session.begin():
                # 1) SET LOCAL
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
                # 2) SET TRANSACTION READ ONLY
                await session.execute(_sql_text("SET TRANSACTION READ ONLY"))
                # 3) 业务 SQL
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
        # 单行数字 → min/max/avg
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
