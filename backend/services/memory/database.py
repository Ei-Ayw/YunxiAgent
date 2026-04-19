"""
模块: database

功能描述: 异步数据库管理。
Stage B 演进: 从 SQLite 迁移至 PostgreSQL (B-4)。
采用 SQLAlchemy (Async) + asyncpg 驱动，提供连接池与 ORM 支持。
"""
from typing import List, Dict, Any, Optional
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy import text, MetaData, Table, Column, String, Integer, TIMESTAMP, ForeignKey
from sqlalchemy.schema import CreateTable

from backend.core.config import settings
from backend.core.logger import logger

class Database:
    """
    异步数据库操作类 (PostgreSQL 适配)。
    """
    def __init__(self, db_url: str = None):
        self.db_url = db_url or settings.DATABASE_URL
        # 创建异步引擎，内置连接池
        self.engine = create_async_engine(
            self.db_url,
            pool_size=10,
            max_overflow=20,
            pool_pre_ping=True,
            echo=False
        )
        self.session_factory = async_sessionmaker(
            self.engine, expire_on_commit=False, class_=AsyncSession
        )
        logger.info(f"PostgreSQL 异步引擎已就绪: {self.db_url.split('@')[-1]}")

    async def execute(self, sql: str, params: dict = {}) -> None:
        """执行写操作"""
        async with self.session_factory() as session:
            async with session.begin():
                await session.execute(text(sql), params)
            await session.commit()

    async def fetch_all(self, sql: str, params: dict = {}) -> List[Dict[str, Any]]:
        """查询多行"""
        async with self.session_factory() as session:
            result = await session.execute(text(sql), params)
            return [dict(row) for row in result.mappings()]

    async def fetch_one(self, sql: str, params: dict = {}) -> Optional[Dict[str, Any]]:
        """查询单行"""
        async with self.session_factory() as session:
            result = await session.execute(text(sql), params)
            row = result.mappings().first()
            return dict(row) if row else None

    async def initialize_tables(self):
        """初始化数据表 (PostgreSQL 语法)"""
        # 注意：这里使用原生 SQL 确保兼容性，或者使用 SQLAlchemy 定义的 metadata
        commands = [
            """CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                avatar_path TEXT,
                preferred_model TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )""",
            """CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT fk_user FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            )""",
            """CREATE TABLE IF NOT EXISTS messages (
                id SERIAL PRIMARY KEY,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT,
                tool_calls TEXT,
                tool_call_id TEXT,
                name TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT fk_session FOREIGN KEY (session_id) REFERENCES sessions (id) ON DELETE CASCADE
            )"""
        ]
        
        async with self.engine.begin() as conn:
            for cmd in commands:
                await conn.execute(text(cmd))
        logger.info("PostgreSQL 数据表结构初始化校验通过")

    async def close(self):
        """关闭引擎"""
        await self.engine.dispose()
        logger.info("数据库连接池已销毁")


# 全局单例
db = Database()
