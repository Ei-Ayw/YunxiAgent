"""
P10: Validation — 结果校验 + 错误分类 + 客服回复渲染。

- ResultValidator   : 结果空/异常/排序 校验
- ErrorClassifier   : 异常 → 13 类
- ValidatorVerdict  : 校验输出
- EmptyReason       : 空结果原因枚举
- ErrorCategory     : 13 类错误枚举
- ResponseRenderer  : 客服回复模板渲染
- RenderedResponse  : 渲染输出
"""
from __future__ import annotations

from backend.text2sql.validation.result_validator import (
    ResultValidator,
    ValidatorVerdict,
    EmptyReason,
    ErrorCategory,
    ErrorClassifier,
)
from backend.text2sql.validation.response_renderer import (
    ResponseRenderer,
    RenderedResponse,
)

__all__ = [
    "ResultValidator",
    "ValidatorVerdict",
    "EmptyReason",
    "ErrorCategory",
    "ErrorClassifier",
    "ResponseRenderer",
    "RenderedResponse",
]
