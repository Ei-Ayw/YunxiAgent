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
        # P0-6: 显式 asyncpg pool 参数,等价于 asyncpg.create_pool 的语义。
        # SQLAlchemy 底层走 asyncpg 驱动,通过 connect_args 注入:
        #   - timeout (10s):        建立连接超时
        #   - command_timeout (30s): 单条 SQL 超时,防止坏查询拖死 pool
        # pool_recycle 模拟 max_inactive_connection_lifetime
        self.engine = create_async_engine(
            self.db_url,
            # 连接池
            # 【核心调优参数】
            # 1. pool_size: 连接池常驻连接数 (P0-6: 由 settings.POSTGRES_POOL_SIZE 控制)
            pool_size=int(getattr(settings, "POSTGRES_POOL_SIZE", 20)),

            # 2. max_overflow: 允许临时增加的连接上限。
            # 当 20 个窗口都满了，由于业务爆发，允许临时再开 10 个窗口（总共 30 个）。
            # 任务处理完后，这额外的 10 个会自动关掉，只保留 20 个常驻。
            max_overflow=10,

            # 3. pool_pre_ping: 每次拿连接前是否先"喂"一声探测存活。
            # 这里设为 False 是为了极致性能。如果在网络极其不稳的环境建议设为 True，防止拿到死连接报错。
            pool_pre_ping=False,

            # 4. pool_recycle: 连接回收周期（秒）= P0-6 max_inactive_connection_lifetime
            pool_recycle=300,

            # 5. echo: 是否打印每一条执行的原始 SQL 到控制台。
            # 开发环境调优时可以开 True，生产环境必须为 False，否则日志量会爆炸。
            echo=False,

            # P0-6: asyncpg 底层参数。SQLAlchemy 透传给 asyncpg.create_pool
            connect_args={
                "timeout": 10,           # 建立连接超时 10s
                "command_timeout": 30,   # 单条 SQL 超时 30s,防止坏查询拖死 pool
            },
        )
        self.session_factory = async_sessionmaker(
            self.engine, expire_on_commit=False, class_=AsyncSession
        )
        logger.info(
            f"PostgreSQL 异步引擎已就绪: {self.db_url.split('@')[-1]} "
            f"(pool_size={getattr(settings, 'POSTGRES_POOL_SIZE', 20)})"
        )

    async def execute(self, sql: str, params: dict = {}) -> None:
        """执行写操作。

        P0-6: 修复双重 commit。
        之前同时使用 ``async with session.begin():``(退出时自动 commit)
        和显式 ``await session.commit()``,会触发第二次 commit 报错或被吞
        但行为不一致。现统一只保留 ``async with session.begin():``。
        """
        async with self.session_factory() as session:
            async with session.begin():
                await session.execute(text(sql), params)

    async def execute_write(self, sql: str, params: dict = {}) -> List[Dict[str, Any]]:
        """执行写操作并返回结果(用于 INSERT ... RETURNING 等需要读回数据的写操作)。

        与 execute() 相同的事务保证(session.begin() + 自动 commit),
        但返回查询结果行,而非仅确认执行完成。
        与 fetch_all() 的区别: fetch_all() 不开事务,写操作不会提交。
        """
        async with self.session_factory() as session:
            async with session.begin():
                result = await session.execute(text(sql), params)
                if not result.returns_rows:
                    return []
                return [dict(row) for row in result.mappings()]

    async def fetch_all(self, sql: str, params: dict = {}) -> List[Dict[str, Any]]:
        """查询多行(只用于 SELECT,写操作请用 execute 或 execute_write)

        P0-9 性能优化:改用 engine.connect() 直连,绕开 session 的 connection 复用竞态
        (asyncpg connection 单线程,SQLAlchemy session_factory() 复用的 conn 会被并发
        coroutine 撞到 'another operation in progress')。
        """
        async with self.engine.connect() as conn:
            result = await conn.execute(text(sql), params)
            return [dict(row) for row in result.mappings()]

    async def fetch_one(self, sql: str, params: dict = {}) -> Optional[Dict[str, Any]]:
        """查询单行

        P0-9 性能优化:同 fetch_all,改用 engine.connect()。
        """
        async with self.engine.connect() as conn:
            result = await conn.execute(text(sql), params)
            row = result.mappings().first()
            return dict(row) if row else None

    async def initialize_tables(self):
        """初始化数据表 (PostgreSQL 语法)"""
        # 注意：这里使用原生 SQL 确保兼容性，或者使用 SQLAlchemy 定义的 metadata
        commands = [
            """CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                password_hash TEXT,
                display_name TEXT,
                avatar_path TEXT,
                preferred_model TEXT,
                api_key TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )""",
            # 兼容已存在的库:加 password_hash / display_name 列(IF NOT EXISTS,PG 9.6+)
            """ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash TEXT""",
            """ALTER TABLE users ADD COLUMN IF NOT EXISTS display_name TEXT""",
            # 兼容已存在的库:如果 api_key 列不存在则补上 (PG 9.6+ 支持 IF NOT EXISTS)
            """ALTER TABLE users ADD COLUMN IF NOT EXISTS api_key TEXT""",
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
                user_id TEXT NOT NULL,
                message_id TEXT,
                trace_id TEXT,
                rating TEXT NOT NULL,
                comment TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT uq_feedback_unique UNIQUE (session_id, message_id, user_id, rating)
            )""",
            """CREATE INDEX IF NOT EXISTS idx_feedback_session ON message_feedback (session_id)""",
            """CREATE INDEX IF NOT EXISTS idx_feedback_user ON message_feedback (user_id)""",
            """CREATE INDEX IF NOT EXISTS idx_feedback_trace ON message_feedback (trace_id) WHERE trace_id IS NOT NULL""",
            # P0-5: 复合索引,加速会话消息按时间倒序拉取 (get_messages ORDER BY id DESC)
            """CREATE INDEX IF NOT EXISTS idx_messages_session_id ON messages (session_id, id DESC)""",
            # P0-5: 加速 list_sessions (WHERE user_id=? ORDER BY updated_at DESC)
            """CREATE INDEX IF NOT EXISTS idx_sessions_user_updated ON sessions (user_id, updated_at DESC)""",
            # P4 Flywheel: 训练样本表(SFT/DPO/RLVR 共享),uq_flywheel_trace 保证幂等
            """CREATE TABLE IF NOT EXISTS flywheel_samples (
                id SERIAL PRIMARY KEY,
                task TEXT NOT NULL,
                nl TEXT NOT NULL,
                schema_json JSONB,
                sql TEXT,
                preferred_sql TEXT,
                rejected_sql TEXT,
                reward REAL,
                source TEXT,
                trace_id TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT uq_flywheel_trace UNIQUE (trace_id)
            )""",
            """CREATE INDEX IF NOT EXISTS idx_flywheel_task ON flywheel_samples (task)""",
            """CREATE INDEX IF NOT EXISTS idx_flywheel_created ON flywheel_samples (created_at DESC)""",
        ]
        
        async with self.engine.begin() as conn:
            for cmd in commands:
                await conn.execute(text(cmd))
        logger.info("PostgreSQL 数据表结构初始化校验通过")

    # -----------------------------------------------------------------------
    # Feedback 查询: 前端加载历史反馈合并到消息 rating
    # -----------------------------------------------------------------------
    async def get_session_feedback(self, session_id: str) -> List[Dict[str, Any]]:
        """查询指定会话的所有反馈记录(按最新优先)"""
        return await self.fetch_all(
            """
            SELECT id, session_id, user_id, message_id, trace_id, rating, comment, created_at
            FROM message_feedback
            WHERE session_id = :session_id
            ORDER BY created_at DESC
            """,
            {"session_id": session_id},
        )

    async def close(self):
        """关闭引擎"""
        await self.engine.dispose()
        logger.info("数据库连接池已销毁")

    # -----------------------------------------------------------------------
    # 安全/所有权相关:防止越权访问他人 session
    # -----------------------------------------------------------------------
    async def get_session_owner(self, session_id: str) -> Optional[str]:
        """
        [异步] 读取 session 的归属 user_id。
        找不到时返回 None,调用方需自行处理 404 / 鉴权失败。
        """
        row = await self.fetch_one(
            "SELECT user_id FROM sessions WHERE id = :sid",
            {"sid": session_id},
        )
        return row["user_id"] if row else None

    async def verify_session_owner(self, session_id: str, user_id: str) -> None:
        """
        [异步] 校验 session 是否归属于传入 user_id。
        - session 不存在 -> 抛 PermissionError (避免泄漏存在性)
        - 归属不匹配 -> 抛 PermissionError
        - 通过 -> 静默返回

        使用 SQLAlchemy text() 绑参,防止 SQL 注入。
        """
        owner = await self.get_session_owner(session_id)
        if owner is None:
            # 防止枚举:对不存在的 session 同样报权限错
            raise PermissionError(f"session 不存在或无权访问: {session_id[:8]}")
        if owner != user_id:
            logger.warning(
                f"owner 校验失败: session={session_id[:8]} 期望={user_id} 实际={owner}"
            )
            raise PermissionError(f"session 不存在或无权访问: {session_id[:8]}")

    async def get_messages_for_user(
        self, session_id: str, user_id: str
    ) -> List[Dict[str, Any]]:
        """
        [异步] 获取属于 user_id 的 session 下的所有消息。
        先做 owner 校验,再带 user_id 维度查询双重保险。
        """
        await self.verify_session_owner(session_id, user_id)
        return await self.fetch_all(
            """
            SELECT role, content, tool_calls, tool_call_id, name, created_at
            FROM messages
            WHERE session_id = :sid
              AND session_id IN (SELECT id FROM sessions WHERE user_id = :uid)
            ORDER BY id ASC
            """,
            {"sid": session_id, "uid": user_id},
        )

    async def clear_session_for_user(self, session_id: str, user_id: str) -> None:
        """
        [异步] 删除归属于 user_id 的 session 及其消息。
        先做 owner 校验,再带 user_id 维度 DELETE 双重保险。
        """
        await self.verify_session_owner(session_id, user_id)
        await self.execute(
            """
            DELETE FROM messages
            WHERE session_id = :sid
              AND session_id IN (SELECT id FROM sessions WHERE user_id = :uid)
            """,
            {"sid": session_id, "uid": user_id},
        )
        await self.execute(
            "DELETE FROM sessions WHERE id = :sid AND user_id = :uid",
            {"sid": session_id, "uid": user_id},
        )

    async def clear_all_sessions_for_user(self, user_id: str) -> int:
        """
        [异步] 删除归属于 user_id 的所有 session 及其消息。
        返回删除的 session 数量。
        """
        # 先取 session_id 列表,再批量 DELETE (用于清理 session_cache 与 JSON 备份)
        rows = await self.fetch_all(
            "SELECT id FROM sessions WHERE user_id = :uid",
            {"uid": user_id},
        )
        session_ids = [r["id"] for r in rows]
        if not session_ids:
            return 0
        # 一次 DELETE messages + 一次 DELETE sessions,而不是 N 次,保证原子性 + 性能
        await self.execute(
            "DELETE FROM messages WHERE session_id IN :sids",
            {"sids": tuple(session_ids)},
        )
        await self.execute(
            "DELETE FROM sessions WHERE user_id = :uid",
            {"uid": user_id},
        )
        return len(session_ids)

    async def add_message_for_user(
        self,
        session_id: str,
        user_id: str,
        role: str,
        content: Optional[str],
        tool_calls: Optional[str] = None,
    ) -> None:
        """
        [异步] 在已校验 owner 的前提下写入消息。
        若 session 不归属 user_id 则直接 raise PermissionError。
        """
        await self.verify_session_owner(session_id, user_id)
        await self.execute(
            """
            INSERT INTO messages (session_id, role, content, tool_calls)
            VALUES (:sid, :role, :content, :tc)
            """,
            {
                "sid": session_id,
                "role": role,
                "content": content,
                "tc": tool_calls,
            },
        )
        await self.execute(
            "UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = :sid",
            {"sid": session_id},
        )


# 全局单例
db = Database()
