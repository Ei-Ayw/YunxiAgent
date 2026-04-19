"""
模块: embedding_service

功能描述: 向量化服务封装。
使用智谱 embedding-3 模型将文本转化为高维向量，
为历史记忆的向量相似度检索提供基础能力。

设计要点:
- 内置 LRU 缓存，相同文本不重复调用 API
- 支持批量向量化以减少 API 调用次数
- 向量维度: 2048 (智谱 embedding-3)
"""
import asyncio
import hashlib
from functools import lru_cache
from typing import List, Optional

from zhipuai import ZhipuAI

from backend.core.config import settings
from backend.core.logger import logger


class EmbeddingService:
    """
    向量化服务。
    
    封装智谱 Embedding API，提供文本向量化能力。
    """

    def __init__(self, api_key: str = None, model: str = None):
        self.api_key = api_key or settings.ZHIPU_API_KEY
        self.model = model or settings.EMBEDDING_MODEL
        self.client = ZhipuAI(api_key=self.api_key)
        
        # 内存缓存：text_hash -> embedding vector
        self._cache = {}
        self._cache_max_size = 10000
        
        logger.info(f"向量化服务初始化完成，模型: {self.model}")

    def _text_hash(self, text: str) -> str:
        """计算文本的 MD5 哈希用于缓存索引"""
        return hashlib.md5(text.encode("utf-8")).hexdigest()

    def embed_text(self, text: str) -> Optional[List[float]]:
        """
        将单段文本转化为向量。

        :param text: 待向量化的文本
        :return: 浮点数向量列表，失败返回 None
        """
        if not text or not text.strip():
            return None

        # 查缓存
        text_hash = self._text_hash(text)
        if text_hash in self._cache:
            return self._cache[text_hash]

        try:
            response = self.client.embeddings.create(
                model=self.model,
                input=text,
            )
            
            if response and response.data:
                embedding = response.data[0].embedding
                
                # 写缓存（LRU 淘汰策略）
                if len(self._cache) >= self._cache_max_size:
                    # 淘汰最早的 10% 缓存
                    evict_count = self._cache_max_size // 10
                    keys_to_evict = list(self._cache.keys())[:evict_count]
                    for k in keys_to_evict:
                        del self._cache[k]
                
                self._cache[text_hash] = embedding
                return embedding
            
            return None

        except Exception as e:
            logger.error(f"Embedding API 调用失败: {str(e)}")
            return None

    async def embed_text_async(self, text: str) -> Optional[List[float]]:
        """
        异步版本的文本向量化（在线程池中执行同步 API 调用）。

        :param text: 待向量化的文本
        :return: 浮点数向量列表
        """
        return await asyncio.to_thread(self.embed_text, text)

    async def embed_batch_async(self, texts: List[str]) -> List[Optional[List[float]]]:
        """
        批量异步向量化多段文本。
        使用 asyncio.gather 并发执行以提高效率。

        :param texts: 文本列表
        :return: 对应的向量列表
        """
        if not texts:
            return []
        
        tasks = [self.embed_text_async(t) for t in texts]
        results = await asyncio.gather(*tasks)
        
        success_count = sum(1 for r in results if r is not None)
        logger.info(f"批量向量化完成: {success_count}/{len(texts)} 成功")
        
        return list(results)

    def get_cache_stats(self) -> dict:
        """获取缓存统计信息"""
        return {
            "cache_size": len(self._cache),
            "cache_max_size": self._cache_max_size,
            "model": self.model,
        }
