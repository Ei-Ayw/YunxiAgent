import pytest
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock, patch, MagicMock
from backend.main import app

client = TestClient(app)

@pytest.fixture
def mock_orchestrator():
    with patch("backend.api.v1.chat_router.get_agent_orchestrator") as mock:
        orchestrator = MagicMock()
        # 模拟异步生成器
        async def mock_gen():
            yield "data: {\"type\": \"text\", \"content\": \"hello\"}\n\n"
        
        orchestrator.handle_chat_stream.return_value = mock_gen()
        mock.return_value = orchestrator
        yield orchestrator

@pytest.fixture
def mock_memory():
    with patch("backend.api.v1.chat_router.get_memory_manager") as mock:
        memory = MagicMock()
        memory.list_sessions = AsyncMock(return_value=[])
        mock.return_value = memory
        yield memory

def test_health_check():
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"

def test_chat_stream(mock_orchestrator):
    response = client.post(
        "/api/v1/chat/stream",
        json={
            "session_id": "test_sid",
            "prompt": "hi",
            "model": "glm-4",
            "max_tokens": 100,
            "temperature": 0.7
        }
    )
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    # 验证 X-Request-Id 是否注入
    assert "X-Request-Id" in response.headers
