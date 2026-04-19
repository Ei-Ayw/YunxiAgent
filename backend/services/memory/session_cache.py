"""
模块: session_cache

功能描述: 基于 Redis 的活跃会话缓存。
实现 Stage B-2: 读写分离，热数据存放在 Redis 以获得微秒级响应。

数据结构 (B-11b 加 hash tag):
- session:{session_id}:meta -> Hash (存储标题、用户ID等)
- session:{session_id}:msgs -> List (存储序列化后的 JSON 消息)

hash tag {session_id} 保证同一会话的 meta/msgs 落在同一 Redis slot，
使 clear_session 的 multi-key DELETE 在 Cluster 模式下不触发 CROSSSLOT 错误。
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

    async def get_client(self) -> RedisLike:
        """获取或初始化 Redis 客户端 (支持 standalone / cluster 双模式)"""
        if self._redis is None:
            self._redis = create_redis_client()
            try:
                await self._redis.ping()
                logger.info(f"Redis 会话缓存连接成功 (mode={settings.REDIS_MODE})")
            except Exception as e:
                logger.error(f"Redis 连接失败: {e}")
                raise e
        return self._redis

    def _get_msg_key(self, session_id: str) -> str:
        # hash tag 让 msgs 与 meta 落在同 slot，避免 cluster CROSSSLOT
        return f"session:{{{session_id}}}:msgs"

    def _get_meta_key(self, session_id: str) -> str:
        return f"session:{{{session_id}}}:meta"

    async def get_messages(self, session_id: str) -> Optional[List[Dict[str, Any]]]:
        """
        [异步] 从 Redis 获取缓存的消息。
        如果 key 不存在，返回 None，触发回源 PG/SQLite。
        """
        client = await self.get_client()
        key = self._get_msg_key(session_id)
        
        # 检查是否存在
        if not await client.exists(key):
            return None
        
        # 获取所有消息并解析
        raw_msgs = await client.lrange(key, 0, -1)
        # 刷新过期时间
        await client.expire(key, self.ttl)
        
        return [json.loads(m) for m in raw_msgs]

    async def set_messages(self, session_id: str, messages: List[Dict[str, Any]]):
        """
        [异步] 覆盖写入整个会话的缓存。
        """
        client = await self.get_client()
        key = self._get_msg_key(session_id)
        
        # 管道操作确保原子性
        async with client.pipeline(transaction=True) as pipe:
            await pipe.delete(key)
            if messages:
                serialized = [json.dumps(m) for m in messages]
                await pipe.rpush(key, *serialized)
                await pipe.expire(key, self.ttl)
            await pipe.execute()

    async def add_message(self, session_id: str, message: Dict[str, Any]):
        """
        [异步] 向缓存中追加单条消息。
        """
        client = await self.get_client()
        key = self._get_msg_key(session_id)
        
        # 只有在缓存存在时才追加，否则应由 get_messages 触发加载
        if await client.exists(key):
            await client.rpush(key, json.dumps(message))
            await client.expire(key, self.ttl)

    async def clear_session(self, session_id: str):
        """清理缓存"""
        client = await self.get_client()
        await client.delete(self._get_msg_key(session_id), self._get_meta_key(session_id))

    async def close(self):
        if self._redis:
            await self._redis.close()
            self._redis = None

# 全局单例
session_cache = SessionCache()
