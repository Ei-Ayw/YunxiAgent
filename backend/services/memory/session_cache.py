"""
模块: session_cache

功能描述: 基于 Redis 的活跃会话缓存。
实现 Stage B-2: 读写分离，热数据存放在 Redis 以获得微秒级响应。

数据结构 (B-11b 加 hash tag + user 维度):
- user:{user_id}:session:{session_id}:meta -> Hash (存储标题等)
- user:{user_id}:session:{session_id}:msgs -> List (存储序列化后的 JSON 消息)
- active_session:{session_id} -> String (分布式锁 owner_id, P0-2)

hash tag {user_id:session_id} 保证同一用户的同一会话的 meta/msgs 落在同一 Redis slot，
使 clear_session 的 multi-key DELETE 在 Cluster 模式下不触发 CROSSSLOT 错误。

user 维度把不同用户的同名 session_id 隔离,防止越权命中。
"""
import json
from typing import List, Dict, Any, Optional

from backend.core.config import settings
from backend.core.logger import logger
from backend.services.redis_factory import create_redis_client, RedisLike

class SessionCache:
    """
    活跃会话缓存管理器。
    """
    def __init__(self):
        self._redis: Optional[RedisLike] = None
        self.ttl = settings.SESSION_CACHE_TTL

    async def get_client(self) -> Optional[RedisLike]:
        """获取或初始化 Redis 客户端 (支持 standalone / cluster 双模式)

        P0-7: 失败时返回 None(由调用方降级到 PG),不再 raise,
        避免上层 get_messages 整体不可用。
        """
        if self._redis is None:
            try:
                self._redis = create_redis_client()
                await self._redis.ping()
                logger.info(f"Redis 会话缓存连接成功 (mode={settings.REDIS_MODE})")
            except Exception as e:
                logger.warning(f"Redis 连接失败,降级走 PG: {e}")
                self._redis = None
                return None
        return self._redis

    @staticmethod
    def _normalize_user_id(user_id: Optional[str]) -> str:
        """
        防止 user_id 为空/None 时破坏 hash tag 与 cache key 结构。
        """
        if not user_id:
            # 用 _ 占位:仍然走同 hash tag,便于排查
            return "_"
        # hash tag 内不允许有空格/特殊字符(Redis Cluster 限制),做一次安全替换
        return str(user_id).replace(" ", "_").replace("}", "_").replace("{", "_")

    def _get_msg_key(self, session_id: str, user_id: Optional[str] = None) -> str:
        """
        Redis Hash Tag 技术。通过在 Key 中给 user_id:session_id 加上大括号，
        确保了同一个用户的同一个会话的消息列表和元数据能够落在 Redis 集群的
        同一个 Slot（槽位） 中。这样在进行批量删除或管道事务操作时，就能
        完美避免 CROSSSLOT 错误，保证了系统在集群环境下的高可用性和一致性。
        """
        uid = self._normalize_user_id(user_id)
        # hash tag 让 msgs 与 meta 落在同 slot，避免 cluster CROSSSLOT
        return f"user:{{{uid}:{session_id}}}:msgs"

    def _get_meta_key(self, session_id: str, user_id: Optional[str] = None) -> str:
        uid = self._normalize_user_id(user_id)
        return f"user:{{{uid}:{session_id}}}:meta"

    async def get_messages(
        self, session_id: str, user_id: Optional[str] = None
    ) -> Optional[List[Dict[str, Any]]]:
        """
        [异步] 从 Redis 获取缓存的消息。
        如果 key 不存在，返回 None，触发回源 PG/SQLite。

        P0-7: Redis 不可用时返回 None(由 memory_manager 降级查 PG)。
        """
        try:
            client = await self.get_client()
        except Exception as e:
            logger.warning(f"session_cache.get_messages: Redis 不可用, fallback to PG: {e}")
            return None
        if client is None:
            logger.warning("session_cache.get_messages: Redis 不可用, fallback to PG")
            return None
        key = self._get_msg_key(session_id, user_id)

        try:
            # 检查是否存在
            if not await client.exists(key):
                return None

            # 获取所有消息并解析
            raw_msgs = await client.lrange(key, 0, -1)
            # 刷新过期时间
            await client.expire(key, self.ttl)

            return [json.loads(m) for m in raw_msgs]
        except Exception as e:
            logger.warning(f"session_cache.get_messages: 读 Redis 失败, fallback to PG: {e}")
            return None

    async def set_messages(
        self,
        session_id: str,
        messages: List[Dict[str, Any]],
        user_id: Optional[str] = None,
    ):
        """
        [异步] 覆盖写入整个会话的缓存。

        P0-7: Redis 不可用时直接 no-op,不影响主流程。
        """
        try:
            client = await self.get_client()
        except Exception as e:
            logger.warning(f"session_cache.set_messages: Redis 不可用, 跳过写入: {e}")
            return
        if client is None:
            logger.warning("session_cache.set_messages: Redis 不可用, 跳过写入")
            return
        key = self._get_msg_key(session_id, user_id)

        try:
            # Pipeline（管道）。原本要分 3 次发给 Redis 的指令，现在打包成 1 个包发过去
            # 管道操作确保原子性
            async with client.pipeline(transaction=True) as pipe:
                await pipe.delete(key)
                if messages:
                    serialized = [json.dumps(m) for m in messages]
                    await pipe.rpush(key, *serialized)
                    # 如果一个会话 1 小时没人理，Redis 就会自动把它踢出去。
                    # 下次再聊时，系统会重新从数据库里加载。
                    await pipe.expire(key, self.ttl)
                await pipe.execute()
        except Exception as e:
            logger.warning(f"session_cache.set_messages: 写 Redis 失败(已吞): {e}")

    async def add_message(
        self,
        session_id: str,
        message: Dict[str, Any],
        user_id: Optional[str] = None,
    ):
        """
        [异步] 向缓存中追加单条消息。
        """
        client = await self.get_client()
        key = self._get_msg_key(session_id, user_id)

        # 只有在缓存存在时才追加，否则应由 get_messages 触发加载
        if await client.exists(key):
            await client.rpush(key, json.dumps(message))
            await client.expire(key, self.ttl)

    async def clear_session(
        self, session_id: str, user_id: Optional[str] = None
    ):
        """清理缓存"""
        client = await self.get_client()
        await client.delete(
            self._get_msg_key(session_id, user_id),
            self._get_meta_key(session_id, user_id),
        )

    # =========================================================
    # P0-2 分布式锁:同 session 并发互斥(进程间共享)
    # =========================================================
    @staticmethod
    def _get_lock_key(session_id: str) -> str:
        # 故意不用 hash tag:这个 key 是按 session 全局唯一,不需要同 slot
        return f"active_session:{session_id}"

    async def acquire_session_lock(
        self,
        session_id: str,
        owner_id: str,
        ttl: Optional[int] = None,
    ) -> bool:
        """
        [异步] SETNX 获取 session 锁。
        - 成功 -> True (当前进程可独占)
        - 失败 -> False (说明另一个 owner 正在处理)
        - TTL 默认 ACTIVE_SESSION_LOCK_TTL_SEC, 防止进程崩溃后死锁
        """
        try:
            client = await self.get_client()
            key = self._get_lock_key(session_id)
            ex = int(ttl) if ttl else int(settings.ACTIVE_SESSION_LOCK_TTL_SEC)
            # Redis SETNX 等价 set(key, val, nx=True, ex=ex)
            ok = await client.set(key, owner_id, nx=True, ex=ex)
            return bool(ok)
        except Exception as e:
            # Redis 故障时降级为允许通过(不阻塞正常请求)
            logger.warning(f"acquire_session_lock Redis 失败,降级放行: {e}")
            return True

    async def release_session_lock(
        self,
        session_id: str,
        owner_id: str,
    ) -> bool:
        """
        [异步] 释放 session 锁。Lua 脚本保证只释放自己的锁(防误删)。
        """
        try:
            client = await self.get_client()
            key = self._get_lock_key(session_id)
            # compare-and-delete:仅当 value == owner_id 时删除
            lua = """
            if redis.call('get', KEYS[1]) == ARGV[1] then
                return redis.call('del', KEYS[1])
            else
                return 0
            end
            """
            res = await client.eval(lua, 1, key, owner_id)
            return int(res or 0) == 1
        except Exception as e:
            logger.warning(f"release_session_lock Redis 失败(已吞): {e}")
            return False

    async def close(self):
        if self._redis:
            await self._redis.close()
            self._redis = None

# 全局单例
session_cache = SessionCache()
