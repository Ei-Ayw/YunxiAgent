"""
P2 (simplified): 把 PG information_schema 抽成 MetaDoc。
- 不做 ES 索引,只读 PG
- 后续可以接 ES 灌库,本模块保持只读 + 纯 Pydantic
"""
from __future__ import annotations
import time
from typing import Dict, List

from pydantic import BaseModel, Field


class MetaDoc(BaseModel):
    doc_id: str
    table: str
    columns: Dict[str, str] = Field(default_factory=dict)
    sample_values: Dict[str, List[str]] = Field(default_factory=dict)
    text_blob: str = ""
    updated_at: float = Field(default_factory=time.time)

    def to_es_body(self) -> Dict:
        return self.model_dump()

    def to_embedding_text(self) -> str:
        return self.text_blob


class MetadataStore:
    """PG 源 — 只读访问 information_schema。"""

    async def list_tables(self) -> List[str]:
        from backend.services.memory.database import db
        rows = await db.fetch_all(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_type = 'BASE TABLE'
            """
        )
        return [r["table_name"] for r in rows]

    async def fetch_table_meta(self, table: str) -> MetaDoc:
        from backend.services.memory.database import db
        cols = await db.fetch_all(
            """
            SELECT column_name, data_type
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = :t
            ORDER BY ordinal_position
            """,
            {"t": table},
        )
        col_types = {c["column_name"]: c["data_type"] for c in cols}

        sample_values: Dict[str, List[str]] = {}
        # 选前 3 个 text/varchar 列采样 DISTINCT 值,避免给数值列造噪声
        pick = [k for k, v in col_types.items() if v in ("text", "varchar")][:3]
        for col in pick:
            try:
                rows = await db.fetch_all(
                    f'SELECT DISTINCT "{col}" AS v FROM "{table}" '
                    f'WHERE "{col}" IS NOT NULL LIMIT 5'
                )
                sample_values[col] = [str(r["v"]) for r in rows if r["v"] is not None]
            except Exception:
                # 表可能没数据或列被锁,跳过
                sample_values[col] = []

        text_blob = self._build_text_blob(table, col_types, sample_values)
        return MetaDoc(
            doc_id=f"meta::{table}",
            table=table,
            columns=col_types,
            sample_values=sample_values,
            text_blob=text_blob,
        )

    @staticmethod
    def _build_text_blob(
        table: str, cols: Dict[str, str], samples: Dict[str, List[str]]
    ) -> str:
        col_text = " ".join(f"{k}({v})" for k, v in cols.items())
        sample_text = " ".join(
            f"{k}: {','.join(v[:5])}" for k, v in samples.items() if v
        )
        return f"表 {table} 列 {col_text} 示例 {sample_text}".strip()


metadata_store = MetadataStore()
