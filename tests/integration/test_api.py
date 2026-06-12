import pytest
import uuid
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock, patch, MagicMock
from backend.main import app


# scope=session: TestClient 一次,完整跑 lifespan 启动(DB / Langfuse / skill / text2sql / Kafka)
# 解决原先模块级 client=TestClient(app) 没等 lifespan startup 就打请求导致 500 的问题。
@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def _login_token(client: TestClient) -> str:
    """注册一个随机用户,拿 access_token。
    P0-2 之后所有 chat 端点强制 JWT,测试前置登录。
    """
    uname = f"int_test_{uuid.uuid4().hex[:12]}"
    res = client.post("/api/v1/auth/register", json={"username": uname})
    assert res.status_code == 200, f"register failed: {res.text}"
    return res.json()["access_token"]


@pytest.fixture
def auth_headers(client):
    return {"Authorization": f"Bearer {_login_token(client)}"}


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
