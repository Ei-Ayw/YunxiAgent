"""
模块: rate_limiter

功能描述: 基于 Redis 滑动窗口的限流器 (B-8)。

算法: Sorted Set + Lua 脚本
- 每个限流 key 对应一个 ZSET，成员为请求时间戳
- Lua 脚本在单次 RTT 内完成 "清理过期 + 计数 + 写入 + 续期" 四步原子操作
- 相比固定窗口，无边界突刺问题

降级策略 (Fail-open):
- Redis 不可用时放行请求 + 打 warning 日志
- 保证限流组件故障不拖垮主链路

B-11b 改造: Redis 客户端经 redis_factory 统一创建，支持 standalone / cluster 双模式。
Cluster 模式下 script_load 会由客户端自动广播到所有 master 节点。
"""
import time
from typing import Optional, Tuple

import redis.asyncio as redis

from backend.core.config import settings
from backend.core.logger import logger
from backend.services.redis_factory import create_redis_client, RedisLike


# 滑动窗口 Lua 脚本
# KEYS[1] = 限流 key
# ARGV[1] = now (毫秒)
# ARGV[2] = window (毫秒)
# ARGV[3] = limit
# ARGV[4] = req_id (保证 ZSET 成员唯一)
# 返回: {allowed (1/0), remaining}
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local req_id = ARGV[4]

redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count < limit then
    redis.call('ZADD', key, now, req_id)
    redis.call('PEXPIRE', key, window)
    return {1, limit - count - 1}
else
    return {0, 0}
end
"""


class RateLimiter:
    """
    Redis 滑动窗口限流器。

    使用方法:
        allowed, remaining = await rate_limiter.check("uid:123", limit=60, window_sec=60)
        if not allowed:
            return 429 response
    """

    def __init__(self):
        self._redis: Optional[RedisLike] = None
        self._script_sha: Optional[str] = None

    async def _client(self) -> RedisLike:
        if self._redis is None:
            self._redis = create_redis_client()
        return self._redis

    async def _ensure_script(self, client: RedisLike) -> str:
        """首次调用时加载 Lua 脚本，缓存 SHA 以复用 (cluster 模式下会自动广播到所有 master)"""
        if self._script_sha is None:
            self._script_sha = await client.script_load(_SLIDING_WINDOW_LUA)
        return self._script_sha

    async def check(
        self, identifier: str, limit: int, window_sec: int
    ) -> Tuple[bool, int]:
        """
        检查指定标识是否允许通过限流。

        :param identifier: 限流维度标识，如 "uid:123" 或 "ip:1.2.3.4"
        :param limit: 窗口内最大请求数
        :param window_sec: 窗口秒数
        :return: (allowed, remaining)；Redis 异常时返回 (True, -1) 执行 fail-open
        """
        try:
            client = await self._client()
            sha = await self._ensure_script(client)

            now_ms = int(time.time() * 1000)
            window_ms = window_sec * 1000
            req_id = f"{now_ms}-{identifier}"
            key = f"ratelimit:{identifier}"

            result = await client.evalsha(
                sha, 1, key,
                str(now_ms), str(window_ms), str(limit), req_id,
            )
            allowed = bool(int(result[0]))
            remaining = int(result[1])
            return allowed, remaining

        except redis.ConnectionError as e:
            logger.warning(f"限流器 Redis 不可用，fail-open: {e}")
            return True, -1
        except Exception as e:
            logger.error(f"限流器异常，fail-open: {e}", exc_info=True)
            return True, -1

    async def close(self):
        if self._redis:
            await self._redis.close()
            self._redis = None
            self._script_sha = None


# 全局单例
rate_limiter = RateLimiter()
