"""
模块: embedding_service

功能描述: 向量化服务封装。
Stage B 优化: 引入 Redis 全局缓存 (B-6)。
"""
import asyncio
import hashlib
from typing import List, Optional

from zhipuai import ZhipuAI

from backend.core.config import settings
from backend.core.logger import logger
from backend.services.cache_service import global_cache


class EmbeddingService:
    """
    向量化服务。
    """

    def __init__(self, api_key: str = None, model: str = None):
        self.api_key = api_key or settings.ZHIPU_API_KEY
        self.model = model or settings.EMBEDDING_MODEL
        self.client = ZhipuAI(api_key=self.api_key)
        
        # 本地 L1 缓存
        self._l1_cache = {}
        self._semaphore = asyncio.Semaphore(5)
        
        logger.info(f"向量化服务已启用 L1(Local) + L2(Redis) 混合缓存")

    def _text_hash(self, text: str) -> str:
        return hashlib.md5(text.encode("utf-8")).hexdigest()

    async def embed_text_async(self, text: str, retries: int = 3) -> Optional[List[float]]:
        """
        [异步] 将单段文本转化为向量。
        缓存层级: L1 -> L2 -> API
        """
        if not text or not text.strip():
            return None

        # 1. 查 L1 本地缓存
        text_hash = self._text_hash(text)
        if text_hash in self._l1_cache:
            return self._l1_cache[text_hash]

        # 2. 查 L2 Redis 缓存
        try:
            l2_val = await global_cache.get_embedding(text)
            if l2_val:
                self._l1_cache[text_hash] = l2_val
                return l2_val
        except Exception as e:
            logger.warning(f"L2 缓存读取异常: {e}")

        # 3. 调用 API 并限流
        async with self._semaphore:
            for i in range(retries):
                try:
                    def _call_api():
                        return self.client.embeddings.create(model=self.model, input=text)
                    
                    response = await asyncio.to_thread(_call_api)
                    
                    if response and response.data:
                        embedding = response.data[0].embedding
                        
                        # 同步到 L1 & L2
                        self._l1_cache[text_hash] = embedding
                        asyncio.create_task(global_cache.set_embedding(text, embedding))
                        
                        return embedding
                    
                except Exception as e:
                    if i == retries - 1:
                        logger.error(f"Embedding API 最终失败: {e}")
                        return None
                    await asyncio.sleep(2 ** i)

        return None

    async def embed_batch_async(self, texts: List[str]) -> List[Optional[List[float]]]:
        if not texts: return []
        tasks = [self.embed_text_async(t) for t in texts]
        return list(await asyncio.gather(*tasks))
