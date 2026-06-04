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
from collections import deque
from typing import Optional, Tuple, Dict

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
    Redis 滑动窗口限流器 + 内存回退机制。
    
    设计理念 (B-8, B-11):
    1. 默认使用 Redis (Lua 脚本) 实现全局精准限流。
    2. 如果 Redis 故障，自动回退到本地内存限流 (Fail-over to Local)。
    """

    def __init__(self):
        self._redis: Optional[RedisLike] = None
        self._script_sha: Optional[str] = None
        # 本地回退存储：{identifier: deque([timestamp1, timestamp2, ...])}
        self._local_storage: Dict[str, deque] = {}

    async def _client(self) -> RedisLike:
        if self._redis is None:
            self._redis = create_redis_client()
        return self._redis

    async def _ensure_script(self, client: RedisLike) -> str:
        """首次调用时加载 Lua 脚本，缓存 SHA 以复用"""
        if self._script_sha is None:
            self._script_sha = await client.script_load(_SLIDING_WINDOW_LUA)
        return self._script_sha

    async def _check_local(self, identifier: str, limit: int, window_sec: int) -> Tuple[bool, int]:
        """
        内存回退限流逻辑：使用 collections.deque 实现滑动窗口。
        注意：此模式下多台服务器之间的限流不共享。
        """
        now = time.time()
        if identifier not in self._local_storage:
            self._local_storage[identifier] = deque()
        
        window = self._local_storage[identifier]
        
        # 1. 清理窗口外的时间戳
        while window and now - window[0] > window_sec:
            window.popleft()
        
        # 2. 检查是否超限
        if len(window) < limit:
            window.append(now)
            return True, limit - len(window)
        else:
            return False, 0

    async def check(
        self, identifier: str, limit: int, window_sec: int
    ) -> Tuple[bool, int]:
        """
        检查指定标识是否允许通过限流。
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

        except (redis.ConnectionError, redis.TimeoutError) as e:
            logger.warning(f"限流器 Redis 不可用，切换至内存回退模式: {e}")
            # Redis 挂了，切换到本地内存限流
            return await self._check_local(identifier, limit, window_sec)
        except Exception as e:
            logger.error(f"限流器未知异常，fail-open: {e}", exc_info=True)
            return True, -1

    async def close(self):
        if self._redis:
            await self._redis.close()
            self._redis = None
            self._script_sha = None
        self._local_storage.clear()


# 全局单例
rate_limiter = RateLimiter()
