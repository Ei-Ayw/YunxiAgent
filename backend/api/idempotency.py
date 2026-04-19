"""
模块: idempotency

功能描述: 基于 Redis 的接口幂等存储 (B-9)。

核心能力:
- get/set: 响应快照的读写 (status_code + headers + body)
- try_lock/unlock: in-flight 锁，防并发同 key 重复执行
- fail-open: Redis 异常时放行，避免幂等组件故障拖垮主链路

约定:
- TTL 默认 300s (5 分钟)，业务无需在这个窗口内同一 key 多次重放
- in-flight 锁 TTL 30s，覆盖典型接口执行时长

B-11b 改造: Redis 客户端经 redis_factory 统一创建，支持 standalone / cluster 双模式。
主 key 与 inflight 锁 key 之间无 multi-key 操作，天然 cluster 安全。
"""
import json
from typing import Optional, Dict, Any

import redis.asyncio as redis

from backend.core.config import settings
from backend.core.logger import logger
from backend.services.redis_factory import create_redis_client, RedisLike


class IdempotencyStore:
    """
    幂等响应缓存 + in-flight 锁。

    使用方法:
        store = IdempotencyStore()
        cached = await store.get(key)
        if cached:
            return replay(cached)

        if not await store.try_lock(key):
            return 409  # 有正在处理的同 key 请求

        try:
            response = await do_work()
            if 200 <= response.status_code < 300:
                await store.set(key, snapshot(response))
            return response
        finally:
            await store.unlock(key)
    """

    INFLIGHT_SUFFIX = ":inflight"

    def __init__(self):
        self._redis: Optional[RedisLike] = None

    async def _client(self) -> RedisLike:
        if self._redis is None:
            self._redis = create_redis_client()
        return self._redis

    async def get(self, key: str) -> Optional[Dict[str, Any]]:
        """获取已缓存的响应快照"""
        try:
            client = await self._client()
            val = await client.get(key)
            if val:
                return json.loads(val)
            return None
        except Exception as e:
            logger.warning(f"幂等缓存读取失败，fail-open: {e}")
            return None

    async def set(
        self, key: str, response_snapshot: Dict[str, Any], ttl: int
    ) -> bool:
        """写入响应快照"""
        try:
            client = await self._client()
            await client.set(key, json.dumps(response_snapshot), ex=ttl)
            return True
        except Exception as e:
            logger.warning(f"幂等缓存写入失败: {e}")
            return False

    async def try_lock(self, key: str, ttl: int) -> bool:
        """
        尝试获取 in-flight 锁。

        :return: True 锁到；False 已有同 key 请求在处理
        """
        try:
            client = await self._client()
            lock_key = key + self.INFLIGHT_SUFFIX
            # NX + EX 原子设置
            result = await client.set(lock_key, "1", nx=True, ex=ttl)
            return bool(result)
        except Exception as e:
            logger.warning(f"幂等锁获取失败，fail-open 放行: {e}")
            return True  # Redis 异常时放行，避免死锁

    async def unlock(self, key: str):
        """释放 in-flight 锁"""
        try:
            client = await self._client()
            await client.delete(key + self.INFLIGHT_SUFFIX)
        except Exception as e:
            logger.warning(f"幂等锁释放失败 (TTL 会自动过期): {e}")

    async def close(self):
        if self._redis:
            await self._redis.close()
            self._redis = None


# 全局单例
idempotency_store = IdempotencyStore()
