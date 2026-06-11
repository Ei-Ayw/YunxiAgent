"""
P10: dev_smoke_t2sql.py — Text-to-SQL 端到端冒烟脚本。

用法:
  python scripts/dev_smoke_t2sql.py --question "iPhone 15 销量"
  python scripts/dev_smoke_t2sql.py --question "..." --mock-db
  python scripts/dev_smoke_t2sql.py --question "..." --load-graph /path/snapshot.json

不连真 PG / 真 MLX / 真 Kafka:用 mock 走全链路,验证 7 步状态机能跑通。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

# 把项目根加进 path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.text2sql.orchestrator import (
    QueryOrchestrator,
    QueryOrchestratorResult,
    query_orchestrator,
)
from backend.text2sql.retrieval.context import (
    MatchedEntity,
    QueryContext,
    QueryContextBuilder,
)
from backend.text2sql.retrieval.expander import Subgraph, TableInfo
from backend.text2sql.retrieval.hybrid_retriever import RetrievedNode


# ============== Mock 组件 ==============


class MockRetriever:
    """Mock HybridRetriever — 固定返一个 product 节点。"""

    async def search(self, question: str, top_k: int = 30, **kwargs: Any) -> List[RetrievedNode]:
        return [
            RetrievedNode(
                node_id=1,
                node_type="TABLE",
                node_key="product",
                node_name="商品表",
                description="product",
                score=0.95,
                match_sources=["kw"],
                metadata={
                    "entity_type": "product_name",
                    "raw_text": "iPhone 15",
                    "canonical_value": "iPhone 15",
                    "entity_id": 1,
                    "confidence": 0.95,
                },
            )
        ]


class MockExpander:
    """Mock SubgraphExpander — 固定返 product 子图。"""

    def expand(self, seeds: List[RetrievedNode], hops: int = 2, max_nodes: int = 50) -> Subgraph:
        return Subgraph(
            tables=[
                TableInfo(
                    table_key="product",
                    table_name="product",
                    description="商品主表",
                    columns=[],
                ),
            ],
            metrics=[],
            verified_sqls=[],
            join_edges=[],
        )


def make_mock_context_builder() -> QueryContextBuilder:
    return QueryContextBuilder(
        hybrid_retriever=MockRetriever(),  # type: ignore[arg-type]
        expander=MockExpander(),
    )


# ============== Stage 进度回调 ==============


def make_progress_logger() -> Any:
    """返一个会打 stage 进度的事件回调(替代 SSE 流式观察)。"""
    last_state: Dict[str, str] = {"state": "INIT"}

    def _on_stage(result: QueryOrchestratorResult) -> None:
        s = result.state
        if s == last_state["state"]:
            return
        last_state["state"] = s
        ms = (result.latency_detail or {}).get("total_ms", 0)
        print(f"[STAGE] {s:25s} (total {ms:.0f}ms)", flush=True)

    return _on_stage


# ============== Main ==============


async def run_smoke(
    question: str,
    mock_db: bool,
    load_graph: Optional[str],
) -> int:
    """跑端到端 + 打印。"""
    print(f"=== Text-to-SQL 冒烟测试 ===", flush=True)
    print(f"question : {question}", flush=True)
    print(f"mock_db  : {mock_db}", flush=True)
    print(f"load_graph: {load_graph or '(none)'}", flush=True)
    print(flush=True)

    # 构造 orchestrator
    orchestrator = QueryOrchestrator()
    if mock_db or load_graph is None:
        orchestrator.context_builder = make_mock_context_builder()
    elif load_graph:
        # 简单 json 读 subgraph
        try:
            with open(load_graph, "r", encoding="utf-8") as f:
                raw = json.load(f)
            # 不做完整反序列化,只用一个轻量 mock
            print(f"[INFO] load_graph 暂走 mock 兜底 ({load_graph})", flush=True)
            orchestrator.context_builder = make_mock_context_builder()
        except Exception as e:
            print(f"[WARN] load_graph 失败,降级 mock: {e}", flush=True)
            orchestrator.context_builder = make_mock_context_builder()

    request_id = f"smoke-{int(time.time())}-{uuid.uuid4().hex[:6]}"
    user_id = "smoke-user"
    t0 = time.perf_counter()
    result = await orchestrator.process(
        question=question,
        request_id=request_id,
        user_id=user_id,
    )
    total_ms = int((time.perf_counter() - t0) * 1000)

    # 打印 stage 链
    print("--- 状态机走过的 stage ---", flush=True)
    seen = set()
    # 按 latency_detail 顺序打印已知 key
    for k in ("normalize_ms", "graph_ms", "generate_ms", "validate_ms", "execute_ms", "validate_result_ms", "render_ms", "total_ms"):
        v = (result.latency_detail or {}).get(k)
        if v is not None:
            print(f"  {k:25s} = {v:>8.1f} ms", flush=True)
    print(flush=True)

    print(f"--- 关键输出 ---", flush=True)
    print(f"state           : {result.state}", flush=True)
    print(f"channel         : {result.channel}", flush=True)
    print(f"generated_sql   : {result.generated_sql[:120]}", flush=True)
    print(f"final_sql       : {result.final_sql[:120]}", flush=True)
    print(f"error_type      : {result.error_type}", flush=True)
    print(f"error_message   : {(result.error_message or '')[:200]}", flush=True)
    print(f"repair_attempt  : {result.repair_attempt}", flush=True)
    print(f"selected_tables : {result.selected_tables[:5]}", flush=True)
    print(f"verdict         : {result.verdict.verdict} ({result.verdict.confidence:.2f}) — {result.verdict.rationale[:100]}", flush=True)
    print(f"total wall-time : {total_ms} ms", flush=True)
    print(flush=True)

    if result.read_only_result is not None:
        ro = result.read_only_result
        print(f"--- 执行结果 ---", flush=True)
        print(f"row_count       : {ro.row_count}", flush=True)
        print(f"truncated       : {ro.truncated}", flush=True)
        print(f"exec_time_ms    : {ro.execution_time_ms}", flush=True)
        print(f"summary         : {ro.summary[:200]}", flush=True)
        if ro.rows:
            print(f"first_row       : {ro.rows[0]}", flush=True)
        print(flush=True)

    if result.rendered is not None:
        print(f"--- 客服回复 ---", flush=True)
        print(result.rendered.text, flush=True)
        print(flush=True)

    print(f"--- 退出 ---", flush=True)
    if result.state == "ANSWER_RENDERED":
        print("OK (full success)", flush=True)
        return 0
    elif result.error_type:
        print(f"DEGRADED (error_type={result.error_type})", flush=True)
        return 1
    else:
        print(f"PARTIAL (state={result.state})", flush=True)
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Text-to-SQL 端到端冒烟")
    parser.add_argument("--question", type=str, default="iPhone 15 Pro Max 还有多少库存", help="用户问题")
    parser.add_argument("--mock-db", action="store_true", help="用 mock db(默认开)")
    parser.add_argument("--load-graph", type=str, default=None, help="加载 graph snapshot(json)")
    args = parser.parse_args()
    return asyncio.run(run_smoke(args.question, args.mock_db, args.load_graph))


if __name__ == "__main__":
    sys.exit(main())
