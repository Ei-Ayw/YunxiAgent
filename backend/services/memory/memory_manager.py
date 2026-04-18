"""
模块: memory_manager

功能描述: 会话上下文记忆管理器。
已升级为基于 SQLite 的持久化存储，支持多用户预留、多会话加载与工具调用历史持久化。
"""
import uuid
import json
from typing import List, Dict, Any, Optional

from backend.core.logger import logger
from backend.services.memory.database import db


class MemoryManager:
    """
    会话记忆管理器。

    负责将内存中的对话状态同步至 SQLite 数据库。
    """

    def __init__(self):
        """初始化时不再持有大容量字典，改由数据库驱动"""
        pass

    def create_session(self, user_id: str = "guest_user", name: str = "新会话") -> str:
        """
        在数据库中创建一个新的会话。
        """
        session_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO sessions (id, user_id, name) VALUES (?, ?, ?)",
            (session_id, user_id, name)
        )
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
        
        # 格式化输出，处理 JSON 反序列化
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
        向数据库追加消息，并更新会话的最后活跃时间。
        """
        tool_calls_json = json.dumps(tool_calls) if tool_calls else None
        
        db.execute(
            "INSERT INTO messages (session_id, role, content, tool_calls) VALUES (?, ?, ?, ?)",
            (session_id, role, content, tool_calls_json)
        )
        
        # 更新会话活跃时间
        db.execute(
            "UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (session_id,)
        )

    def add_message_with_tool_result(
        self, 
        session_id: str, 
        tool_call_id: str, 
        name: str, 
        content: str
    ) -> None:
        """
        存储工具执行结果 (role: tool)。
        """
        db.execute(
            "INSERT INTO messages (session_id, role, content, tool_call_id) VALUES (?, ?, ?, ?)",
            (session_id, "tool", content, tool_call_id)
        )
        # 注意: 智谱接口在 role='tool' 时有时需要 name 字段记录来源，但 tool_call_id 是必须的。
        # 我们这里暂时按标准 OpenAI 消息结构存储。

    def clear_session(self, session_id: str) -> None:
        """
        从数据库物理删除会话及其所有关联消息。
        """
        db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        # 由于设置了 ON DELETE CASCADE，关联的 messages 会自动删除（取决于 SQLite 环境配置，
        # 为了保险我们也可以手动删除）
        db.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        logger.info(f"会话数据已从数据库抹除: {session_id}")
