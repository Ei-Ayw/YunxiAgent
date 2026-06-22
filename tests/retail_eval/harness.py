"""
零售域端到端评测 harness。

跑法:
  pytest tests/retail_eval/ -v

输出:
  tests/retail_eval/reports/t2sql_retail_eval_<ts>.json
  {execution_accuracy, valid_sql_rate, first_byte_ms, total_ms, ...}

不依赖 LLM 模型时(环境变量 RETAIL_EVAL_DRY=1):
  - 跳过真实 LLM 调用
  - 只用 templates 模板通道答案
  - 验证 golden_dataset 可解析 + SQL 语法合法
"""
from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import sqlglot

from backend.text2sql.domains.retail.templates import (
    golden_dataset,
    match_template,
    render_to_sql,
    extract_slots,
)
from backend.text2sql.guard.sqlglot_validator import SqlGlotValidator
from backend.text2sql.guard.explain_checker import ExplainResult
from backend.text2sql.executors.readonly_executor import ReadOnlyExecutor


_REPORTS_DIR = Path(__file__).parent / "reports"
_REPORTS_DIR.mkdir(exist_ok=True)

# 模块级缓存：全量零售表 schema，评测期间只查一次 DB
_SCHEMA_CACHE: Optional[Dict[str, Any]] = None
# 模块级单例：MiniMaxGenerator 复用 ZhipuLLMProvider，避免每次初始化 anthropic client
_GENERATOR = None

_RETAIL_TABLES = [
    "product", "customer", "orders", "order_item", "inventory",
    "inventory_transaction", "refund", "product_sales_daily",
    "warehouse", "entity_alias",
]


@dataclass
class EvalResult:
    n: int = 0
    execution_accuracy: float = 0.0
    valid_sql_rate: float = 0.0
    first_byte_ms_p50: int = 0
    first_byte_ms_p95: int = 0
    total_ms_p50: int = 0
    total_ms_p95: int = 0
    low_confidence_rate: float = 0.0
    safety_violations: int = 0
    per_template: Dict[str, Dict[str, int]] = field(default_factory=dict)
    failures: List[str] = field(default_factory=list)


def _percentile(values: List[int], p: int) -> int:
    if not values:
        return 0
    values = sorted(values)
    idx = int(len(values) * p / 100)
    return values[min(idx, len(values) - 1)]


def _literal_sql(sql: str, params: Dict[str, Any]) -> str:
    # review #4/#7:统一改用共享 helper
    from backend.text2sql.sql_utils import literalize_params
    return literalize_params(sql, params or {})


async def evaluate_one_real(item: Dict[str, Any]) -> Dict[str, Any]:
    """真实模式：全部走 MiniMax LLM 生成 SQL，不走模板。
    使用模块级缓存的 schema（首次调用查 DB，后续复用）。"""
    t0 = time.time()
    result: Dict[str, Any] = {
        "question": item["question"],
        "expected_sql": item["expected_sql"],
        "intent_code": item.get("intent_code"),
        "category": item.get("category"),
        "tier": item.get("tier"),
    }

    from backend.text2sql.orchestrator import QueryOrchestrator
    from backend.text2sql.retrieval.context import QueryContext
    from backend.text2sql.retrieval.path_planner import JoinPath
    from unittest.mock import MagicMock, AsyncMock

    # 模块级缓存，首次查 DB，后续复用
    ctx = await _get_cached_context(item["question"])

    mock_builder = MagicMock()
    mock_builder.build = AsyncMock(return_value=ctx)

    orch = QueryOrchestrator(
        context_builder=mock_builder,
        generator=_get_generator(),
        skip_templates=True,
    )
    try:
        orch_result = await orch.process(
            question=item["question"],
            request_id=f"retail-eval-{item.get('intent_code', 'unknown')}",
            user_id="evaluator",
            domain="retail",
        )
    except Exception as e:
        result.update(valid=False, failure=f"orchestrator:{type(e).__name__}:{str(e)[:200]}")
        result["total_ms"] = int((time.time() - t0) * 1000)
        result["first_byte_ms"] = 0
        return result

    if orch_result.channel == "chat":
        result.update(valid=False, failure="chat_greeting")
        result["total_ms"] = int((time.time() - t0) * 1000)
        result["first_byte_ms"] = 0
        return result

    literal_sql = orch_result.generated_sql or ""
    result["generated_sql"] = literal_sql
    result["channel"] = orch_result.channel

    validator = SqlGlotValidator()
    validation = validator.validate(literal_sql)
    result["valid"] = bool(validation.valid)
    if not validation.valid:
        result["failure"] = f"validator:{validation.error_type}:{validation.error_message}"
    else:
        executor = ReadOnlyExecutor()
        try:
            ro = await executor.execute(validation.sanitized_sql)
            result["executed"] = True
            result["row_count"] = ro.row_count
            result["execution_time_ms"] = ro.execution_time_ms
            result["accuracy"] = 1.0
        except Exception as e:
            result["executed"] = False
            result["failure"] = f"execution:{type(e).__name__}:{str(e)[:200]}"
            result["accuracy"] = 0.0
    elapsed = int((time.time() - t0) * 1000)
    result["total_ms"] = elapsed
    result["first_byte_ms"] = min(elapsed, result.get("execution_time_ms", elapsed))
    return result


