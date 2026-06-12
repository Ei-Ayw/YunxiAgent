"""
P8-B: QueryContext / QueryContextBuilder —— 对外接口的上下文容器 + 串联器。

设计要点:
  - QueryContext 是 P8-B 对 P9 MLXGenerator / P10 Orchestrator 的稳定接口
  - 字段:original_question / normalized_question / retrieved_nodes / subgraph /
         join_path / mschema_text / matched_entities / latency_detail
  - QueryContextBuilder 串联:hybrid → expander → path_planner → mschema
  - Fallback:扩展不到任何表时,subgraph=None + latency_detail={"error":"no_table"}
    (下游 P9 走 CANNOT_GENERATE_SQL)

Py3.9 兼容:`from __future__ import annotations` + `Optional[X]`
Pydantic v2:extra="forbid",protected_namespaces=()
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.text2sql.retrieval.hybrid_retriever import HybridRetriever, RetrievedNode
from backend.text2sql.retrieval.expander import Subgraph
from backend.text2sql.retrieval.path_planner import PathPlanner, JoinPath
from backend.text2sql.retrieval.mschema import MSchemaSerializer
from backend.core.logger import logger


# ============== 数据模型 ==============


class MatchedEntity(BaseModel):
    """Query 中匹配到的实体(供 P10 在 SQL 模板填充时使用)。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    entity_type: str
    raw_text: str
    canonical_value: str = ""
    entity_id: Optional[int] = None
    confidence: float = 1.0


class QueryContext(BaseModel):
    """
    检索上下文,作为 P8-B 对下游(P9 / P10)的稳定接口。

    字段约定(跨 P 兼容,不可改名):
      - original_question     : 原始问题
      - normalized_question   : 归一后的问题
      - retrieved_nodes       : 混合召回的种子节点
      - subgraph              : 2 跳子图;扩展不到任何表时为 None
      - join_path             : 路径规划结果
      - mschema_text          : M-Schema 文本(给 3B 模型看)
      - matched_entities      : 实体匹配结果(供 P10 模板填充)
      - latency_detail        : 各阶段耗时 ms
    """

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    original_question: str
    normalized_question: str = ""
    domain: str = "general"  # P13: 域路由("general" / "retail")
    retrieved_nodes: List[RetrievedNode] = Field(default_factory=list)
    subgraph: Optional[Subgraph] = None
    join_path: Optional[JoinPath] = None
    mschema_text: str = ""
    matched_entities: List[MatchedEntity] = Field(default_factory=list)
    latency_detail: Dict[str, Any] = Field(default_factory=dict)

    def has_tables(self) -> bool:
        """扩展后是否包含表(下游据此判断走 CANNOT_GENERATE_SQL)。"""
        return self.subgraph is not None and len(self.subgraph.tables) > 0


# ============== 串联器 ==============


