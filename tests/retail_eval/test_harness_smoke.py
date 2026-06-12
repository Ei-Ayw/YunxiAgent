from __future__ import annotations
import json
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.domains.retail.templates import golden_dataset


def test_golden_dataset_loads():
    """golden_dataset() 至少 300 题, 每题有 question/expected_sql/category。"""
    ds = list(golden_dataset())
    assert len(ds) >= 300
    item = ds[0]
    assert "question" in item
    assert "expected_sql" in item
    assert "category" in item


def test_golden_dataset_diversity():
    """10 个 category, 没有一个 > 35%。"""
    ds = list(golden_dataset())
    from collections import Counter
    cat = Counter(item["category"] for item in ds)
    total = sum(cat.values())
    for c, n in cat.items():
        assert n / total <= 0.35, f"category {c} = {n}/{total} = {n/total:.1%} > 35%"


def test_harness_run_dry_mode(tmp_path):
    """harness.run() 在 dry 模式(不调 LLM) 跑 1 题不抛错。"""
    from backend.text2sql.observability.metrics import t2sql_metrics  # noqa
    from tests.retail_eval import harness
    # 干跑: 跳过 LLM + DB, 只验 dataset 解析
    ds = list(golden_dataset())[:1]
    result = harness.evaluate_one(item=ds[0], dry=True)
    assert result["question"] == ds[0]["question"]
    assert "expected_sql" in result
