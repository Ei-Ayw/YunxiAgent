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


class SqlVerdict(_Base):
    """验证器对一次 SQL 生成给出的判定 + 证据。"""
    trace_id: str
    verdict: Literal["correct", "wrong", "partial", "refused"]
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: Dict[str, Any] = Field(default_factory=dict)
    rationale: str = ""