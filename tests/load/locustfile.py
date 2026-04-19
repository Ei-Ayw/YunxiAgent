"""
模块: locustfile

功能描述: 性能压测脚本。
模拟多用户并发创建会话与流式对话，用于建立系统性能基线。
"""
from locust import HttpUser, task, between
import uuid

class YunxiAgentUser(HttpUser):
    wait_time = between(1, 3)
    
    def on_start(self):
        """用户进入时创建一个新会话"""
        self.user_id = f"locust_user_{uuid.uuid4().hex[:8]}"
        response = self.client.post(f"/api/v1/chat/session?user_id={self.user_id}")
        if response.status_code == 200:
            self.session_id = response.json()["session_id"]
        else:
            self.session_id = None

    @task(3)
    def chat_stream(self):
        """模拟对话"""
        if not self.session_id:
            return
            
        payload = {
            "session_id": self.session_id,
            "prompt": "请简单自我介绍一下并告诉我当前时间。",
            "model": "glm-4-flash",
            "max_tokens": 512,
            "temperature": 0.7
        }
        
        # 压测 SSE 接口（这里使用 stream=True 模式捕获响应）
        with self.client.post("/api/v1/chat/stream", json=payload, stream=True, name="/chat/stream") as response:
            if response.status_code != 200:
                response.failure(f"SSE failed with {response.status_code}")

    @task(1)
    def list_sessions(self):
        """模拟查看历史列表"""
        self.client.get(f"/api/v1/chat/sessions?user_id={self.user_id}", name="/chat/sessions")

    @task(1)
    def get_messages(self):
        """模拟加载历史消息"""
        if self.session_id:
            self.client.get(f"/api/v1/chat/session/{self.session_id}/messages", name="/chat/messages")
