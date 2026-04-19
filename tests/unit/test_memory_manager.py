import pytest
from unittest.mock import AsyncMock, patch
from backend.services.memory.memory_manager import MemoryManager

@pytest.mark.asyncio
async def test_create_session():
    # 模拟数据库单例
    with patch("backend.services.memory.memory_manager.db") as mock_db:
        mock_db.execute = AsyncMock()
        
        manager = MemoryManager()
        session_id = await manager.create_session(user_id="test_user", title="Test Session")
        
        assert session_id is not None
        assert len(session_id) == 36 # UUID length
        mock_db.execute.assert_called_once()

@pytest.mark.asyncio
async def test_get_messages():
    with patch("backend.services.memory.memory_manager.db") as mock_db:
        # 模拟返回的 Row 对象行为
        mock_row = {"role": "user", "content": "hello", "tool_calls": None, "tool_call_id": None}
        mock_db.fetch_all = AsyncMock(return_value=[mock_row])
        
        manager = MemoryManager()
        messages = await manager.get_messages("test_sid")
        
        assert len(messages) == 1
        assert messages[0]["role"] == "user"
        assert messages[0]["content"] == "hello"
