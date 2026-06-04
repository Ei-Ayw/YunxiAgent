"""
模块: locustfile

功能描述: 性能压测脚本（Stage A-14 基线）。
包含两套 profile：
  1. CRUD 压测（默认）：/session, /sessions, /messages — 用于测系统吞吐
  2. LLM 压测（LLM_LOAD=true）：/chat/stream — 串行少量样本，用于测端到端体感

用法：
  locust -f tests/load/locustfile.py --headless -u 20 -r 5 -t 30s --host http://localhost:8000
"""
import os
import uuid

from locust import HttpUser, task, between, events


LLM_LOAD = os.getenv("LLM_LOAD", "false").lower() == "true"


class CrudUser(HttpUser):
    """轻量 CRUD 压测：测框架吞吐（去掉 LLM 延迟主导）"""
    wait_time = between(0.5, 1.5)

    def on_start(self):
        self.user_id = f"locust_user_{uuid.uuid4().hex[:8]}"
        with self.client.post(
            f"/api/v1/chat/session?user_id={self.user_id}",
            name="/chat/session",
            catch_response=True,
        ) as r:
            if r.status_code == 200:
                self.session_id = r.json().get("session_id")
                r.success()
            else:
                self.session_id = None
                r.failure(f"create session {r.status_code}")

    @task(3)
    def list_sessions(self):
        self.client.get(
            f"/api/v1/chat/sessions?user_id={self.user_id}",
            name="/chat/sessions",
        )

    @task(2)
    def get_messages(self):
        if self.session_id:
            self.client.get(
                f"/api/v1/chat/session/{self.session_id}/messages",
                name="/chat/messages",
            )

    @task(1)
    def health(self):
        self.client.get("/", name="/health")


class LlmUser(HttpUser):
    """LLM 压测：仅在 LLM_LOAD=true 时启用，测端到端体感"""
    wait_time = between(3, 6)

    def on_start(self):
        if not LLM_LOAD:
            self.environment.runner.quit()
            return
        self.user_id = f"llm_user_{uuid.uuid4().hex[:8]}"
        r = self.client.post(f"/api/v1/chat/session?user_id={self.user_id}", name="/chat/session[llm]")
        self.session_id = r.json().get("session_id") if r.status_code == 200 else None

    @task
    def chat_stream(self):
        if not LLM_LOAD or not self.session_id:
            return
        payload = {
            "session_id": self.session_id,
            "prompt": "用一句话自我介绍。",
            "model": "glm-4-flash",
            "max_tokens": 64,
            "temperature": 0.3,
        }
        with self.client.post(
            "/api/v1/chat/stream",
            json=payload,
            stream=True,
            name="/chat/stream",
            catch_response=True,
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"stream {resp.status_code}")
                return
            # 消费整流以测量端到端延迟（不存原文本）
            for _ in resp.iter_lines():
                pass
            resp.success()


# 仅在非 LLM 模式下关闭 LlmUser（轻量模式默认跑两个 user 类也无妨，LlmUser 会自退出）
@events.init.add_listener
def _init(environment, **_):
    if not LLM_LOAD:
        environment.user_classes = [CrudUser]
