"""
模块: chat_schemas

功能描述: 对话相关的 Pydantic 数据模型定义。
用于 FastAPI 路由层的请求体校验和响应体序列化，
确保前后端数据交互的类型安全与结构一致性。
"""
from pydantic import BaseModel, Field
from typing import Optional


class ChatPromptRequest(BaseModel):
    """对话请求体，前端/CLI 向 /chat/stream 接口提交时使用"""

    session_id: str = Field(..., description="唯一的会话 ID，用于追踪历史记忆")
    prompt: str = Field(..., description="用户发出的提示词")
    model: Optional[str] = Field("glm-4.7-flash", description="指定使用的大语言模型版本")
    max_tokens: Optional[int] = Field(4096, description="生成的最大 Token 数量")
    temperature: Optional[float] = Field(0.7, description="采样温度，值越高输出越随机")


class SessionResponse(BaseModel):
    """会话创建响应体"""

    session_id: str = Field(..., description="分配的会话唯一标识")
    message: str = Field(..., description="操作结果描述")
