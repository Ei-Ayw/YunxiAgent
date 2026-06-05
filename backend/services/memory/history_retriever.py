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
    
    设计理念 (B-10, B-12):
    1. 混合检索：结合传统的 BM25 (全文搜索) 与现代的 Dense Vector (语义搜索)。
    2. RRF 融合：通过排名融合算法平衡两种搜索方式的结果。
    3. 性能优化：使用 async_bulk 批量写入，并引入 IK 中文分词提高检索精度。
    """

    def __init__(self, embedding_service: EmbeddingService):
        self.embedding = embedding_service
        self.es_client = None
        self.index_name = f"{settings.ES_INDEX_PREFIX}_chunks"
        self.top_k = settings.HISTORY_RETRIEVAL_TOP_K      # 最终返回多少条
        self.candidates = settings.HISTORY_RETRIEVAL_CANDIDATES # 粗排候选集大小
        self.chunk_size = settings.MEMORY_CHUNK_SIZE
        self.time_decay_lambda = settings.TIME_DECAY_LAMBDA # 时间衰减系数
        
        # 自然语言时间映射：用于解析“昨天”、“上周”等口语化的时间过滤
        self._time_patterns = {
            r"上周": timedelta(weeks=1),
            r"上个月": timedelta(days=30),
            r"昨天": timedelta(days=1),
            r"前天": timedelta(days=2),
            r"三天前": timedelta(days=3),
            r"一周前": timedelta(weeks=1),
            r"两周前": timedelta(weeks=2),
            r"上个星期": timedelta(weeks=1),
            r"(\d+)天前": None, # 动态解析“n天前”
            r"(\d+)周前": None,
        }

    async def initialize(self):
        """初始化 Elasticsearch 连接"""
        try:
            from elasticsearch import AsyncElasticsearch
            
            # 配置高性能异步 ES 客户端
            self.es_client = AsyncElasticsearch(
                hosts=[settings.ES_URL],
                request_timeout=15,
                retry_on_timeout=True,
                max_retries=3,
            )
            
            # 探测连接并确保索引映射(Mapping)已创建
            await self.es_client.info()
            await self._ensure_index()
            logger.info("HistoryRetriever (ES) 初始化完成")
            
        except Exception as e:
            # 失败降级：如果 ES 挂了，Agent 仍能运行，但会失去长期记忆检索能力
            logger.warning(f"Elasticsearch 无法连接，检索功能已降级: {str(e)}")
            self.es_client = None

    async def _ensure_index(self):
        """
        创建/更新 ES 索引映射。
        重点：配置了 IK 中文分词器和 Cosine 相似度的向量空间。
        """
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
                            "ik_analyzer": {
                                "type": "custom",
                                "tokenizer": "ik_smart" # ik_smart 是最常用的中文分词模式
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
                            "analyzer": "ik_smart", # 存储时分词
                            "search_analyzer": "ik_smart" # 搜索时也分词
                        },
                        "embedding": {
                            "type": "dense_vector", # 向量字段
                            "dims": 2048,           # Zhipu-Embedding-V2 的维度
                            # 修复: 之前用了三引号 """...""" 写中文注释,
                            # 在 Python dict 字面量里这是字符串字面量,不是注释!
                            # 导致 dims 的 value 变成 "2048, ..." 长串,index 键被解析
                            # 为那个长串的子字段,ES 8.17 拒绝 dense_vector 子键的
                            # 'index' 参数,抛 mapper_parsing_exception。
                            # 改成单行 # 注释即可。
                            # 在 Elasticsearch 8.x 版本中,只要你在 dense_vector 字段上设置了 "index": True,ES 底层就会自动为你创建 HNSW 索引
                            "index": True,          # 开启 HNSW 索引实现快速 KNN 搜索
                            "similarity": "cosine"  # 余弦相似度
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
                # 兼容性处理：如果环境里没装 IK 插件，回退到 standard 分词器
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
        将会话摘要切片、向量化并存入 ES。
        """
        if not self.es_client or not summary_text:
            return 0

        # 1. 文本切片 (Chunking)，防止单个段落过长影响检索精度
        chunks = chunk_text(summary_text, self.chunk_size, overlap=50)
        if not chunks:
            return 0

        # 2. 批量生成向量 (比一个一个生成快得多)
        embeddings = await self.embedding.embed_batch_async(chunks)
        
        now = datetime.utcnow().isoformat()
        actions = []
        for i, (chunk_str, emb) in enumerate(zip(chunks, embeddings)):
            if emb is None: continue
            
            # 构建 ES 批量操作指令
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
            # 使用 async_bulk 异步批量执行入库，极大地减少了 IO 等待
            success, _ = await helpers.async_bulk(self.es_client, actions)
            logger.info(f"ES 批量入库成功: {success}/{len(chunks)} chunks")
            return success
        except Exception as e:
            logger.exception(f"ES 批量写入失败: {e}")
            return 0

    async def search(
        self,
        query: str,
        user_id: str,
        max_tokens: int,
        session_id: str = None,
    ) -> str:
        """
        混合检索核心逻辑：BM25 + KNN + RRF + Time Decay。
        """
        if not self.es_client or max_tokens <= 0:
            return ""

        # 1. 解析时间意图（比如“昨天的会话”）
        date_filter = self._parse_time_intent(query)
        
        # 2. 同时发起关键词搜索和向量搜索 (并行提高效率)
        bm25_task = self._bm25_search(query, user_id, date_filter, session_id)
        vector_task = self._vector_search(query, user_id, date_filter, session_id)
        bm25_results, vector_results = await asyncio.gather(bm25_task, vector_task)

        # 3. RRF 融合：将两个维度的排序结果进行数学融合
        fused = self._rrf_fusion(bm25_results, vector_results)
        
        # 4. 时间衰减：让最新的记忆拥有更高的加分
        decayed = self._apply_time_decay(fused)

        top_results = sorted(decayed, key=lambda x: x["final_score"], reverse=True)[:self.top_k]
        return self._format_results(top_results, max_tokens) if top_results else ""

    async def _bm25_search(self, query: str, user_id: str, date_filter: Optional[Dict], exclude_session: str = None) -> List[Dict]:
        """传统的 Elasticsearch 文本搜索"""
        try:
            must = [{"match": {"chunk_text": query}}, {"term": {"user_id": user_id}}]
            # 排除当前会话，避免循环引用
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
            logger.exception(f"BM25 检索失败: {e}")
            return []

    async def _vector_search(self, query: str, user_id: str, date_filter: Optional[Dict], exclude_session: str = None) -> List[Dict]:
        """现代的 Dense Vector 语义搜索"""
        try:
            # 将用户的问题转为向量
            emb = await self.embedding.embed_text_async(query)
            if not emb: return []

            filter_clauses = [{"term": {"user_id": user_id}}]
            if exclude_session: filter_clauses.append({"bool": {"must_not": {"term": {"session_id": exclude_session}}}})
            if date_filter: filter_clauses.append({"range": {"created_at": date_filter}})

            # 使用 ES 的高性能 KNN 查询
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
            logger.exception(f"向量检索失败: {e}")
            return []

    def _rrf_fusion(self, bm25_results: List[Dict], vector_results: List[Dict], k: int = 60) -> List[Dict]:
        """
        Reciprocal Rank Fusion (RRF) 算法实现。
        它不看原始分值，只看排名，能平衡不同算法的得分差异。
        """
        doc_scores = {}
        # 计算 BM25 排名得分
        for rank, doc in enumerate(bm25_results):
            doc_scores[doc["id"]] = {**doc, "rrf_score": 1.0 / (k + rank + 1)}
        # 叠加向量排名得分
        for rank, doc in enumerate(vector_results):
            doc_id = doc["id"]
            if doc_id not in doc_scores: doc_scores[doc_id] = {**doc, "rrf_score": 0}
            doc_scores[doc_id]["rrf_score"] += 1.0 / (k + rank + 1)
        return list(doc_scores.values())

    def _apply_time_decay(self, results: List[Dict]) -> List[Dict]:
        """
        应用时间衰减公式：Score = RRF_Score * exp(-lambda * days)
        让陈旧的记忆得分逐渐变低。
        """
        now = datetime.utcnow()
        for doc in results:
            try:
                dt = datetime.fromisoformat(doc["created_at"].replace("Z", "+00:00"))
                days = (now - dt.replace(tzinfo=None)).days
            except: days = 30 # 解析失败兜底为 30 天
            # 指数级衰减公式
            doc["final_score"] = doc["rrf_score"] * math.exp(-self.time_decay_lambda * days)
            doc["days_ago"] = days
        return results

    def _parse_time_intent(self, query: str) -> Optional[Dict]:
        """通过正则匹配用户问题中的时间关键词，生成 ES 的 range 过滤器。"""
        for pattern, delta in self._time_patterns.items():
            match = re.search(pattern, query)
            if match:
                # 动态计算天数，比如“3天前”
                days = delta.days if delta else (int(match.group(1)) * 7 if "周" in pattern else int(match.group(1)))
                # 稍微扩大一点范围 (±3天)，避免用户表达不精确
                return {"gte": f"now-{days + 3}d", "lte": f"now-{max(0, days - 3)}d"}
        return None

    def _format_results(self, results: List[Dict], max_tokens: int) -> str:
        """将检索到的片段格式化为 Prompt 能接受的字符串。"""
        lines, tokens = [], 0
        for i, doc in enumerate(results):
            entry = f"[记忆 {i+1}] ({doc['days_ago']}天前)\n{doc['chunk_text']}"
            t_count = count_tokens(entry)
            # 如果 Token 超支，则截断多余片段
            if tokens + t_count > max_tokens:
                if (rem := max_tokens - tokens) > 50: lines.append(truncate_to_tokens(entry, rem))
                break
            lines.append(entry); tokens += t_count
        return "\n\n".join(lines)

    async def close(self):
        """关闭 ES 连接资源"""
        if self.es_client:
            await self.es_client.close()
