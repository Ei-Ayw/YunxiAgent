"""
模块: embedding_service

功能描述: 向量化服务封装。
Stage B 优化: 引入 Redis 全局缓存 (B-6)。
"""
import asyncio
import hashlib
from typing import List, Optional

from zhipuai import ZhipuAI
from zhipuai.core._errors import APIReachLimitError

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
        # 防击穿：记录正在进行的任务 {text_hash: Task}
        self._inflight = {}
        self._semaphore = asyncio.Semaphore(10) # 批量模式下可以放宽一点
        
        logger.info(f"向量化服务已启用 L1+L2 混合缓存 + In-flight 请求合并")

    def _text_hash(self, text: str) -> str:
        return hashlib.md5(text.encode("utf-8")).hexdigest()

    async def embed_text_async(self, text: str, retries: int = 3) -> Optional[List[float]]:
        """[异步] 将单段文本转化为向量。支持并发合并与多级缓存。"""
        if not text or not text.strip(): return None

        text_hash = self._text_hash(text)

        # 1. 查 L1 & 检查 In-flight (防止重复请求)
        if text_hash in self._l1_cache:
            return self._l1_cache[text_hash]

        if text_hash in self._inflight:
            logger.debug(f"命中 In-flight 任务合并: {text_hash}")
            return await self._inflight[text_hash]

        task = asyncio.create_task(self._embed_text_impl(text, text_hash, retries))
        self._inflight[text_hash] = task
        try:
            return await task
        finally:
            if self._inflight.get(text_hash) is task:
                self._inflight.pop(text_hash, None)

    async def _embed_text_impl(self, text: str, text_hash: str, retries: int) -> Optional[List[float]]:
        # 2. 查 L2 Redis (透传 hash)
        l2_val = await global_cache.get_embedding(text, text_hash=text_hash)
        if l2_val:
            self._l1_cache[text_hash] = l2_val
            return l2_val

        # 3. 真正调用 API
        return await self._call_api_with_retry(text, text_hash, retries)

    async def embed_batch_async(self, texts: List[str]) -> List[Optional[List[float]]]:
        """[异步] 批量向量化实现：去重 + 混合缓存 + 智谱 Batch API"""
        if not texts: return []
        
        # 1. 预处理：计算 Hash 并去重
        text_hashes = [self._text_hash(t) for t in texts]
        unique_map = {h: t for h, t in zip(text_hashes, texts)}
        
        results_map = {} # {hash: vector}
        to_fetch_l2 = [] # [(hash, text)]
        
        # 2. 第一轮：查 L1 & In-flight
        for h, t in unique_map.items():
            if h in self._l1_cache:
                results_map[h] = self._l1_cache[h]
            elif h in self._inflight:
                results_map[h] = await self._inflight[h]
            else:
                to_fetch_l2.append((h, t))

        # 3. 第二轮：批量查 L2 (Redis)
        if to_fetch_l2:
            # 这里的 get_embedding 目前是单条的，我们可以后续扩展 global_cache 支持 mget
            for h, t in to_fetch_l2:
                val = await global_cache.get_embedding(t, text_hash=h)
                if val:
                    self._l1_cache[h] = val
                    results_map[h] = val
        
        # 4. 第三轮：剩下的真正调用 API (Batch 模式)
        final_miss_hashes = [h for h in unique_map if h not in results_map]
        if final_miss_hashes:
            miss_texts = [unique_map[h] for h in final_miss_hashes]
            logger.info(f"API 批量调用: 正在请求 {len(miss_texts)} 段文本的向量")
            
            async with self._semaphore:
                def _call_batch():
                    return self.client.embeddings.create(model=self.model, input=miss_texts)
                try:
                    resp = await asyncio.to_thread(_call_batch)
                except APIReachLimitError as e:
                    logger.warning(f"Embedding 批量调用降级: {e}")
                    resp = None

                if resp and resp.data:
                    for h, data_item in zip(final_miss_hashes, resp.data):
                        vec = data_item.embedding
                        results_map[h] = vec
                        self._l1_cache[h] = vec
                        await global_cache.set_embedding(unique_map[h], vec, text_hash=h)

        # 5. 按原始顺序组装结果
        return [results_map.get(h) for h in text_hashes]

    async def _call_api_with_retry(self, text: str, text_hash: str, retries: int) -> Optional[List[float]]:
        async with self._semaphore:
            for i in range(retries):
                try:
                    def _call(): return self.client.embeddings.create(model=self.model, input=text)
                    response = await asyncio.to_thread(_call)
                    if response and response.data:
                        vec = response.data[0].embedding
                        self._l1_cache[text_hash] = vec
                        await global_cache.set_embedding(text, vec, text_hash=text_hash)
                        return vec
                except APIReachLimitError as e:
                    logger.warning(f"Embedding 调用降级: {e}")
                    return None
                except Exception as e:
                    if i == retries - 1:
                        raise
                    await asyncio.sleep(2 ** i)
        return None
