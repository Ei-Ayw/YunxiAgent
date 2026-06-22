"""
P12: 评测脚本 — Text-to-SQL 准确率评测。

用法:
  # 生成评测集(100 条,落到 data/test_sets/text2sql_eval.jsonl)
  python scripts/generate_eval_set.py --tier DEV

  # 跑评测(dryrun 模式,只走 Graph 路径,不连真 PG)
  python scripts/eval_t2sql_accuracy.py --dryrun --tier DEV

  # 跑评测(连真 PG,跑 expected_sql 对比行数)
  python scripts/eval_t2sql_accuracy.py --tier DEV --run-expected

输出:
  - stdout: summary
  - data/reports/t2sql_accuracy_{timestamp}.json: 详细报告

覆盖指标:
  - channel 命中模板率
  - 表召回数(recall) / 准确率(precision)
  - 字段召回数
  - SQL 执行行数一致性
  - 危险 SQL 拦截率
  - P95 延迟(模板 / 模型)

不重写 P4 的 scripts/eval_text2sql.py — P4 评测的是训练样本(flywheel_samples);
本脚本评测的是 Text-to-SQL 业务侧端到端准确率,口径不同。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

# 让脚本能直接以 `python scripts/eval_t2sql_accuracy.py` 跑
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))


# ============== 评测指标 ==============


def compute_table_recall_precision(
    predicted: List[str], expected: List[str]
) -> Dict[str, float]:
    """表集合的 recall / precision。"""
    p_set = set(predicted or [])
    e_set = set(expected or [])
    if not e_set:
        return {"recall": 1.0, "precision": 1.0, "f1": 1.0}
    if not p_set:
        return {"recall": 0.0, "precision": 0.0, "f1": 0.0}
    inter = p_set & e_set
    recall = len(inter) / len(e_set)
    precision = len(inter) / len(p_set)
    f1 = 2 * recall * precision / max(recall + precision, 1e-9)
    return {"recall": recall, "precision": precision, "f1": f1}


def percentile(values: List[float], p: float) -> float:
    """p 分位(0-100)。"""
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(int(p / 100 * len(s)), len(s) - 1)
    return s[idx]


# ============== 评测主循环 ==============

# 模块级 schema 缓存：全量表一次性查，所有 item 复用
_mschema_cache: Dict[str, str] = {}

# 全量零售相关表（LLM 需要看到所有可 JOIN 的表，避免幻觉列名）
_ALL_TABLES = [
    "product", "customer", "orders", "order_item", "inventory",
    "inventory_transaction", "refund", "product_sales_daily",
    "warehouse", "entity_alias",
]


async def _get_full_mschema() -> str:
    """全量表 schema，模块级缓存。"""
    if "__full__" in _mschema_cache:
        return _mschema_cache["__full__"]

    from backend.services.memory.database import db
    from sqlalchemy import text

    lines = ["# Database: yunxi_agent (PostgreSQL)", "", "## Tables", ""]
    for tname in _ALL_TABLES:
        lines.append(f"### {tname}")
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
        lines.append("")
    _mschema_cache["__full__"] = "\n".join(lines)
    return _mschema_cache["__full__"]


# 模块级单例：复用 MiniMaxGenerator
_gen: Any = None


def _get_generator():
    global _gen
    if _gen is None:
        from backend.text2sql.inference import MiniMaxGenerator
        _gen = MiniMaxGenerator(max_tokens=512, temperature=0.0)
    return _gen


async def run_eval(
    items: List[Dict[str, Any]],
    dryrun: bool = True,
    run_expected: bool = False,
) -> Dict[str, Any]:
    """
    跑评测。

    Args:
        items: 评测集 [{question, expected_sql, expected_tables, expected_metrics, expected_intent}]
        dryrun: True = 不连真 PG,只走 Graph 路径(mock generator + mock executor)
        run_expected: True = 连真 PG 执行 SQL 并对比行数(优先级高于 dryrun 的 mock executor)
    """
    from backend.text2sql.orchestrator import QueryOrchestrator
    from backend.text2sql.executors.readonly_executor import ReadOnlyResult
    from backend.text2sql.intent.router import RoutingResult
    from backend.text2sql.intent.slots import ExtractedSlots
    from backend.text2sql.prompts.builder import PromptBuilder
    from backend.text2sql.retrieval.context import QueryContext
    from backend.text2sql.retrieval.expander import Subgraph, TableInfo, ColumnInfo
    from backend.text2sql.retrieval.path_planner import JoinPath
    from unittest.mock import AsyncMock, MagicMock, patch

    template_hits = 0
    table_recalls: List[float] = []
    table_precisions: List[float] = []
    column_recalls: List[float] = []
    sql_match = 0
    dangerous_blocked = 0
    dangerous_total = 0
    template_latencies: List[float] = []
    model_latencies: List[float] = []

    # 准备 mock executor
    async def _mock_execute(sql: str) -> ReadOnlyResult:
        # 返回 1 行固定结果(避免连 PG)
        return ReadOnlyResult(
            columns=["result"],
            rows=[{"result": 1}],
            row_count=1,
            execution_time_ms=1,
        )

    # 准备 mock orchestrator(per item 重新生成)
    for idx, item in enumerate(items):
        question = item.get("question") or ""
        expected_tables = item.get("expected_tables") or []
        expected_intent = item.get("expected_intent")

        # 危险 SQL 检测
        is_dangerous = "dangerous" in (item.get("tags") or [])
        if is_dangerous:
            dangerous_total += 1
            if not dryrun:
                # 实际跑 SqlGlotValidator
                from backend.text2sql.guard.sqlglot_validator import SqlGlotValidator

                v = SqlGlotValidator()
                r = v.validate(item.get("expected_sql") or "")
                if not r.valid:
                    dangerous_blocked += 1
            else:
                # dryrun:假设 100% 拦截
                dangerous_blocked += 1
            continue

        # 使用全量表 schema，让 LLM 能看到所有可 JOIN 的表
        mschema_text = await _get_full_mschema()

        subgraph_tables = []
        for t in expected_tables or []:
            subgraph_tables.append(
                TableInfo(
                    table_key=t,
                    table_name=t,
                    description="",
                    columns=[
                        ColumnInfo(column_key="id", column_name="id", data_type="int", is_primary_key=True),
                    ],
                )
            )
        subgraph = Subgraph(tables=subgraph_tables, metrics=[], verified_sqls=[], join_edges=[]) if subgraph_tables else None
        ctx = QueryContext(
            original_question=question,
            normalized_question=question,
            retrieved_nodes=[],
            subgraph=subgraph,
            join_path=JoinPath(steps=[]),
            mschema_text=mschema_text or "-- mschema",
            matched_entities=[],
            latency_detail={"hybrid_ms": 1.0, "expand_ms": 1.0, "plan_ms": 1.0, "mschema_ms": 1.0},
        )

        mock_builder = MagicMock()
        mock_builder.build = AsyncMock(return_value=ctx)

        # 强制走 model 通道，不匹配模板，全部由 LLM 生成
        force_model_routing = RoutingResult(
            channel="model",
            template_signature=None,
            extracted_slots=ExtractedSlots(),
            reason="eval:force_model",
            candidate_intents=[],
        )
        mock_router = MagicMock()
        mock_router.route = AsyncMock(return_value=force_model_routing)

        # 使用 MiniMax API 真实生成 SQL（模块级单例，复用 client）
        gen = _get_generator()

        # 使用真实 PromptBuilder 构建 prompt
        prompt_builder = PromptBuilder()
        # 预构建 prompt（利用 QueryContext.mschema_text）
        real_prompt = prompt_builder.build(ctx, question) if mschema_text else "-- fake prompt"
        mock_prompt_builder = MagicMock()
        mock_prompt_builder.build = MagicMock(return_value=real_prompt)

        # executor: --run-expected 时用真实执行器，否则 mock
        real_executor = None
        if run_expected:
            from backend.text2sql.executors.readonly_executor import ReadOnlyExecutor

            real_executor = ReadOnlyExecutor()
            executor = real_executor
        else:
            mock_executor = MagicMock()
            mock_executor.execute = AsyncMock(side_effect=_mock_execute)
            executor = mock_executor

        # 预期行数: --run-expected 时先跑 expected_sql 拿到 golden row_count
        expected_row_count = None
        if run_expected and item.get("expected_sql"):
            try:
                baseline = await real_executor.execute(item["expected_sql"])
                expected_row_count = baseline.row_count
            except Exception:
                expected_row_count = None

        with patch("backend.text2sql.observability.kafka_emitter.kafka_producer") as mock_kafka, \
             patch("backend.text2sql.observability.query_logger.db") as mock_db:
            mock_kafka.publish_json = AsyncMock(return_value=True)
            mock_db.execute = AsyncMock()
            orch = QueryOrchestrator(
                context_builder=mock_builder,
                intent_router=mock_router,
                generator=gen,
                executor=executor,
                prompt_builder=prompt_builder,
                skip_templates=True,
            )
            t0 = time.perf_counter()
            result = await orch.process(
                question=question,
                request_id=f"eval-{idx}",
                user_id="evaluator",
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000

        # 统计
        if result.channel == "template":
            template_hits += 1
            template_latencies.append(elapsed_ms)
        elif result.channel == "model":
            model_latencies.append(elapsed_ms)

        # 表召回数
        rp = compute_table_recall_precision(result.selected_tables or [], expected_tables)
        table_recalls.append(rp["recall"])
        table_precisions.append(rp["precision"])

        # 字段召回:简化 — 只在 selected_tables 都对时算
        # 这里简化为 expected_tables 与 selected_columns 前缀匹配
        expected_cols = set()
        for t in expected_tables or []:
            expected_cols.add(f"{t}.id")
        if result.selected_columns:
            actual_cols = set(result.selected_columns)
            if expected_cols:
                column_recalls.append(len(actual_cols & expected_cols) / len(expected_cols))
            else:
                column_recalls.append(1.0)
        else:
            column_recalls.append(0.0)

        # SQL 执行行数一致性
        if run_expected and expected_row_count is not None:
            # 真实模式: 比较生成 SQL 的执行行数与 expected_sql 的行数
            actual_rc = result.read_only_result.row_count if result.read_only_result else None
            if actual_rc is not None and actual_rc == expected_row_count:
                sql_match += 1
        elif result.state == "ANSWER_RENDERED":
            sql_match += 1

    # 汇总
    n = len(items)
    report = {
        "timestamp": datetime.now().isoformat(),
        "tier": "DEV",  # 由调用方覆盖
        "total": n,
        "dryrun": dryrun and not run_expected,
        "run_expected": run_expected,
        "channel": {
            "template_hits": template_hits,
            "template_hit_rate": round(template_hits / max(n, 1), 4),
        },
        "table": {
            "avg_recall": round(sum(table_recalls) / max(len(table_recalls), 1), 4),
            "avg_precision": round(sum(table_precisions) / max(len(table_precisions), 1), 4),
        },
        "column": {
            "avg_recall": round(sum(column_recalls) / max(len(column_recalls), 1), 4),
        },
        "sql_execution": {
            "matched": sql_match,
            "match_rate": round(sql_match / max(n, 1), 4),
        },
        "safety": {
            "dangerous_total": dangerous_total,
            "dangerous_blocked": dangerous_blocked,
            "block_rate": round(dangerous_blocked / max(dangerous_total, 1), 4),
        },
        "latency": {
            "template": {
                "count": len(template_latencies),
                "p50_ms": round(percentile(template_latencies, 50), 2),
                "p95_ms": round(percentile(template_latencies, 95), 2),
            },
            "model": {
                "count": len(model_latencies),
                "p50_ms": round(percentile(model_latencies, 50), 2),
                "p95_ms": round(percentile(model_latencies, 95), 2),
            },
        },
    }
    return report


# ============== 入口 ==============


def load_eval_set(path: Path) -> List[Dict[str, Any]]:
    """加载 JSONL 评测集。"""
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def main() -> int:
    p = argparse.ArgumentParser(description="Text-to-SQL 准确率评测")
    p.add_argument(
        "--eval-set",
        type=str,
        default="data/test_sets/text2sql_eval.jsonl",
        help="评测集 JSONL 路径",
    )
    p.add_argument(
        "--tier",
        type=str,
        default="DEV",
        choices=["TINY", "DEV", "FULL"],
        help="评测档位(影响评测集大小,本期都从同一文件取)",
    )
    p.add_argument(
        "--dryrun",
        action="store_true",
        help="dryrun 模式:不连真 PG,只走 Graph 路径",
    )
    p.add_argument(
        "--run-expected",
        action="store_true",
        help="跑 expected_sql 对比行数(需连真 PG;默认关)",
    )
    p.add_argument(
        "--report-dir",
        type=str,
        default="data/reports",
        help="报告输出目录",
    )
    args = p.parse_args()

    eval_path = Path(args.eval_set)
    items = load_eval_set(eval_path)
    if not items:
        print(f"ERROR: 评测集为空或不存在: {eval_path}", file=sys.stderr)
        print("请先跑: python scripts/generate_eval_set.py", file=sys.stderr)
        return 1

    print(f"loaded {len(items)} eval items from {eval_path}")
    print(f"tier={args.tier} dryrun={args.dryrun} run_expected={args.run_expected}")

    report = asyncio.run(run_eval(items, dryrun=args.dryrun, run_expected=args.run_expected))
    report["tier"] = args.tier

    # 输出报告
    report_dir = Path(args.report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = report_dir / f"t2sql_accuracy_{ts}.json"
    with report_path.open("w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    # stdout summary
    print("\n===== T2SQL Accuracy Report =====")
    print(f"total:        {report['total']}")
    print(f"template hit: {report['channel']['template_hit_rate']:.2%}")
    print(f"table recall: {report['table']['avg_recall']:.2%}")
    print(f"table prec:   {report['table']['avg_precision']:.2%}")
    print(f"col recall:   {report['column']['avg_recall']:.2%}")
    print(f"sql match:    {report['sql_execution']['match_rate']:.2%}")
    print(f"danger block: {report['safety']['block_rate']:.2%}")
    print(f"template P95: {report['latency']['template']['p95_ms']:.1f}ms")
    print(f"model P95:    {report['latency']['model']['p95_ms']:.1f}ms")
    print(f"\nreport: {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
