"""
模块: memory_manager

功能描述: 会话上下文记忆管理器。
Stage B 演进: 适配 PostgreSQL 命名占位符。
"""
import uuid
import json
import os
import asyncio
from typing import List, Dict, Any, Optional

from backend.core.logger import logger
from backend.services.memory.database import db
from backend.services.memory.session_cache import session_cache
from backend.core.config import settings


class MemoryManager:
    """
    会话记忆管理器 (冷热分层模式)。
    """

    def __init__(self):
        self.data_dir = settings.DATA_DIR

    async def _async_sync_to_json(self, session_id: str):
        """[异步] JSON 备份"""
        try:
            sessions_dir = os.path.join(self.data_dir, "sessions_json")
            os.makedirs(sessions_dir, exist_ok=True)
            messages = await self.get_messages(session_id)
            json_path = os.path.join(sessions_dir, f"{session_id}.json")
            def save_json():
                with open(json_path, "w", encoding="utf-8") as f:
                    json.dump(messages, f, ensure_ascii=False, indent=2)
            await asyncio.to_thread(save_json)
        except Exception: pass

    def trigger_background_tasks(self, session_id: str):
        asyncio.create_task(self._async_sync_to_json(session_id))

    async def create_session(self, user_id: str = "guest_user", title: str = "新会话") -> str:
        session_id = str(uuid.uuid4())
        await db.execute(
            "INSERT INTO sessions (id, user_id, title) VALUES (:id, :user_id, :title)",
            {"id": session_id, "user_id": user_id, "title": title}
        )
        await session_cache.set_messages(session_id, [])
        self.trigger_background_tasks(session_id)
        return session_id

    async def get_messages(self, session_id: str) -> List[Dict[str, Any]]:
        messages = await session_cache.get_messages(session_id)
        if messages is not None:
            return messages
        
        logger.info(f"会话 {session_id[:8]} 缓存未命中，回源加载...")
        rows = await db.fetch_all(
            "SELECT role, content, tool_calls, tool_call_id, name FROM messages WHERE session_id = :sid ORDER BY id ASC",
            {"sid": session_id}
        )
        
        messages = []
        for row in rows:
            msg = {"role": row["role"], "content": row["content"]}
            if row["tool_calls"]: msg["tool_calls"] = json.loads(row["tool_calls"])
            if row["tool_call_id"]: msg["tool_call_id"] = row["tool_call_id"]
            if row["name"]: msg["name"] = row["name"]
            messages.append(msg)
            
        await session_cache.set_messages(session_id, messages)
        return messages

    async def add_message(
        self, 
        session_id: str, 
        role: str, 
        content: Optional[str], 
        tool_calls: Optional[List[Dict[str, Any]]] = None
    ) -> None:
        message = {"role": role, "content": content}
        if tool_calls: message["tool_calls"] = tool_calls
        
        await session_cache.add_message(session_id, message)
        
        async def _persist():
            tc_json = json.dumps(tool_calls) if tool_calls else None
            await db.execute(
                "INSERT INTO messages (session_id, role, content, tool_calls) VALUES (:sid, :role, :content, :tc)",
                {"sid": session_id, "role": role, "content": content, "tc": tc_json}
            )
            await db.execute(
                "UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = :sid", 
                {"sid": session_id}
            )
            self.trigger_background_tasks(session_id)
            
        asyncio.create_task(_persist())

    async def add_message_with_tool_result(
        self, 
        session_id: str, 
        tool_call_id: str, 
        name: str, 
        content: str
    ) -> None:
        message = {"role": "tool", "content": content, "tool_call_id": tool_call_id, "name": name}
        await session_cache.add_message(session_id, message)
        
        async def _persist():
            await db.execute(
                "INSERT INTO messages (session_id, role, content, tool_call_id, name) VALUES (:sid, :role, :content, :tcid, :name)",
                {"sid": session_id, "role": "tool", "content": content, "tcid": tool_call_id, "name": name}
            )
            self.trigger_background_tasks(session_id)
            
        asyncio.create_task(_persist())

    async def list_sessions(self, user_id: str = "guest_user") -> List[Dict[str, Any]]:
        rows = await db.fetch_all(
            "SELECT * FROM sessions WHERE user_id = :uid ORDER BY updated_at DESC", 
            {"uid": user_id}
        )
        return rows

    async def clear_session(self, session_id: str) -> None:
        await db.execute("DELETE FROM sessions WHERE id = :sid", {"sid": session_id})
        await session_cache.clear_session(session_id)
        
        json_path = os.path.join(self.data_dir, "sessions_json", f"{session_id}.json")
        if os.path.exists(json_path): os.remove(json_path)

    async def get_message_count(self, session_id: str) -> int:
        msgs = await session_cache.get_messages(session_id)
        if msgs is not None:
            return len(msgs)
        
        row = await db.fetch_one(
            "SELECT COUNT(*) as cnt FROM messages WHERE session_id = :sid", 
            {"sid": session_id}
        )
        return row["cnt"] if row else 0

    async def get_session_user_id(self, session_id: str) -> str:
        row = await db.fetch_one(
            "SELECT user_id FROM sessions WHERE id = :sid", 
            {"sid": session_id}
        )
        return row["user_id"] if row else "guest_user"
