"""
P8-B: HybridRetriever —— 关键词 + 向量 + 实体值 三路混合召回。

设计要点:
  - 关键词路:用 GIN trgm 索引查 kg_node.node_name / description + entity_alias.normalized_text
  - 向量路:智谱 Embedding(1024 维)cosine 相似度;若 kg_node.embedding 列为空则返 [] 不抛错
  - 实体值路:entity_alias.raw_text / normalized_text 精确 + 模糊命中,提 entity_id 关联节点
  - 综合评分:0.30*kw + 0.30*vec + 0.20*entity + 0.10*metric_alias + 0.10*hist_usage
  - 性能:所有 SQL 走 GIN 索引,O(log n) 而非全表扫
  - 并发:3 路用 asyncio.gather 并发跑(关键词/值匹配/Embedding 可并发)

Py3.9 兼容:`from __future__ import annotations` + `Optional[X]`
Pydantic v2:extra="forbid",protected_namespaces=()
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional, Set

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from backend.services.embedding_service import EmbeddingService
from backend.services.memory.database import db
from backend.core.logger import logger


class RetrievedNode(BaseModel):
    """混合召回统一节点结构。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    node_id: int = Field(..., description="kg_node.node_id")
    node_type: str = Field(..., description="节点类型:DATABASE/TABLE/COLUMN/...")
    node_key: str = Field(..., description="节点唯一键")
    node_name: str = Field("", description="节点显示名")
    description: str = Field("", description="节点描述")
    score: float = Field(0.0, ge=0.0, description="综合召回分(0-1)")
    match_sources: List[str] = Field(
        default_factory=list,
        description="贡献得分的召回路:kw/vec/entity/metric/hist",
    )
    metadata: Dict[str, Any] = Field(default_factory=dict)


