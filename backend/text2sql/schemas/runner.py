"""
P6 runner: 在 main.py lifespan 中调用 ensure_business_tables()
注意: db.execute 不支持事务(单条 DDL 走一次连接,IF NOT EXISTS 允许重复跑)
"""
from __future__ import annotations
import logging
from typing import List

from backend.services.memory.database import db
from .business_tables import (
    EXTENSION_STATEMENTS,
    PRODUCT_DDL,
    PRODUCT_PHONE_FEATURE_DDL,
    PRODUCT_ATTRIBUTE_VALUE_DDL,
    ORDERS_DDL,
    ORDER_ITEM_DDL,
    INVENTORY_DDL,
    PRODUCT_SALES_DAILY_DDL,
    KG_NODE_DDL,
    KG_EDGE_DDL,
    BUSINESS_METRIC_DDL,
    ENTITY_ALIAS_DDL,
    SQL_TEMPLATE_DDL,
    VERIFIED_QUERY_DDL,
    QUERY_LOG_DDL,
    DATA_SOURCE_REGISTRY_DDL,
    INDEX_STATEMENTS,
    BUSINESS_TABLES,
)

logger = logging.getLogger("yunxi.p6")

# fmt_track 内联 (原 backend.core.obs)
def fmt_track(track: str, msg: str) -> str:
    return f"[P6-SCHEMAS] {msg}"


ALL_DDL: List[str] = [
    *EXTENSION_STATEMENTS,
    PRODUCT_DDL,
    PRODUCT_PHONE_FEATURE_DDL,
    PRODUCT_ATTRIBUTE_VALUE_DDL,
    ORDERS_DDL,
    ORDER_ITEM_DDL,
    INVENTORY_DDL,
    PRODUCT_SALES_DAILY_DDL,
    KG_NODE_DDL,
    KG_EDGE_DDL,
    BUSINESS_METRIC_DDL,
    ENTITY_ALIAS_DDL,
    SQL_TEMPLATE_DDL,
    VERIFIED_QUERY_DDL,
    QUERY_LOG_DDL,
    DATA_SOURCE_REGISTRY_DDL,
]


async def ensure_extensions() -> None:
    """单独跑扩展(pgvector 失败不致命,只 warn)"""
    for stmt in EXTENSION_STATEMENTS:
        try:
            await db.execute(stmt)
        except Exception as e:
            logger.warning(fmt_track("P6", f"extension 失败(可能已装/无权限): {e}"))


async def ensure_business_tables() -> None:
    """业务表 + 索引全量初始化,幂等(IF NOT EXISTS)"""
    await ensure_extensions()
    for stmt in ALL_DDL:
        await db.execute(stmt)
    for stmt in INDEX_STATEMENTS:
        await db.execute(stmt)
    logger.info(fmt_track("P6", f"业务表 {len(BUSINESS_TABLES)} 张 + 索引 {len(INDEX_STATEMENTS)} 条 已就绪"))


async def business_tables_exist() -> bool:
    """检查业务表是否已建(用于生成器跳过重建)"""
    rows = await db.fetch_all(
        "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename = ANY(:names)",
        {"names": BUSINESS_TABLES},
    )
    return len(rows) == len(BUSINESS_TABLES)
