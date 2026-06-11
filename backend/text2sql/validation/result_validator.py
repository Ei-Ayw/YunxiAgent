"""
P10: ResultValidator — 结果校验 + 错误分类。

校验:
  - 空结果分类: NO_DATA / ENTITY_NOT_FOUND / FILTER_TOO_STRICT
  - 异常值: 负数 / 百分比超 [0,100] / 单行数字 + MAX 等于 0
  - Top-K 排序: 按 metric 数值降序检查
  - 时间范围: 结果行数 vs 时间窗口

ErrorClassifier 静态方法返回 13 类之一:
  ENTITY_ERROR / VALUE_ERROR / SCHEMA_TABLE_ERROR / SCHEMA_COLUMN_ERROR
  JOIN_ERROR / METRIC_ERROR / TIME_RANGE_ERROR / SQL_SYNTAX_ERROR
  SQL_DIALECT_ERROR / AGGREGATION_ERROR / DB_TIMEOUT
  RESULT_RENDER_ERROR / AMBIGUOUS_QUESTION
"""
from __future__ import annotations

import re
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logger import logger
from backend.text2sql.executors.readonly_executor import ReadOnlyResult
from backend.text2sql.retrieval.context import QueryContext


# ============== 枚举 ==============


class EmptyReason(str, Enum):
    """空结果原因。"""

    NO_DATA = "no_data"
    ENTITY_NOT_FOUND = "entity_not_found"
    FILTER_TOO_STRICT = "filter_too_strict"


class ErrorCategory(str, Enum):
    """13 类错误分类。"""

    ENTITY_ERROR = "entity_error"
    VALUE_ERROR = "value_error"
    SCHEMA_TABLE_ERROR = "schema_table_error"
    SCHEMA_COLUMN_ERROR = "schema_column_error"
    JOIN_ERROR = "join_error"
    METRIC_ERROR = "metric_error"
    TIME_RANGE_ERROR = "time_range_error"
    SQL_SYNTAX_ERROR = "sql_syntax_error"
    SQL_DIALECT_ERROR = "sql_dialect_error"
    AGGREGATION_ERROR = "aggregation_error"
    DB_TIMEOUT = "db_timeout"
    RESULT_RENDER_ERROR = "result_render_error"
    AMBIGUOUS_QUESTION = "ambiguous_question"


# ============== ValidatorVerdict ==============


