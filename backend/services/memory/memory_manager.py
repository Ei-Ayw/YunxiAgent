"""
模块: memory_manager

功能描述: 会话上下文记忆管理器。
采用 JSON + SQLite 混合持久化方案：
- SQLite: 核心数据存储，支持高效查询与多用户、多会话隔离。
- JSON: 实时同步的会话日志，存储在数据目录下，方便开发者直接查看与备份。
"""
import uuid
import json
import os
from typing import List, Dict, Any, Optional

from backend.core.logger import logger
from backend.services.memory.database import db
from backend.core.config import settings


class MemoryManager:
    """
    会话记忆管理器 (JSON + SQLite 混合模式)。
    """

    def __init__(self):
        self.data_dir = settings.DATA_DIR

    def _sync_to_json(self, session_id: str):
        """
        将指定会话的完整历史同步回写到一个 JSON 文件中，供用户直接查阅。
        文件路径: [DATA_DIR]/sessions/[session_id].json
        """
        try:
            sessions_dir = os.path.join(self.data_dir, "sessions_json")
            os.makedirs(sessions_dir, exist_ok=True)
            
            messages = self.get_messages(session_id)
            json_path = os.path.join(sessions_dir, f"{session_id}.json")
            
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(messages, f, ensure_ascii=False, indent=2)
                
            logger.debug(f"会话 JSON 已同步: {json_path}")
        except Exception as e:
            logger.warning(f"同步 JSON 失败: {str(e)}")

    def create_session(self, user_id: str = "guest_user", name: str = "新会话") -> str:
        """
        在数据库中创建一个新的会话。
        """
        session_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO sessions (id, user_id, name) VALUES (?, ?, ?)",
            (session_id, user_id, name)
        )
        self._sync_to_json(session_id) # 初始化 JSON
        logger.info(f"会话已入库: {session_id} (用户: {user_id})")
        return session_id

    def list_sessions(self, user_id: str = "guest_user") -> List[Dict[str, Any]]:
        """
        获取指定用户的所有会话列表。
        """
        return db.fetch_all(
            "SELECT * FROM sessions WHERE user_id = ? ORDER BY updated_at DESC",
            (user_id,)
        )

    def get_messages(self, session_id: str) -> List[Dict[str, Any]]:
        """
        从数据库加载指定会话的完整历史。
        """
        rows = db.fetch_all(
            "SELECT role, content, tool_calls, tool_call_id FROM messages WHERE session_id = ? ORDER BY id ASC",
            (session_id,)
        )
        
        messages = []
        for row in rows:
            msg = {
                "role": row["role"],
                "content": row["content"]
            }
            if row["tool_calls"]:
                msg["tool_calls"] = json.loads(row["tool_calls"])
            if row["tool_call_id"]:
                msg["tool_call_id"] = row["tool_call_id"]
            messages.append(msg)
            
        return messages

    def add_message(
        self, 
        session_id: str, 
        role: str, 
        content: Optional[str], 
        tool_calls: Optional[List[Dict[str, Any]]] = None
    ) -> None:
        """
        追加消息并同时回写 JSON 备份。
        """
        tool_calls_json = json.dumps(tool_calls) if tool_calls else None
        
        db.execute(
            "INSERT INTO messages (session_id, role, content, tool_calls) VALUES (?, ?, ?, ?)",
            (session_id, role, content, tool_calls_json)
        )
        
        db.execute(
            "UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (session_id,)
        )
        
        # 混合持久化: 同步到 JSON
        self._sync_to_json(session_id)

    def add_message_with_tool_result(
        self, 
        session_id: str, 
        tool_call_id: str, 
        name: str, 
        content: str
    ) -> None:
        """
        存储工具执行结果并同步 JSON。
        """
        db.execute(
            "INSERT INTO messages (session_id, role, content, tool_call_id) VALUES (?, ?, ?, ?)",
            (session_id, "tool", content, tool_call_id)
        )
        self._sync_to_json(session_id)

    def clear_session(self, session_id: str) -> None:
        """
        物理删除数据并清理 JSON 备份。
        由于 messages 表设置了 ON DELETE CASCADE，删除 sessions 记录会自动同步。
        """
        db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        
        json_path = os.path.join(self.data_dir, "sessions_json", f"{session_id}.json")
        if os.path.exists(json_path):
            os.remove(json_path)
            
        logger.info(f"会话数据及 JSON 备份已清除: {session_id}")

    def get_message_count(self, session_id: str) -> int:
        """
        获取指定会话的消息数量。
        供 SessionCompactor 判断是否需要重新压缩。

        :param session_id: 会话 ID
        :return: 消息数量
        """
        row = db.fetch_one(
            "SELECT COUNT(*) as cnt FROM messages WHERE session_id = ?",
            (session_id,)
        )
        return row["cnt"] if row else 0

    def get_recent_messages(
        self, session_id: str, limit: int = 10
    ) -> List[Dict[str, Any]]:
        """
        获取指定会话的最近 N 条消息。
        供快速预览或降级场景使用。

        :param session_id: 会话 ID
        :param limit: 最大返回数量
        :return: 最近的消息列表
        """
        rows = db.fetch_all(
            "SELECT role, content, tool_calls, tool_call_id FROM messages "
            "WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit)
        )
        
        # 反转为时间正序
        messages = []
        for row in reversed(rows):
            msg = {
                "role": row["role"],
                "content": row["content"]
            }
            if row["tool_calls"]:
                msg["tool_calls"] = json.loads(row["tool_calls"])
            if row["tool_call_id"]:
                msg["tool_call_id"] = row["tool_call_id"]
            messages.append(msg)
        
        return messages

    def get_session_user_id(self, session_id: str) -> str:
        """
        获取会话所属的用户 ID。

        :param session_id: 会话 ID
        :return: 用户 ID，默认 'guest_user'
        """
        row = db.fetch_one(
            "SELECT user_id FROM sessions WHERE id = ?",
            (session_id,)
        )
        return row["user_id"] if row else "guest_user"
