"""
模块: cache_service

功能描述: 基于 Redis 的全局缓存服务。
实现 Stage B-5 & B-6:
- LLMCache: 缓存大模型非流式响应（或完整回复）。
- EmbeddingCache: 全局共享文本向量缓存。

B-11b 改造: Redis 客户端经 redis_factory 统一创建，支持 standalone / cluster 双模式。
"""
import json
import hashlib
from typing import Optional, List, Any

from backend.core.config import settings
from backend.core.logger import logger
from backend.services.redis_factory import create_redis_client, RedisLike

class CacheService:
    def __init__(self):
        self._redis: Optional[RedisLike] = None
        self.default_ttl = 86400 * 7 # 默认缓存 7 天

    async def get_client(self) -> RedisLike:
        if self._redis is None:
            self._redis = create_redis_client()
        return self._redis

    def _hash_key(self, prefix: str, text: str) -> str:
        h = hashlib.md5(text.encode("utf-8")).hexdigest()
        return f"cache:{prefix}:{h}"

    def _get_key_by_hash(self, prefix: str, text_hash: str) -> str:
        return f"cache:{prefix}:{text_hash}"

    async def get_embedding(self, text: str, text_hash: str = None) -> Optional[List[float]]:
        """获取向量缓存"""
        client = await self.get_client()
        h = text_hash or hashlib.md5(text.encode("utf-8")).hexdigest()
        key = self._get_key_by_hash("emb", h)
        val = await client.get(key)
        if val:
            return json.loads(val)
        return None

    async def set_embedding(self, text: str, vector: List[float], text_hash: str = None):
        """设置向量缓存"""
        client = await self.get_client()
        h = text_hash or hashlib.md5(text.encode("utf-8")).hexdigest()
        key = self._get_key_by_hash("emb", h)
        await client.set(key, json.dumps(vector), ex=self.default_ttl)

    async def get_llm_response(self, prompt_key: str) -> Optional[str]:
        """获取 LLM 响应缓存 (用于非流式或完整生成后缓存)"""
        client = await self.get_client()
        key = self._hash_key("llm", prompt_key)
        return await client.get(key)

    async def set_llm_response(self, prompt_key: str, response: str, ttl: int = 3600):
        """设置 LLM 响应缓存"""
        client = await self.get_client()
        key = self._hash_key("llm", prompt_key)
        await client.set(key, response, ex=ttl)

    async def close(self):
        if self._redis:
            await self._redis.close()

# 全局单例
global_cache = CacheService()
