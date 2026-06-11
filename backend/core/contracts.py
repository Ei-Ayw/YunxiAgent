"""
F0: 跨轨道数据契约 (Pydantic v2 BaseModel)
P1-P4 轨道只允许通过本模块 import 类型 + 反序列化事件,
禁止各自定义同名 dataclass,确保消息总线一致。
"""
from __future__ import annotations
from typing import Optional, List, Dict, Any, Literal
from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, protected_namespaces=())


class ToolExecEvent(_Base):
    """P1: 单次工具执行观测事件。"""
    trace_id: str
    session_id: str
    user_id: Optional[str] = None
    tool_name: str
    args: Dict[str, Any] = Field(default_factory=dict)
    started_at: float
    ended_at: float
    latency_ms: float = 0
    status: Literal["ok", "error", "timeout", "not_found", "rejected"]
    output_excerpt: str = ""
    error: Optional[str] = None
    retry_count: int = 0
    circuit_state: Optional[Literal["closed", "open", "half_open"]] = None


class SqlTraceEvent(_Base):
    """P2: NL2SQL 一次生成的完整轨迹。"""
    trace_id: str
    session_id: str
    user_id: Optional[str] = None
    nl: str
    table_set: List[str] = Field(default_factory=list)
    columns: List[str] = Field(default_factory=list)
    generated_sql: str
    exec_ms: int = 0
    row_count: int = 0
    status: Literal["ok", "sql_error", "safety_reject", "timeout", "no_table"]
    exec_error: Optional[str] = None
    verdict: Literal["correct", "wrong", "partial", "unknown", "refused"] = "unknown"
    verdict_source: Optional[Literal["user", "verifier", "exec_only"]] = None
    confidence: Optional[float] = None


class ArchiveEvent(_Base):
    """P3: 会话结束异步归档事件 (Kafka: memory.archive)。"""
    trace_id: str
    session_id: str
    user_id: str
    summary_text: str
    topic: str = ""
    message_count: int = 0
    created_at: datetime = Field(default_factory=datetime.utcnow)


class FeedbackEvent(_Base):
    """P3: 用户反馈事件 (Kafka: feedback.events)。"""
    trace_id: Optional[str] = None
    session_id: str
    user_id: str
    message_id: str
    rating: Literal["up", "down", "1", "2", "3", "4", "5"]
    comment: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)


class SqlVerdict(_Base):
    """P4: 验证器对一次 SQL 生成给出的判定 + 证据。"""
    trace_id: str
    verdict: Literal["correct", "wrong", "partial", "refused"]
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: Dict[str, Any] = Field(default_factory=dict)
    rationale: str = ""


class FlywheelSample(_Base):
    """P4: 一条训练样本,供 SFT/DPO/RLVR 共用。"""
    task: Literal["text2sql", "sql_repair", "preference", "refusal"]
    nl: str
    schema: Dict[str, Any] = Field(default_factory=dict)
    sql: str = ""
    preferred_sql: str = ""
    rejected_sql: str = ""
    reward: Optional[float] = None
    source: Literal["archive", "feedback", "verifier"] = "archive"
    trace_id: str
    created_at: datetime = Field(default_factory=datetime.utcnow)