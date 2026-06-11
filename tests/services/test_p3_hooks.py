"""
P3: smoke test — verify P3 hooks are wired into agent_orchestrator + main.
This is a static source check (no live Kafka), since the lifespan
requires the full FastAPI app to be imported.
"""


def test_orchestrator_drains_tool_events():
    src = open("/Users/apple/yunxiAgent/backend/services/agent_orchestrator.py", encoding="utf-8").read()
    assert "registry_v2.drain_events" in src
    assert "trace_aggregator.publish_tool_events" in src


def test_main_wires_flywheel_consumer():
    src = open("/Users/apple/yunxiAgent/backend/main.py", encoding="utf-8").read()
    assert "FlywheelConsumer" in src
    assert "flywheel_consumer.start" in src or "flywheel_consumer = FlywheelConsumer" in src
