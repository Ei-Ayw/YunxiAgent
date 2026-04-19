"""
模块: history_retriever

功能描述: 历史记忆混合检索器。
Stage A 优化: 引入 ES async_bulk 批量写入与中文分词器 (IK) 配置。
"""
import asyncio
import re
import math
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional, Tuple

from elasticsearch import helpers

from backend.core.config import settings
from backend.core.logger import logger
from backend.core.token_counter import count_tokens, truncate_to_tokens, chunk_text
from backend.services.embedding_service import EmbeddingService


class HistoryRetriever:
    """
    历史记忆混合检索器。
    """

    def __init__(self, embedding_service: EmbeddingService):
        self.embedding = embedding_service
        self.es_client = None
        self.index_name = f"{settings.ES_INDEX_PREFIX}_chunks"
        self.top_k = settings.HISTORY_RETRIEVAL_TOP_K
        self.candidates = settings.HISTORY_RETRIEVAL_CANDIDATES
        self.chunk_size = settings.MEMORY_CHUNK_SIZE
        self.time_decay_lambda = settings.TIME_DECAY_LAMBDA
        
        self._time_patterns = {
            r"上周": timedelta(weeks=1),
            r"上个月": timedelta(days=30),
            r"昨天": timedelta(days=1),
            r"前天": timedelta(days=2),
            r"三天前": timedelta(days=3),
            r"一周前": timedelta(weeks=1),
            r"两周前": timedelta(weeks=2),
            r"上个星期": timedelta(weeks=1),
            r"(\d+)天前": None,
            r"(\d+)周前": None,
        }

    async def initialize(self):
        """初始化 ES 连接"""
        try:
            from elasticsearch import AsyncElasticsearch
            
            self.es_client = AsyncElasticsearch(
                hosts=[settings.ES_URL],
                request_timeout=15,
                retry_on_timeout=True,
                max_retries=3,
            )
            
            await self.es_client.info()
            await self._ensure_index()
            logger.info("HistoryRetriever (ES) 初始化完成")
            
        except Exception as e:
            logger.warning(f"Elasticsearch 无法连接，检索功能已降级: {str(e)}")
            self.es_client = None

    async def _ensure_index(self):
        """创建/更新 ES 索引映射，使用 IK 分词器提升中文检索效果。"""
        if not self.es_client:
            return
        
        exists = await self.es_client.indices.exists(index=self.index_name)
        if not exists:
            # 定义索引映射
            mapping = {
                "settings": {
                    "number_of_shards": 1,
                    "number_of_replicas": 0,
                    "analysis": {
                        "analyzer": {
                            "ik_analyzer": {
                                "type": "custom",
                                "tokenizer": "ik_smart" # 推荐使用 IK 插件
                            }
                        }
                    }
                },
                "mappings": {
                    "properties": {
                        "user_id": {"type": "keyword"},
                        "session_id": {"type": "keyword"},
                        "chunk_text": {
                            "type": "text",
                            "analyzer": "ik_smart", # 默认尝试 ik_smart
                            "search_analyzer": "ik_smart"
                        },
                        "embedding": {
                            "type": "dense_vector",
                            "dims": 2048,
                            "index": True,
                            "similarity": "cosine"
                        },
                        "topic": {"type": "text", "analyzer": "ik_smart"},
                        "created_at": {"type": "date"},
                    }
                }
            }
            
            try:
                await self.es_client.indices.create(index=self.index_name, body=mapping)
                logger.info(f"ES 索引 {self.index_name} 创建成功 (IK分词)")
            except Exception as e:
                # 如果 IK 插件未安装，回退到 standard
                logger.warning(f"IK 分词器不可用，回退至 standard: {e}")
                mapping["mappings"]["properties"]["chunk_text"]["analyzer"] = "standard"
                mapping["mappings"]["properties"]["chunk_text"]["search_analyzer"] = "standard"
                mapping["mappings"]["properties"]["topic"]["analyzer"] = "standard"
                del mapping["settings"]["analysis"]
                await self.es_client.indices.create(index=self.index_name, body=mapping)

    async def index_session_memory(
        self,
        user_id: str,
        session_id: str,
        summary_text: str,
        topic: str = "",
    ) -> int:
        """
        [异步批量] 将会话压缩摘要入库。
        A-10 优化: 使用 async_bulk 提升性能。
        """
        if not self.es_client or not summary_text:
            return 0

        chunks = chunk_text(summary_text, self.chunk_size, overlap=50)
        if not chunks:
            return 0

        # 批量向量化
        embeddings = await self.embedding.embed_batch_async(chunks)
        
        now = datetime.utcnow().isoformat()
        actions = []
        for i, (chunk_str, emb) in enumerate(zip(chunks, embeddings)):
            if emb is None: continue
            
            actions.append({
                "_index": self.index_name,
                "_source": {
                    "user_id": user_id,
                    "session_id": session_id,
                    "chunk_text": chunk_str,
                    "embedding": emb,
                    "topic": topic,
                    "created_at": now,
                }
            })

        if not actions:
            return 0

        try:
            # A-10: 使用 async_bulk
            success, _ = await helpers.async_bulk(self.es_client, actions)
            logger.info(f"ES 批量入库成功: {success}/{len(chunks)} chunks")
            return success
        except Exception as e:
            logger.error(f"ES 批量写入失败: {str(e)}")
            return 0

    async def search(
        self,
        query: str,
        user_id: str,
        max_tokens: int,
        session_id: str = None,
    ) -> str:
        """混合检索逻辑 (BM25 + KNN + RRF + Time Decay)"""
        if not self.es_client or max_tokens <= 0:
            return ""

        date_filter = self._parse_time_intent(query)
        bm25_task = self._bm25_search(query, user_id, date_filter, session_id)
        vector_task = self._vector_search(query, user_id, date_filter, session_id)
        
        bm25_results, vector_results = await asyncio.gather(bm25_task, vector_task)

        # RRF 融合与时间衰减
        fused = self._rrf_fusion(bm25_results, vector_results)
        decayed = self._apply_time_decay(fused)

        top_results = sorted(decayed, key=lambda x: x["final_score"], reverse=True)[:self.top_k]
        return self._format_results(top_results, max_tokens) if top_results else ""

    async def _bm25_search(self, query: str, user_id: str, date_filter: Optional[Dict], exclude_session: str = None) -> List[Dict]:
        try:
            must = [{"match": {"chunk_text": query}}, {"term": {"user_id": user_id}}]
            must_not = [{"term": {"session_id": exclude_session}}] if exclude_session else []
            if date_filter: must.append({"range": {"created_at": date_filter}})

            body = {"query": {"bool": {"must": must, "must_not": must_not}}, "size": self.candidates}
            resp = await self.es_client.search(index=self.index_name, body=body)
            return [{
                "id": h["_id"], "score": h["_score"], "chunk_text": h["_source"]["chunk_text"],
                "session_id": h["_source"].get("session_id", ""), "topic": h["_source"].get("topic", ""),
                "created_at": h["_source"].get("created_at", "")
            } for h in resp["hits"]["hits"]]
        except Exception as e:
            logger.error(f"BM25 检索失败: {e}")
            return []

    async def _vector_search(self, query: str, user_id: str, date_filter: Optional[Dict], exclude_session: str = None) -> List[Dict]:
        try:
            emb = await self.embedding.embed_text_async(query)
            if not emb: return []

            filter_clauses = [{"term": {"user_id": user_id}}]
            if exclude_session: filter_clauses.append({"bool": {"must_not": {"term": {"session_id": exclude_session}}}})
            if date_filter: filter_clauses.append({"range": {"created_at": date_filter}})

            body = {
                "knn": {
                    "field": "embedding", "query_vector": emb, "k": self.candidates,
                    "num_candidates": self.candidates * 2, "filter": {"bool": {"must": filter_clauses}}
                }
            }
            resp = await self.es_client.search(index=self.index_name, body=body)
            return [{
                "id": h["_id"], "score": h["_score"], "chunk_text": h["_source"]["chunk_text"],
                "session_id": h["_source"].get("session_id", ""), "topic": h["_source"].get("topic", ""),
                "created_at": h["_source"].get("created_at", "")
            } for h in resp["hits"]["hits"]]
        except Exception as e:
            logger.error(f"向量检索失败: {e}")
            return []

    def _rrf_fusion(self, bm25_results: List[Dict], vector_results: List[Dict], k: int = 60) -> List[Dict]:
        doc_scores = {}
        for rank, doc in enumerate(bm25_results):
            doc_scores[doc["id"]] = {**doc, "rrf_score": 1.0 / (k + rank + 1)}
        for rank, doc in enumerate(vector_results):
            doc_id = doc["id"]
            if doc_id not in doc_scores: doc_scores[doc_id] = {**doc, "rrf_score": 0}
            doc_scores[doc_id]["rrf_score"] += 1.0 / (k + rank + 1)
        return list(doc_scores.values())

    def _apply_time_decay(self, results: List[Dict]) -> List[Dict]:
        now = datetime.utcnow()
        for doc in results:
            try:
                dt = datetime.fromisoformat(doc["created_at"].replace("Z", "+00:00"))
                days = (now - dt.replace(tzinfo=None)).days
            except: days = 30
            doc["final_score"] = doc["rrf_score"] * math.exp(-self.time_decay_lambda * days)
            doc["days_ago"] = days
        return results

    def _parse_time_intent(self, query: str) -> Optional[Dict]:
        for pattern, delta in self._time_patterns.items():
            match = re.search(pattern, query)
            if match:
                days = delta.days if delta else (int(match.group(1)) * 7 if "周" in pattern else int(match.group(1)))
                return {"gte": f"now-{days + 3}d", "lte": f"now-{max(0, days - 3)}d"}
        return None

    def _format_results(self, results: List[Dict], max_tokens: int) -> str:
        lines, tokens = [], 0
        for i, doc in enumerate(results):
            entry = f"[记忆 {i+1}] ({doc['days_ago']}天前)\n{doc['chunk_text']}"
            t_count = count_tokens(entry)
            if tokens + t_count > max_tokens:
                if (rem := max_tokens - tokens) > 50: lines.append(truncate_to_tokens(entry, rem))
                break
            lines.append(entry); tokens += t_count
        return "\n\n".join(lines)

    async def close(self):
        if self.es_client:
            await self.es_client.close()
