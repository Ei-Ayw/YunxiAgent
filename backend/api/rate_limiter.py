"""
模块: rate_limiter

功能描述: 基于 Redis 滑动窗口的限流器 (B-8)。

算法: Sorted Set + Lua 脚本
- 每个限流 key 对应一个 ZSET，成员为请求时间戳
- Lua 脚本在单次 RTT 内完成 "清理过期 + 计数 + 写入 + 续期" 四步原子操作
- 相比固定窗口，无边界突刺问题

降级策略 (P0-4 Fail-closed):
- Redis 不可用时 -> 抛 RateLimiterUnavailable,中间件返回 503。
- 不再回退到本地内存(因为单机内存限流在多副本下形同虚设,会被攻击者逐副本打爆)。
- 计数器 metrics["rate_limiter_fail_closed"] 用于监控告警。

B-11b 改造: Redis 客户端经 redis_factory 统一创建，支持 standalone / cluster 双模式。
Cluster 模式下 script_load 会由客户端自动广播到所有 master 节点。
"""
import time
from typing import Optional, Tuple, Dict

import redis.asyncio as redis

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


class RateLimiterUnavailable(Exception):
    """P0-4: 限流器在 Redis 不可用时抛出,中间件应返回 503。"""


class RateLimiter:
    """
    Redis 滑动窗口限流器 (P0-4 改造: fail-closed)。
    """

    def __init__(self):
        self._redis: Optional[RedisLike] = None
        self._script_sha: Optional[str] = None
        # P0-4: 监控指标(fail-closed 计数)
        self.metrics: Dict[str, int] = {
            "rate_limiter_fail_closed": 0,
            "rate_limiter_allowed": 0,
            "rate_limiter_rejected": 0,
        }

    async def _client(self) -> RedisLike:
        if self._redis is None:
            self._redis = create_redis_client()
        return self._redis

    async def _ensure_script(self, client: RedisLike) -> str:
        """首次调用时加载 Lua 脚本，缓存 SHA 以复用"""
        if self._script_sha is None:
            self._script_sha = await client.script_load(_SLIDING_WINDOW_LUA)
        return self._script_sha

    async def check(
        self, identifier: str, limit: int, window_sec: int
    ) -> Tuple[bool, int]:
        """
        检查指定标识是否允许通过限流。

        P0-4 改造:Redis 不可用或未知异常时 -> 抛 RateLimiterUnavailable(fail-closed),
        不再返回 True(fail-open)。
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
            if allowed:
                self.metrics["rate_limiter_allowed"] += 1
            else:
                self.metrics["rate_limiter_rejected"] += 1
            return allowed, remaining

        except (redis.ConnectionError, redis.TimeoutError, OSError) as e:
            # P0-4: Redis 故障 -> fail-closed,不再回退到内存
            self.metrics["rate_limiter_fail_closed"] += 1
            logger.error(
                f"[P0-4] 限流器 Redis 不可用,fail-closed: {e}",
                exc_info=True,
            )
            raise RateLimiterUnavailable(f"rate limiter backend unavailable: {e}") from e
        except Exception as e:
            # P0-4: 未知异常同样 fail-closed,记录到 metrics
            self.metrics["rate_limiter_fail_closed"] += 1
            logger.error(
                f"[P0-4] 限流器未知异常,fail-closed: {e}",
                exc_info=True,
            )
            raise RateLimiterUnavailable(f"rate limiter error: {e}") from e

    async def close(self):
        if self._redis:
            await self._redis.close()
            self._redis = None
            self._script_sha = None


# 全局单例
rate_limiter = RateLimiter()
