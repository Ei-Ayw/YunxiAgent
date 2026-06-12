"""
模块: chat_schemas

功能描述: 对话相关的 Pydantic 数据模型定义。
定义了请求与响应的 JSON 结构，确保 API 接口的数据一致性。
已增加对会话列表与消息载入的支持。
"""
from typing import Optional, List, Dict, Any
from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict

# 2026-06-06 LLM 切换: 默认模型跟 settings.DEFAULT_MODEL 走,避免硬编码 glm-4.7-flash
# 触发 MiniMax 401 unknown model
from backend.core.config import settings as _settings  # noqa: E402


class ChatPromptRequest(BaseModel):
    """用户对话请求模型"""

    session_id: str = Field(..., description="会话唯一标识")
    prompt: str = Field(..., description="用户输入的提示词")
    model: Optional[str] = Field(
        default_factory=lambda: _settings.DEFAULT_MODEL,
        description="大模型选择(默认跟 settings.DEFAULT_MODEL)",
    )
    temperature: Optional[float] = Field(0.7, description="采样温度")
    max_tokens: Optional[int] = Field(4096, description="单次最大输出长度")


class SessionResponse(BaseModel):
    """会话创建响应模型"""

    session_id: str = Field(..., description="分配的会话 ID")
    message: str = Field(..., description="提示信息")


class MessageSchema(BaseModel):
    """消息项模型"""
    id: Optional[int] = None
    role: str
    content: Optional[str]
    tool_calls: Optional[List[Dict[str, Any]]] = None
    tool_call_id: Optional[str] = None
    name: Optional[str] = None


class SessionSchema(BaseModel):
    """会话摘要模型（适配 PG sessions 表列）"""
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: Optional[str] = None
    title: str = "新会话"
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class FeedbackRequest(BaseModel):
    """用户对助手消息的反馈(👍/👎)"""
    rating: str = Field(..., description="up | down | 1-5", pattern=r"^(up|down|[1-5])$")
    trace_id: Optional[str] = Field(None, description="Langfuse trace_id,用于上报 score")
    message_id: Optional[str] = Field(None, description="对应消息 id(可为整数或客户端 UUID)")
    comment: Optional[str] = Field(None, max_length=1000)


class FeedbackResponse(BaseModel):
    """反馈接收结果"""
    status: str
    trace_id: Optional[str] = None
    score_uploaded: bool = False
