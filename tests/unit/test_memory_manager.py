import pytest
from unittest.mock import AsyncMock, patch
from backend.services.memory.memory_manager import MemoryManager

@pytest.mark.asyncio
async def test_create_session():
    with patch("backend.services.memory.memory_manager.db") as mock_db, \
         patch("backend.services.memory.memory_manager.session_cache") as mock_cache:
        mock_db.execute = AsyncMock()
        mock_cache.set_messages = AsyncMock()

        manager = MemoryManager()
        session_id = await manager.create_session(user_id="test_user", title="Test Session")

        assert session_id is not None
        # P0-1 安全修复: 先确保 user 行存在(users upsert) + 创建 session
        assert mock_db.execute.await_count == 2
        mock_cache.set_messages.assert_called_once()

@pytest.mark.asyncio
async def test_get_messages():
    with patch("backend.services.memory.memory_manager.db") as mock_db, \
         patch("backend.services.memory.memory_manager.session_cache") as mock_cache:
        
        # 1. 模拟缓存未命中
        mock_cache.get_messages = AsyncMock(return_value=None)
        mock_cache.set_messages = AsyncMock()
        
        # 2. 模拟 DB 返回
        mock_row = {"role": "user", "content": "hello", "tool_calls": None, "tool_call_id": None, "name": None}
        mock_db.fetch_all = AsyncMock(return_value=[mock_row])
        
        manager = MemoryManager()
        messages = await manager.get_messages("test_sid")
        
        assert len(messages) == 1
        assert messages[0]["role"] == "user"
        mock_cache.get_messages.assert_called_once()
        mock_cache.set_messages.assert_called_once()
