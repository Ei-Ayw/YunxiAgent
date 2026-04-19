"""
模块: history_retriever

功能描述: 历史记忆混合检索器。
基于 Elasticsearch 实现关键词 + 向量相似度的混合检索，
通过 RRF (Reciprocal Rank Fusion) 融合两路结果，
并引入时间衰减因子确保近期记忆优先级更高。

核心流程:
1. 入库: 会话压缩摘要 → chunk 化 → 向量化 → 写入 ES
2. 检索: 用户 query → 关键词检索 + 向量检索 → RRF 融合 → 时间衰减 → Top K
3. 时间意图解析: 识别"上周""昨天"等时间词，转为日期范围过滤条件
"""
import asyncio
import re
import math
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional, Tuple

import numpy as np

from backend.core.config import settings
from backend.core.logger import logger
from backend.core.token_counter import count_tokens, truncate_to_tokens, chunk_text
from backend.services.embedding_service import EmbeddingService


class HistoryRetriever:
    """
    历史记忆混合检索器。

    使用 Elasticsearch 实现 BM25 关键词检索 + 向量 KNN 检索的混合召回，
    通过 RRF 融合排序并引入时间衰减因子。
    """

    def __init__(self, embedding_service: EmbeddingService):
        self.embedding = embedding_service
        self.es_client = None
        self.index_name = f"{settings.ES_INDEX_PREFIX}_chunks"
        self.top_k = settings.HISTORY_RETRIEVAL_TOP_K
        self.candidates = settings.HISTORY_RETRIEVAL_CANDIDATES
        self.chunk_size = settings.MEMORY_CHUNK_SIZE
        self.time_decay_lambda = settings.TIME_DECAY_LAMBDA
        
        # 时间意图解析的正则模式
        self._time_patterns = {
            r"上周": timedelta(weeks=1),
            r"上个月": timedelta(days=30),
            r"昨天": timedelta(days=1),
            r"前天": timedelta(days=2),
            r"三天前": timedelta(days=3),
            r"一周前": timedelta(weeks=1),
            r"两周前": timedelta(weeks=2),
            r"上个星期": timedelta(weeks=1),
            r"(\d+)天前": None,  # 动态解析
            r"(\d+)周前": None,
        }

    async def initialize(self):
        """
        初始化 ES 连接并确保索引存在。
        如果 ES 不可用，降级为禁用检索模式。
        """
        try:
            from elasticsearch import AsyncElasticsearch
            
            self.es_client = AsyncElasticsearch(
                hosts=[settings.ES_URL],
                request_timeout=10,
                retry_on_timeout=True,
                max_retries=2,
            )
            
            # 测试连接
            info = await self.es_client.info()
            logger.info(f"Elasticsearch 连接成功: {info['version']['number']}")
            
            # 确保索引存在
            await self._ensure_index()
            
        except Exception as e:
            logger.warning(f"Elasticsearch 连接失败，历史检索将被禁用: {str(e)}")
            self.es_client = None

    async def _ensure_index(self):
        """创建 ES 索引（如果不存在），包含 BM25 和 dense_vector 字段映射。"""
        if not self.es_client:
            return
        
        exists = await self.es_client.indices.exists(index=self.index_name)
        if not exists:
            mapping = {
                "settings": {
                    "number_of_shards": 1,
                    "number_of_replicas": 0,
                    "analysis": {
                        "analyzer": {
                            "chinese_analyzer": {
                                "type": "standard"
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
                            "analyzer": "chinese_analyzer"
                        },
                        "embedding": {
                            "type": "dense_vector",
                            "dims": 2048,  # 智谱 embedding-3 维度
                            "index": True,
                            "similarity": "cosine"
                        },
                        "topic": {"type": "text"},
                        "summary_source": {"type": "text"},
                        "created_at": {"type": "date"},
                    }
                }
            }
            
            await self.es_client.indices.create(
                index=self.index_name, body=mapping
            )
            logger.info(f"ES 索引已创建: {self.index_name}")

    async def index_session_memory(
        self,
        user_id: str,
        session_id: str,
        summary_text: str,
        topic: str = "",
    ) -> int:
        """
        将会话压缩摘要分块后入库到 ES。

        流程:
        1. 将摘要文本按 chunk_size 分块
        2. 对每个 chunk 调用 Embedding API 生成向量
        3. 批量写入 ES

        :param user_id: 用户 ID
        :param session_id: 会话 ID
        :param summary_text: 压缩摘要文本
        :param topic: 主题标签
        :return: 成功入库的 chunk 数
        """
        if not self.es_client:
            logger.warning("ES 不可用，跳过历史记忆入库")
            return 0

        if not summary_text or not summary_text.strip():
            return 0

        # 1. 分块
        chunks = chunk_text(summary_text, self.chunk_size, overlap=50)
        if not chunks:
            return 0

        logger.info(f"会话 {session_id[:8]} 摘要分块: {len(chunks)} chunks")

        # 2. 批量向量化
        embeddings = await self.embedding.embed_batch_async(chunks)

        # 3. 批量写入 ES
        success_count = 0
        now = datetime.utcnow().isoformat()
        
        for i, (chunk_str, emb) in enumerate(zip(chunks, embeddings)):
            if emb is None:
                logger.warning(f"Chunk {i} 向量化失败，跳过")
                continue
            
            doc = {
                "user_id": user_id,
                "session_id": session_id,
                "chunk_text": chunk_str,
                "embedding": emb,
                "topic": topic,
                "summary_source": summary_text[:200],
                "created_at": now,
            }

            try:
                await self.es_client.index(
                    index=self.index_name,
                    document=doc,
                    refresh="wait_for" if i == len(chunks) - 1 else False,
                )
                success_count += 1
            except Exception as e:
                logger.error(f"ES 写入失败 (chunk {i}): {str(e)}")

        logger.info(f"历史记忆入库完成: {success_count}/{len(chunks)} chunks")
        return success_count

    async def search(
        self,
        query: str,
        user_id: str,
        max_tokens: int,
        session_id: str = None,
    ) -> str:
        """
        混合检索历史记忆。

        流程:
        1. 时间意图解析 → 生成日期过滤条件
        2. 关键词检索 (BM25) → Top candidates
        3. 向量检索 (KNN) → Top candidates
        4. RRF 融合 → 统一排序
        5. 时间衰减 → 调整得分
        6. 取 Top K → 按 Token 预算截断

        :param query: 用户查询文本
        :param user_id: 用户 ID
        :param max_tokens: 检索结果的最大 Token 预算
        :param session_id: 当前会话 ID（排除当前会话，避免重复）
        :return: 格式化的检索结果文本
        """
        if not self.es_client or max_tokens <= 0:
            return ""

        # 1. 时间意图解析
        date_filter = self._parse_time_intent(query)

        # 2. 并发执行关键词检索和向量检索
        bm25_task = self._bm25_search(query, user_id, date_filter, session_id)
        vector_task = self._vector_search(query, user_id, date_filter, session_id)
        
        bm25_results, vector_results = await asyncio.gather(
            bm25_task, vector_task
        )

        # 3. RRF 融合
        fused = self._rrf_fusion(bm25_results, vector_results, k=60)

        # 4. 时间衰减
        decayed = self._apply_time_decay(fused)

        # 5. 取 Top K
        top_results = sorted(decayed, key=lambda x: x["final_score"], reverse=True)
        top_results = top_results[:self.top_k]

        if not top_results:
            return ""

        # 6. 按 Token 预算格式化输出
        return self._format_results(top_results, max_tokens)

    async def _bm25_search(
        self,
        query: str,
        user_id: str,
        date_filter: Optional[Dict],
        exclude_session: str = None,
    ) -> List[Dict]:
        """BM25 关键词检索"""
        try:
            must = [
                {"match": {"chunk_text": query}},
                {"term": {"user_id": user_id}},
            ]
            must_not = []
            
            if exclude_session:
                must_not.append({"term": {"session_id": exclude_session}})
            
            if date_filter:
                must.append({"range": {"created_at": date_filter}})

            body = {
                "query": {
                    "bool": {
                        "must": must,
                        "must_not": must_not,
                    }
                },
                "size": self.candidates,
                "_source": ["chunk_text", "session_id", "topic", "created_at"],
            }

            response = await self.es_client.search(
                index=self.index_name, body=body
            )
            
            results = []
            for hit in response["hits"]["hits"]:
                results.append({
                    "id": hit["_id"],
                    "score": hit["_score"],
                    "chunk_text": hit["_source"]["chunk_text"],
                    "session_id": hit["_source"].get("session_id", ""),
                    "topic": hit["_source"].get("topic", ""),
                    "created_at": hit["_source"].get("created_at", ""),
                })
            
            logger.debug(f"BM25 检索命中 {len(results)} 条")
            return results

        except Exception as e:
            logger.error(f"BM25 检索失败: {str(e)}")
            return []

    async def _vector_search(
        self,
        query: str,
        user_id: str,
        date_filter: Optional[Dict],
        exclude_session: str = None,
    ) -> List[Dict]:
        """向量 KNN 检索"""
        try:
            # 将 query 向量化
            query_embedding = await self.embedding.embed_text_async(query)
            if query_embedding is None:
                logger.warning("Query 向量化失败，跳过向量检索")
                return []

            # 构建过滤条件
            filter_clauses = [{"term": {"user_id": user_id}}]
            if exclude_session:
                filter_clauses.append(
                    {"bool": {"must_not": {"term": {"session_id": exclude_session}}}}
                )
            if date_filter:
                filter_clauses.append({"range": {"created_at": date_filter}})

            body = {
                "knn": {
                    "field": "embedding",
                    "query_vector": query_embedding,
                    "k": self.candidates,
                    "num_candidates": self.candidates * 2,
                    "filter": {"bool": {"must": filter_clauses}},
                },
                "_source": ["chunk_text", "session_id", "topic", "created_at"],
            }

            response = await self.es_client.search(
                index=self.index_name, body=body
            )

            results = []
            for hit in response["hits"]["hits"]:
                results.append({
                    "id": hit["_id"],
                    "score": hit["_score"],
                    "chunk_text": hit["_source"]["chunk_text"],
                    "session_id": hit["_source"].get("session_id", ""),
                    "topic": hit["_source"].get("topic", ""),
                    "created_at": hit["_source"].get("created_at", ""),
                })

            logger.debug(f"向量检索命中 {len(results)} 条")
            return results

        except Exception as e:
            logger.error(f"向量检索失败: {str(e)}")
            return []

    def _rrf_fusion(
        self,
        bm25_results: List[Dict],
        vector_results: List[Dict],
        k: int = 60,
    ) -> List[Dict]:
        """
        RRF (Reciprocal Rank Fusion) 融合两路检索结果。
        
        公式: RRF_score = Σ 1/(k + rank_i)
        k = 60 是标准推荐值，平衡两路结果的权重。
        """
        # 为每个文档分配 RRF 分数
        doc_scores = {}  # id -> {doc_info, rrf_score}

        # 处理 BM25 结果
        for rank, doc in enumerate(bm25_results):
            doc_id = doc["id"]
            rrf_score = 1.0 / (k + rank + 1)
            if doc_id not in doc_scores:
                doc_scores[doc_id] = {**doc, "rrf_score": 0}
            doc_scores[doc_id]["rrf_score"] += rrf_score

        # 处理向量检索结果
        for rank, doc in enumerate(vector_results):
            doc_id = doc["id"]
            rrf_score = 1.0 / (k + rank + 1)
            if doc_id not in doc_scores:
                doc_scores[doc_id] = {**doc, "rrf_score": 0}
            doc_scores[doc_id]["rrf_score"] += rrf_score

        logger.debug(
            f"RRF 融合: BM25={len(bm25_results)}, "
            f"Vector={len(vector_results)}, 合并={len(doc_scores)}"
        )

        return list(doc_scores.values())

    def _apply_time_decay(self, results: List[Dict]) -> List[Dict]:
        """
        对检索结果应用时间衰减因子。
        
        公式: final_score = rrf_score × e^(-λ × Δdays)
        λ = 0.01 (默认), Δdays = 距今天数

        效果: 7 天前的记忆保留 93% 权重, 30 天前保留 74%, 90 天前保留 41%
        """
        now = datetime.utcnow()
        
        for doc in results:
            rrf_score = doc.get("rrf_score", 0)
            created_at_str = doc.get("created_at", "")
            
            try:
                if created_at_str:
                    created_at = datetime.fromisoformat(
                        created_at_str.replace("Z", "+00:00").replace("+00:00", "")
                    )
                    delta_days = (now - created_at).days
                else:
                    delta_days = 30  # 默认假设 30 天前
            except (ValueError, TypeError):
                delta_days = 30
            
            decay = math.exp(-self.time_decay_lambda * delta_days)
            doc["final_score"] = rrf_score * decay
            doc["decay_factor"] = decay
            doc["days_ago"] = delta_days

        return results

    def _parse_time_intent(self, query: str) -> Optional[Dict]:
        """
        解析查询中的时间意图，转为 ES 日期范围过滤条件。
        
        示例:
        - "上周让你查的竞品" → {"gte": "now-14d", "lte": "now-7d"}
        - "昨天的分析" → {"gte": "now-2d", "lte": "now"}
        """
        for pattern, delta in self._time_patterns.items():
            match = re.search(pattern, query)
            if match:
                if delta is not None:
                    # 固定时间偏移
                    days = delta.days
                    # 给一个时间窗口: [目标日期 - 3天, 目标日期 + 3天]
                    return {
                        "gte": f"now-{days + 3}d",
                        "lte": f"now-{max(0, days - 3)}d",
                    }
                else:
                    # 动态解析: "X天前" / "X周前"
                    num = int(match.group(1))
                    if "周" in pattern:
                        days = num * 7
                    else:
                        days = num
                    return {
                        "gte": f"now-{days + 3}d",
                        "lte": f"now-{max(0, days - 3)}d",
                    }

        return None

    def _format_results(self, results: List[Dict], max_tokens: int) -> str:
        """
        将检索结果格式化为可注入 Prompt 的文本，按 Token 预算截断。
        """
        lines = []
        accumulated_tokens = 0

        for i, doc in enumerate(results):
            chunk = doc.get("chunk_text", "")
            topic = doc.get("topic", "")
            days_ago = doc.get("days_ago", 0)
            score = doc.get("final_score", 0)
            
            # 构建单条结果
            entry = f"[记忆 {i+1}] (约{days_ago}天前"
            if topic:
                entry += f", 主题: {topic}"
            entry += f", 相关度: {score:.3f})\n{chunk}"
            
            entry_tokens = count_tokens(entry)
            if accumulated_tokens + entry_tokens > max_tokens:
                # 预算不足，尝试截断当前条目
                remaining = max_tokens - accumulated_tokens
                if remaining > 50:
                    entry = truncate_to_tokens(entry, remaining)
                    lines.append(entry)
                break
            
            lines.append(entry)
            accumulated_tokens += entry_tokens

        result = "\n\n".join(lines)
        logger.info(
            f"历史检索输出: {len(results)} 条, "
            f"{count_tokens(result)}/{max_tokens} tokens"
        )
        return result

    async def close(self):
        """关闭 ES 连接"""
        if self.es_client:
            await self.es_client.close()
            logger.info("Elasticsearch 连接已关闭")
