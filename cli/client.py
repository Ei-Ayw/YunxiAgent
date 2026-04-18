"""
模块: client

功能描述: CLI 端的 HTTP 客户端封装。
通过 httpx 与 YunxiAgent 后端服务通信，支持会话创建与流式 SSE 响应解析。
"""
import httpx
import json
from typing import Generator

# 后端服务默认地址
BASE_URL = "http://localhost:8000/api/v1"


class AgentClient:
    """
    YunxiAgent 后端 API 客户端。

    封装了会话管理和流式对话两个核心操作，
    供 CLI 交互界面调用。
    """

    def __init__(self, base_url: str = BASE_URL):
        """
        初始化客户端。

        :param base_url: 后端 API 根路径
        """
        self.base_url = base_url

    def create_session(self) -> str:
        """
        调用后端接口创建新会话，返回分配的 session_id。

        :return: 会话唯一标识字符串
        :raises Exception: 接口调用失败时抛出
        """
        try:
            response = httpx.post(f"{self.base_url}/chat/session")
            response.raise_for_status()
            return response.json().get("session_id")
        except Exception as e:
            raise Exception(f"创建会话失败: {str(e)}")

    def chat_stream(self, session_id: str, prompt: str) -> Generator[str, None, None]:
        """
        向后端发送对话请求，并以生成器方式逐块返回模型输出。

        :param session_id: 当前会话 ID
        :param prompt: 用户输入的提示词
        :return: 文本块生成器
        """
        url = f"{self.base_url}/chat/stream"
        payload = {
            "session_id": session_id,
            "prompt": prompt,
            "model": "glm-4.7-flash",
        }

        with httpx.Client() as client:
            try:
                with client.stream("POST", url, json=payload, timeout=60.0) as response:
                    if response.status_code != 200:
                        yield f"[错误] 接口请求异常，状态码: {response.status_code}\n"
                        return

                    # 按行解析 SSE 数据流
                    for line in response.iter_lines():
                        if line.startswith("data: "):
                            data_str = line[6:]
                            if data_str == "[DONE]":
                                break
                            try:
                                data = json.loads(data_str)
                                if "content" in data:
                                    yield data["content"]
                                elif "error" in data:
                                    yield f"\n[后台报错]: {data['error']}\n"
                            except json.JSONDecodeError:
                                pass

            except httpx.RequestError as e:
                yield f"\n[连接错误]: 无法连接到后端服务 ({str(e)})\n"
