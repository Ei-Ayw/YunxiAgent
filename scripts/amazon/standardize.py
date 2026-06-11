"""
P7: Amazon 子集标准化

读 data/mock_catalog/raw/amazon_meta_*.jsonl
清洗(去重/字段映射/单位统一/价格参考/分类映射/属性键归一化)
写 data/mock_catalog/standardized/amazon_standardized.jsonl
保留数据血缘(source_id/source_record_key/transform_version)
"""
from __future__ import annotations

import json
import logging
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Set


_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from scripts.download_amazon_subset import _raw_dir, _std_dir, TARGET_CATEGORIES


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
)
logger = logging.getLogger("yunxi.p7.amazon.std")


TRANSFORM_VERSION = "v1.0.0"


# ============= 字段映射 =============
# Amazon meta 字段 → 内部标准字段
_FIELD_MAP = {
    "title": "raw_title",
    "description": "raw_description",
    "brand": "raw_brand",
    "price": "raw_price",
    "asin": "asin",
    "parent_asin": "parent_asin",
    "main_category": "raw_main_category",
    "categories": "raw_categories",
    "features": "raw_features",
    "details": "raw_details",
    "rating_number": "raw_rating_count",
    "average_rating": "raw_avg_rating",
    "bought_in_past_month": "raw_recent_sales",
    "image_url": "raw_image_url",
    "store": "raw_store",
    "subtitle": "raw_subtitle",
    "author": "raw_author",
}


# 单位统一(字符串 → 内部表达)
_PRICE_RE = re.compile(r"[\$¥€£￥]\s*([\d.,]+)")


def _normalize_price(raw_price) -> Optional[float]:
    if raw_price is None:
        return None
    if isinstance(raw_price, (int, float)):
        if raw_price <= 0:
            return None
        return float(raw_price)
    s = str(raw_price)
    m = _PRICE_RE.search(s)
    if m:
        try:
            v = float(m.group(1).replace(",", ""))
            if v > 0:
                return v
        except Exception:
            pass
    # 纯数字
    try:
        v = float(s.replace(",", "").strip())
        if v > 0:
            return v
    except Exception:
        return None
    return None


def _dedup_str_list(values) -> List[str]:
    seen: Set[str] = set()
    out: List[str] = []
    if not values:
        return out
    if isinstance(values, str):
        values = [values]
    for v in values:
        if not v:
            continue
        s = str(v).strip()
        if not s or s in seen:
            continue
        seen.add(s)
        out.append(s)
    return out


def _normalize_features(features) -> List[str]:
    if not features:
        return []
    if isinstance(features, str):
        return [features]
    if isinstance(features, list):
        out = []
        for f in features:
            if f is None:
                continue
            if isinstance(f, dict):
                # {key: value} 形式
                for k, v in f.items():
                    if v:
                        out.append(f"{k}: {v}")
            else:
                out.append(str(f))
        return out
    return [str(features)]


def _map_category(internal_cat_id: int) -> int:
    return int(internal_cat_id) if 1 <= internal_cat_id <= 10 else 10


# ============= 主流程 =============
def standardize(
    in_pattern: str = "amazon_meta_*.jsonl",
    out_path: Optional[Path] = None,
    transform_version: str = TRANSFORM_VERSION,
) -> Path:
    raw = _raw_dir()
    std = _std_dir()
    std.mkdir(parents=True, exist_ok=True)
    out_path = out_path or (std / "amazon_standardized.jsonl")
    src_files = sorted(raw.glob(in_pattern))
    if not src_files:
        logger.warning(f"未发现 {in_pattern} 文件,退出")
        return out_path
    n_in = 0
    n_out = 0
    seen_keys: Set[str] = set()
    with open(out_path, "w", encoding="utf-8") as fout:
        for src in src_files:
            logger.info(f"处理 {src}")
            with open(src, "r", encoding="utf-8") as fin:
                for line in fin:
                    n_in += 1
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    record_key = obj.get("_source_record_key") or obj.get("asin") or f"row_{n_in}"
                    if record_key in seen_keys:
                        continue
                    seen_keys.add(record_key)
                    std_row = {
                        "transform_version": transform_version,
                        "source_name": "amazon_reviews_2023",
                        "source_record_key": str(record_key),
                        "internal_category_id": _map_category(int(obj.get("_internal_category_id", 10) or 10)),
                        "source_category": obj.get("_source_category", ""),
                    }
                    # 字段映射
                    for src_f, std_f in _FIELD_MAP.items():
                        if src_f in obj:
                            std_row[std_f] = obj[src_f]
                    # 价格归一(美元 → 内部按 USD 存储,后续由 orchestrator 决定是否换算)
                    price = _normalize_price(obj.get("price"))
                    if price is not None:
                        std_row["price_usd"] = round(price, 2)
                    # features 归一
                    std_row["features_list"] = _normalize_features(obj.get("features"))
                    # categories 归一
                    std_row["categories_list"] = _dedup_str_list(obj.get("categories"))
                    # details dict → flat
                    if isinstance(obj.get("details"), dict):
                        for k, v in obj["details"].items():
                            if v is not None and v != "":
                                std_row[f"detail_{k}"] = str(v)
                    # 标准化 ID(对外不暴露)
                    std_row["internal_uuid"] = uuid.uuid5(
                        uuid.NAMESPACE_URL, f"amazon/{record_key}"
                    ).hex
                    fout.write(json.dumps(std_row, ensure_ascii=False))
                    fout.write("\n")
                    n_out += 1
                    if n_out % 10000 == 0:
                        logger.info(f"  {n_out:,} / {n_in:,}")
    logger.info(f"标准化完成: {n_out:,} / {n_in:,} 行 → {out_path}")
    return out_path


if __name__ == "__main__":
    standardize()
