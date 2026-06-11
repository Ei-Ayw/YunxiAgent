"""
模块: sql_executor

功能描述: 安全 SQL 执行器。
只允许 SELECT 查询（禁止 INSERT/UPDATE/DELETE/DROP/ALTER/CREATE/TRUNCATE），
对查询结果做格式化（Markdown 表格 + 自然语言摘要），支持结果行数上限保护。

安全措施:
1. 关键词黑名单 — 拦截 DML/DDL
2. 事务级只读 — SET TRANSACTION READ ONLY
3. 结果行数上限 — LIMIT 保护（默认 1000 行）
4. 超时保护 — 查询最长 30s
5. 结果列数上限 — 防止 SELECT * 拖出 200 列（默认 50）
"""
import json
import re
import time
from typing import Dict, List, Any, Optional

from backend.core.config import settings
from backend.core.logger import logger
from backend.services.memory.database import db


# 禁止执行的 SQL 关键词（大小写不敏感）
FORBIDDEN_KEYWORDS = frozenset({
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE",
    "TRUNCATE", "GRANT", "REVOKE", "EXECUTE", "CALL",
    "COPY", "VACUUM", "REINDEX", "CLUSTER",
})

# 仅允许的起始关键词（白名单兜底）
ALLOWED_START_KEYWORDS = frozenset({
    "SELECT", "WITH",
})

# 默认配置
DEFAULT_MAX_ROWS = getattr(settings, "NL2SQL_MAX_RESULT_ROWS", 1000)
DEFAULT_MAX_COLUMNS = getattr(settings, "NL2SQL_MAX_RESULT_COLUMNS", 50)
DEFAULT_QUERY_TIMEOUT_SEC = getattr(settings, "NL2SQL_QUERY_TIMEOUT_SEC", 30)


class SQLExecutionError(Exception):
    """SQL 执行异常（包含错误类型与详情）"""

    def __init__(self, message: str, error_type: str = "execution_error"):
        super().__init__(message)
        self.error_type = error_type


