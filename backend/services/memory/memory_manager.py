"""
模块: memory_manager

功能描述: 会话上下文记忆管理器。
支持标准的 OpenAI/智谱 消息格式，包含对 Tool Calling 状态（tool_calls, tool_result）的支持。
"""
import uuid
from typing import List, Dict, Any, Optional

from backend.core.logger import logger


class MemoryManager:
    """
    会话记忆管理器。

    维护一个 session_id → 消息列表的映射关系。
    支持处理工具调用相关的复杂消息结构。
    """

    def __init__(self):
        """初始化内存存储字典"""
        self._sessions: Dict[str, List[Dict[str, Any]]] = {}

    def create_session(self) -> str:
        """
        创建一个新的会话。
        """
        session_id = str(uuid.uuid4())
        self._sessions[session_id] = []
        logger.info(f"新会话已创建: {session_id}")
        return session_id

    def get_messages(self, session_id: str) -> List[Dict[str, Any]]:
        """
        获取指定会话的完整消息历史。
        """
        return self._sessions.get(session_id, [])

    def add_message(
        self, 
        session_id: str, 
        role: str, 
        content: Optional[str], 
        tool_calls: Optional[List[Dict[str, Any]]] = None
    ) -> None:
        """
        向指定会话追加一条消息。
        支持传入 tool_calls 字段（assistant 角色）。
        """
        if session_id not in self._sessions:
            self._sessions[session_id] = []
        
        msg = {"role": role, "content": content}
        if tool_calls:
            msg["tool_calls"] = tool_calls
            
        self._sessions[session_id].append(msg)

    def add_message_with_tool_result(
        self, 
        session_id: str, 
        tool_call_id: str, 
        name: str, 
        content: str
    ) -> None:
        """
        向会话追加一条工具执行结果消息 (role: tool)。
        """
        if session_id not in self._sessions:
            self._sessions[session_id] = []
            
        self._sessions[session_id].append({
            "role": "tool",
            "content": content,
            "tool_call_id": tool_call_id,
        })

    def clear_session(self, session_id: str) -> None:
        """
        清空并删除指定会话。
        """
        if session_id in self._sessions:
            del self._sessions[session_id]
            logger.info(f"会话记忆已清除: {session_id}")
