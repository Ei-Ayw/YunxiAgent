"""
P8-A: AliasGenerator - 商品别名批量生成器。

读 product 表所有 product_name,每个商品生成 1-5 个别名,写入 entity_alias:
    - OFFICIAL           (0.99):  产品名本身
    - NORMALIZED         (0.95):  去多余空格/特殊字符 + 全角转半角
    - RULE_GENERATED     (0.90):  模板拼接 (品牌+系列+型号+规格)
    - TYPO_GENERATED     (0.70):  随机 1-2 字符替换生成错别字
    - MANUAL             (空):     留位,人工后期补

DEV 档(10 万商品 x 平均 3 个别名 = 30 万)性能:
    - 分批 LIMIT/OFFSET,每 1 万条 commit 一次进度
    - 错别字用确定性 hash 避免重复(同 product_id 同一字符位置)
"""
from __future__ import annotations

import hashlib
import random
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from backend.services.memory.database import db
from backend.core.logger import logger


# 别名 source 常量
SRC_OFFICIAL = "OFFICIAL"
SRC_NORMALIZED = "NORMALIZED"
SRC_RULE = "RULE_GENERATED"
SRC_TYPO = "TYPO_GENERATED"
SRC_MANUAL = "MANUAL"

CONFIDENCE = {
    SRC_OFFICIAL: 0.99,
    SRC_NORMALIZED: 0.95,
    SRC_RULE: 0.90,
    SRC_TYPO: 0.70,
    SRC_MANUAL: 1.00,
}

# 错别字字符集(常见同音/形近字池,中文友好;非中文用字母替换)
_TYPO_MAP_ZH = {
    "款": "欻", "型": "形", "大": "太", "小": "少", "新": "薪",
    "白": "百", "黑": "墨", "红": "虹", "蓝": "篮", "绿": "录",
    "年": "念", "月": "越", "日": "曰", "时": "是",
    "壳": "咳", "膜": "模", "贴": "帖", "套": "逃",
    "星": "惺", "环": "还", "王": "玉", "手": "守",
    "机": "基", "板": "版", "芯": "新", "存": "村",
    "销": "肖", "售": "受", "量": "两", "价": "架",
}
_TYPO_MAP_EN = {
    "a": "s", "s": "a", "e": "r", "r": "e", "i": "o", "o": "i",
    "b": "v", "v": "b", "n": "m", "m": "n",
    "l": "1", "1": "l", "0": "o",
}


