"""
P9: SqlExtractor — 从模型原始输出提取纯 SQL。

模型输出可能含:
  - ```sql ... ``` 代码块围栏
  - "SQL:" / "Answer:" 等前缀
  - 多行(SQL 跨行)
  - 解释/Markdown(用户期望纯 SQL)
  - CANNOT_GENERATE_SQL 标记 → 返 "" 让上游走 NEED_CLARIFICATION

策略:
  1. 剥 markdown 围栏
  2. 剥常见前缀
  3. 命中 CANNOT_GENERATE_SQL → ""
  4. 多行取首条含 SELECT/WITH 的连续行
  5. 用 sqlglot.parse_one(dialect='postgres') 校验 — 失败返 "" + warning
"""
from __future__ import annotations

import re
from typing import Optional

from backend.core.logger import logger


# CANNOT_GENERATE_SQL 标记(系统 prompt 中规定的)
_CANNOT_MARK = "CANNOT_GENERATE_SQL"

# 常见前缀
_PREFIX_RE = re.compile(
    r"^\s*(?:sql|answer|final[_\s]*sql|query|sql[_\s]*query)\s*[:：]\s*",
    re.IGNORECASE,
)

# 代码块围栏
_FENCE_RE = re.compile(r"```(?:sql|postgresql|postgres)?\s*\n?(.*?)\n?```", re.DOTALL | re.IGNORECASE)

# 找 SELECT/WITH 起始
_SELECT_RE = re.compile(r"\b(SELECT|WITH)\b", re.IGNORECASE)


class SqlExtractor:
    """
    提取器,无状态,可单例可 new。

    Methods:
        extract(raw_output: str) -> str
            返 SQL 字符串;无法提取返 ""
    """

    def __init__(self, dialect: str = "postgres") -> None:
        self.dialect = dialect

    def extract(self, raw_output: str) -> str:
        """
        主入口。

        顺序:
          1) 剥 markdown 围栏
          2) 剥前缀
          3) CANNOT 命中 → ""
          4) 找 SELECT/WITH 起 + 截到分号 / 末尾
          5) sqlglot 校验
        """
        if not raw_output or not raw_output.strip():
            return ""

        text = raw_output.strip()

        # 1) 剥代码块围栏
        m = _FENCE_RE.search(text)
        if m:
            text = m.group(1).strip()
        else:
            # 还可能有 ``` 起头但没匹配的 — 删首行
            if text.startswith("```"):
                text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
                text = re.sub(r"\n?```\s*$", "", text)

        # 2) 剥前缀
        text = _PREFIX_RE.sub("", text, count=1).strip()

        if not text:
            return ""

        # 3) CANNOT 标记
        if _CANNOT_MARK in text.upper():
            logger.info("SqlExtractor: 模型返 CANNOT_GENERATE_SQL,上游走 NEED_CLARIFICATION")
            return ""

        # 4) 找 SELECT/WITH
        sm = _SELECT_RE.search(text)
        if not sm:
            # 没 SELECT/WITH — 可能是说明性文字
            logger.warning(f"SqlExtractor: 输出中无 SELECT/WITH: {text[:120]!r}")
            return ""

        # 截取从 sm.start() 开始
        candidate = text[sm.start():].strip()

        # 截到第一个分号(多语句时只取第一条)
        semi = candidate.find(";")
        if 0 <= semi < len(candidate) - 1:
            # 还有后续内容 — 截到分号
            candidate = candidate[: semi + 1]
        elif semi == len(candidate) - 1:
            # 分号在末尾 — 保留
            pass
        # else: 无分号 — 整段

        # 末尾分号规整(模型有时打多/少)
        candidate = candidate.rstrip(";").strip() + ";"

        # 5) sqlglot 校验
        if not self._validate(candidate):
            return ""

        return candidate

    def _validate(self, sql: str) -> bool:
        """
        用 sqlglot parse 一次,失败打 warning + 返 False。

        Py3.9 兼容:异常吞掉不抛。
        """
        if not sql:
            return False
        try:
            import sqlglot  # type: ignore
            from sqlglot import parse_one  # type: ignore

            parse_one(sql, read=self.dialect)
            return True
        except Exception as e:
            logger.warning(f"SqlExtractor: sqlglot 校验失败: {e} | sql={sql[:120]!r}")
            return False