class QueryContextBuilder:
    """
    串联 HybridRetriever → SubgraphExpander → PathPlanner → MSchemaSerializer。
    """

    def __init__(
        self,
        hybrid_retriever: HybridRetriever,
        expander: Any,  # SubgraphExpander
        path_planner: Optional[PathPlanner] = None,
        mschema_serializer: Optional[MSchemaSerializer] = None,
    ) -> None:
        self.hybrid_retriever = hybrid_retriever
        self.expander = expander
        self.path_planner = path_planner or PathPlanner()
        self.mschema_serializer = mschema_serializer or MSchemaSerializer()

    async def build(
        self,
        question: str,
        top_k: int = 30,
        max_nodes: int = 50,
        hops: int = 2,
        cached_query_embedding: Optional[List[float]] = None,
        domain: str = "general",
    ) -> QueryContext:
        """
        构建 QueryContext。

        Args:
            question: 用户问题
            top_k: 召回节点上限
            max_nodes: 子图节点上限
            hops: 扩展跳数
            cached_query_embedding: 可选,上游缓存的 query 向量

        Returns:
            QueryContext(扩展不到表时 subgraph=None)
        """
        latency: Dict[str, float] = {}
        normalized = self._normalize_question(question)

        # 1. Hybrid Retrieval
        t0 = time.perf_counter()
        try:
            seeds = await self.hybrid_retriever.search(
                normalized,
                top_k=top_k,
                cached_query_embedding=cached_query_embedding,
            )
        except Exception as e:
            logger.error(f"Hybrid Retrieval 失败: {e}")
            seeds = []
        latency["hybrid_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        if not seeds:
            return QueryContext(
                original_question=question,
                normalized_question=normalized,
                domain=domain,
                retrieved_nodes=[],
                subgraph=None,
                join_path=None,
                mschema_text="",
                matched_entities=[],
                latency_detail={**latency, "error": "no_seeds"},
            )

        # 2. 匹配实体(从种子 + 路径)
        matched_entities = self._extract_entities(seeds)

        # 3. Subgraph Expansion
        t0 = time.perf_counter()
        try:
            subgraph = self.expander.expand(seeds, hops=hops, max_nodes=max_nodes)
        except Exception as e:
            logger.error(f"Subgraph Expansion 失败: {e}")
            subgraph = Subgraph()
        latency["expand_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        if not subgraph.tables:
            return QueryContext(
                original_question=question,
                normalized_question=normalized,
                domain=domain,
                retrieved_nodes=seeds,
                subgraph=None,
                join_path=None,
                mschema_text="",
                matched_entities=matched_entities,
                latency_detail={**latency, "error": "no_table"},
            )

        # 4. Path Planning
        t0 = time.perf_counter()
        try:
            required = {t.table_key for t in subgraph.tables}
            join_path = self.path_planner.plan(subgraph, required_tables=required)
        except Exception as e:
            logger.error(f"Path Planning 失败: {e}")
            join_path = JoinPath(warnings=[f"plan_error:{e}"])
        latency["plan_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        # 5. MSchema Serialization
        t0 = time.perf_counter()
        try:
            mschema_text = self.mschema_serializer.to_mschema(subgraph, join_path)
        except Exception as e:
            logger.error(f"MSchema Serialization 失败: {e}")
            mschema_text = ""
        latency["mschema_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        # 6. unreachable 警告合并
        if join_path.unreachable_tables:
            logger.warning(
                f"QueryContext: 不可达表 {join_path.unreachable_tables},question='{question[:50]}'"
            )

        return QueryContext(
            original_question=question,
            normalized_question=normalized,
            domain=domain,
            retrieved_nodes=seeds,
            subgraph=subgraph,
            join_path=join_path,
            mschema_text=mschema_text,
            matched_entities=matched_entities,
            latency_detail=latency,
        )

    # ==================================================================
    # 归一 + 实体提取
    # ==================================================================

    @staticmethod
    def _normalize_question(question: str) -> str:
        """简单归一:去多余空白 + 标点归一。"""
        if not question:
            return ""
        # 全角转半角
        s = question.strip()
        s = s.replace("，", ",").replace("？", "?").replace("！", "!")
        s = " ".join(s.split())  # 多空白合并
        return s

    @staticmethod
    def _extract_entities(seeds: List[RetrievedNode]) -> List[MatchedEntity]:
        """从种子节点中提取业务实体(简化版,从 metadata 读 entity_alias 信息)。"""
        out: List[MatchedEntity] = []
        for s in seeds:
            meta = s.metadata or {}
            et = meta.get("entity_type")
            if et and (meta.get("raw_text") or s.node_name):
                out.append(
                    MatchedEntity(
                        entity_type=et,
                        raw_text=meta.get("raw_text") or s.node_name,
                        canonical_value=meta.get("canonical_value", "") or "",
                        entity_id=meta.get("entity_id"),
                        confidence=float(meta.get("confidence", 1.0) or 1.0),
                    )
                )
        return out