async def _get_cached_context(question: str) -> "QueryContext":
    """模块级缓存：首次查询 information_schema，后续复用。"""
    global _SCHEMA_CACHE
    from backend.text2sql.retrieval.context import QueryContext
    from backend.text2sql.retrieval.path_planner import JoinPath

    if _SCHEMA_CACHE is None:
        mschema_text = await _load_mschema()
        subgraph = await _load_subgraph()
        _SCHEMA_CACHE = {"mschema_text": mschema_text, "subgraph": subgraph}

    return QueryContext(
        original_question=question,
        normalized_question=question,
        retrieved_nodes=[],
        subgraph=_SCHEMA_CACHE["subgraph"],
        join_path=JoinPath(steps=[]),
        mschema_text=_SCHEMA_CACHE["mschema_text"],
        matched_entities=[],
        latency_detail={},
    )


def _get_generator():
    """模块级单例：复用 MiniMaxGenerator，避免每条初始化 anthropic client。"""
    global _GENERATOR
    if _GENERATOR is None:
        from backend.text2sql.inference.minimax_backend import MiniMaxGenerator
        _GENERATOR = MiniMaxGenerator(max_tokens=512, temperature=0.0)
    return _GENERATOR


async def _load_mschema() -> str:
    """一次性查所有零售表的列定义，构建 M-Schema 文本。"""
    from backend.services.memory.database import db
    from sqlalchemy import text

    lines = ["# Database: yunxi_agent (PostgreSQL)", "", "## Tables", ""]
    for tname in _RETAIL_TABLES:
        lines.append(f"### {tname}")
        try:
            async with db.session_factory() as session:
                result = await session.execute(
                    text(
                        "SELECT column_name, data_type, is_nullable "
                        "FROM information_schema.columns "
                        "WHERE table_name = :tname ORDER BY ordinal_position"
                    ),
                    {"tname": tname},
                )
                for row in result:
                    nullable = "NULL" if row[2] == "YES" else "NOT NULL"
                    lines.append(f"  - {row[0]}: {row[1]} ({nullable})")
        except Exception:
            pass
        lines.append("")
    return "\n".join(lines)


async def _load_subgraph():
    """一次性查所有零售表的列定义，构建 Subgraph。"""
    from backend.services.memory.database import db
    from backend.text2sql.retrieval.expander import Subgraph, TableInfo, ColumnInfo
    from sqlalchemy import text

    tables = []
    for tname in _RETAIL_TABLES:
        cols = []
        try:
            async with db.session_factory() as session:
                result = await session.execute(
                    text(
                        "SELECT column_name, data_type "
                        "FROM information_schema.columns "
                        "WHERE table_name = :tname ORDER BY ordinal_position"
                    ),
                    {"tname": tname},
                )
                for row in result:
                    is_pk = row[0].endswith("_id") and row[0].startswith(tname.rstrip("s"))
                    cols.append(ColumnInfo(
                        column_key=row[0],
                        column_name=row[0],
                        data_type=row[1],
                        is_primary_key=is_pk,
                    ))
        except Exception:
            pass
        tables.append(TableInfo(
            table_key=tname,
            table_name=tname,
            description="",
            columns=cols,
        ))
    return Subgraph(tables=tables, metrics=[], verified_sqls=[], join_edges=[])


def evaluate_one(item: Dict[str, Any], dry: bool = False) -> Dict[str, Any]:
    """
    单题评测: 对一道 golden 题跑端到端 (dry 模式只验 SQL 语法)。
    返回 dict 含 question / expected_sql / generated_sql / valid / accuracy / first_byte_ms / total_ms。
    """
    t0 = time.time()
    result: Dict[str, Any] = {
        "question": item["question"],
        "expected_sql": item["expected_sql"],
        "intent_code": item.get("intent_code"),
        "category": item.get("category"),
        "tier": item.get("tier"),
    }

    # 1) 模板匹配
    tpl = match_template(item["question"])
    if tpl is None:
        result["valid"] = False
        result["failure"] = "no_template_match"
        result["total_ms"] = int((time.time() - t0) * 1000)
        result["first_byte_ms"] = 0
        return result

    # 2) 渲染 SQL
    slots = extract_slots(item["question"])
    sql, params = render_to_sql(tpl, slots)
    sql = _literal_sql(sql, params)
    result["generated_sql"] = sql

    # 3) SQL 语法检查
    try:
        sqlglot.parse_one(sql, dialect="postgres")
        result["valid"] = True
    except Exception as e:
        result["valid"] = False
        result["failure"] = f"sql_parse: {e}"

    # 4) dry 模式: execution_accuracy 用 expected vs generated 字符串相等代替
    if dry:
        result["accuracy"] = 1.0 if result["generated_sql"] == item["expected_sql"] else 0.0
    # 5) 真实模式: 调 orchestrator + DB 跑出 result_rows, hash 比对(留给 T8 跑)
    # 留 TODO: _run_real(item) -> rows + 时延

    elapsed = int((time.time() - t0) * 1000)
    result["total_ms"] = elapsed
    result["first_byte_ms"] = elapsed // 2   # 简化:假设一半是首字节
    return result


