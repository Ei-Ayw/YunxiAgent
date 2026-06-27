import asyncio
import pytest
import uuid
import sys
from pathlib import Path
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock, MagicMock

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.api.dependencies import get_agent_orchestrator, get_memory_manager
from backend.main import app
from backend.services.memory.database import db


# function scope: 避免 session 级别的 TestClient 在 pytest 关停事件循环后才触发
# app shutdown，导致 Redis/asyncpg 清理碰到 "Event loop is closed"。
@pytest.fixture
def client():
    # 先释放此前测试已使用过的 asyncpg 连接，避免 TestClient 在线程事件循环里
    # 复用旧连接时触发 "another operation is in progress"。
    asyncio.run(db.close())
    with TestClient(app) as c:
        yield c


def _login_token(client: TestClient) -> str:
    """注册一个随机用户,拿 access_token。
    P0-2 之后所有 chat 端点强制 JWT,测试前置登录。
    """
    uname = f"int_test_{uuid.uuid4().hex[:12]}"
    res = client.post(
        "/api/v1/auth/register",
        json={"username": uname, "password": "12345678"},
    )
    assert res.status_code == 200, f"register failed: {res.text}"
    return res.json()["access_token"]


@pytest.fixture
def auth_headers(client):
    return {"Authorization": f"Bearer {_login_token(client)}"}


@pytest.fixture
def mock_orchestrator():
    orchestrator = MagicMock()

    async def mock_gen():
        yield "data: {\"type\": \"text\", \"content\": \"hello\"}\n\n"

    orchestrator.handle_chat_stream.return_value = mock_gen()
    app.dependency_overrides[get_agent_orchestrator] = lambda: orchestrator
    try:
        yield orchestrator
    finally:
        app.dependency_overrides.pop(get_agent_orchestrator, None)

@pytest.fixture
def mock_memory():
    memory = MagicMock()
    memory.list_sessions = AsyncMock(return_value=[])
    app.dependency_overrides[get_memory_manager] = lambda: memory
    try:
        yield memory
    finally:
        app.dependency_overrides.pop(get_memory_manager, None)

def test_health_check(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"

def test_chat_stream(client, mock_orchestrator, auth_headers):
    response = client.post(
        "/api/v1/chat/stream",
        json={
            "session_id": "test_sid",
            "prompt": "hi",
            "model": "glm-4",
            "max_tokens": 100,
            "temperature": 0.7
        },
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    # 验证 X-Request-Id 是否注入
    assert "X-Request-Id" in response.headers
