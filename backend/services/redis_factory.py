"""
模块: redis_factory

功能描述: Redis 客户端统一工厂 (B-11b)。

根据 REDIS_MODE 环境变量选择:
- standalone: redis.asyncio.Redis.from_url(REDIS_URL)
- cluster:    redis.asyncio.cluster.RedisCluster.from_url(任一 node)

两种客户端都支持 get/set/delete/pipeline/script_load/evalsha 等常用 API，
业务层面向统一接口编程，切换模式只需改配置无需改代码。

Cluster 注意事项:
- multi-key 操作需保证 key 在同 slot，使用 hash tag {key_tag} 强制路由
- pipeline 自动按 slot 分组转发；transaction 需显式指定同 key
- script_load / evalsha 由客户端自动广播到所有 master 节点，业务无感
"""
from typing import Union

import redis.asyncio as redis
from redis.asyncio.cluster import RedisCluster

from backend.core.config import settings
from backend.core.logger import logger

RedisLike = Union[redis.Redis, RedisCluster]


def create_redis_client() -> RedisLike:
    """
    创建异步 Redis 客户端。

    返回的对象在两种模式下都实现相同的常用方法签名，
    业务代码无需区分具体类型。
    """
    mode = settings.REDIS_MODE.lower()

    if mode == "cluster":
        nodes_csv = settings.REDIS_CLUSTER_NODES
        first_node = nodes_csv.split(",")[0].strip()
        if not first_node.startswith("redis://"):
            first_node = f"redis://{first_node}"
        logger.info(f"Redis 工厂: 创建 Cluster 客户端 (seed={first_node})")
        return RedisCluster.from_url(first_node, decode_responses=True)

    logger.info(f"Redis 工厂: 创建 standalone 客户端 (url={settings.REDIS_URL})")
    return redis.from_url(settings.REDIS_URL, decode_responses=True)
