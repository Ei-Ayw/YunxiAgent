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
    幂等响应缓存 + 并发锁。
    它像是一个“存根记录仪”，记录下每个请求的处理结果。
    """

    # 正在处理中的标记后缀
    INFLIGHT_SUFFIX = ":inflight"

    def __init__(self):
        self._redis: Optional[RedisLike] = None

    async def _client(self) -> RedisLike:
        """获取或创建 Redis 客户端连接"""
        if self._redis is None:
            self._redis = create_redis_client()
        return self._redis

    async def get(self, key: str) -> Optional[Dict[str, Any]]:
        """获取已缓存的响应快照（看看这个请求以前是不是处理过）"""
        try:
            client = await self._client()
            val = await client.get(key)
            if val:
                return json.loads(val)  # 把 JSON 字符串转回字典
            return None
        except Exception as e:
            # 这里的 fail-open 很关键：如果 Redis 挂了，我们宁愿让请求重复跑，也不能让系统崩溃
            logger.warning(f"幂等缓存读取失败，fail-open: {e}")
            return None

    async def set(
        self, key: str, response_snapshot: Dict[str, Any], ttl: int
    ) -> bool:
        """写入响应快照（把成功的处理结果存起来）"""
        try:
            client = await self._client()
            # 将字典转为 JSON 字符串存入 Redis，并设置过期时间（ttl）
            await client.set(key, json.dumps(response_snapshot), ex=ttl)
            return True
        except Exception as e:
            logger.warning(f"幂等缓存写入失败: {e}")
            return False

    async def try_lock(self, key: str, ttl: int) -> bool:
        """
        尝试获取“处理中”锁（防止两个一样的请求同时在跑）。
        
        :return: True 代表锁到了，你可以继续处理；False 代表已经有同 key 请求在处理了
        """
        try:
            client = await self._client()
            lock_key = key + self.INFLIGHT_SUFFIX
            # 使用 Redis 的 SET NX EX 命令：
            # nx=True: 只有 key 不存在时才设置成功（保证唯一性）
            # ex=ttl: 自动过期时间（防止程序崩了导致死锁）
            result = await client.set(lock_key, "1", nx=True, ex=ttl)
            return bool(result)
        except Exception as e:
            # Redis 异常时放行，确保业务不中断
            logger.warning(f"幂等锁获取失败，fail-open 放行: {e}")
            return True 

    async def unlock(self, key: str):
        """释放“处理中”锁（任务跑完了，不管成功失败都要释放）"""
        try:
            client = await self._client()
            await client.delete(key + self.INFLIGHT_SUFFIX)
        except Exception as e:
            logger.warning(f"幂等锁释放失败 (TTL 会自动过期): {e}")

    async def close(self):
        """关闭 Redis 连接"""
        if self._redis:
            await self._redis.close()
            self._redis = None


# 全局单例
idempotency_store = IdempotencyStore()
