"""P1 接入: 确认 orchestrator 引入了 registry_v2。"""
def test_orchestrator_imports_v2():
    src = open("/Users/apple/yunxiAgent/backend/services/agent_orchestrator.py", encoding="utf-8").read()
    assert "from backend.services.tools.registry_v2 import registry_v2" in src
    assert "registry_v2.invoke" in src