"""
P10: ResponseRenderer — 客服回复模板。

根据 ReadOnlyResult + ValidatorVerdict 渲染中文自然语言回复。

模板:
  - 单数字: "查询结果:{metric_name} 为 {value}{unit}"
  - 多行 Top-K: "Top 3 销量商品:\n1. iPhone 15 Pro Max - 销量 1200\n2. ..."
  - 空: 按 EmptyReason 分类返回

Py3.9 兼容:全 Optional[X]
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logger import logger
from backend.text2sql.executors.readonly_executor import ReadOnlyResult
from backend.text2sql.validation.result_validator import (
    EmptyReason,
    ValidatorVerdict,
)


# ============== RenderedResponse ==============


class RenderedResponse(BaseModel):
    """渲染后的客服回复。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    text: str
    data: Dict[str, Any] = Field(default_factory=dict)
    confidence: float = 1.0
    sql_status: str = "executed"  # executed / rejected / no_table / error


# ============== ResponseRenderer ==============


class ResponseRenderer:
    """客服回复模板渲染器。"""

    # 关键字 → 单位映射
    _UNIT_HINT = {
        "qty": "件",
        "quantity": "件",
        "count": "个",
        "amount": "元",
        "gmv": "元",
        "price": "元",
        "rating": "分",
        "rate": "%",
        "ratio": "%",
        "pct": "%",
        "percent": "%",
    }

    def __init__(self) -> None:
        pass

    def render(
        self,
        question: str,
        result: Optional[ReadOnlyResult],
        verdict: ValidatorVerdict,
        channel: str = "executed",
    ) -> RenderedResponse:
        """
        主入口。

        :param question: 原始问题
        :param result: ReadOnlyResult(None 表示未执行)
        :param verdict: ValidatorVerdict
        :param channel: "executed" | "rejected" | "no_table" | "error"
        :return: RenderedResponse
        """
        if channel in ("rejected", "no_table", "error") or result is None:
            return self._render_failure(question, verdict, channel)

        # 空结果
        if verdict.verdict == "empty":
            return self._render_empty(question, verdict)

        # 单行单数字
        if result.row_count == 1 and len(result.columns) == 1:
            return self._render_single_value(question, result)

        # 单行多列
        if result.row_count == 1:
            return self._render_single_row(question, result)

        # 多行 Top-K
        return self._render_topk(question, result)

    # ==================================================================
    # 渲染
    # ==================================================================

    def _render_failure(
        self, question: str, verdict: ValidatorVerdict, channel: str
    ) -> RenderedResponse:
        msg_map = {
            "rejected": "抱歉,生成的 SQL 未通过安全校验,无法执行。",
            "no_table": "抱歉,未识别到对应的业务表,请换个说法重试。",
            "error": "抱歉,查询过程中出现错误,已记录日志。",
        }
        text = msg_map.get(channel, msg_map["error"])
        return RenderedResponse(
            text=text,
            data={"question": question, "channel": channel},
            confidence=0.0,
            sql_status=channel,
        )

    def _render_empty(self, question: str, verdict: ValidatorVerdict) -> RenderedResponse:
        reason = verdict.empty_reason
        msg_map = {
            EmptyReason.NO_DATA: "查询结果为空,数据库中没有符合条件的数据。",
            EmptyReason.ENTITY_NOT_FOUND: "未能识别您提到的实体/表名,请检查商品/品牌/品类名称是否正确。",
            EmptyReason.FILTER_TOO_STRICT: "未找到匹配数据,可能是时间范围或过滤条件过严,建议放宽条件重试。",
        }
        text = msg_map.get(reason, "未找到匹配数据。")
        return RenderedResponse(
            text=text,
            data={"question": question, "empty_reason": reason.value if reason else None},
            confidence=verdict.confidence,
            sql_status="executed",
        )

    def _render_single_value(
        self, question: str, result: ReadOnlyResult
    ) -> RenderedResponse:
        col = result.columns[0]
        val = result.rows[0].get(col) if result.rows else None
        unit = self._detect_unit(col)
        text = f"查询结果:{col} = {val}{unit}。"
        return RenderedResponse(
            text=text,
            data={"column": col, "value": val, "unit": unit, "row_count": 1},
            confidence=0.95,
            sql_status="executed",
        )

    def _render_single_row(
        self, question: str, result: ReadOnlyResult
    ) -> RenderedResponse:
        r = result.rows[0]
        parts = []
        for col, val in r.items():
            unit = self._detect_unit(col)
            parts.append(f"{col}={val}{unit}")
        text = "查询结果:" + ", ".join(parts) + "。"
        return RenderedResponse(
            text=text,
            data={"row": r, "row_count": 1},
            confidence=0.95,
            sql_status="executed",
        )

    def _render_topk(self, question: str, result: ReadOnlyResult) -> RenderedResponse:
        # 找名字列 + 数值列
        name_col = None
        value_col = None
        for col in result.columns:
            col_low = col.lower()
            if name_col is None and any(k in col_low for k in ("name", "product", "商品", "sku")):
                name_col = col
            elif value_col is None and self._looks_numeric(col):
                value_col = col
        if name_col is None:
            name_col = result.columns[0]
        if value_col is None:
            value_col = result.columns[-1]
        n = min(result.row_count, 10)
        lines = [f"为您找到 {result.row_count} 条结果,展示前 {n} 条:"]
        for i in range(n):
            r = result.rows[i]
            name = r.get(name_col, "?")
            val = r.get(value_col, "?")
            unit = self._detect_unit(value_col)
            lines.append(f"{i + 1}. {name} - {val}{unit}")
        text = "\n".join(lines)
        return RenderedResponse(
            text=text,
            data={
                "name_col": name_col,
                "value_col": value_col,
                "rows": result.rows[:n],
                "row_count": result.row_count,
                "truncated": result.truncated,
            },
            confidence=0.9,
            sql_status="executed",
        )

    # ==================================================================
    # 工具
    # ==================================================================

    def _detect_unit(self, col: str) -> str:
        col_low = col.lower()
        for k, u in self._UNIT_HINT.items():
            if k in col_low:
                return u
        return ""

    @staticmethod
    def _looks_numeric(col: str) -> bool:
        return any(
            k in col.lower()
            for k in (
                "qty",
                "quantity",
                "count",
                "amount",
                "gmv",
                "price",
                "rating",
                "rate",
                "ratio",
                "pct",
                "percent",
                "available",
                "sold",
            )
        )