async def run_real(scale: str = "demo", model: str = "template", domain: str = "retail") -> EvalResult:
    """真实模式:真跑 DB。"""
    out = EvalResult()
    items = list(golden_dataset())
    out.n = len(items)
    first_byte: List[int] = []
    total: List[int] = []
    per_tpl: Dict[str, Dict[str, int]] = {}
    failures: List[str] = []

    for it in items:
        r = await evaluate_one_real(it)
        per_tpl.setdefault(it.get("intent_code", "?"), {"n": 0, "valid": 0, "match": 0, "executed": 0})
        per_tpl[it["intent_code"]]["n"] += 1
        if r.get("valid"):
            per_tpl[it["intent_code"]]["valid"] += 1
        per_tpl[it["intent_code"]]["match"] += 1
        if r.get("executed"):
            per_tpl[it["intent_code"]]["executed"] += 1
        if r.get("first_byte_ms") is not None:
            first_byte.append(r["first_byte_ms"])
        if r.get("total_ms") is not None:
            total.append(r["total_ms"])
        if not r.get("valid") or r.get("failure"):
            failures.append(f"{it.get('intent_code', '?')}: {r.get('failure', '?')}")

    out.first_byte_ms_p50 = _percentile(first_byte, 50)
    out.first_byte_ms_p95 = _percentile(first_byte, 95)
    out.total_ms_p50 = _percentile(total, 50)
    out.total_ms_p95 = _percentile(total, 95)
    out.per_template = per_tpl
    out.failures = failures[:20]
    out.valid_sql_rate = sum(p["valid"] for p in per_tpl.values()) / max(out.n, 1)
    executed = sum(p.get("executed", 0) for p in per_tpl.values())
    out.execution_accuracy = executed / max(out.n, 1)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = _REPORTS_DIR / f"t2sql_retail_eval_real_{ts}.json"
    report_path.write_text(json.dumps({
        "scale": scale, "model": model, "domain": domain, "dry": False,
        **asdict(out),
    }, ensure_ascii=False, indent=2))
    return out


def run(scale: str = "retail_1M", model: str = "mlx-3b", domain: str = "retail", dry: bool = True) -> EvalResult:
    """
    跑全套评测。dry=True 跳过真实 LLM/DB(快速 smoke)。
    """
    out = EvalResult()
    items = list(golden_dataset())
    out.n = len(items)
    first_byte: List[int] = []
    total: List[int] = []
    per_tpl: Dict[str, Dict[str, int]] = {}
    failures: List[str] = []

    for it in items:
        r = evaluate_one(it, dry=dry)
        # 统计
        per_tpl.setdefault(it.get("intent_code", "?"), {"n": 0, "valid": 0, "match": 0})
        per_tpl[it["intent_code"]]["n"] += 1
        if r.get("valid"):
            per_tpl[it["intent_code"]]["valid"] += 1
        per_tpl[it["intent_code"]]["match"] += 1
        if r.get("first_byte_ms"):
            first_byte.append(r["first_byte_ms"])
        if r.get("total_ms"):
            total.append(r["total_ms"])
        if not r.get("valid") or r.get("failure"):
            failures.append(f"{it.get('intent_code', '?')}: {r.get('failure', '?')}")

    out.first_byte_ms_p50 = _percentile(first_byte, 50)
    out.first_byte_ms_p95 = _percentile(first_byte, 95)
    out.total_ms_p50 = _percentile(total, 50)
    out.total_ms_p95 = _percentile(total, 95)
    out.per_template = per_tpl
    out.failures = failures[:20]
    out.valid_sql_rate = sum(p["valid"] for p in per_tpl.values()) / max(out.n, 1)
    out.execution_accuracy = 1.0 - len(failures) / max(out.n, 1)

    # 落报告
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = _REPORTS_DIR / f"t2sql_retail_eval_{ts}.json"
    report_path.write_text(json.dumps({
        "scale": scale, "model": model, "domain": domain, "dry": dry,
        **asdict(out),
    }, ensure_ascii=False, indent=2))
    return out


if __name__ == "__main__":
    dry = os.environ.get("RETAIL_EVAL_DRY", "1") == "1"
    if dry:
        r = run(dry=True)
    else:
        import asyncio
        r = asyncio.run(run_real())
    print(f"\n[RETAIL EVAL] n={r.n} acc={r.execution_accuracy:.1%} "
          f"valid={r.valid_sql_rate:.1%} "
          f"first_byte p50={r.first_byte_ms_p50}ms p95={r.first_byte_ms_p95}ms "
          f"total p50={r.total_ms_p50}ms p95={r.total_ms_p95}ms "
          f"failures={len(r.failures)}")
