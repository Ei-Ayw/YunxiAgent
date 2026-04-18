"""
模块: chat_schemas

功能描述: 对话相关的 Pydantic 数据模型定义。
定义了请求与响应的 JSON 结构，确保 API 接口的数据一致性。
已增加对会话列表与消息载入的支持。
"""
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field


class ChatPromptRequest(BaseModel):
    """用户对话请求模型"""

    session_id: str = Field(..., description="会话唯一标识")
    prompt: str = Field(..., description="用户输入的提示词")
    model: Optional[str] = Field("glm-4.7-flash", description="大模型选择")
    temperature: Optional[float] = Field(0.7, description="采样温度")
    max_tokens: Optional[int] = Field(4096, description="单次最大输出长度")


class SessionResponse(BaseModel):
    """会话创建响应模型"""

    session_id: str = Field(..., description="分配的会话 ID")
    message: str = Field(..., description="提示信息")


class MessageSchema(BaseModel):
    """消息项模型"""
    role: str
    content: Optional[str]
    tool_calls: Optional[List[Dict[str, Any]]] = None
    tool_call_id: Optional[str] = None


class SessionSchema(BaseModel):
    """会话摘要模型"""
    id: str
    name: str = "新会话"
    created_at: str
    updated_at: str
