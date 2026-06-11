"""
P8-B: MSchemaSerializer —— 把 Subgraph + JoinPath 渲染为 3B 模型可读的 M-Schema 文本。

设计要点:
  - 输出:纯文本 schema 描述,模型易读
  - 内容:# Database / ## Tables / ## Joins / ## Business Metrics / ## Verified SQL Examples
  - 字符超 max_chars 时:优先压缩 examples → 压缩 metrics 描述 → 保留 tables + joins
  - 字段顺序:PK 排最前,然后高频用到的字段
  - 目标:3-6 表 / 10-30 字段 / 1-5 指标 / 2-4 examples

Py3.9 兼容:`from __future__ import annotations` + `Optional[X]`
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set

from backend.text2sql.retrieval.expander import Subgraph
from backend.text2sql.retrieval.path_planner import JoinPath, JoinStep
from backend.core.logger import logger


class MSchemaSerializer:
    """
    M-Schema 文本序列化器。

    用法:
        ser = MSchemaSerializer(database_name="yunxi_agent", db_kind="PostgreSQL")
        text = ser.to_mschema(subgraph, join_path, max_chars=6000)
    """

    def __init__(
        self,
        database_name: str = "yunxi_agent",
        db_kind: str = "PostgreSQL",
    ) -> None:
        self.database_name = database_name
        self.db_kind = db_kind

    def to_mschema(
        self,
        subgraph: Subgraph,
        join_path: JoinPath,
        max_chars: int = 6000,
    ) -> str:
        """
        渲染 M-Schema 文本。

        Args:
            subgraph: 2 跳子图
            join_path: 规划好的 join 路径
            max_chars: 输出字符上限(默认 6000)

        Returns:
            多行 markdown-ish 纯文本
        """
        # 收集所有列(用于标 PK/FK)
        all_pks: Set[str] = set()
        all_fks: Set[str] = set()
        for t in subgraph.tables:
            for c in t.columns:
                if c.is_primary_key:
                    all_pks.add(f"{t.table_key}.{c.column_key}")
                if c.is_foreign_key:
                    all_fks.add(f"{t.table_key}.{c.column_key}")

        # 优先用 join_path 中的表(限制表数)
        priority_tables = self._priority_tables(subgraph, join_path)

        parts: List[str] = []
        parts.append(f"# Database: {self.database_name} ({self.db_kind})")
        parts.append("")

        # 1. Tables 段
        parts.append(f"## Tables ({len(priority_tables)})")
        for t in priority_tables:
            parts.append(f"### {t.table_name or t.table_key}")
            parts.append("Columns:")
            if not t.columns:
                parts.append("  (no columns in subgraph)")
            for c in t.columns:
                pk_marker = " PK" if c.is_primary_key else ""
                fk_marker = " FK" if c.is_foreign_key and not c.is_primary_key else ""
                col_line = (
                    f"- {c.column_name} ({c.data_type or '?'})"
                    f"{pk_marker}{fk_marker}"
                )
                if c.fk_target:
                    col_line += f" -> {c.fk_target}"
                parts.append(col_line)
                if c.description:
                    # 缩进描述
                    desc = c.description.strip().replace("\n", " ")
                    if len(desc) > 120:
                        desc = desc[:120] + "..."
                    parts.append(f"  Description: {desc}")
            if t.description:
                desc = t.description.strip().replace("\n", " ")
                if len(desc) > 200:
                    desc = desc[:200] + "..."
                parts.append(f"  Table Description: {desc}")
            parts.append("")

        # 2. Joins 段
        parts.append("## Joins")
        join_lines: List[str] = []
        seen: Set[str] = set()
        for s in join_path.steps:
            line = self._format_join_step(s)
            if line and line not in seen:
                join_lines.append(line)
                seen.add(line)
        if not join_lines:
            # fallback:subgraph.join_edges
            for je in subgraph.join_edges:
                line = self._format_join_edge(je)
                if line and line not in seen:
                    join_lines.append(line)
                    seen.add(line)
        if not join_lines:
            parts.append("  (no explicit join edges;infer from foreign keys)")
        else:
            parts.extend(join_lines)
        parts.append("")

        # 3. Business Metrics 段
        parts.append(f"## Business Metrics ({len(subgraph.metrics)})")
        if not subgraph.metrics:
            parts.append("  (none)")
        else:
            for m in subgraph.metrics[:5]:
                parts.append(f"- {m.metric_code}: {m.metric_name}")
                if m.description:
                    desc = m.description.strip().replace("\n", " ")
                    if len(desc) > 200:
                        desc = desc[:200] + "..."
                    parts.append(f"  Description: {desc}")
                if m.expression:
                    parts.append(f"  Expression: {m.expression}")
                if m.aggregation:
                    parts.append(f"  Aggregation: {m.aggregation}")
                if m.source_table:
                    parts.append(f"  Source: {m.source_table}.{m.time_column or '(time)'}")
                if m.default_filters:
                    parts.append(f"  Default Filters: {m.default_filters}")
                if m.aliases:
                    parts.append(f"  Aliases: {m.aliases}")
                parts.append("")

        # 4. Verified SQL Examples 段
        parts.append(f"## Verified SQL Examples ({len(subgraph.verified_sqls)})")
        if not subgraph.verified_sqls:
            parts.append("  (none)")
        else:
            for vq in subgraph.verified_sqls[:4]:
                q = vq.question.strip().replace("\n", " ")
                sql = vq.sql_text.strip()
                parts.append(f"Q: {q}")
                parts.append(f"SQL: {sql}")
                parts.append("")

        # 5. 拼接 + 字符裁剪
        result = "\n".join(parts)
        if len(result) > max_chars:
            result = self._truncate(result, max_chars, subgraph, join_path)
        return result

    # ==================================================================
    # 工具方法
    # ==================================================================

    def _priority_tables(self, subgraph: Subgraph, join_path: JoinPath) -> List:
        """按 join_path 出现频次排,优先保留 6 张表。"""
        if not subgraph.tables:
            return []
        if not join_path.steps:
            return subgraph.tables[:6]
        # 统计每张表在 join_path 中出现的频次
        freq: Dict[str, int] = {}
        for s in join_path.steps:
            for tk in (s.from_table, s.to_table):
                freq[tk] = freq.get(tk, 0) + 1
        # 排序:频次降序,缺省表用 -1 排末位
        tables_sorted = sorted(
            subgraph.tables,
            key=lambda t: (-freq.get(t.table_key, 0), t.table_name or t.table_key),
        )
        return tables_sorted[:6]

    def _format_join_step(self, s: JoinStep) -> str:
        if s.from_table and s.to_table:
            if s.from_col and s.to_col:
                return (
                    f"- {s.from_table}.{s.from_col} = {s.to_table}.{s.to_col} "
                    f"({s.edge_type}{', verified' if s.verified else ''})"
                )
            return f"- {s.from_table} {s.edge_type} {s.to_table} (column info missing)"
        return ""

    def _format_join_edge(self, je) -> str:
        if je.from_table and je.to_table and je.from_col and je.to_col:
            return (
                f"- {je.from_table}.{je.from_col} = {je.to_table}.{je.to_col} "
                f"({je.edge_type}{', verified' if je.verified else ''})"
            )
        return ""

    def _truncate(
        self,
        text: str,
        max_chars: int,
        subgraph: Subgraph,
        join_path: JoinPath,
    ) -> str:
        """字符超限时的压缩策略:
        1) 删 examples 描述
        2) 删 metric description / default_filters
        3) 删表 description
        4) 删列 description
        5) 砍掉多余 examples / metrics
        仍超限则砍列
        """
        # 简单策略:按行裁剪
        lines = text.split("\n")
        # 1) 找各段边界
        out: List[str] = []
        cur_section = ""
        for ln in lines:
            if ln.startswith("## "):
                cur_section = ln.strip()
            if cur_section.startswith("## Verified SQL Examples"):
                # 简化 examples:仅留 Q + SQL,去 Q 中的多余描述
                if ln.startswith("Q:"):
                    ln = ln[:300]  # 截断长 Q
            elif cur_section.startswith("## Business Metrics"):
                if "Description:" in ln or "Default Filters:" in ln or "Aliases:" in ln:
                    continue  # 删描述/过滤/别名
            elif cur_section.startswith("### ") or cur_section == f"## Tables ({len(subgraph.tables)})":
                if ln.strip().startswith("Description:"):
                    continue  # 删表/列描述
            out.append(ln)
        result = "\n".join(out)
        if len(result) > max_chars:
            result = result[: max_chars - 20] + "\n...[truncated]"
        return result
