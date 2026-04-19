"""
模块: database

功能描述: 自研 SQLite 持久化存储引擎。
负责管理项目数据目录下的数据库初始化、连接与基础 CRUD 操作。
"""
import sqlite3
import os
import json
from datetime import datetime
from backend.core.config import settings
from backend.core.logger import logger


class Database:
    """
    SQLite 数据库抽象管理。
    """

    def __init__(self):
        # 确保数据目录存在
        self.data_dir = settings.DATA_DIR
        os.makedirs(self.data_dir, exist_ok=True)
        
        self.db_path = os.path.join(self.data_dir, "yunxi_agent.db")
        self._init_db()

    def _get_connection(self):
        """获取数据库连接，设置 row_factory 为 Row 以支持字典访问"""
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        """初始化表结构"""
        conn = self._get_connection()
        cursor = conn.cursor()

        # 1. 用户表 (存储个性化资料与配置)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                avatar_path TEXT,
                config_json TEXT, -- 存储加密后的 API Key, 偏好模型等
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # 创建默认用户
        cursor.execute("SELECT id FROM users WHERE id = 'guest_user'")
        if not cursor.fetchone():
            cursor.execute(
                "INSERT INTO users (id, username) VALUES ('guest_user', '访客用户')"
            )

        # 2. 会话表 (保持原有结构)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                user_id TEXT DEFAULT 'guest_user',
                name TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            )
        """)

        # 3. 消息历史表 (支持存储 JSON 格式的 tool_calls)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT,
                tool_calls TEXT,
                tool_call_id TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (session_id) REFERENCES sessions (id) ON DELETE CASCADE
            )
        """)

        # 4. 会话压缩摘要缓存表 (Auto Compact 使用)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS session_summaries (
                session_id TEXT PRIMARY KEY,
                summary_text TEXT NOT NULL,
                topic TEXT,
                time_range TEXT,
                message_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (session_id) REFERENCES sessions (id) ON DELETE CASCADE
            )
        """)

        conn.commit()
        conn.close()
        logger.info(f"SQLite 数据库初始化完成: {self.db_path}")

    def execute(self, query: str, params: tuple = ()):
        """执行写操作"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params)
            conn.commit()
            return cursor
        finally:
            conn.close()

    def fetch_all(self, query: str, params: tuple = ()):
        """执行查询操作"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def fetch_one(self, query: str, params: tuple = ()):
        """执行单行查询"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params)
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


# 全局数据库实例
db = Database()
