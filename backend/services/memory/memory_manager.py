"""
模块: memory_manager

功能描述: 会话上下文记忆管理器。
当前采用基于内存的 Dict 存储实现，提供会话创建、消息追加、历史查询与清除等操作。
后续可平滑替换为 Redis 或 Elasticsearch 持久化存储层。
"""
import uuid
from typing import List, Dict

from backend.core.logger import logger


class MemoryManager:
    """
    会话记忆管理器。

    维护一个 session_id → 消息列表的映射关系。
    每个会话的消息列表遵循 OpenAI 标准格式:
    [{"role": "user"|"assistant"|"system", "content": "..."}]
    """

    def __init__(self):
        """初始化内存存储字典"""
        self._sessions: Dict[str, List[Dict[str, str]]] = {}

    def create_session(self) -> str:
        """
        创建一个新的会话，并分配唯一的 session_id。

        :return: 新创建的会话 UUID 字符串
        """
        session_id = str(uuid.uuid4())
        self._sessions[session_id] = []
        logger.info(f"新会话已创建: {session_id}")
        return session_id

    def get_messages(self, session_id: str) -> List[Dict[str, str]]:
        """
        获取指定会话的完整消息历史。

        :param session_id: 目标会话 ID
        :return: 消息列表；若会话不存在则返回空列表
        """
        return self._sessions.get(session_id, [])

    def add_message(self, session_id: str, role: str, content: str) -> None:
        """
        向指定会话追加一条消息。

        :param session_id: 目标会话 ID
        :param role: 消息角色（'user', 'assistant', 'system'）
        :param content: 消息文本内容
        """
        if session_id not in self._sessions:
            self._sessions[session_id] = []
        self._sessions[session_id].append({"role": role, "content": content})

    def clear_session(self, session_id: str) -> None:
        """
        清空并删除指定会话的所有记忆。

        :param session_id: 目标会话 ID
        """
        if session_id in self._sessions:
            del self._sessions[session_id]
            logger.info(f"会话记忆已清除: {session_id}")
