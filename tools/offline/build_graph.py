#!/usr/bin/env python3
"""
P8-A: Graph 离线构建 CLI 入口。

用法:
    python scripts/build_graph.py [--tier DEV] [--with-metrics] [--with-aliases] [--snapshot-path data/graph_snapshots/v1.json]

退出码:
    0 = 成功
    1 = 构建异常
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from typing import Optional

# 让脚本能直接以 `python tools/offline/build_graph.py` 跑
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from backend.core.logger import logger
from tools.offline.graph.builder import GraphBuilder
from tools.offline.graph.exporter import graph_memory


def fmt_track(stage: str, msg: str) -> str:
    """P0 风格进度日志(Stage|消息)。"""
    return f"[{stage}] {msg}"


def _default_snapshot_path(tier: str) -> str:
    return os.path.join(_ROOT, "data", "graph_snapshots", f"{tier.lower()}.json")


async def main_async(
    tier: str,
    with_metrics: bool,
    with_aliases: bool,
    snapshot_path: Optional[str],
) -> int:
    snap = snapshot_path or _default_snapshot_path(tier)
    logger.info(fmt_track("P8", f"开始构建 Graph tier={tier} with_metrics={with_metrics} with_aliases={with_aliases}"))

    builder = GraphBuilder()
    try:
        result = await builder.build_all(
            include_metrics=with_metrics,
            include_aliases=with_aliases,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception(fmt_track("P8", f"build_all 失败: {exc}"))
        return 1

    logger.info(
        fmt_track(
            "P8",
            f"build_all 完成 nodes={result.get('nodes')} edges={result.get('edges')} version={result.get('version')}",
        )
    )

    # 加载到内存
    g = await graph_memory.load_to_memory(enabled_only=True)
    logger.info(fmt_track("P8", f"load_to_memory nodes={g.number_of_nodes()} edges={g.number_of_edges()}"))

    # 写快照
    try:
        graph_memory.dump_json(snap)
        logger.info(fmt_track("P8", f"快照写入 {snap}"))
    except Exception as exc:  # noqa: BLE001
        logger.warning(fmt_track("P8", f"快照写入失败: {exc}"))

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="P8-A Graph 离线构建")
    parser.add_argument("--tier", default="DEV", choices=["DEV", "STAGING", "PROD"], help="环境档位")
    parser.add_argument("--with-metrics", action="store_true", help="加载业务指标 YAML")
    parser.add_argument("--with-aliases", action="store_true", help="生成商品别名")
    parser.add_argument("--snapshot-path", default=None, help="快照输出路径,默认 data/graph_snapshots/{tier}.json")
    args = parser.parse_args()

    return asyncio.run(
        main_async(
            tier=args.tier,
            with_metrics=args.with_metrics,
            with_aliases=args.with_aliases,
            snapshot_path=args.snapshot_path,
        )
    )


if __name__ == "__main__":
    sys.exit(main())
