"""
模块: database

功能描述: 异步 SQLite 数据库管理。
采用 aiosqlite 实现异步访问，开启 WAL (Write-Ahead Logging) 模式以提升并发读写性能。
"""
import aiosqlite
import os
from typing import List, Dict, Any, Optional
from backend.core.config import settings
from backend.core.logger import logger

class Database:
    """
    异步数据库操作类。
    """
    def __init__(self, db_path: str = None):
        if not db_path:
            db_path = os.path.join(settings.DATA_DIR, "yunxi_agent.db")
        self.db_path = db_path
        self._conn: Optional[aiosqlite.Connection] = None

    async def get_connection(self) -> aiosqlite.Connection:
        """
        获取数据库连接，并进行基础配置（如 WAL）。
        """
        if self._conn is None:
            os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
            self._conn = await aiosqlite.connect(self.db_path)
            # 设置行工厂为 Row，方便通过列名访问
            self._conn.row_factory = aiosqlite.Row
            
            await self._conn.execute("PRAGMA journal_mode=WAL")
            await self._conn.execute("PRAGMA busy_timeout=5000")
            await self._conn.execute("PRAGMA foreign_keys=ON")
            
            logger.info(f"SQLite 异步数据库初始化完成 (WAL 模式): {self.db_path}")
        
        return self._conn

    async def execute(self, sql: str, params: tuple = ()) -> None:
        """执行写操作"""
        conn = await self.get_connection()
        await conn.execute(sql, params)
        await conn.commit()

    async def fetch_all(self, sql: str, params: tuple = ()) -> List[aiosqlite.Row]:
        """查询多行"""
        conn = await self.get_connection()
        async with conn.execute(sql, params) as cursor:
            return await cursor.fetchall()

    async def fetch_one(self, sql: str, params: tuple = ()) -> Optional[aiosqlite.Row]:
        """查询单行"""
        conn = await self.get_connection()
        async with conn.execute(sql, params) as cursor:
            return await cursor.fetchone()

    async def initialize_tables(self):
        """初始化核心数据表"""
        # 复用 execute 逻辑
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
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            )""",
            """CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT,
                tool_calls TEXT,
                tool_call_id TEXT,
                name TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (session_id) REFERENCES sessions (id) ON DELETE CASCADE
            )"""
        ]
        conn = await self.get_connection()
        for cmd in commands:
            await conn.execute(cmd)
        await conn.commit()
        logger.info("核心数据表初始化校验通过")

    async def close(self):
        """关闭连接"""
        if self._conn:
            await self._conn.close()
            self._conn = None
            logger.info("数据库连接已关闭")


# 全局单例
db = Database()
