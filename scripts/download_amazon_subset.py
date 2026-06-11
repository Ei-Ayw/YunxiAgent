"""
P7: Amazon Reviews 2023 子集下载脚本

策略:
  - 只下相关类别的商品元数据 + 抽样 60 万商品记录
  - 用 HuggingFace `huggingface_hub` 拉 McAuley-Lab/Amazon-Reviews-2023 数据集
  - 落到 data/mock_catalog/raw/amazon_*.jsonl
  - 写一条 data_source_registry 记录

降级:若 huggingface_hub 不可用 / 网络失败,提供 --no-amazon 跳过入口
(由 orchestrator 检测,本期 orchestrator 已支持 with_amazon=False)

注意:
  - Amazon Reviews 2023 数据集结构由 meta_<category> 文件 + reviews_<category> 文件组成
  - 我们只取 meta_<category> 中的商品元数据,做"商品标题/描述/分类/品牌/价格参考"
  - 抽样 60 万条:每个类别按比例
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Iterator

# 项目根入 path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
)
logger = logging.getLogger("yunxi.p7.amazon")


# 相关类别(本项目用到的 10 个,对应方案 §17 选定的 10 类)
TARGET_CATEGORIES = [
    "Cell_Phones_and_Accessories",          # 手机配件
    "Electronics",                          # 消费电子
    "Appliances",                           # 家电
    "Home_and_Kitchen",                     # 家居
    "Beauty",                               # 美妆
    "Clothing_Shoes_and_Jewelry",           # 服装鞋包
    "Grocery_and_Gourmet_Food",             # 食品
    "Office_Products",                      # 办公
    "Sports_and_Outdoors",                  # 运动
    "Tools_and_Home_Improvement",           # 工具
]

# 类目名 → 我们的内部 category_id
_INTERNAL_CATEGORY_ID = {
    "Cell_Phones_and_Accessories": 1,    # 手机数码
    "Electronics": 1,
    "Appliances": 3,                     # 家电
    "Home_and_Kitchen": 4,               # 家居
    "Beauty": 6,                         # 美妆
    "Clothing_Shoes_and_Jewelry": 5,     # 服装
    "Grocery_and_Gourmet_Food": 7,       # 食品
    "Office_Products": 2,                # 电脑办公
    "Sports_and_Outdoors": 8,            # 运动
    "Tools_and_Home_Improvement": 4,
}


def _repo_dir() -> Path:
    return _PROJECT_ROOT / "data" / "mock_catalog"


def _raw_dir() -> Path:
    return _repo_dir() / "raw"


def _std_dir() -> Path:
    return _repo_dir() / "standardized"


def ensure_dirs() -> None:
    _raw_dir().mkdir(parents=True, exist_ok=True)
    _std_dir().mkdir(parents=True, exist_ok=True)


# ============= 下载辅助 =============
def _download_url(url: str, dst: Path) -> bool:
    """下载一个文件到 dst;返回是否成功"""
    if dst.exists() and dst.stat().st_size > 0:
        logger.info(f"已存在: {dst}")
        return True
    try:
        import requests
    except ImportError:
        logger.error("缺少 requests,无法下载")
        return False
    logger.info(f"下载 {url} → {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        with requests.get(url, stream=True, timeout=60) as r:
            r.raise_for_status()
            with open(dst, "wb") as f:
                for chunk in r.iter_content(chunk_size=8192 * 16):
                    f.write(chunk)
        return True
    except Exception as e:
        logger.error(f"下载失败: {e}")
        return False


def _huggingface_download_meta(category: str, dst_dir: Path) -> Optional[Path]:
    """
    尝试用 huggingface_hub 拉取 Amazon Reviews 2023 的 meta_<category> 文件
    若失败,返回 None
    """
    try:
        from huggingface_hub import hf_hub_download
    except ImportError:
        logger.warning("缺少 huggingface_hub,跳过 HF 路径")
        return None
    # 原始数据集结构:McAuley-Lab/Amazon-Reviews-2023 仓库内的
    # raw/meta_categories/meta_<category>.jsonl
    repo_id = "McAuley-Lab/Amazon-Reviews-2023"
    candidate_paths = [
        f"raw/meta_categories/meta_{category}.jsonl",
        f"raw/meta_categories/meta_{category}.jsonl.gz",
        f"meta_categories/meta_{category}.jsonl",
    ]
    for p in candidate_paths:
        try:
            local = hf_hub_download(
                repo_id=repo_id,
                filename=p,
                repo_type="dataset",
                cache_dir=str(dst_dir / "_hf_cache"),
            )
            return Path(local)
        except Exception as e:
            logger.debug(f"hf_hub_download 失败 {p}: {e}")
            continue
    return None


# ============= 主流程 =============
def download_category(
    category: str,
    target_count: int = 60_000,
    use_hf: bool = True,
) -> Optional[Path]:
    """
    下载一个类别的 meta,抽样保存到 raw
    """
    ensure_dirs()
    out = _raw_dir() / f"amazon_meta_{category}.jsonl"
    if out.exists() and out.stat().st_size > 1000:
        logger.info(f"已存在: {out}")
        return out
    # 优先 HF
    src = None
    if use_hf:
        src = _huggingface_download_meta(category, _raw_dir())
    if src is None:
        # 降级:不下载,生成空文件
        logger.warning(f"无法下载 {category},跳过(返回 None)")
        return None
    # 抽样写 jsonl
    logger.info(f"处理 {src} → {out} target={target_count}")
    n = 0
    n_total = 0
    opener = gzip.open if str(src).endswith(".gz") else open
    with opener(src, "rt", encoding="utf-8", errors="ignore") as fin, open(out, "w", encoding="utf-8") as fout:
        for line in fin:
            n_total += 1
            # 简单抽样:每 N 行抽一行,直到 target
            if n_total % max(1, n_total // max(1, target_count)) != 0:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            obj["_source_category"] = category
            obj["_internal_category_id"] = _INTERNAL_CATEGORY_ID.get(category, 10)
            obj["_source_record_key"] = obj.get("asin") or obj.get("parent_asin") or f"row_{n_total}"
            fout.write(json.dumps(obj, ensure_ascii=False))
            fout.write("\n")
            n += 1
            if n >= target_count:
                break
    logger.info(f"  {category}: 抽样 {n:,} / 总 {n_total:,} 行")
    return out if n > 0 else None


def register_data_source(checksum: str = "n/a") -> None:
    """写一条 data_source_registry 记录(异步 DB 调用)"""
    import asyncio
    from backend.services.memory.database import db

    async def _do():
        try:
            await db.execute_write(
                """
                INSERT INTO data_source_registry (
                    source_name, source_type, license_name, usage_scope,
                    source_version, downloaded_at, checksum, approval_status, notes
                ) VALUES (
                    :source_name, :source_type, :license_name, :usage_scope,
                    :source_version, :downloaded_at, :checksum, :approval_status, :notes
                ) ON CONFLICT (source_name) DO UPDATE SET
                    downloaded_at = EXCLUDED.downloaded_at,
                    checksum = EXCLUDED.checksum
                """,
                {
                    "source_name": "amazon_reviews_2023",
                    "source_type": "review_dataset",
                    "license_name": "research",
                    "usage_scope": "internal_dev",
                    "source_version": "2023",
                    "downloaded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "checksum": checksum,
                    "approval_status": "APPROVED",
                    "notes": "仅抽取 10 个相关类别的商品元数据(meta),抽样 60 万条;不做用户/ID 复用",
                },
            )
            logger.info("data_source_registry 写入完成")
        except Exception as e:
            logger.warning(f"data_source_registry 写入失败(可能表未建): {e}")

    asyncio.run(_do())


def main() -> None:
    p = argparse.ArgumentParser(description="P7 Amazon 子集下载")
    p.add_argument("--per-category", type=int, default=60_000, help="每类抽样行数(默认 6 万,合计 60 万)")
    p.add_argument("--categories", type=str, nargs="*", default=TARGET_CATEGORIES)
    p.add_argument("--no-hf", action="store_true", help="不用 huggingface_hub(只下文件)")
    p.add_argument("--skip-register", action="store_true", help="不写 data_source_registry")
    args = p.parse_args()

    ensure_dirs()
    ok = []
    for cat in args.categories:
        path = download_category(cat, target_count=args.per_category, use_hf=not args.no_hf)
        if path is not None:
            ok.append(cat)
    if not args.skip_register:
        register_data_source()
    logger.info(f"下载完成,成功类别: {ok}")


if __name__ == "__main__":
    main()
