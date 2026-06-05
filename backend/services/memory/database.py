"""
模块: database

功能描述: 异步数据库管理。
Stage B 演进: 从 SQLite 迁移至 PostgreSQL (B-4)。
采用 SQLAlchemy (Async) + asyncpg 驱动，提供连接池与 ORM 支持。

为什么不用简单的 SQLite，而要用PostgreSQL
高并发支持：如果同时有 100 个人在和 Agent 聊天，SQLite 可能会因为“文件被锁住”而报错，但 PostgreSQL 可以轻松处理成千上万的并发连接。
异步性能 (asyncpg)：你看代码里用了 create_async_engine。这意味着当数据库在存东西时，我们的 Python 代码可以去干别的事（比如调 AI 接口），而不需要死等数据库写完。
数据安全性：它支持复杂的事务（Transaction），保证数据要么全存进去，要么全不存，不会出现半截子数据。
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
        # pool_pre_ping=False: 避免每次 checkout 多一次 round-trip
        # pool_recycle=1800:   每半小时回收连接，防止 PG wal_sender_timeout 踢连接
        self.engine = create_async_engine(
            self.db_url,
            # 连接池
            # 【核心调优参数】
            # 1. pool_size: 连接池常驻连接数。
            # 就像银行柜台，平时开 20 个窗口。即使没人办业务，这 20 个“专线”也连着，随取随用，省去了建立连接的 0.1s 耗时。
            pool_size=20,
            
            # 2. max_overflow: 允许临时增加的连接上限。
            # 当 20 个窗口都满了，由于业务爆发，允许临时再开 10 个窗口（总共 30 个）。
            # 任务处理完后，这额外的 10 个会自动关掉，只保留 20 个常驻。
            max_overflow=10,
            
            # 3. pool_pre_ping: 每次拿连接前是否先“喂”一声探测存活。
            # 这里设为 False 是为了极致性能。如果在网络极其不稳的环境建议设为 True，防止拿到死连接报错。
            pool_pre_ping=False,
            
            # 4. pool_recycle: 连接回收周期（秒）。
            # 设置为 1800s (30分钟)。防止连接长时间不用被 PostgreSQL 服务器主动踢掉导致报错。
            pool_recycle=1800,
            
            # 5. echo: 是否打印每一条执行的原始 SQL 到控制台。
            # 开发环境调优时可以开 True，生产环境必须为 False，否则日志量会爆炸。
            echo=False,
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
            )""",
            """CREATE TABLE IF NOT EXISTS session_summaries (
                session_id TEXT PRIMARY KEY,
                summary_text TEXT,
                topic TEXT,
                time_range TEXT,
                message_count INTEGER,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )""",
            """CREATE TABLE IF NOT EXISTS message_feedback (
                id SERIAL PRIMARY KEY,
                session_id TEXT NOT NULL,
                message_id INTEGER,
                trace_id TEXT,
                rating TEXT NOT NULL,
                comment TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )""",
            """CREATE INDEX IF NOT EXISTS idx_feedback_session ON message_feedback (session_id)""",
            """CREATE INDEX IF NOT EXISTS idx_feedback_trace ON message_feedback (trace_id)""",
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