class AliasGenerator:
    """商品别名批量生成器。"""

    def __init__(self, db_conn: Any = None) -> None:
        self.db = db_conn if db_conn is not None else db

    # ---------------- 核心方法 ----------------

    async def generate_for_all(self, batch_size: int = 10000) -> int:
        """
        分批遍历 product 表,为每个 product 生成 1-5 个别名,写入 entity_alias。
        返回写入行数。
        """
        total = await self._count_products()
        if total == 0:
            logger.warning("AliasGenerator: product 表为空,跳过")
            return 0

        logger.info("AliasGenerator: 开始生成 product 别名 total_products=%d", total)
        inserted = 0
        offset = 0
        batch_no = 0

        while offset < total:
            batch_no += 1
            products = await self._fetch_products(offset, batch_size)
            if not products:
                break
            aliases: List[Dict[str, Any]] = []
            for p in products:
                aliases.extend(self._build_aliases_for_product(p))
            if aliases:
                # execute_write 返回 RETURNING 行(空表无 RETURNING 也走 execute 简化)
                await self.db.execute(
                    _build_insert_sql(len(aliases[0])),
                    aliases[0] if len(aliases) == 1 else _batched_params(aliases),
                )
            inserted += len(aliases)
            offset += batch_size
            logger.info(
                "AliasGenerator: batch=%d offset=%d/%d inserted_in_batch=%d total_inserted=%d",
                batch_no, offset, total, len(aliases), inserted,
            )

        logger.info("AliasGenerator: 完成 total_aliases=%d", inserted)
        return inserted

    # ---------------- 单商品别名构造 ----------------

    def _build_aliases_for_product(self, p: Dict[str, Any]) -> List[Dict[str, Any]]:
        """为一个商品构造 1-5 个别名行 dict。"""
        product_id = p["product_id"]
        name = (p.get("product_name") or "").strip()
        short = (p.get("short_name") or "").strip()
        brand_id = p.get("brand_id")
        sku = p.get("sku_code") or ""

        rows: List[Dict[str, Any]] = []
        if not name:
            return rows

        # 1) OFFICIAL: 产品名本身
        rows.append(
            _make_alias_row(
                product_id, name, name, SRC_OFFICIAL,
            )
        )
        # 2) NORMALIZED: 去空格 / 全角转半角 / NFKC
        normalized = _normalize_text(name)
        if normalized and normalized != name:
            rows.append(
                _make_alias_row(product_id, normalized, name, SRC_NORMALIZED)
            )
        # 3) short_name
        if short and short != name and short != normalized:
            rows.append(_make_alias_row(product_id, short, name, SRC_RULE))
        # 4) RULE_GENERATED: 品牌+系列+型号(用 sku 后缀当型号)
        if sku and len(sku) >= 4:
            # 去掉 SKU 前缀,取后 4 位当 "型号"
            model = sku[-4:]
            rule = f"{name} {model}"
            if rule != name and len(rule) <= 80:
                rows.append(_make_alias_row(product_id, rule, name, SRC_RULE))
        # 5) TYPO_GENERATED: 确定性错别字
        typo = _gen_typo(name, product_id)
        if typo and typo != name:
            rows.append(_make_alias_row(product_id, typo, name, SRC_TYPO))

        # 去重
        seen: set = set()
        unique: List[Dict[str, Any]] = []
        for r in rows:
            key = r["raw_text"]
            if key in seen:
                continue
            seen.add(key)
            unique.append(r)
        return unique

    # ---------------- DB 辅助 ----------------

    async def _count_products(self) -> int:
        row = await self.db.fetch_one("SELECT COUNT(*) AS c FROM product")
        return int(row["c"]) if row else 0

    async def _fetch_products(self, offset: int, limit: int) -> List[Dict[str, Any]]:
        return await self.db.fetch_all(
            """
            SELECT product_id, sku_code, product_name, short_name, brand_id
            FROM product
            ORDER BY product_id
            LIMIT :lim OFFSET :off
            """,
            {"lim": limit, "off": offset},
        )


# ============= 纯函数 =============

def _make_alias_row(
    entity_id: int,
    raw_text: str,
    canonical_value: str,
    source: str,
) -> Dict[str, Any]:
    """构造单行 entity_alias 入参。"""
    return {
        "entity_type": "product",
        "raw_text": raw_text,
        "normalized_text": _normalize_text(raw_text),
        "canonical_value": canonical_value,
        "entity_id": entity_id,
        "confidence": CONFIDENCE.get(source, 0.80),
        "source": source,
    }


def _normalize_text(s: str) -> str:
    """NFKC + 去多余空白 + 移除控制符。"""
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = "".join(ch for ch in s if not unicodedata.category(ch).startswith("C"))
    return s


def _gen_typo(name: str, product_id: int) -> str:
    """确定性错别字生成:对 product_id 做 hash,选 1-2 个位置替换。"""
    if not name or len(name) < 2:
        return ""
    # 决定改几个字:1-2
    digest = hashlib.md5(f"{product_id}".encode("utf-8")).digest()
    n_changes = 1 + (digest[0] % 2)
    chars = list(name)
    for i in range(n_changes):
        idx = digest[1 + i] % len(chars)
        ch = chars[idx]
        # 中文走同音/形近字池,英文走相邻键
        if "一" <= ch <= "鿿":
            repl = _TYPO_MAP_ZH.get(ch)
            if repl is None:
                # 退而求其次:加一噪声字符
                repl = ch
        elif ch.isalpha():
            repl = _TYPO_MAP_EN.get(ch.lower(), ch)
            if ch.isupper():
                repl = repl.upper()
        else:
            continue
        if repl != ch:
            chars[idx] = repl
    return "".join(chars)


def _build_insert_sql(n_cols: int) -> str:
    """根据 n_cols 数量生成对应列数的 INSERT,支持 executemany。"""
    # 统一按 7 列:entity_type, raw_text, normalized_text, canonical_value, entity_id, confidence, source
    return (
        "INSERT INTO entity_alias "
        "(entity_type, raw_text, normalized_text, canonical_value, entity_id, confidence, source) "
        "VALUES (:entity_type, :raw_text, :normalized_text, :canonical_value, :entity_id, :confidence, :source)"
    )


def _batched_params(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """多行 INSERT 的 params(原样传 list,SQLAlchemy 支持 executemany)。"""
    return rows