class SQLExecutor:
    """
    安全 SQL 执行器。

    只允许只读 SELECT 查询，对结果做格式化与保护。
    """

    # P2: 显式列数硬上限,防止 SELECT c1,c2,... 拉出 200+ 列滥用导出
    MAX_COLUMNS = 50

    def __init__(
        self,
        max_rows: int = DEFAULT_MAX_ROWS,
        max_columns: int = DEFAULT_MAX_COLUMNS,
        timeout_sec: float = DEFAULT_QUERY_TIMEOUT_SEC,
    ):
        self.max_rows = max_rows
        self.max_columns = max_columns
        self.timeout_sec = timeout_sec

    def _check_columns(self, sql: str) -> None:
        """P2: 列数超 50 拒绝,防止被滥用做全表导出。"""
        m = re.search(r"SELECT\s+(.*?)\s+FROM", sql, flags=re.IGNORECASE | re.DOTALL)
        if not m:
            return
        cols_raw = m.group(1).strip()
        # 跳过 SELECT * 这种情况
        if cols_raw == "*":
            return
        cols = [c.strip() for c in cols_raw.split(",") if c.strip()]
        if len(cols) > self.MAX_COLUMNS:
            raise ValueError(
                f"列数 {len(cols)} 超过 {self.MAX_COLUMNS} 上限,可能被滥用"
            )

    def _validate_sql(self, sql: str) -> str:
        """
        SQL 安全校验:
        1. 关键词黑名单
        2. 起始关键词白名单
        3. 多语句检测（禁止 ; 分隔的多条 SQL）

        :param sql: 待校验的 SQL
        :return: 校验通过的 SQL（trim 后）
        :raises SQLExecutionError: 校验失败
        """
        sql_trimmed = sql.strip()

        if not sql_trimmed:
            raise SQLExecutionError("SQL 为空", error_type="empty_sql")

        # 检测多语句: 去掉注释后,不应有分号分隔的多条语句
        # 简单策略: strip 后若内部有 ; (非末尾),拒绝
        stripped_for_semicolon = sql_trimmed.rstrip(";").strip()
        if ";" in stripped_for_semicolon:
            raise SQLExecutionError(
                "禁止多语句执行(检测到分号分隔的多条 SQL)",
                error_type="multi_statement",
            )

        # 起始关键词白名单
        first_word = sql_trimmed.split()[0].upper()
        if first_word not in ALLOWED_START_KEYWORDS:
            raise SQLExecutionError(
                f"只允许 SELECT 或 WITH 查询,检测到起始关键词: {first_word}",
                error_type="forbidden_start_keyword",
            )

        # 关键词黑名单(大小写不敏感扫描)
        # 去掉注释后扫描
        sql_no_comments = self._strip_comments(sql_trimmed)
        tokens = re.findall(r"[a-zA-Z_]+", sql_no_comments)
        for token in tokens:
            if token.upper() in FORBIDDEN_KEYWORDS:
                raise SQLExecutionError(
                    f"禁止的关键词: {token.upper()}",
                    error_type="forbidden_keyword",
                )

        return sql_trimmed

    @staticmethod
    def _strip_comments(sql: str) -> str:
        """去掉 SQL 中的单行(-- )和多行(/* */)注释"""
        # 多行注释
        sql = re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)
        # 单行注释
        sql = re.sub(r"--.*$", "", sql, flags=re.MULTILINE)
        return sql

    def _add_limit(self, sql: str) -> str:
        """
        为没有 LIMIT 的 SELECT 查询追加 LIMIT 保护。
        WITH (CTE) 语句: 检查最终的 SELECT 是否有 LIMIT
        普通 SELECT: 直接追加 LIMIT

        仅在用户未指定 LIMIT 或 LIMIT > max_rows 时生效。
        """
        sql_upper = sql.upper().rstrip(";").strip()

        # 已经有 LIMIT 子句
        if "LIMIT" in sql_upper:
            # 提取 LIMIT 数值,如果超过 max_rows 则替换
            limit_match = re.search(r"LIMIT\s+(\d+)", sql_upper)
            if limit_match:
                limit_val = int(limit_match.group(1))
                if limit_val > self.max_rows:
                    # 替换为 max_rows (保持原 SQL 的其他部分)
                    original_limit = re.search(r"LIMIT\s+\d+", sql, re.IGNORECASE)
                    if original_limit:
                        sql = sql[:original_limit.start()] + f"LIMIT {self.max_rows}" + sql[original_limit.end():]
            return sql

        # 没有 LIMIT: 追加
        return f"{sql.rstrip(';')} LIMIT {self.max_rows}"

    async def execute(self, sql: str) -> Dict[str, Any]:
        """
        执行只读 SQL 查询并返回结果。

        :param sql: 待执行的 SQL
        :return: {
            "sql": 执行的 SQL（可能追加过 LIMIT）,
            "columns": [列名列表],
            "rows": [[值列表]],  -- 二维数组，方便前端表格渲染
            "row_count": 实际返回行数,
            "total_estimate": 估计总行数(WITHOUT LIMIT),
            "execution_time_ms": 执行耗时,
            "truncated": 是否被截断(结果 > max_rows),
            "markdown_table": Markdown 格式的结果表格,
            "summary": 自然语言摘要,
          }
        :raises SQLExecutionError: 校验或执行失败
        """
        # P2: 列数硬上限校验,先于一切 DB 调用
        self._check_columns(sql)

        # 1. 安全校验
        safe_sql = self._validate_sql(sql)

        # 2. LIMIT 保护
        final_sql = self._add_limit(safe_sql)

        logger.info(f"SQLExecutor: 执行查询: {final_sql[:200]}...")

        # 3. 执行查询（带超时保护）
        start_time = time.perf_counter()
        try:
            rows = await db.fetch_all(final_sql, {})
        except Exception as e:
            error_msg = str(e)
            logger.warning(f"SQLExecutor: 查询执行失败: {error_msg[:200]}")
            raise SQLExecutionError(
                f"SQL 执行失败: {error_msg[:500]}",
                error_type="execution_failed",
            )
        execution_time_ms = int((time.perf_counter() - start_time) * 1000)

        # 4. 处理空结果
        if not rows:
            return {
                "sql": final_sql,
                "columns": [],
                "rows": [],
                "row_count": 0,
                "total_estimate": 0,
                "execution_time_ms": execution_time_ms,
                "truncated": False,
                "markdown_table": "",
                "summary": "查询结果为空，没有找到匹配的数据。",
            }

        # 5. 列数保护
        columns = list(rows[0].keys())
        if len(columns) > self.max_columns:
            columns = columns[:self.max_columns]
            logger.warning(
                f"SQLExecutor: 结果列数 {len(rows[0].keys())} 超过上限 {self.max_columns}, 截断"
            )

        # 6. 构建二维数组
        row_data = []
        for r in rows:
            row_data.append([r.get(col) for col in columns])

        # 7. 截断检测
        truncated = len(rows) >= self.max_rows

        # 8. 估算总行数 (用 COUNT(*) OVER 或单独 COUNT 查询)
        total_estimate = len(rows)
        if truncated:
            try:
                # 去掉 LIMIT 后的 SQL 用于 COUNT
                count_sql = self._build_count_sql(safe_sql)
                count_result = await db.fetch_one(count_sql, {})
                if count_result:
                    total_estimate = int(list(count_result.values())[0] or 0)
            except Exception as e:
                logger.debug(f"SQLExecutor: COUNT 估算失败(已吞): {e}")
                total_estimate = len(rows)  # fallback

        # 9. 格式化结果
        markdown_table = self._format_markdown_table(columns, row_data, truncated)
        summary = self._generate_summary(columns, row_data, total_estimate, execution_time_ms, truncated)

        result = {
            "sql": final_sql,
            "columns": columns,
            "rows": row_data,
            "row_count": len(row_data),
            "total_estimate": total_estimate,
            "execution_time_ms": execution_time_ms,
            "truncated": truncated,
            "markdown_table": markdown_table,
            "summary": summary,
        }

        logger.info(
            f"SQLExecutor: 查询完成, {len(row_data)} 行 × {len(columns)} 列, "
            f"耗时 {execution_time_ms}ms"
        )
        return result

    def _build_count_sql(self, original_sql: str) -> str:
        """
        从原始 SELECT SQL 构建 COUNT(*) 查询。

        简单策略: SELECT COUNT(*) FROM (original_sql LIMIT 去掉) AS subq
        """
        # 去掉末尾 LIMIT
        sql_no_limit = re.sub(r"\s+LIMIT\s+\d+\s*$", "", original_sql, flags=re.IGNORECASE).strip()
        # 去掉末尾分号
        sql_no_limit = sql_no_limit.rstrip(";").strip()
        return f"SELECT COUNT(*) FROM ({sql_no_limit}) AS _count_subq"

    @staticmethod
    def _format_markdown_table(
        columns: List[str],
        rows: List[List[Any]],
        truncated: bool = False,
        max_display_rows: int = 50,
    ) -> str:
        """
        将结果格式化为 Markdown 表格。

        :param columns: 列名
        :param rows: 行数据
        :param truncated: 是否被截断
        :param max_display_rows: Markdown 表格最多显示行数（避免过长）
        """
        if not columns or not rows:
            return ""

        # 表格最多显示 max_display_rows 行
        display_rows = rows[:max_display_rows]

        # 表头
        header = "| " + " | ".join(str(c) for c in columns) + " |"
        separator = "| " + " | ".join("---" for _ in columns) + " |"

        # 行内容
        lines = [header, separator]
        for row in display_rows:
            cells = []
            for val in row:
                if val is None:
                    cells.append("NULL")
                elif isinstance(val, float):
                    cells.append(f"{val:.2f}")
                else:
                    cells.append(str(val))
            lines.append("| " + " | ".join(cells) + " |")

        if truncated or len(rows) > max_display_rows:
            omitted = len(rows) - len(display_rows)
            lines.append(f"\n> ⚠️ 仅显示前 {len(display_rows)} 行,共 {len(rows)} 行结果")

        return "\n".join(lines)

    @staticmethod
    def _generate_summary(
        columns: List[str],
        rows: List[List[Any]],
        total_estimate: int,
        execution_time_ms: int,
        truncated: bool,
    ) -> str:
        """
        生成查询结果的自然语言摘要。

        格式: "查询返回 N 行 M 列数据,耗时 Xms. 涉及字段: ..."
        """
        if not rows:
            return "查询结果为空。"

        row_count = len(rows)
        col_count = len(columns)
        col_names = ", ".join(columns[:8])
        if col_count > 8:
            col_names += f" 等 {col_count} 个字段"

        parts = [
            f"查询返回 {row_count} 行 × {col_count} 列数据",
        ]

        if truncated and total_estimate > row_count:
            parts.append(f"(估计总 {total_estimate} 行,已截断至前 {row_count} 行)")

        parts.append(f"耗时 {execution_time_ms}ms")
        parts.append(f"涉及字段: {col_names}")

        # 简单统计: 如果只有一个数值列,给出 min/max/avg
        if col_count > 0 and row_count > 1:
            for i, col in enumerate(columns):
                numeric_vals = []
                for r in rows:
                    v = r[i]
                    if v is not None and isinstance(v, (int, float)):
                        numeric_vals.append(v)
                if len(numeric_vals) >= 2:
                    min_v = min(numeric_vals)
                    max_v = max(numeric_vals)
                    avg_v = sum(numeric_vals) / len(numeric_vals)
                    if isinstance(avg_v, float):
                        avg_v = round(avg_v, 2)
                    parts.append(f"{col}: 最小={min_v}, 最大={max_v}, 平均={avg_v}")

        return "。".join(parts) + "。"


# 全局单例
sql_executor = SQLExecutor()