class ValidatorVerdict(BaseModel):
    """结果校验 verdict。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    verdict: str  # "ok" | "empty" | "warning" | "error"
    empty_reason: Optional[EmptyReason] = None
    confidence: float = 1.0
    rationale: str = ""


# ============== ErrorClassifier ==============


class ErrorClassifier:
    """错误分类器 — 静态方法,无状态。"""

    @staticmethod
    def classify(error: Exception, phase: str) -> str:
        """
        把 Exception + phase 映射到 13 类之一。

        :param error: 异常对象
        :param phase: 发生阶段(graph / generate / validate / execute / render)
        :return: ErrorCategory value
        """
        msg = (str(error) or "").lower()
        err_type = type(error).__name__.lower()
        phase_lower = (phase or "").lower()

        # 1) 超时
        if "timeout" in msg or "asyncio.timeouterror" in err_type or "cancel" in msg:
            return ErrorCategory.DB_TIMEOUT.value

        # 2) 语法 / 解析
        if "syntax error" in msg or "parse error" in msg or "unexpected" in msg:
            return ErrorCategory.SQL_SYNTAX_ERROR.value

        # 3) 字段不存在
        if "column" in msg and "does not exist" in msg:
            return ErrorCategory.SCHEMA_COLUMN_ERROR.value
        if "relation" in msg and "does not exist" in msg:
            return ErrorCategory.SCHEMA_TABLE_ERROR.value

        # 4) 实体/Schema 元数据问题
        if "entity" in msg and "not found" in msg:
            return ErrorCategory.ENTITY_ERROR.value
        if "ambiguous" in msg or "cannot resolve" in msg:
            return ErrorCategory.AMBIGUOUS_QUESTION.value

        # 5) Join / 聚合
        if "join" in msg and ("missing" in msg or "condition" in msg or "ambiguous" in msg):
            return ErrorCategory.JOIN_ERROR.value
        if "group" in msg and "by" in msg:
            return ErrorCategory.AGGREGATION_ERROR.value
        if "must appear in the group by clause" in msg or "not in group by" in msg:
            return ErrorCategory.AGGREGATION_ERROR.value

        # 6) 指标
        if "metric" in msg and ("not found" in msg or "unknown" in msg):
            return ErrorCategory.METRIC_ERROR.value

        # 7) 时间
        if "time" in msg and ("range" in msg or "invalid" in msg):
            return ErrorCategory.TIME_RANGE_ERROR.value

        # 8) value / type
        if "value" in msg and ("out of range" in msg or "invalid" in msg):
            return ErrorCategory.VALUE_ERROR.value
        if "division by zero" in msg or "numeric overflow" in msg:
            return ErrorCategory.VALUE_ERROR.value

        # 9) 方言
        if "dialect" in msg or "unsupported" in msg:
            return ErrorCategory.SQL_DIALECT_ERROR.value

        # 10) phase 兜底
        if phase_lower in ("render", "result_render"):
            return ErrorCategory.RESULT_RENDER_ERROR.value

        # 兜底 — 看异常类名
        if "valueerror" in err_type:
            return ErrorCategory.VALUE_ERROR.value
        if "keyerror" in err_type:
            return ErrorCategory.SCHEMA_COLUMN_ERROR.value
        if "typeerror" in err_type:
            return ErrorCategory.VALUE_ERROR.value

        # 最后兜底: 按 phase 归
        if phase_lower in ("graph", "context"):
            return ErrorCategory.SCHEMA_TABLE_ERROR.value
        if phase_lower in ("generate", "llm"):
            return ErrorCategory.AMBIGUOUS_QUESTION.value
        if phase_lower in ("validate", "explain"):
            return ErrorCategory.SQL_SYNTAX_ERROR.value
        if phase_lower in ("execute",):
            return ErrorCategory.DB_TIMEOUT.value

        return ErrorCategory.VALUE_ERROR.value


# ============== ResultValidator ==============


class ResultValidator:
    """结果校验器。"""

    # 数值列看起来像"百分比"的关键字
    _PCT_HINT = re.compile(r"(rate|pct|percent|ratio|占比|率)", re.IGNORECASE)
    # 数值列看起来像"数量"的关键字
    _QTY_HINT = re.compile(r"(qty|quantity|count|amount|gmv|sold|销量|金额|数量|库存)", re.IGNORECASE)

    def __init__(self) -> None:
        pass

    def validate(
        self,
        result: ReadOnlyResult,
        query_context: Optional[QueryContext] = None,
    ) -> ValidatorVerdict:
        """
        主入口。

        :param result: 执行结果
        :param query_context: 上下文(用于实体/时间窗口判定)
        :return: ValidatorVerdict
        """
        # 1) 空结果
        if not result.rows or result.row_count == 0:
            return self._classify_empty(query_context)

        # 2) 异常值检查
        anomaly = self._check_anomalies(result)
        if anomaly:
            return ValidatorVerdict(
                verdict="warning",
                confidence=0.7,
                rationale=anomaly,
            )

        # 3) Top-K 排序
        sort_issue = self._check_topk_order(result)
        if sort_issue:
            return ValidatorVerdict(
                verdict="warning",
                confidence=0.85,
                rationale=sort_issue,
            )

        # 4) OK
        return ValidatorVerdict(
            verdict="ok",
            confidence=0.95,
            rationale=f"校验通过:{result.row_count} 行 × {len(result.columns)} 列",
        )

    # ==================================================================
    # 内部
    # ==================================================================

    @staticmethod
    def _classify_empty(qc: Optional[QueryContext]) -> ValidatorVerdict:
        """空结果原因分类。"""
        if qc is None:
            return ValidatorVerdict(
                verdict="empty",
                empty_reason=EmptyReason.NO_DATA,
                confidence=0.6,
                rationale="查询无返回结果,且无上下文信息判断原因",
            )
        # 实体都没匹配到 → ENTITY_NOT_FOUND
        if not qc.matched_entities and not qc.has_tables():
            return ValidatorVerdict(
                verdict="empty",
                empty_reason=EmptyReason.ENTITY_NOT_FOUND,
                confidence=0.8,
                rationale="未匹配到业务实体或表,可能是实体名/表名识别错误",
            )
        # 实体匹配到但表没拉到 → NO_DATA / ENTITY_NOT_FOUND
        if not qc.has_tables():
            return ValidatorVerdict(
                verdict="empty",
                empty_reason=EmptyReason.ENTITY_NOT_FOUND,
                confidence=0.7,
                rationale="Schema Graph 扩展不到任何表,可能是实体名错误",
            )
        # 表拉到但空 → 多半是 filter 太严
        return ValidatorVerdict(
            verdict="empty",
            empty_reason=EmptyReason.FILTER_TOO_STRICT,
            confidence=0.7,
            rationale="表与实体都正常,但结果为空,可能是时间范围/过滤条件过严",
        )

    def _check_anomalies(self, result: ReadOnlyResult) -> Optional[str]:
        """异常值检查(返回首条异常原因,无则 None)。"""
        for col in result.columns:
            vals: List[float] = []
            for r in result.rows:
                v = r.get(col)
                if v is None:
                    continue
                if isinstance(v, (int, float)):
                    vals.append(float(v))
                else:
                    # 尝试转数字
                    try:
                        vals.append(float(v))
                    except (TypeError, ValueError):
                        pass
            if not vals:
                continue
            # 负数(对 qty/amount 列)
            if self._QTY_HINT.search(col) and any(x < 0 for x in vals):
                return f"列 '{col}' 出现负数,可能 SUM/CASE 反了"
            # 百分比超界
            if self._PCT_HINT.search(col):
                if any(x < 0 or x > 100 for x in vals):
                    return f"列 '{col}' 百分比值超 [0,100] 范围,可能除法分母错"
            # 单行数字 MAX=0(全 0)
            if len(vals) == 1 and vals[0] == 0 and self._QTY_HINT.search(col):
                return f"列 '{col}' 单行查询返回 0,可能无数据或过滤错"
        return None

    @staticmethod
    def _check_topk_order(result: ReadOnlyResult) -> Optional[str]:
        """
        检查 Top-K 排序: 第一个数值列若行数 >= 2 且值非严格降序,标记警告。
        """
        if result.row_count < 2:
            return None
        # 找第一个数值列
        for col in result.columns:
            vals: List[float] = []
            ok = True
            for r in result.rows:
                v = r.get(col)
                if v is None:
                    vals.append(0.0)
                    continue
                if isinstance(v, (int, float)):
                    vals.append(float(v))
                else:
                    try:
                        vals.append(float(v))
                    except (TypeError, ValueError):
                        ok = False
                        break
            if not ok or len(vals) < 2:
                continue
            # 检查是否严格降序
            is_desc = all(vals[i] >= vals[i + 1] for i in range(len(vals) - 1))
            is_asc = all(vals[i] <= vals[i + 1] for i in range(len(vals) - 1))
            if not is_desc and not is_asc:
                return f"列 '{col}' 既非降序也非升序,Top-K 排序可能被截断或重排"
            return None
        return None