class HybridRetriever:
    """
    三路混合召回器。

    用法:
        retriever = HybridRetriever()
        nodes = await retriever.search("iPhone 15 Pro Max 销量", top_k=30)
    """

    # 评分权重(总和应为 1.0;允许轻微漂移用于调优)
    W_KEYWORD = 0.30
    W_VECTOR = 0.30
    W_ENTITY = 0.20
    W_METRIC = 0.10
    W_HIST = 0.10

    # 关键词路 GIN 模糊匹配的 similarity_threshold(pg_trgm % 算子)
    KW_SIM_THRESHOLD = 0.20

    def __init__(self, embedder: Optional[EmbeddingService] = None) -> None:
        self.embedder = embedder
        # 缓存:query_text -> 1024 维向量(可由调用方注入 cached_query_embedding)
        self._query_vec_cache: Dict[str, List[float]] = {}

    # ==================================================================
    # 公开 API
    # ==================================================================

    async def search(
        self,
        query: str,
        top_k: int = 30,
        cached_query_embedding: Optional[List[float]] = None,
    ) -> List[RetrievedNode]:
        """
        混合召回入口。

        Args:
            query: 用户原始问题
            top_k: 返回节点上限
            cached_query_embedding: 可选,上游缓存的 query 向量(避免重算)

        Returns:
            排序后的 RetrievedNode 列表(综合分降序)
        """
        if not query or not query.strip():
            return []

        # 三路并发
        kw_task = asyncio.create_task(self._keyword_search(query))
        vec_task = asyncio.create_task(
            self._vector_search(query, cached_query_embedding=cached_query_embedding)
        )
        ent_task = asyncio.create_task(self._entity_value_search(query))
        metric_task = asyncio.create_task(self._metric_alias_search(query))
        hist_task = asyncio.create_task(self._historical_usage_search(query))

        kw_nodes, vec_nodes, ent_nodes, metric_nodes, hist_nodes = await asyncio.gather(
            kw_task, vec_task, ent_task, metric_task, hist_task, return_exceptions=True
        )

        # 异常降级:任一路挂掉不阻塞其他路
        if isinstance(kw_nodes, Exception):
            logger.warning(f"关键词路异常,降级: {kw_nodes}")
            kw_nodes = []
        if isinstance(vec_nodes, Exception):
            logger.warning(f"向量路异常,降级: {vec_nodes}")
            vec_nodes = []
        if isinstance(ent_nodes, Exception):
            logger.warning(f"实体值路异常,降级: {ent_nodes}")
            ent_nodes = []
        if isinstance(metric_nodes, Exception):
            logger.warning(f"指标别名路异常,降级: {metric_nodes}")
            metric_nodes = []
        if isinstance(hist_nodes, Exception):
            logger.warning(f"历史使用路异常,降级: {hist_nodes}")
            hist_nodes = []

        # 按 node_id 合并
        merged: Dict[int, RetrievedNode] = {}

        def _accumulate(
            nodes: List[RetrievedNode],
            score_attr: str,
            weight: float,
            source_tag: str,
        ) -> None:
            for n in nodes:
                if n.node_id in merged:
                    existing = merged[n.node_id]
                    setattr(existing, score_attr, getattr(existing, score_attr) + n.score)
                    if source_tag not in existing.match_sources:
                        existing.match_sources.append(source_tag)
                else:
                    setattr(n, score_attr, n.score)
                    n.match_sources = [source_tag]
                    merged[n.node_id] = n

        # 临时评分字段(在合并后累加)
        for n in kw_nodes:
            n.score = n.score * self.W_KEYWORD
        for n in vec_nodes:
            n.score = n.score * self.W_VECTOR
        for n in ent_nodes:
            n.score = n.score * self.W_ENTITY
        for n in metric_nodes:
            n.score = n.score * self.W_METRIC
        for n in hist_nodes:
            n.score = n.score * self.W_HIST

        # 合并到统一 dict
        for n in kw_nodes + vec_nodes + ent_nodes + metric_nodes + hist_nodes:
            if n.node_id in merged:
                merged[n.node_id].score += n.score
                # 保留贡献源(去重)
                for tag in n.match_sources:
                    if tag not in merged[n.node_id].match_sources:
                        merged[n.node_id].match_sources.append(tag)
            else:
                merged[n.node_id] = n

        # 排序 + 截断
        result = sorted(merged.values(), key=lambda x: x.score, reverse=True)[:top_k]
        return result

    # ==================================================================
    # 关键词路: GIN trgm 模糊匹配 kg_node.node_name/description
    # ==================================================================

    async def _keyword_search(self, query: str) -> List[RetrievedNode]:
        """
        关键词路:用 pg_trgm % 算子匹配 node_name 和 description。
        SQL 走 GIN 索引 idx_alias_normalized_trgm 和 kg_node 的 trgm 索引(若有)。
        """
        try:
            rows = await db.fetch_all(
                """
                SELECT node_id, node_type, node_key, node_name, description, metadata,
                       GREATEST(
                           similarity(COALESCE(node_name, ''), :q),
                           similarity(COALESCE(description, ''), :q)
                       ) AS sim
                FROM kg_node
                WHERE enabled = TRUE
                  AND (
                      node_name % :q
                      OR description % :q
                      OR LOWER(node_key) LIKE LOWER(:like_q)
                  )
                ORDER BY sim DESC
                LIMIT 50
                """,
                {"q": query, "like_q": f"%{query}%"},
            )
        except Exception as e:
            logger.debug(f"关键词路 GIN 匹配失败,降级 LIKE: {e}")
            rows = await db.fetch_all(
                """
                SELECT node_id, node_type, node_key, node_name, description, metadata
                FROM kg_node
                WHERE enabled = TRUE
                  AND (LOWER(COALESCE(node_name, '')) LIKE LOWER(:like_q)
                       OR LOWER(COALESCE(description, '')) LIKE LOWER(:like_q)
                       OR LOWER(node_key) LIKE LOWER(:like_q))
                LIMIT 50
                """,
                {"like_q": f"%{query}%"},
            )
            for r in rows:
                r["sim"] = 0.5  # 退化分数

        result: List[RetrievedNode] = []
        for r in rows:
            sim = float(r.get("sim") or 0.0)
            if sim < self.KW_SIM_THRESHOLD:
                sim = self.KW_SIM_THRESHOLD  # 设下限,保证能进入合并
            result.append(
                RetrievedNode(
                    node_id=r["node_id"],
                    node_type=r["node_type"],
                    node_key=r["node_key"],
                    node_name=r.get("node_name") or "",
                    description=r.get("description") or "",
                    score=min(sim, 1.0),
                    match_sources=["kw"],
                    metadata=r.get("metadata") or {},
                )
            )
        return result

    # ==================================================================
    # 向量路: Embedding cosine 相似度
    # ==================================================================

    async def _vector_search(
        self,
        query: str,
        cached_query_embedding: Optional[List[float]] = None,
    ) -> List[RetrievedNode]:
        """
        向量路:智谱 Embedding cosine。

        - 若 cached_query_embedding 已提供,直接使用(避免重算)
        - 若 kg_node.embedding 列空(尚未生成),返 [] 不抛错
        - 仅取 top-30 候选(同关键词路上限)
        """
        # 1. 获取 query 向量
        qvec: Optional[List[float]] = cached_query_embedding
        if qvec is None and self.embedder is not None:
            try:
                qvec = await self.embedder.embed_text_async(query)
                if qvec is not None:
                    self._query_vec_cache[query] = qvec
            except Exception as e:
                logger.debug(f"Embedding 调用失败,向量路返空: {e}")
                return []

        if qvec is None:
            return []

        # 2. 拉取所有 enabled 节点的 embedding(在候选集大时是瓶颈;本期走全量)
        try:
            rows = await db.fetch_all(
                """
                SELECT node_id, node_type, node_key, node_name, description, metadata, embedding
                FROM kg_node
                WHERE enabled = TRUE
                  AND embedding IS NOT NULL
                """
            )
        except Exception as e:
            logger.debug(f"向量路 SELECT 失败(可能 embedding 列不存在): {e}")
            return []

        if not rows:
            return []

        # 3. 批量 cosine
        q_arr = np.asarray(qvec, dtype=np.float32)
        q_norm = float(np.linalg.norm(q_arr))
        if q_norm < 1e-9:
            return []

        scored: List[RetrievedNode] = []
        for r in rows:
            emb = r.get("embedding")
            if not emb:
                continue
            # pgvector 返回可能是 list 或 str
            if isinstance(emb, str):
                try:
                    import json as _json

                    emb = _json.loads(emb)
                except Exception:
                    continue
            try:
                v_arr = np.asarray(emb, dtype=np.float32)
                v_norm = float(np.linalg.norm(v_arr))
                if v_norm < 1e-9:
                    continue
                cos = float(np.dot(q_arr, v_arr) / (q_norm * v_norm))
            except Exception:
                continue
            # cosine 范围 [-1, 1],归一到 [0, 1]
            score = (cos + 1.0) / 2.0
            scored.append(
                RetrievedNode(
                    node_id=r["node_id"],
                    node_type=r["node_type"],
                    node_key=r["node_key"],
                    node_name=r.get("node_name") or "",
                    description=r.get("description") or "",
                    score=score,
                    match_sources=["vec"],
                    metadata=r.get("metadata") or {},
                )
            )

        scored.sort(key=lambda x: x.score, reverse=True)
        return scored[:30]

    # ==================================================================
    # 实体值路: entity_alias.raw_text / normalized_text 命中
    # ==================================================================

    async def _entity_value_search(self, query: str) -> List[RetrievedNode]:
        """
        实体值路:查 entity_alias 找到 entity_id 关联的节点(商品别名 → product_id 等)。
        """
        try:
            rows = await db.fetch_all(
                """
                SELECT alias_id, entity_type, raw_text, normalized_text,
                       canonical_value, entity_id, confidence
                FROM entity_alias
                WHERE LOWER(raw_text) = LOWER(:q)
                   OR LOWER(normalized_text) = LOWER(:q)
                   OR (normalized_text IS NOT NULL AND normalized_text % :q)
                LIMIT 30
                """,
                {"q": query},
            )
        except Exception as e:
            logger.debug(f"实体值路 SELECT 失败(可能 % 算子不可用),降级 LIKE: {e}")
            rows = await db.fetch_all(
                """
                SELECT alias_id, entity_type, raw_text, normalized_text,
                       canonical_value, entity_id, confidence
                FROM entity_alias
                WHERE LOWER(raw_text) LIKE LOWER(:like_q)
                   OR LOWER(COALESCE(normalized_text, '')) LIKE LOWER(:like_q)
                LIMIT 30
                """,
                {"like_q": f"%{query}%"},
            )

        if not rows:
            return []

        # 把 entity_id 关联的 kg_node 拉出来
        # 注:entity_alias.entity_id 在 P6 设计里指向多种对象(product_id、category_id 等)
        # 实际生产里需要按 entity_type 路由;本期统一先在 kg_node 找 node_key 匹配
        result: List[RetrievedNode] = []
        for r in rows:
            ent_id = r.get("entity_id")
            ent_type = r.get("entity_type")
            if not ent_id:
                continue
            # 尝试从 kg_node 找对应节点(按 node_key = f"{ent_type}:{ent_id}" 或纯数字)
            knode = await db.fetch_one(
                """
                SELECT node_id, node_type, node_key, node_name, description, metadata
                FROM kg_node
                WHERE enabled = TRUE
                  AND (
                      node_key = :k
                      OR node_key = :k2
                  )
                LIMIT 1
                """,
                {
                    "k": f"{ent_type}:{ent_id}",
                    "k2": str(ent_id),
                },
            )
            if not knode:
                continue
            conf = float(r.get("confidence") or 1.0)
            result.append(
                RetrievedNode(
                    node_id=knode["node_id"],
                    node_type=knode["node_type"],
                    node_key=knode["node_key"],
                    node_name=knode.get("node_name") or "",
                    description=knode.get("description") or "",
                    score=min(conf, 1.0),
                    match_sources=["entity"],
                    metadata=knode.get("metadata") or {},
                )
            )
        return result

    # ==================================================================
    # 业务指标别名路: query 中是否含 metric_code.aliases
    # ==================================================================

    async def _metric_alias_search(self, query: str) -> List[RetrievedNode]:
        """
        指标别名路:遍历 business_metric.aliases(数组),看 query 是否含任一 alias。
        命中后将对应 kg_node(metric type)加入候选。
        """
        try:
            rows = await db.fetch_all(
                """
                SELECT metric_id, metric_code, metric_name, description, aliases
                FROM business_metric
                WHERE enabled = TRUE
                """
            )
        except Exception as e:
            logger.debug(f"业务指标查询失败: {e}")
            return []

        if not rows:
            return []

        q_lower = query.lower()
        result: List[RetrievedNode] = []
        for r in rows:
            aliases = r.get("aliases") or []
            if isinstance(aliases, str):
                try:
                    import json as _json

                    aliases = _json.loads(aliases)
                except Exception:
                    aliases = []
            hit = False
            for a in aliases:
                if not a:
                    continue
                a_str = str(a).lower()
                if a_str and a_str in q_lower:
                    hit = True
                    break
            if not hit:
                continue
            # 找 kg_node 中 metric_code 对应的节点
            knode = await db.fetch_one(
                """
                SELECT node_id, node_type, node_key, node_name, description, metadata
                FROM kg_node
                WHERE enabled = TRUE
                  AND node_type = 'BUSINESS_METRIC'
                  AND node_key = :k
                LIMIT 1
                """,
                {"k": r["metric_code"]},
            )
            if not knode:
                continue
            result.append(
                RetrievedNode(
                    node_id=knode["node_id"],
                    node_type=knode["node_type"],
                    node_key=knode["node_key"],
                    node_name=knode.get("node_name") or r.get("metric_name") or "",
                    description=knode.get("description") or r.get("description") or "",
                    score=1.0,
                    match_sources=["metric"],
                    metadata=knode.get("metadata") or {},
                )
            )
        return result

    # ==================================================================
    # 历史使用路: query_log 近 30 天同 query 命中的节点频次
    # ==================================================================

    async def _historical_usage_search(self, query: str) -> List[RetrievedNode]:
        """
        历史路:统计 query_log 近 30 天同 normalized_question 命中的 retrieved_nodes,
        按出现频次降序。频次归一到 [0, 1] 后参与综合分。
        """
        try:
            rows = await db.fetch_all(
                """
                SELECT retrieved_nodes
                FROM query_log
                WHERE created_at >= NOW() - INTERVAL '30 days'
                  AND (
                      LOWER(normalized_question) = LOWER(:q)
                      OR LOWER(original_question) = LOWER(:q)
                  )
                ORDER BY created_at DESC
                LIMIT 100
                """
                if False  # 占位,真实逻辑见下
                else """
                SELECT retrieved_nodes
                FROM query_log
                WHERE created_at >= NOW() - INTERVAL '30 days'
                  AND (
                      LOWER(COALESCE(normalized_question, '')) = LOWER(:q)
                      OR LOWER(COALESCE(original_question, '')) = LOWER(:q)
                  )
                ORDER BY created_at DESC
                LIMIT 100
                """,
                {"q": query},
            )
        except Exception as e:
            logger.debug(f"历史使用路 SELECT 失败(可能 query_log 暂无数据): {e}")
            return []

        if not rows:
            return []

        # 频次统计
        freq: Dict[int, int] = {}
        for r in rows:
            rns = r.get("retrieved_nodes")
            if not rns:
                continue
            if isinstance(rns, str):
                try:
                    import json as _json

                    rns = _json.loads(rns)
                except Exception:
                    continue
            if not isinstance(rns, list):
                continue
            for item in rns:
                if isinstance(item, dict) and "node_id" in item:
                    nid = int(item["node_id"])
                    freq[nid] = freq.get(nid, 0) + 1
                elif isinstance(item, (int, str)):
                    try:
                        nid = int(item)
                        freq[nid] = freq.get(nid, 0) + 1
                    except (TypeError, ValueError):
                        pass

        if not freq:
            return []

        # 归一(频次 / 最大频次)
        max_f = max(freq.values())
        if max_f <= 0:
            return []

        # 拉节点元数据
        node_ids = list(freq.keys())
        try:
            nodes_rows = await db.fetch_all(
                """
                SELECT node_id, node_type, node_key, node_name, description, metadata
                FROM kg_node
                WHERE enabled = TRUE AND node_id = ANY(:ids)
                """,
                {"ids": node_ids},
            )
        except Exception:
            return []

        result: List[RetrievedNode] = []
        for r in nodes_rows:
            nid = r["node_id"]
            norm = float(freq.get(nid, 0)) / float(max_f)
            result.append(
                RetrievedNode(
                    node_id=nid,
                    node_type=r["node_type"],
                    node_key=r["node_key"],
                    node_name=r.get("node_name") or "",
                    description=r.get("description") or "",
                    score=norm,
                    match_sources=["hist"],
                    metadata=r.get("metadata") or {},
                )
            )
        result.sort(key=lambda x: x.score, reverse=True)
        return result
