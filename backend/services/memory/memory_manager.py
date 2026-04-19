"""
模块: memory_manager

功能描述: 会话上下文记忆管理器。
采用 JSON + SQLite 混合持久化方案：
- SQLite: 核心数据存储，基于 aiosqlite 实现异步访问。
- JSON: 异步去抖备份，方便开发者查阅，不阻塞主流程。
"""
import uuid
import json
import os
import asyncio
from typing import List, Dict, Any, Optional

from backend.core.logger import logger
from backend.services.memory.database import db
from backend.core.config import settings


class MemoryManager:
    """
    会话记忆管理器 (异步混合模式)。
    """

    def __init__(self):
        self.data_dir = settings.DATA_DIR

    async def _async_sync_to_json(self, session_id: str):
        """
        [异步] 将指定会话同步回写到 JSON 文件。
        作为后台任务执行，不阻塞主对话流程。
        """
        try:
            sessions_dir = os.path.join(self.data_dir, "sessions_json")
            os.makedirs(sessions_dir, exist_ok=True)
            
            messages = await self.get_messages(session_id)
            json_path = os.path.join(sessions_dir, f"{session_id}.json")
            
            # 使用 aiofiles 等异步库会更好，但这里简单起见使用线程池运行同步写
            def save_json():
                with open(json_path, "w", encoding="utf-8") as f:
                    json.dump(messages, f, ensure_ascii=False, indent=2)
            
            await asyncio.to_thread(save_json)
            logger.debug(f"会话 JSON 异步备份完成: {session_id}")
        except Exception as e:
            logger.warning(f"异步同步 JSON 失败: {str(e)}")

    def trigger_json_backup(self, session_id: str):
        """触发异步 JSON 备份"""
        asyncio.create_task(self._async_sync_to_json(session_id))

    async def create_session(self, user_id: str = "guest_user", title: str = "新会话") -> str:
        """
        创建一个新的会话。
        """
        session_id = str(uuid.uuid4())
        await db.execute(
            "INSERT INTO sessions (id, user_id, title) VALUES (?, ?, ?)",
            (session_id, user_id, title)
        )
        self.trigger_json_backup(session_id)
        logger.info(f"会话已创建: {session_id} (用户: {user_id})")
        return session_id

    async def list_sessions(self, user_id: str = "guest_user") -> List[Dict[str, Any]]:
        """
        获取用户会话列表。
        """
        rows = await db.fetch_all(
            "SELECT * FROM sessions WHERE user_id = ? ORDER BY updated_at DESC",
            (user_id,)
        )
        return [dict(row) for row in rows]

    async def get_messages(self, session_id: str) -> List[Dict[str, Any]]:
        """
        加载会话完整历史。
        """
        rows = await db.fetch_all(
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

    async def add_message(
        self, 
        session_id: str, 
        role: str, 
        content: Optional[str], 
        tool_calls: Optional[List[Dict[str, Any]]] = None
    ) -> None:
        """
        追加消息。
        """
        tool_calls_json = json.dumps(tool_calls) if tool_calls else None
        
        await db.execute(
            "INSERT INTO messages (session_id, role, content, tool_calls) VALUES (?, ?, ?, ?)",
            (session_id, role, content, tool_calls_json)
        )
        
        await db.execute(
            "UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (session_id,)
        )
        
        self.trigger_json_backup(session_id)

    async def add_message_with_tool_result(
        self, 
        session_id: str, 
        tool_call_id: str, 
        name: str, 
        content: str
    ) -> None:
        """
        存储工具执行结果。
        """
        await db.execute(
            "INSERT INTO messages (session_id, role, content, tool_call_id, name) VALUES (?, ?, ?, ?, ?)",
            (session_id, "tool", content, tool_call_id, name)
        )
        self.trigger_json_backup(session_id)

    async def clear_session(self, session_id: str) -> None:
        """
        物理删除数据。
        """
        await db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        
        json_path = os.path.join(self.data_dir, "sessions_json", f"{session_id}.json")
        if os.path.exists(json_path):
            os.remove(json_path)
            
        logger.info(f"会话数据已清空: {session_id}")

    async def get_message_count(self, session_id: str) -> int:
        """获取消息数量"""
        row = await db.fetch_one(
            "SELECT COUNT(*) as cnt FROM messages WHERE session_id = ?",
            (session_id,)
        )
        return row["cnt"] if row else 0

    async def get_session_user_id(self, session_id: str) -> str:
        """获取所属用户 ID"""
        row = await db.fetch_one(
            "SELECT user_id FROM sessions WHERE id = ?",
            (session_id,)
        )
        return row["user_id"] if row else "guest_user"
