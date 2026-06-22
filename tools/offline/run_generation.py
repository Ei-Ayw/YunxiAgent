"""
P7: 数据生成启动脚本

用法:
  python scripts/run_generation.py --tier DEV [--with-amazon] [--no-clear]
  python scripts/run_generation.py --tier TINY --no-clear
  python scripts/run_generation.py --tier FULL
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path

# 把项目根加进 sys.path,这样直接 `python tools/offline/run_generation.py` 也能 import
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from tools.offline.generation.config import GenerationTier
from tools.offline.generation.orchestrator import run_generation
from tools.offline.generation.validator import validate

# fmt_track 内联 (原 backend.core.obs)
def fmt_track(track: str, msg: str) -> str:
    _PREFIX = {"P7": "P7-GENERATION"}
    return f"[{_PREFIX.get(track, track)}] {msg}"


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
)
logger = logging.getLogger("yunxi.p7.cli")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="P7 数据生成器启动脚本")
    p.add_argument(
        "--tier",
        type=str,
        default="DEV",
        choices=[t.value for t in GenerationTier],
        help="档位:TINY/DEV/STAGING/FULL",
    )
    p.add_argument(
        "--with-amazon",
        action="store_true",
        help="是否拉取 Amazon Reviews 2023 子集(网络不通时跳过)",
    )
    p.add_argument(
        "--no-clear",
        action="store_true",
        help="不清表(在已有数据上追加,慎用)",
    )
    p.add_argument(
        "--skip-validate",
        action="store_true",
        help="跳过校验(节省时间)",
    )
    return p.parse_args()


async def main() -> None:
    args = parse_args()
    tier = GenerationTier(args.tier)
    logger.info(fmt_track("P7", f"CLI 启动: tier={tier.value} with_amazon={args.with_amazon} clear={not args.no_clear}"))
    t0 = time.time()
    stats = await run_generation(
        tier=tier,
        with_amazon=args.with_amazon,
        clear=not args.no_clear,
    )
    logger.info(fmt_track("P7", f"生成完毕,stats={json.dumps(stats, ensure_ascii=False, default=str)}"))
    if not args.skip_validate:
        logger.info(fmt_track("P7", "开始校验..."))
        vres = await validate(tier)
        logger.info(fmt_track("P7", f"校验结果: {json.dumps(vres, ensure_ascii=False, default=str)}"))
    dt = time.time() - t0
    logger.info(fmt_track("P7", f"全部完成,总耗时 {dt:.1f}s"))


if __name__ == "__main__":
    asyncio.run(main())
