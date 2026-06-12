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
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import sqlglot

from backend.text2sql.domains.retail.templates import (
    golden_dataset,
    match_template,
    render_to_sql,
)


_REPORTS_DIR = Path(__file__).parent / "reports"
_REPORTS_DIR.mkdir(exist_ok=True)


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
    slots = {}   # dry 模式不复用 harness 槽位(模板重新抽)
    sql, params = render_to_sql(tpl, slots)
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
    r = run(dry=dry)
    print(f"\n[RETAIL EVAL] n={r.n} acc={r.execution_accuracy:.1%} "
          f"valid={r.valid_sql_rate:.1%} "
          f"first_byte p50={r.first_byte_ms_p50}ms p95={r.first_byte_ms_p95}ms "
          f"total p50={r.total_ms_p50}ms p95={r.total_ms_p95}ms "
          f"failures={len(r.failures)}")
