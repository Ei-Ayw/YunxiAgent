"""
模块: embedding_service

功能描述: 向量化服务封装。
Stage A 优化: 增加并发 Semaphore 限流与重试机制。
"""
import asyncio
import hashlib
import time
from typing import List, Optional

from zhipuai import ZhipuAI

from backend.core.config import settings
from backend.core.logger import logger


class EmbeddingService:
    """
    向量化服务。
    """

    def __init__(self, api_key: str = None, model: str = None):
        self.api_key = api_key or settings.ZHIPU_API_KEY
        self.model = model or settings.EMBEDDING_MODEL
        self.client = ZhipuAI(api_key=self.api_key)
        
        # 内存缓存
        self._cache = {}
        self._cache_max_size = 10000
        
        # 并发控制：智谱免费版/基础版并发限制通常较低，默认限制为 5
        self._semaphore = asyncio.Semaphore(5)
        
        logger.info(f"向量化服务初始化完成，并发限制: 5, 模型: {self.model}")

    def _text_hash(self, text: str) -> str:
        """计算文本哈希"""
        return hashlib.md5(text.encode("utf-8")).hexdigest()

    async def embed_text_async(self, text: str, retries: int = 3) -> Optional[List[float]]:
        """
        [异步] 将单段文本转化为向量。
        包含并发限流与指数退避重试。
        """
        if not text or not text.strip():
            return None

        # 1. 查缓存
        text_hash = self._text_hash(text)
        if text_hash in self._cache:
            return self._cache[text_hash]

        # 2. 并发限流并重试
        async with self._semaphore:
            for i in range(retries):
                try:
                    def _call_api():
                        return self.client.embeddings.create(
                            model=self.model,
                            input=text,
                        )
                    
                    response = await asyncio.to_thread(_call_api)
                    
                    if response and response.data:
                        embedding = response.data[0].embedding
                        
                        # 管理缓存大小
                        if len(self._cache) >= self._cache_max_size:
                            self._cache.clear() # 简单粗暴清理，或实现 OrderedDict LRU
                        
                        self._cache[text_hash] = embedding
                        return embedding
                    
                except Exception as e:
                    # 如果是最后一次尝试，记录错误并返回 None
                    if i == retries - 1:
                        logger.error(f"Embedding API 调用最终失败: {str(e)}")
                        return None
                    
                    # 指数退避: 1s, 2s, 4s...
                    wait_time = (2 ** i)
                    logger.warning(f"Embedding API 调用失败 (重试 {i+1}/{retries}): {str(e)}，等待 {wait_time}s...")
                    await asyncio.sleep(wait_time)

        return None

    async def embed_batch_async(self, texts: List[str]) -> List[Optional[List[float]]]:
        """
        批量异步向量化多段文本。
        """
        if not texts:
            return []
        
        # 注意: 这里并发数仍受 self._semaphore 控制
        tasks = [self.embed_text_async(t) for t in texts]
        results = await asyncio.gather(*tasks)
        
        success_count = sum(1 for r in results if r is not None)
        logger.info(f"批量向量化完成: {success_count}/{len(texts)} 成功")
        
        return list(results)

    def get_cache_stats(self) -> dict:
        return {
            "cache_size": len(self._cache),
            "model": self.model,
        }
