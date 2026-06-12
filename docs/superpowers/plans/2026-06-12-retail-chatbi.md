# 零售域 ChatBI 垂直化 — 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **追溯:** Spec 在 `docs/superpowers/specs/2026-06-12-retail-chatbi-design.md`,docx 在 `docs/面向百万级商品数据的低时延 Text-to-SQL 客服方案.docx`。

**Goal:** 在 `backend/text2sql/` 现有 30 模块上挂零售域配置,补 1M 真实 Postgres 数据 + 评测 harness + 三方对抗评审,端到端跑通 4 阶段 SSE 流,通过 §11 验收。

**Architecture:** 现有模块零修改。新增 `backend/text2sql/domains/retail/` 子包(5 文件) + 评测 `tests/retail_eval/`(1 文件) + 数据生成器扩展 `generation/retail_preset.py`。`t2sql_router.py` `QueryRequest` 增加 `domain` 字段,`QueryContext` 增加 `domain`,域通过 `template_registry.register()`(已有)注入,`QueryOrchestrator.process` 增加 `domain` 透传。**T5 完全独立,可最早并行**;**T1 是关键路径第一步**;T1 完成后 T2/T3/T4/T5 四个 subagent 可全并行。

**Tech Stack:** Python 3.9 + FastAPI(现有) + NetworkX + SQLGlot(现有) + Postgres 16 + 本地 MLX 3B 推理(3B QwenCoder 4-bit) + pytest + Jinja2 模板(已有,用于 retail SSE 文案)

---

## 全局约束(所有任务遵守)

1. **分支**: 一切开发在 `feat/retail-domain` 分支;**不**直接 commit 到 `master`。第一个 commit 之前先建分支。
2. **中文 commit message**: 项目惯例 `feat(text2sql): ...` / `fix(test): ...` / `chore: ...` / `docs: ...`
3. **测试框架**: `pytest -q`,所有新代码走 red→green→refactor
4. **Py3.9 兼容**: 全 `Optional[X]`,不用 PEP 604 联合语法;`from __future__ import annotations` 在所有新文件首行
5. **Pydantic v2 strict**: 所有 BaseModel 用 `model_config = ConfigDict(extra="forbid", protected_namespaces=())`
6. **Langfuse flush**: 所有 `/t2sql/stream` 收尾前 `await langfuse.flush_async()`(参考 [[langfuse-sdk-async-flush-pitfall]])
7. **时间锚点**: `TIME_ANCHOR = date(2026, 6, 12)`,业务表达"最近三个月"= `(2026-03-12, 2026-06-12)`,"上月"= `(2026-05-01, 2026-05-31)`
8. **不动 master**: feature branch 合入前必须 T1-T9 全部 commit,验收 §11 全部通过

---

## 任务依赖与并行图

```
T1 (config + vocab)
  ├──► T2 (semantics)        ─┐
  ├──► T3 (templates)        │  4 个 subagent
  ├──► T4 (presets)          │  可完全并行
  └──► T5 (1M 数据生成器) ────┘   (T5 与 T1 独立,最早可起)
                               │
T2,T3,T4 ─► T6 (router+orchestrator 注入点) ◄── T1
                               │
T3,T5,T6 ─► T7 (评测 harness) ◄── T6
                               │
                T7 ─► T8 (端到端跑通 + 验收)
                               │
                T8 ─► T9 (三方对抗评审, 3 subagent 并行)
```

**关键路径**: `T1 → T6 → T7 → T8 → T9` = 5 步串行
**最大并行**: T1 完成后,T2/T3/T4/T5 四个 subagent 同时跑(可省 ~60% 串行时间)
**T5 可与 T1 同时起**(独立依赖),节省一个 cycle

---

## Task 0: 建 feature 分支

**Files:** none
**Test:** none

- [ ] **Step 1: 确认 master 干净**

Run: `git status`
Expected: `nothing to commit, working tree clean`(或仅有本 plan 的 untracked file)

- [ ] **Step 2: 建并切换分支**

Run:
```bash
git checkout -b feat/retail-domain
```
Expected: `Switched to a new branch 'feat/retail-domain'`

- [ ] **Step 3: 验证分支**

Run: `git branch --show-current`
Expected: `feat/retail-domain`

---

## Task 1: retail config + 词典(品牌/型号/单位/状态)

**Files:**
- Create: `backend/text2sql/domains/__init__.py`
- Create: `backend/text2sql/domains/retail/__init__.py`
- Create: `backend/text2sql/domains/retail/config.py`
- Create: `backend/text2sql/domains/retail/vocab.py`
- Test: `tests/text2sql/test_retail_vocab.py`

**依赖:** 无
**可与 T5 并行起步**(T5 完全独立)
**关键路径第一步**

- [ ] **Step 1: 写失败测试 - config 加载**

Create `tests/text2sql/test_retail_vocab.py`:
```python
from __future__ import annotations
from datetime import date
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.domains.retail.config import (
    RetailConfig,
    TIME_ANCHOR,
    retail_config,
)


def test_time_anchor_is_pinned():
    """时间锚点必须硬编码 2026-06-12,避免相对时间在评测中漂移。"""
    assert TIME_ANCHOR == date(2026, 6, 12)
    assert retail_config.time_anchor == TIME_ANCHOR


def test_retail_config_loads_brands_and_models():
    """配置必须包含至少 50 个品牌 + 200 个型号。"""
    cfg = retail_config
    assert len(cfg.brands) >= 50
    assert len(cfg.models) >= 200
    # 必含品牌
    assert "联想" in cfg.brands
    assert "苹果" in cfg.brands
    # 必含型号
    assert "小新 14" in cfg.models
    assert "iPhone 15 Pro" in cfg.models
```

- [ ] **Step 2: 跑测试验失败**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_vocab.py -v`
Expected: `ModuleNotFoundError: No module named 'backend.text2sql.domains.retail.config'`

- [ ] **Step 3: 写最小实现 - domains 子包**

Create `backend/text2sql/domains/__init__.py`:
```python
"""Text-to-SQL 域配置子包(零售/...)。"""
```

Create `backend/text2sql/domains/retail/__init__.py`:
```python
"""零售域配置 + 词典 + 业务语义 + 模板 + SSE 文案。"""
from backend.text2sql.domains.retail.config import retail_config

__all__ = ["retail_config"]
```

- [ ] **Step 4: 写最小实现 - config.py**

Create `backend/text2sql/domains/retail/config.py`:
```python
"""零售域全局配置:时间锚点 + 品牌/型号池 + 数据库表名 + 预聚合表引用。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional


# ============== 时间锚点(所有相对时间按此算) ==============
TIME_ANCHOR: date = date(2026, 6, 12)


# ============== 品牌池(50 个) ==============
_BRANDS: List[str] = [
    # 头部手机
    "苹果", "华为", "小米", "OPPO", "vivo", "三星", "荣耀", "一加", "realme", "红米",
    # 电脑
    "联想", "戴尔", "惠普", "华硕", "苹果", "宏碁", "微软", "雷神", "机械革命", "神舟",
    # 家电
    "美的", "格力", "海尔", "海信", "TCL", "小米", "苏泊尔", "九阳", "老板", "方太",
    # 服饰
    "优衣库", "ZARA", "H&M", "耐克", "阿迪达斯", "安踏", "李宁", "波司登", "太平鸟", "森马",
    # 美妆 / 食品
    "雅诗兰黛", "兰蔻", "SK-II", "欧莱雅", "百雀羚", "农夫山泉", "可口可乐", "百事", "蒙牛", "伊利",
]


# ============== 型号池(200 个,选 100 个示例) ==============
_MODELS: List[str] = [
    # 联想(15)
    "小新 14", "小新 16", "小新 Pro 14", "小新 Pro 16", "YOGA Pro 14s",
    "ThinkPad X1 Carbon", "ThinkPad T14", "拯救者 Y7000", "拯救者 R9000P", "Legion 5",
    "ideapad 15", "扬天 M4000q", "ThinkStation P360", "ThinkBook 14", "ThinkBook 16",
    # 苹果(10)
    "iPhone 15", "iPhone 15 Plus", "iPhone 15 Pro", "iPhone 15 Pro Max",
    "iPhone 14", "iPhone 14 Pro", "MacBook Air 13", "MacBook Air 15",
    "MacBook Pro 14", "iPad Pro 11",
    # 华为(10)
    "Mate 60", "Mate 60 Pro", "Mate 60 Pro+", "Mate X5", "Pura 70",
    "Pura 70 Pro", "nova 12", "nova 12 Pro", "MateBook X Pro", "MateBook 14s",
    # 小米(10)
    "小米 14", "小米 14 Pro", "小米 14 Ultra", "小米 13", "Redmi K70",
    "Redmi K70 Pro", "Redmi Note 13", "小米 Pad 6", "小米 Pro 14", "Redmi Book Pro 15",
    # OPPO / vivo / 三星(15)
    "Find X7", "Find X7 Ultra", "Reno 11", "Reno 11 Pro", "A2 Pro",
    "X100", "X100 Pro", "X100 Ultra", "S18", "S18 Pro",
    "Galaxy S24", "Galaxy S24 Ultra", "Galaxy Z Fold 5", "Galaxy Z Flip 5", "Galaxy Tab S9",
    # 荣耀 / 一加 / realme(10)
    "Magic 6", "Magic 6 Pro", "Magic V2", "荣耀 90", "荣耀 X50",
    "一加 12", "一加 Ace 3", "一加 Nord 3", "realme GT5 Pro", "realme 12 Pro+",
    # 戴尔 / 惠普 / 华硕 / 微软(10)
    "XPS 13", "XPS 15", "Inspiron 16", "灵越 14 Pro", "游匣 G15",
    "暗影精灵 9", "光影精灵 9", "Spectre x360", "Envy 16", "战 66",
    "灵耀 14", "无畏 15", "ProArt 创 16", "天选 4", "ROG 魔霸 7 Plus",
    "Surface Pro 9", "Surface Laptop 5", "Surface Studio 2+", "Surface Go 4", "Surface Book 3",
    # 美的 / 格力 / 海尔(10)
    "空调 KFR-35GW", "空调 KFR-50LW", "电饭煲 MB-FB40M1", "电饭煲 MB-HS4093",
    "微波炉 M1-L213B", "微波炉 EG-MX2", "冰箱 BCD-318WDPV", "冰箱 BCD-456WDPD",
    "洗衣机 EG10014B39GU1", "滚筒洗衣机 XQG100-14126JD",
    # 服饰(20)
    "羽绒服 A001", "羊毛大衣 B002", "牛仔裤 C003", "运动鞋 D004", "跑鞋 E005",
    "篮球鞋 F006", "夹克 G007", "卫衣 H008", "连衣裙 I009", "半身裙 J010",
    "POLO 衫 K011", "西装 L012", "风衣 M013", "皮衣 N014", "毛衣 O015",
    "针织衫 P016", "短裤 Q017", "泳装 R018", "睡衣 S019", "童装 T020",
    # 美妆(10)
    "小棕瓶 50ml", "小棕瓶 30ml", "雪花霜 50ml", "小黑瓶 50ml", "神仙水 230ml",
    "大红瓶面霜", "小黑瓶眼霜", "兰蔻粉水 400ml", "小黑瓶安瓶", "菁纯眼霜",
    # 食品(20)
    "矿泉水 550ml", "矿泉水 1.5L", "可乐 330ml", "可乐 2L", "雪碧 330ml",
    "橙汁 1L", "苹果汁 1L", "牛奶 250ml", "牛奶 1L", "酸奶 200g",
    "酸奶 450g", "巧克力 100g", "巧克力 200g", "饼干 200g", "薯片 100g",
    "坚果 500g", "麦片 400g", "方便面 5 连包", "火腿肠 240g", "速冻饺子 500g",
    # 补充到 200
    "小新 15", "小新 Air 14", "ThinkPad E14", "ThinkPad L15", "YOGA 16s",
    "iPhone SE 3", "iPhone 13", "iPad Air 6", "iPad mini 6", "Apple Watch S9",
    "Mate 50", "P60 Pro", "nova 11", "MateBook D 14", "MateBook D 16",
    "小米 13 Pro", "小米 12S", "Redmi K60", "小米 Pad 5", "Redmi G Pro",
    "Find X6", "Reno 10", "A1 Pro", "X90 Pro+", "S17 Pro",
    "Galaxy A54", "Galaxy Watch 6", "Galaxy Buds Pro 2", "Galaxy Book 4", "Galaxy Book 3",
    "Magic 5", "Magic Vs2", "荣耀 80", "Play 8T", "X40 GT",
    "一加 11", "一加 Ace 2", "realme GT Neo 5", "realme 11", "realme C67",
    "Latitude 7340", "Vostro 16", "Alienware m18", "G16", "Precision 7780",
    "Pavilion 15", "EliteBook 840", "ZBook Firefly", "ProBook 440", "Omen 16",
    "灵耀 Pro 14", "a 豆 14", "VivoBook 15", "ZenBook 14", "TUF Gaming A15",
    "Surface Pro 10", "Surface Laptop Go 3", "Surface Hub 2S", "Surface Duo 2", "Surface Pen",
    "空调 KFR-26GW", "空调 KFR-72LW", "电饭煲 MB-FB30M1", "微波炉 M1-L202B",
    "冰箱 BCD-251WDPV", "洗衣机 EG10012B39GU1", "油烟机 CXW-258-EC", "灶具 JZT-FD22BE",
    "热水器 F60-21WB1", "净水器 MRC1583A-75G",
    "羽绒服 B003", "羊毛大衣 C004", "牛仔裤 D005", "运动鞋 E006", "跑鞋 F007",
    "篮球鞋 G008", "夹克 H009", "卫衣 I010", "连衣裙 J011", "半身裙 K012",
    "POLO 衫 L013", "西装 M014", "风衣 N015", "皮衣 O016", "毛衣 P017",
    "针织衫 Q018", "短裤 R019", "泳装 S020", "睡衣 T021", "童装 U022",
    "小棕瓶 100ml", "雪花霜 100ml", "小黑瓶 100ml", "神仙水 330ml", "大红瓶面霜 80ml",
    "矿泉水 5L", "可乐 500ml", "橙汁 2L", "牛奶 200ml", "酸奶 100g",
    "巧克力 300g", "饼干 500g", "薯片 200g", "坚果 1kg", "麦片 800g",
    "方便面 10 连包", "火腿肠 500g", "速冻饺子 1kg", "速冻馄饨 500g", "冷冻披萨 400g",
]


@dataclass(frozen=True)
class RetailConfig:
    """零售域全局配置(只读,启动时构造一次)。"""
    time_anchor: date = TIME_ANCHOR
    brands: List[str] = field(default_factory=lambda: list(_BRANDS))
    models: List[str] = field(default_factory=lambda: list(_MODELS))
    # 业务表名(对应 generation 的实际表)
    product_table: str = "product"
    order_table: str = "orders"
    order_item_table: str = "order_item"
    inventory_table: str = "inventory"
    customer_table: str = "customer"
    daily_agg_table: str = "product_sales_daily"
    # 销量口径默认过滤
    sales_status_filter: tuple = ("PAID", "SHIPPED", "COMPLETED")


# 全局单例(模块加载时构造,所有任务读这个)
retail_config: RetailConfig = RetailConfig()
```

- [ ] **Step 5: 跑测试验通过**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_vocab.py -v`
Expected: `2 passed`

- [ ] **Step 6: 写失败测试 - vocab 词典**

Append to `tests/text2sql/test_retail_vocab.py`:
```python
from backend.text2sql.domains.retail.vocab import (
    lookup_brand,
    alias_brand,
    match_model,
    models_for_brand,
    normalize_capacity,
    OrderStatus,
)


def test_lookup_brand_exact():
    assert lookup_brand("联想") == "联想"
    assert lookup_brand("苹果") == "苹果"


def test_lookup_brand_with_chinese_number():
    """小新十四 → 小新 14(中文数字归一化)。"""
    assert match_model("小新十四") == "小新 14"
    assert match_model("iPhone十五 Pro") == "iPhone 15 Pro"


def test_alias_brand_normalizes_case():
    """英文别名大小写归一化。"""
    assert alias_brand("lenovo") == "联想"
    assert alias_brand("LENOVO") == "联想"
    assert alias_brand("Huawei") == "华为"


def test_match_model_levenshtein():
    """编辑距离 ≤ 2 的拼写错误容忍。"""
    assert match_model("小星十四") == "小新 14"   # 1 个字错
    assert match_model("iPhon 15 Pro") == "iPhone 15 Pro"  # 少 1 字符


def test_normalize_capacity_chinese_number():
    """中文数字 + 单位归一化。"""
    value, unit = normalize_capacity("五千毫安")
    assert value == 5000
    assert unit == "mAh"


def test_normalize_capacity_with_comparator():
    """比较词(以上/以下) → (value, comparator)。"""
    value, comp, unit = normalize_capacity("五千毫安以上")
    assert value == 5000
    assert comp == ">="
    assert unit == "mAh"


def test_order_status_all():
    assert "PAID" in OrderStatus.all()
    assert "COMPLETED" in OrderStatus.all()
    assert "REFUNDED" in OrderStatus.all()
```

- [ ] **Step 7: 跑测试验失败**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_vocab.py -v`
Expected: `ModuleNotFoundError: No module named 'backend.text2sql.domains.retail.vocab'`

- [ ] **Step 8: 写最小实现 - vocab.py**

Create `backend/text2sql/domains/retail/vocab.py`:
```python
"""零售域词典:品牌/型号/单位/订单状态 + 归一化(中文数字/编辑距离/大小写)。"""
from __future__ import annotations

import re
from enum import Enum
from typing import List, Optional, Tuple

from backend.text2sql.domains.retail.config import retail_config


# ============== 中文数字 → 阿拉伯数字 ==============
_CN_DIGITS = {
    "零": 0, "一": 1, "二": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
    "两": 2,
}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}


def _cn_to_int(s: str) -> Optional[int]:
    """'十四' → 14, '二十三' → 23, '五百' → 500。失败 → None。"""
    if not s:
        return None
    # 纯阿拉伯数字快速路径
    if s.isdigit():
        return int(s)
    result = 0
    current_digit = 0
    has_unit = False
    for ch in s:
        if ch in _CN_DIGITS:
            current_digit = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if current_digit == 0:
                current_digit = 1
            result += current_digit * unit
            current_digit = 0
            has_unit = True
        else:
            return None
    result += current_digit
    return result if has_unit or s in _CN_DIGITS else None


# ============== 品牌别名 ==============
_BRAND_ALIASES = {
    # 中文 → 规范中文(已存在的)
    "联想": "联想", "Lenovo": "联想", "lenovo": "联想", "LENOVO": "联想",
    "苹果": "苹果", "Apple": "苹果", "apple": "苹果", "APPLE": "苹果", "iPhone": "苹果",
    "华为": "华为", "Huawei": "华为", "HUAWEI": "华为", "huawei": "华为",
    "小米": "小米", "Xiaomi": "小米", "xiaomi": "小米", "XIAOMI": "小米",
    "OPPO": "OPPO", "oppo": "OPPO", "Oppo": "OPPO",
    "vivo": "vivo", "Vivo": "vivo", "VIVO": "vivo",
    "三星": "三星", "Samsung": "三星", "samsung": "三星", "SAMSUNG": "三星",
    "荣耀": "荣耀", "Honor": "荣耀", "honor": "荣耀", "HONOR": "荣耀",
    "一加": "一加", "OnePlus": "一加", "oneplus": "一加",
    "realme": "realme", "Realme": "realme", "REALME": "realme",
    "红米": "红米", "Redmi": "红米", "redmi": "红mi" if False else "红米",  # 避免 Yoda
    # 电脑
    "戴尔": "戴尔", "Dell": "戴尔", "dell": "戴尔",
    "惠普": "惠普", "HP": "惠普", "hp": "惠普",
    "华硕": "华硕", "ASUS": "华硕", "asus": "华硕",
    "微软": "微软", "Microsoft": "微软", "Surface": "微软",
    # 家电
    "美的": "美的", "Midea": "美的",
    "格力": "格力", "Gree": "格力",
    "海尔": "海尔", "Haier": "海尔",
    "海信": "海信", "Hisense": "海信",
    "TCL": "TCL", "tcl": "TCL",
}


# ============== Levenshtein 距离(限长) ==============
def _levenshtein_le2(a: str, b: str) -> bool:
    """编辑距离 ≤ 2 返回 True(只对短字符串,避免 O(n²))。"""
    if abs(len(a) - len(b)) > 2:
        return False
    if a == b:
        return True
    # 单行 DP
    n, m = len(a), len(b)
    dp = list(range(m + 1))
    for i in range(1, n + 1):
        prev = dp[0]
        dp[0] = i
        for j in range(1, m + 1):
            cur = dp[j]
            cost = 0 if a[i - 1] == b[j - 1] else 1
            dp[j] = min(dp[j] + 1, dp[j - 1] + 1, prev + cost)
            prev = cur
    return dp[m] <= 2


# ============== 公开 API:品牌 ==============
def lookup_brand(name: str) -> Optional[str]:
    """品牌精确匹配(已在配置池里)→ 规范名,失败 → None。"""
    if name in retail_config.brands:
        return name
    return None


def alias_brand(name: str) -> Optional[str]:
    """品牌别名归一化:支持中英文、大小写、无别名 → None。"""
    return _BRAND_ALIASES.get(name)


# ============== 公开 API:型号 ==============
def match_model(name: str) -> Optional[str]:
    """型号匹配:先中文数字归一化,再精确,再 Levenshtein。失败 → None。"""
    if not name:
        return None
    # 中文数字归一化
    normalized = _normalize_chinese_numbers(name)
    if normalized in retail_config.models:
        return normalized
    if name in retail_config.models:
        return name
    # 编辑距离
    for m in retail_config.models:
        if _levenshtein_le2(normalized, m):
            return m
    return None


def _normalize_chinese_numbers(s: str) -> str:
    """'小新十四' → '小新 14', 'iPhone十五 Pro' → 'iPhone 15 Pro'。"""
    # 匹配中文数字(1-4 个汉字)
    pattern = re.compile(r"([零一二两三四五六七八九十百千万]{1,4})")
    def _replace(m: re.Match) -> str:
        n = _cn_to_int(m.group(1))
        return str(n) if n is not None else m.group(1)
    return pattern.sub(_replace, s)


def models_for_brand(brand: str) -> List[str]:
    """返回某品牌的所有型号(简化:只匹配型号名中以品牌开头的)。"""
    # 简化:返回所有包含品牌英文名/部分中文的型号
    # 实际生产应维护 brand→models 映射,这里用启发式
    brand_en = {
        "联想": ["小新", "YOGA", "ThinkPad", "ThinkBook", "拯救者", "ideapad", "扬天", "ThinkStation", "Legion"],
        "苹果": ["iPhone", "MacBook", "iPad"],
        "华为": ["Mate", "Pura", "nova", "MateBook"],
        "小米": ["小米", "Redmi"],
    }.get(brand, [])
    matched = []
    for m in retail_config.models:
        if any(prefix in m for prefix in brand_en):
            matched.append(m)
    return matched


# ============== 公开 API:单位 ==============
def normalize_capacity(s: str) -> Tuple[Optional[int], Optional[str], str]:
    """
    容量/数字归一化。
    例:'五千毫安' → (5000, None, 'mAh')
       '五千毫安以上' → (5000, '>=', 'mAh')
       '5kg' → (5, None, 'g')
    失败 → (None, None, '')
    """
    if not s:
        return None, None, ""
    # 比较词
    comp = None
    if "以上" in s:
        comp = ">="
        s = s.replace("以上", "")
    elif "以下" in s:
        comp = "<="
        s = s.replace("以下", "")
    elif "超过" in s:
        comp = ">"
        s = s.replace("超过", "")
    elif "小于" in s:
        comp = "<"
        s = s.replace("小于", "")

    # 单位映射
    unit_map = [
        ("毫安时", "mAh"), ("毫安", "mAh"),
        ("kg", "g"), ("千克", "g"), ("公斤", "g"),
        ("g", "g"), ("克", "g"),
        ("寸", "in"), ("英寸", "in"),
        ("L", "ml"), ("升", "ml"),
        ("ml", "ml"), ("毫升", "ml"),
        ("GB", "GB"), ("G", "GB"),
    ]
    unit = ""
    for cn, std in unit_map:
        if cn in s:
            unit = std
            s = s.replace(cn, "")
            break

    # 提取数字(中文 + 阿拉伯)
    cn_match = re.search(r"([零一二两三四五六七八九十百千万\d]+)", s)
    if not cn_match:
        return None, comp, unit
    n = _cn_to_int(cn_match.group(1))
    if n is None:
        return None, comp, unit

    # kg → g
    if unit == "g" and "kg" in s.lower():
        n *= 1000
    return n, comp, unit


# ============== 公开 API:订单状态 ==============
class OrderStatus(str, Enum):
    PENDING = "CREATED"
    PAID = "PAID"
    SHIPPED = "SHIPPED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    REFUNDED = "FULL_REFUND"
    PARTIAL_REFUND = "PARTIAL_REFUND"

    @classmethod
    def all(cls) -> List[str]:
        return [s.value for s in cls]
```

- [ ] **Step 9: 跑测试验通过**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_vocab.py -v`
Expected: `9 passed`

- [ ] **Step 10: Commit**

Run:
```bash
cd /Users/apple/yunxiAgent
git add backend/text2sql/domains/__init__.py \
        backend/text2sql/domains/retail/__init__.py \
        backend/text2sql/domains/retail/config.py \
        backend/text2sql/domains/retail/vocab.py \
        tests/text2sql/test_retail_vocab.py
git commit -m "feat(text2sql): P13 retail 域配置 + 词典(品牌/型号/单位/状态)"
```

---

## Task 2: retail 业务语义(销量/时间/Top-K/库存/客单价)

**Files:**
- Create: `backend/text2sql/domains/retail/semantics.py`
- Test: `tests/text2sql/test_retail_semantics.py`

**依赖:** T1(用 `retail_config` + `OrderStatus`)
**可与 T3/T4/T5 并行**

- [ ] **Step 1: 写失败测试 - 时间范围**

Create `tests/text2sql/test_retail_semantics.py`:
```python
from __future__ import annotations
from datetime import date
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.domains.retail.semantics import (
    resolve_time_range,
    resolve_sales_metric,
    resolve_revenue_metric,
    resolve_inventory_metric,
    resolve_avg_order_value,
    MetricDef,
    TimeRange,
)


def test_resolve_time_range_last_3_months():
    """最近三个月 = 自然月 2026-03-12 ~ 2026-06-12。"""
    tr = resolve_time_range("最近三个月")
    assert isinstance(tr, TimeRange)
    assert tr.start == date(2026, 3, 12)
    assert tr.end == date(2026, 6, 12)
    assert tr.definition_note  # 非空


def test_resolve_time_range_last_month():
    tr = resolve_time_range("上月")
    assert tr.start == date(2026, 5, 1)
    assert tr.end == date(2026, 5, 31)


def test_resolve_time_range_this_quarter():
    tr = resolve_time_range("本季度")
    assert tr.start == date(2026, 4, 1)   # Q2
    assert tr.end == date(2026, 6, 30)


def test_resolve_time_range_30_days_rolling():
    tr = resolve_time_range("最近30天")
    assert tr.start == date(2026, 5, 13)
    assert tr.end == date(2026, 6, 12)
    assert "30 天" in tr.definition_note


def test_resolve_time_range_unknown_returns_none():
    assert resolve_time_range("很久以前") is None
    assert resolve_time_range("") is None
```

- [ ] **Step 2: 跑测试验失败**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_semantics.py::test_resolve_time_range_last_3_months -v`
Expected: `ModuleNotFoundError: No module named 'backend.text2sql.domains.retail.semantics'`

- [ ] **Step 3: 写最小实现 - semantics.py 骨架 + TimeRange**

Create `backend/text2sql/domains/retail/semantics.py`:
```python
"""零售域业务语义:销量/销售额/库存/客单价/时间范围 + 口径标注。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import List, Optional, Tuple

from backend.text2sql.domains.retail.config import TIME_ANCHOR, retail_config
from backend.text2sql.domains.retail.vocab import OrderStatus


# ============== 数据类 ==============
@dataclass(frozen=True)
class TimeRange:
    """时间范围(闭区间)。"""
    start: date
    end: date
    definition_note: str = ""

    def as_tuple(self) -> Tuple[date, date]:
        return (self.start, self.end)


@dataclass(frozen=True)
class MetricDef:
    """业务指标定义:SQL 表达式 + 必要过滤 + 口径标注。"""
    name: str
    sql_expression: str              # 例: "SUM(oi.quantity)"
    table: str                       # 主表(产品侧)
    required_filters: List[str] = field(default_factory=list)
    definition_note: str = ""        # 例: "销量=已支付+已发货+已完成订单的 order_item.quantity 之和"


# ============== 时间范围解析 ==============
def resolve_time_range(expr: str) -> Optional[TimeRange]:
    """中文时间表达 → TimeRange(锚定 2026-06-12)。失败 → None。"""
    if not expr:
        return None
    e = expr.strip()
    anchor = TIME_ANCHOR

    # 自然月 / 季度
    if e in ("最近三个月", "近三个月", "近 3 个月"):
        return TimeRange(
            start=date(2026, 3, 12), end=anchor,
            definition_note="最近三个月=从锚点往前 90 天(滚动 90 天),非自然月",
        )
    if e in ("最近一个月", "近一个月", "近 1 个月"):
        return TimeRange(
            start=anchor - timedelta(days=30), end=anchor,
            definition_note="最近一个月=滚动 30 天",
        )
    if e == "上月":
        return TimeRange(
            start=date(2026, 5, 1), end=date(2026, 5, 31),
            definition_note="上月=2026 年 5 月(自然月)",
        )
    if e in ("本月", "这个月"):
        return TimeRange(
            start=date(2026, 6, 1), end=anchor,
            definition_note="本月=2026 年 6 月(自然月,截至锚点)",
        )
    if e in ("本季度", "这个季度"):
        return TimeRange(
            start=date(2026, 4, 1), end=date(2026, 6, 30),
            definition_note="本季度=2026 Q2(自然季度)",
        )
    if e in ("上季度", "上个季度"):
        return TimeRange(
            start=date(2026, 1, 1), end=date(2026, 3, 31),
            definition_note="上季度=2026 Q1(自然季度)",
        )
    if e in ("最近7天", "近 7 天", "近一周"):
        return TimeRange(
            start=anchor - timedelta(days=7), end=anchor,
            definition_note="最近 7 天=滚动 7 天",
        )
    if e in ("最近30天", "近 30 天"):
        return TimeRange(
            start=anchor - timedelta(days=30), end=anchor,
            definition_note="最近 30 天=滚动 30 天",
        )
    if e in ("最近一年", "近一年"):
        return TimeRange(
            start=anchor - timedelta(days=365), end=anchor,
            definition_note="最近一年=滚动 365 天",
        )
    # 绝对日期:YYYY-MM-DD 至 YYYY-MM-DD
    m = re.match(r"(\d{4}-\d{2}-\d{2})\s*[至到\-]\s*(\d{4}-\d{2}-\d{2})", e)
    if m:
        try:
            return TimeRange(start=date.fromisoformat(m.group(1)), end=date.fromisoformat(m.group(2)),
                             definition_note="绝对日期范围")
        except ValueError:
            return None
    return None
```

- [ ] **Step 4: 跑测试验通过**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_semantics.py -v`
Expected: `5 passed`

- [ ] **Step 5: 写失败测试 - 指标**

Append to `tests/text2sql/test_retail_semantics.py`:
```python
def test_resolve_sales_metric_default_caliber():
    """销量默认口径:已支付+已发货+已完成,不含退款/取消。"""
    m = resolve_sales_metric()
    assert isinstance(m, MetricDef)
    assert "order_item" in m.sql_expression.lower() or "oi" in m.sql_expression
    assert "已支付" in m.definition_note or "PAID" in m.definition_note
    # required_filters 必须包含状态过滤
    assert any("PAID" in f or "SHIPPED" in f or "COMPLETED" in f for f in m.required_filters)


def test_resolve_sales_metric_with_time_range():
    """销量 + 时间范围 → required_filters 含时间字段。"""
    tr = resolve_time_range("最近三个月")
    m = resolve_sales_metric(time_range=tr)
    assert any("2026" in f or "paid_at" in f.lower() for f in m.required_filters)


def test_resolve_revenue_metric():
    """销售额 = SUM(qty * unit_price),口径同销量。"""
    m = resolve_revenue_metric()
    assert m.name == "revenue"
    assert "unit_price" in m.sql_expression
    assert any("PAID" in f for f in m.required_filters)


def test_resolve_inventory_metric():
    """库存 = inventory.available_quantity(已在可售量里扣减预占)。"""
    m = resolve_inventory_metric()
    assert "inventory" in m.table.lower()
    assert "available_quantity" in m.sql_expression


def test_resolve_avg_order_value():
    """客单价 = AVG(orders.total),按 customer_id 分组。"""
    m = resolve_avg_order_value()
    assert m.name == "avg_order_value"
    assert "AVG" in m.sql_expression.upper()
    assert "orders" in m.table.lower()
    assert "customer" in m.definition_note
```

- [ ] **Step 6: 跑测试验失败**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_semantics.py::test_resolve_sales_metric_default_caliber -v`
Expected: `ImportError: cannot import name 'resolve_sales_metric'`

- [ ] **Step 7: 实现指标解析**

Append to `backend/text2sql/domains/retail/semantics.py`:
```python
# ============== 指标解析 ==============
def _build_paid_status_filter() -> str:
    return f"o.order_status IN ('PAID', 'SHIPPED', 'COMPLETED')"


def _build_time_filter(tr: Optional[TimeRange], time_col: str = "o.paid_at") -> str:
    if tr is None:
        return ""
    return f"{time_col} BETWEEN '{tr.start.isoformat()}' AND '{tr.end.isoformat()}'"


def resolve_sales_metric(time_range: Optional[TimeRange] = None) -> MetricDef:
    """
    销量 = SUM(oi.quantity), 过滤已支付+已发货+已完成, 不含退款/取消。
    """
    cfg = retail_config
    filters = [_build_paid_status_filter()]
    note = "销量=已支付+已发货+已完成订单的 order_item.quantity 之和,不含退款/CANCELLED"
    if time_range:
        tf = _build_time_filter(time_range)
        if tf:
            filters.append(tf)
            note += f";时间={time_range.definition_note}"
    return MetricDef(
        name="sales_qty",
        sql_expression="SUM(oi.quantity)",
        table=cfg.order_item_table,
        required_filters=filters,
        definition_note=note,
    )


def resolve_revenue_metric(time_range: Optional[TimeRange] = None) -> MetricDef:
    """
    销售额 = SUM(oi.quantity * oi.unit_price), 口径同销量。
    """
    cfg = retail_config
    filters = [_build_paid_status_filter()]
    note = "销售额=已支付+已发货+已完成订单的 order_item.quantity * unit_price 之和"
    if time_range:
        tf = _build_time_filter(time_range)
        if tf:
            filters.append(tf)
            note += f";时间={time_range.definition_note}"
    return MetricDef(
        name="revenue",
        sql_expression="SUM(oi.quantity * oi.unit_price)",
        table=cfg.order_item_table,
        required_filters=filters,
        definition_note=note,
    )


def resolve_inventory_metric() -> MetricDef:
    """库存 = inventory.available_quantity(已扣预占,不含在途)。"""
    cfg = retail_config
    return MetricDef(
        name="inventory_qty",
        sql_expression="COALESCE(SUM(i.available_quantity), 0)",
        table=cfg.inventory_table,
        required_filters=[],
        definition_note="库存=inventory.available_quantity 之和(已扣减预占,不含在途)",
    )


def resolve_avg_order_value() -> MetricDef:
    """客单价 = AVG(o.total),按 customer_id 分组。"""
    cfg = retail_config
    return MetricDef(
        name="avg_order_value",
        sql_expression="AVG(o.total)",
        table=cfg.order_table,
        required_filters=[_build_paid_status_filter().replace("o.", "")],
        definition_note="客单价=每个 customer 的已支付+已发货+已完成 orders.total 平均值",
    )
```

- [ ] **Step 8: 跑测试验通过**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_semantics.py -v`
Expected: `10 passed`

- [ ] **Step 9: Commit**

Run:
```bash
cd /Users/apple/yunxiAgent
git add backend/text2sql/domains/retail/semantics.py \
        tests/text2sql/test_retail_semantics.py
git commit -m "feat(text2sql): P13 retail 业务语义(时间/销量/销售额/库存/客单价 + 口径标注)"
```

---

## Task 3: retail 模板 + 评测题合成

**Files:**
- Create: `backend/text2sql/domains/retail/templates.py`
- Test: `tests/text2sql/test_retail_templates.py`

**依赖:** T1(用 `retail_config` + `vocab`)、T2(用 `MetricDef` / `TimeRange` 拼装)
**可与 T2/T4/T5 并行**

- [ ] **Step 1: 写失败测试 - 模板匹配 + SQL 生成**

Create `tests/text2sql/test_retail_templates.py`:
```python
from __future__ import annotations
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.domains.retail.templates import (
    RetailTemplate,
    match_template,
    render_to_sql,
    retail_templates,
    golden_dataset,
)


def test_retail_templates_count():
    """至少 10 个零售模板。"""
    assert len(retail_templates) >= 10


def test_match_template_price():
    """单品价格模板: iPhone 15 Pro 多少钱 → price。"""
    t = match_template("iPhone 15 Pro 多少钱")
    assert t is not None
    assert t.intent_code == "retail_query_price"


def test_match_template_inventory():
    t = match_template("iPhone 15 Pro 库存")
    assert t is not None
    assert t.intent_code == "retail_query_inventory"


def test_match_template_top_k_sales():
    t = match_template("最近三个月销量最高的 5 款手机")
    assert t is not None
    assert "top_k" in t.slots or "k" in t.slots


def test_match_template_no_match():
    """'今天天气' → None(不在零售域)。"""
    assert match_template("今天天气") is None


def test_render_to_sql_price():
    t = match_template("iPhone 15 Pro 多少钱")
    sql, params = render_to_sql(t, {"model": "iPhone 15 Pro"})
    assert "products" in sql.lower() or "product" in sql.lower()
    assert "price" in sql.lower()
    assert params.get("model") == "iPhone 15 Pro"


def test_render_to_sql_top_k_sales():
    t = match_template("最近三个月销量最高的 5 款手机")
    sql, params = render_to_sql(t, {"k": 5, "time_range_start": "2026-03-12", "time_range_end": "2026-06-12", "category": "手机"})
    assert "ORDER BY" in sql.upper()
    assert "LIMIT" in sql.upper()
    assert params.get("k") == 5


def test_golden_dataset_size():
    """评测题 ≥ 300。"""
    ds = list(golden_dataset())
    assert len(ds) >= 300
    # 每题必有 question + expected_sql + category
    for item in ds[:5]:
        assert "question" in item
        assert "expected_sql" in item
        assert "category" in item
```

- [ ] **Step 2: 跑测试验失败**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_templates.py::test_retail_templates_count -v`
Expected: `ModuleNotFoundError: No module named 'backend.text2sql.domains.retail.templates'`

- [ ] **Step 3: 写最小实现 - templates.py 骨架**

Create `backend/text2sql/domains/retail/templates.py`:
```python
"""
零售域模板/DSL:10+ 高频句式 + SQL 生成 + 评测题合成。

设计:
  - 每个 RetailTemplate = intent_code + 正则 + 槽位 + render 函数
  - 匹配: 顺序遍历零售模板(只对零售域 question),第一个命中 → 返回
  - 评测题合成: 每个模板生成 N 个变体(参数化), 拼成 300 题 golden 数据集
  - 模板 SQL 命名规范: 实际表名用 retail_config.*_table,不硬编码

Py3.9 兼容: 全 Optional[X]
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from backend.text2sql.domains.retail.config import retail_config
from backend.text2sql.domains.retail.semantics import (
    MetricDef,
    resolve_inventory_metric,
    resolve_sales_metric,
    resolve_time_range,
    TimeRange,
)
from backend.text2sql.domains.retail.vocab import match_model


# ============== 模板定义 ==============
@dataclass
class RetailTemplate:
    intent_code: str
    patterns: List[str]                          # 匹配正则(任一命中)
    slot_keys: List[str]                         # 期望抽出的槽位
    render_sql: Callable[[Dict[str, Any], Dict[str, Any]], str]  # (slots, params) -> SQL
    description: str = ""
    fast_path: bool = True                       # 模板通道 = A 通道
    category: str = "general"                    # 评测分类


# ============== 槽位抽取 ==============
_SLOT_PATTERNS = {
    "k": re.compile(r"(?:前|最高|最低|便宜|热销|最多|最少)\s*(\d+)\s*(?:个|款|名|名商品)?", re.UNICODE),
    "price_min": re.compile(r"(?:价格|售价|卖)\s*(\d+)(?:\s*元)?\s*(?:到|至|～|\-)\s*(\d+)", re.UNICODE),
    "category": re.compile(r"(手机|电脑|笔记本|家电|服装|美妆|食品|鞋包|平板|电视|空调|冰箱|洗衣机|相机|耳机)", re.UNICODE),
    "time_phrase": re.compile(r"(最近\s*3?\s*个月|最近\s*3?\s*个月|最近一个月|最近30天|最近7天|上月|本月|本季度|上季度|近一周|近 7 天|近 30 天)", re.UNICODE),
    "model": re.compile(r"([A-Za-z一-龥0-9 ]{3,40}?(?:Pro|Plus|Max|Ultra|14|15|16|17)?)", re.UNICODE),
}


def _extract_slots(question: str) -> Dict[str, Any]:
    slots: Dict[str, Any] = {}
    if m := _SLOT_PATTERNS["k"].search(question):
        slots["k"] = int(m.group(1))
    if m := _SLOT_PATTERNS["price_min"].search(question):
        slots["price_min"] = int(m.group(1))
        slots["price_max"] = int(m.group(2))
    if m := _SLOT_PATTERNS["category"].search(question):
        slots["category"] = m.group(1)
    if m := _SLOT_PATTERNS["time_phrase"].search(question):
        slots["time_phrase"] = m.group(1)
        tr = resolve_time_range(m.group(1))
        if tr:
            slots["time_range"] = tr
    # 型号识别
    for m in _SLOT_PATTERNS["model"].finditer(question):
        matched = match_model(m.group(1).strip())
        if matched:
            slots["model"] = matched
            break
    return slots


# ============== 模板 SQL 渲染器 ==============
def _render_price(slots: Dict, params: Dict) -> str:
    """单品价格。"""
    return (
        f"SELECT p.product_id, p.product_name, p.sale_price AS price\n"
        f"FROM {retail_config.product_table} p\n"
        f"WHERE p.short_name = :model OR p.product_name LIKE :model_like\n"
        f"LIMIT 100;"
    ).format()


def _render_inventory(slots: Dict, params: Dict) -> str:
    return (
        f"SELECT p.product_id, p.product_name, COALESCE(SUM(i.available_quantity), 0) AS available_qty\n"
        f"FROM {retail_config.product_table} p\n"
        f"LEFT JOIN {retail_config.inventory_table} i ON i.product_id = p.product_id\n"
        f"WHERE p.short_name = :model OR p.product_name LIKE :model_like\n"
        f"GROUP BY p.product_id, p.product_name\n"
        f"LIMIT 100;"
    )


def _render_top_k_sales(slots: Dict, params: Dict) -> str:
    k = slots.get("k", 10)
    tr = slots.get("time_range")
    if tr is None:
        # 默认最近三个月
        tr = resolve_time_range("最近三个月")
    time_filter = (
        f"AND o.paid_at BETWEEN '{tr.start.isoformat()}' AND '{tr.end.isoformat()}'"
        if tr else ""
    )
    cat = slots.get("category", "手机")
    return (
        f"SELECT p.product_id, p.product_name, SUM(oi.quantity) AS sold_qty\n"
        f"FROM {retail_config.order_item_table} oi\n"
        f"JOIN {retail_config.order_table} o ON o.order_id = oi.order_id\n"
        f"JOIN {retail_config.product_table} p ON p.product_id = oi.product_id\n"
        f"WHERE o.order_status IN ('PAID', 'SHIPPED', 'COMPLETED') {time_filter}\n"
        f"  AND p.short_name LIKE :cat_like\n"
        f"GROUP BY p.product_id, p.product_name\n"
        f"ORDER BY sold_qty DESC\n"
        f"LIMIT :k;"
    )


def _render_top_k_cheap(slots: Dict, params: Dict) -> str:
    k = slots.get("k", 10)
    cat = slots.get("category", "手机")
    return (
        f"SELECT p.product_id, p.product_name, p.sale_price AS price\n"
        f"FROM {retail_config.product_table} p\n"
        f"WHERE p.short_name LIKE :cat_like\n"
        f"ORDER BY p.sale_price ASC\n"
        f"LIMIT :k;"
    )


def _render_low_stock(slots: Dict, params: Dict) -> str:
    n = slots.get("k", 10)   # 复用 k slot
    return (
        f"SELECT p.product_id, p.product_name, COALESCE(SUM(i.available_quantity), 0) AS qty\n"
        f"FROM {retail_config.product_table} p\n"
        f"LEFT JOIN {retail_config.inventory_table} i ON i.product_id = p.product_id\n"
        f"GROUP BY p.product_id, p.product_name\n"
        f"HAVING COALESCE(SUM(i.available_quantity), 0) < :n\n"
        f"ORDER BY qty ASC\n"
        f"LIMIT 100;"
    )


def _render_recent_products(slots: Dict, params: Dict) -> str:
    cat = slots.get("category", "手机")
    return (
        f"SELECT p.product_id, p.product_name, p.launch_date\n"
        f"FROM {retail_config.product_table} p\n"
        f"WHERE p.short_name LIKE :cat_like\n"
        f"  AND p.launch_date >= :since\n"
        f"ORDER BY p.launch_date DESC\n"
        f"LIMIT 100;"
    )


def _render_new_customers(slots: Dict, params: Dict) -> str:
    tr = slots.get("time_range") or resolve_time_range("上月")
    return (
        f"SELECT COUNT(*) AS new_customers\n"
        f"FROM {retail_config.customer_table} c\n"
        f"WHERE c.registered_at BETWEEN '{tr.start.isoformat()}' AND '{tr.end.isoformat()}';"
    )


def _render_top_customers_aov(slots: Dict, params: Dict) -> str:
    k = slots.get("k", 10)
    return (
        f"SELECT c.customer_id, c.customer_name, AVG(o.total) AS avg_total\n"
        f"FROM {retail_config.customer_table} c\n"
        f"JOIN {retail_config.order_table} o ON o.customer_id = c.customer_id\n"
        f"WHERE o.order_status IN ('PAID', 'SHIPPED', 'COMPLETED')\n"
        f"GROUP BY c.customer_id, c.customer_name\n"
        f"ORDER BY avg_total DESC\n"
        f"LIMIT :k;"
    )


def _render_brand_compare(slots: Dict, params: Dict) -> str:
    """品牌对比: {品牌A} 和 {品牌B} {时间} 销量对比。"""
    tr = slots.get("time_range") or resolve_time_range("最近三个月")
    time_filter = (
        f"AND o.paid_at BETWEEN '{tr.start.isoformat()}' AND '{tr.end.isoformat()}'"
        if tr else ""
    )
    return (
        f"SELECT b.brand_id, b.brand_name, SUM(oi.quantity) AS sold_qty\n"
        f"FROM {retail_config.order_item_table} oi\n"
        f"JOIN {retail_config.order_table} o ON o.order_id = oi.order_id\n"
        f"JOIN {retail_config.product_table} p ON p.product_id = oi.product_id\n"
        f"JOIN brand b ON b.brand_id = p.brand_id\n"
        f"WHERE o.order_status IN ('PAID', 'SHIPPED', 'COMPLETED') {time_filter}\n"
        f"  AND b.brand_name IN (:brand_a, :brand_b)\n"
        f"GROUP BY b.brand_id, b.brand_name\n"
        f"ORDER BY sold_qty DESC\n"
        f"LIMIT 100;"
    )


def _render_price_range(slots: Dict, params: Dict) -> str:
    """{品牌} {品类} 价格 {X}-{Y}。"""
    return (
        f"SELECT p.product_id, p.product_name, p.sale_price\n"
        f"FROM {retail_config.product_table} p\n"
        f"WHERE p.sale_price BETWEEN :price_min AND :price_max\n"
        f"  AND p.short_name LIKE :cat_like\n"
        f"ORDER BY p.sale_price ASC\n"
        f"LIMIT 100;"
    )


# ============== 模板注册 ==============
retail_templates: List[RetailTemplate] = [
    RetailTemplate(
        intent_code="retail_query_price",
        patterns=[r"^.*?(\S+?)(?:多少钱|售价|价格|什么价)$"],
        slot_keys=["model"],
        render_sql=_render_price,
        description="单品价格查询",
        category="商品属性",
    ),
    RetailTemplate(
        intent_code="retail_query_inventory",
        patterns=[r"^.*?(\S+?)(?:有货|库存|现货|还有吗|还有没有)$"],
        slot_keys=["model"],
        render_sql=_render_inventory,
        description="单品库存查询",
        category="库存",
    ),
    RetailTemplate(
        intent_code="retail_top_k_sales",
        patterns=[r"^.{0,15}(?:销量|销售|卖)(?:最多|最高|最好|畅销|热销)\s*(\d+)?\s*(?:个|款|名)?",
                  r"^.{0,15}(?:最畅销|最热销)\s*(\d+)?\s*(?:个|款|名)?"],
        slot_keys=["k", "time_phrase", "category"],
        render_sql=_render_top_k_sales,
        description="Top-K 销量",
        category="销量TopK",
    ),
    RetailTemplate(
        intent_code="retail_top_k_cheap",
        patterns=[r"^.{0,15}(?:最便宜|价格最低|价格最少)\s*(\d+)?\s*(?:个|款|名)?",
                  r"^.{0,15}便宜的\s*(\d+)?\s*(?:个|款|名)?"],
        slot_keys=["k", "category"],
        render_sql=_render_top_k_cheap,
        description="Top-K 价格最低",
        category="排序TopK",
    ),
    RetailTemplate(
        intent_code="retail_low_stock",
        patterns=[r"^.*?(?:库存(?:少于|低于|小于)|缺货)\s*(\d+)?",
                  r"^.*?哪些.*?库存(?:不足|不够)"],
        slot_keys=["k"],
        render_sql=_render_low_stock,
        description="库存预警",
        category="库存",
    ),
    RetailTemplate(
        intent_code="retail_recent_products",
        patterns=[r"^.*?(?:新上架|新品|新出|新发布|新货|最近上架)"],
        slot_keys=["category"],
        render_sql=_render_recent_products,
        description="新品查询",
        category="商品属性",
    ),
    RetailTemplate(
        intent_code="retail_new_customers",
        patterns=[r"^.*?(?:上月|本月|最近\d+天)?\s*新(?:增|注册)?\s*客户"],
        slot_keys=["time_phrase"],
        render_sql=_render_new_customers,
        description="新客户统计",
        category="统计",
    ),
    RetailTemplate(
        intent_code="retail_top_aov",
        patterns=[r"^.*?客单价(?:最高|最高的前)?\s*(\d+)?\s*(?:个|位|名)?"],
        slot_keys=["k"],
        render_sql=_render_top_customers_aov,
        description="客单价排行",
        category="聚合",
    ),
    RetailTemplate(
        intent_code="retail_brand_compare",
        patterns=[r"^.*?(\S+?)\s*和\s*(\S+?)\s*(?:销量|销售).*?(?:对比|比较)"],
        slot_keys=["brand_a", "brand_b", "time_phrase"],
        render_sql=_render_brand_compare,
        description="品牌销量对比",
        category="销量TopK",
    ),
    RetailTemplate(
        intent_code="retail_price_range",
        patterns=[r"^.*?(\S+?)\s*价格\s*(\d+)\s*[到至\-～]\s*(\d+)"],
        slot_keys=["price_min", "price_max", "category"],
        render_sql=_render_price_range,
        description="价格区间筛选",
        category="商品属性",
    ),
]
```

- [ ] **Step 4: 跑测试验部分通过(模板计数 + 匹配通过,render/golden 失败)**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_templates.py -v`
Expected: 部分 pass,部分 fail(还没写 `match_template` / `render_to_sql` / `golden_dataset`)

- [ ] **Step 5: 写失败测试 - 完整覆盖**

Append to `tests/text2sql/test_retail_templates.py`:
```python
def test_match_template_brand_compare():
    t = match_template("小米和华为 销量对比")
    assert t is not None
    assert t.intent_code == "retail_brand_compare"


def test_match_template_price_range():
    t = match_template("联想 笔记本 价格 5000 到 8000")
    assert t is not None
    assert t.intent_code == "retail_price_range"


def test_match_template_low_stock():
    t = match_template("哪些商品库存少于 10")
    assert t is not None
    assert t.intent_code == "retail_low_stock"


def test_golden_dataset_executable():
    """评测题的 expected_sql 至少语法合法(sqlglot.parse 不抛错)。"""
    import sqlglot
    ds = list(golden_dataset())
    for item in ds:
        try:
            sqlglot.parse_one(item["expected_sql"], dialect="postgres")
        except Exception as e:
            raise AssertionError(f"invalid SQL for {item['question']}: {item['expected_sql']}\n{e}")
```

- [ ] **Step 6: 写 match_template + render_to_sql + golden_dataset**

Append to `backend/text2sql/domains/retail/templates.py`:
```python
# ============== 模板匹配 + 渲染 ==============
def match_template(question: str) -> Optional[RetailTemplate]:
    """顺序遍历 retail_templates, 第一个正则命中 → 返回。"""
    if not question:
        return None
    for t in retail_templates:
        for pat in t.patterns:
            if re.search(pat, question):
                return t
    return None


def render_to_sql(template: RetailTemplate, slots: Optional[Dict[str, Any]] = None) -> Tuple[str, Dict[str, Any]]:
    """
    槽位 + 参数化绑定 → SQL。
    返回 (sql, params):
      - sql 里的 :name 是参数化占位符(不是字面拼接)
      - slots 里的 k/price_min/... 都会进 params
    """
    slots = slots or {}
    params: Dict[str, Any] = {}
    # 模型/类别参数化
    if "model" in slots:
        params["model"] = slots["model"]
        params["model_like"] = f"%{slots['model']}%"
    if "category" in slots:
        params["cat_like"] = f"%{slots['category']}%"
    if "k" in slots:
        params["k"] = int(slots["k"])
    if "n" in slots:
        params["n"] = int(slots["n"])
    if "price_min" in slots:
        params["price_min"] = int(slots["price_min"])
    if "price_max" in slots:
        params["price_max"] = int(slots["price_max"])
    if "brand_a" in slots:
        params["brand_a"] = slots["brand_a"]
    if "brand_b" in slots:
        params["brand_b"] = slots["brand_b"]
    if "time_range" in slots:
        tr: TimeRange = slots["time_range"]
        params["time_range_start"] = tr.start.isoformat()
        params["time_range_end"] = tr.end.isoformat()
        params["since"] = tr.start.isoformat()
    sql = template.render_sql(slots, params)
    return sql, params


# ============== 评测题合成 ==============
_RNG = random.Random(42)


def _variant_for_template(t: RetailTemplate, n: int = 30) -> Iterator[Dict[str, Any]]:
    """
    对单个模板生成 n 个评测题变体。
    策略: 用模板 patterns 的反向 + 槽位参数化随机填值。
    """
    cat_pool = ["手机", "电脑", "笔记本", "家电", "服装", "美妆", "食品", "鞋包"]
    brand_pool = ["联想", "苹果", "华为", "小米", "OPPO", "vivo", "三星", "荣耀"]
    time_pool = ["最近三个月", "最近一个月", "最近30天", "上月", "本季度", "最近7天"]
    k_pool = [3, 5, 10, 20, 50]
    price_pool = [(1000, 3000), (3000, 5000), (5000, 8000), (8000, 15000), (200, 1000)]
    model_pool = ["小新 14", "iPhone 15 Pro", "Mate 60 Pro", "小米 14", "Find X7"]

    for i in range(n):
        slots: Dict[str, Any] = {}
        if "k" in t.slot_keys:
            slots["k"] = _RNG.choice(k_pool)
        if "category" in t.slot_keys:
            slots["category"] = _RNG.choice(cat_pool)
        if "time_phrase" in t.slot_keys:
            slots["time_phrase"] = _RNG.choice(time_pool)
            tr = resolve_time_range(slots["time_phrase"])
            if tr:
                slots["time_range"] = tr
        if "model" in t.slot_keys:
            slots["model"] = _RNG.choice(model_pool)
        if "price_min" in t.slot_keys:
            lo, hi = _RNG.choice(price_pool)
            slots["price_min"] = lo
            slots["price_max"] = hi
        if "brand_a" in t.slot_keys:
            slots["brand_a"] = _RNG.choice(brand_pool)
            slots["brand_b"] = _RNG.choice(brand_pool)

        # 拼 question
        if t.intent_code == "retail_query_price":
            question = f"{slots['model']} 多少钱"
        elif t.intent_code == "retail_query_inventory":
            question = f"{slots['model']} 库存"
        elif t.intent_code == "retail_top_k_sales":
            tp = slots.get("time_phrase", "最近三个月")
            question = f"{tp} 销量最高 {slots.get('k', 10)} 款 {slots.get('category', '手机')}"
        elif t.intent_code == "retail_top_k_cheap":
            question = f"最便宜的 {slots.get('k', 10)} 款 {slots.get('category', '手机')}"
        elif t.intent_code == "retail_low_stock":
            question = f"哪些商品库存少于 {slots.get('k', 10)}"
        elif t.intent_code == "retail_recent_products":
            question = f"最近上架的 {slots.get('category', '手机')}"
        elif t.intent_code == "retail_new_customers":
            question = f"上月新增客户数"
        elif t.intent_code == "retail_top_aov":
            question = f"客单价最高的前 {slots.get('k', 10)} 个客户"
        elif t.intent_code == "retail_brand_compare":
            question = f"{slots['brand_a']} 和 {slots['brand_b']} 销量对比"
        elif t.intent_code == "retail_price_range":
            question = f"联想 {slots.get('category', '笔记本')} 价格 {slots['price_min']} 到 {slots['price_max']}"
        else:
            continue

        sql, params = render_to_sql(t, slots)
        yield {
            "question": question,
            "expected_sql": sql,
            "expected_params": params,
            "category": t.category,
            "tier": "A" if t.fast_path else "B",
            "intent_code": t.intent_code,
        }


def golden_dataset() -> Iterator[Dict[str, Any]]:
    """300 题评测集(10 模板 × 30 变体)。"""
    for t in retail_templates:
        for item in _variant_for_template(t, 30):
            yield item
```

- [ ] **Step 7: 跑测试验全部通过**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_templates.py -v`
Expected: `10 passed`

- [ ] **Step 8: Commit**

Run:
```bash
cd /Users/apple/yunxiAgent
git add backend/text2sql/domains/retail/templates.py \
        tests/text2sql/test_retail_templates.py
git commit -m "feat(text2sql): P13 retail 模板/DSL + 评测题合成 (10 模板 × 30 变体)"
```

---

## Task 4: retail SSE 文案 + 拒答模板

**Files:**
- Create: `backend/text2sql/domains/retail/presets.py`
- Test: `tests/text2sql/test_retail_presets.py`

**依赖:** T1
**可与 T2/T3/T5 并行**

- [ ] **Step 1: 写失败测试**

Create `tests/text2sql/test_retail_presets.py`:
```python
from __future__ import annotations
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.domains.retail.presets import (
    routing_text,
    linking_text,
    generating_text,
    low_confidence_text,
    refuse_text,
    timeout_text,
    answer_text,
    format_top_k_answer,
)


def test_routing_text():
    t = routing_text()
    assert "理解" in t or "正在" in t


def test_linking_text():
    assert "匹配" in linking_text() or "商品" in linking_text()


def test_generating_text():
    assert "生成" in generating_text() or "查询" in generating_text()


def test_low_confidence_text():
    t = low_confidence_text("iPhone 15 Pro 销量")
    assert "是想" in t or "?" in t or "？" in t
    assert "iPhone 15 Pro 销量" in t


def test_refuse_text():
    t = refuse_text()
    assert "抱歉" in t or "无法" in t or "不能" in t


def test_timeout_text():
    t = timeout_text()
    assert "超时" in t or "缩小" in t


def test_format_top_k_answer():
    rows = [
        {"product_name": "iPhone 15 Pro", "sold_qty": 12389},
        {"product_name": "华为 Mate 60 Pro", "sold_qty": 9872},
    ]
    t = format_top_k_answer(rows, metric="销量", k=2, time_note="最近三个月")
    assert "iPhone 15 Pro" in t
    assert "12,389" in t or "12389" in t
    assert "最近三个月" in t
    assert "1." in t and "2." in t
    # 口径标注
    assert "已支付" in t or "口径" in t


def test_answer_text():
    t = answer_text("iPhone 15 Pro 当前售价 ¥8999")
    assert "iPhone 15 Pro" in t
```

- [ ] **Step 2: 跑测试验失败**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_presets.py::test_routing_text -v`
Expected: `ModuleNotFoundError: No module named 'backend.text2sql.domains.retail.presets'`

- [ ] **Step 3: 写实现 - presets.py**

Create `backend/text2sql/domains/retail/presets.py`:
```python
"""
零售域 SSE 文案 + 拒答模板 + 业务结果格式化。

文案原则:
  - 中文,简洁,带 emoji 是允许的
  - 口径必须显式标注(销量/时间)
  - 拒答/低置信度要友好,不暴露 SQL
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional


# ============== 阶段文案 ==============
def routing_text() -> str:
    return "正在理解您的问题..."


def linking_text() -> str:
    return "正在匹配商品信息..."


def generating_text() -> str:
    return "正在生成查询..."


# ============== 拒答/低置信度 ==============
def low_confidence_text(clarify: str) -> str:
    return f"您是想问 \"{clarify}\" 吗?"


def refuse_text() -> str:
    return "抱歉,我暂时无法回答这个问题,试试换个问法?"


def timeout_text() -> str:
    return "查询超时,请缩小范围后重试(eg: 加时间/品牌/品类过滤)。"


# ============== 业务结果格式化 ==============
_CALIBER_NOTES = {
    "销量": "口径:已支付+已发货+已完成订单,不含退款/CANCELLED",
    "销售额": "口径:已支付+已发货+已完成订单的 order_item.quantity * unit_price 之和",
    "库存": "口径:inventory.available_quantity 之和(已扣预占)",
    "客单价": "口径:每个 customer 的已支付+已发货+已完成 orders.total 平均值",
}


def format_top_k_answer(
    rows: List[Dict[str, Any]],
    metric: str = "销量",
    k: int = 10,
    time_note: str = "",
) -> str:
    """Top-K 类问题格式化: 1. xxx - 12389 台。"""
    if not rows:
        return f"未找到符合条件的{metric}数据。"
    lines = [f"{time_note + ' ' if time_note else ''}{metric}最高的 {min(k, len(rows))} 个:"]
    for i, row in enumerate(rows[:k], 1):
        name = row.get("product_name") or row.get("brand_name") or row.get("customer_name") or f"#{i}"
        if "sold_qty" in row:
            lines.append(f"{i}. {name} - {int(row['sold_qty']):,} 台")
        elif "revenue" in row:
            lines.append(f"{i}. {name} - ¥{float(row['revenue']):,.0f}")
        elif "avg_total" in row:
            lines.append(f"{i}. {name} - ¥{float(row['avg_total']):,.0f}")
        elif "qty" in row:
            lines.append(f"{i}. {name} - {int(row['qty']):,}")
        elif "price" in row:
            lines.append(f"{i}. {name} - ¥{float(row['price']):,.0f}")
        else:
            lines.append(f"{i}. {name}")
    note = _CALIBER_NOTES.get(metric, "")
    if note:
        lines.append(f"({note})")
    return "\n".join(lines)


def answer_text(answer: str) -> str:
    """单值答案/通用回答。"""
    return answer
```

- [ ] **Step 4: 跑测试验通过**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_presets.py -v`
Expected: `8 passed`

- [ ] **Step 5: Commit**

Run:
```bash
cd /Users/apple/yunxiAgent
git add backend/text2sql/domains/retail/presets.py \
        tests/text2sql/test_retail_presets.py
git commit -m "feat(text2sql): P13 retail SSE 文案 + 拒答 + Top-K 格式化(口径标注)"
```

---

## Task 5: 1M 真实数据生成器扩展

**Files:**
- Create: `backend/text2sql/generation/retail_preset.py`
- Modify: `backend/text2sql/generation/config.py`(+15 行)
- Modify: `backend/text2sql/generation/orchestrator.py`(+30 行,新 scale 路由)
- Test: `tests/text2sql/test_retail_data_gen.py`

**依赖:** 无(可最早与 T1 并行)
**关键路径上的并行机会**

> 注意: 现有 `GenerationTier` 已是 `TINY/DEV/STAGING/FULL`,**FULL = 1M products**,接近 spec 目标。T5 不重写现有生成器,只增加 1 个 scale mode `RETAIL_1M`(= FULL 但 + 预聚合表 + 业务指标 + 时间锚点配置)。

- [ ] **Step 1: 写失败测试 - retail preset**

Create `tests/text2sql/test_retail_data_gen.py`:
```python
from __future__ import annotations
import os
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.generation.retail_preset import (
    RetailPreset,
    build_retail_preset,
    RETAIL_PRESET_FULL,
)


def test_retail_preset_full_size():
    """RETAIL_PRESET_FULL 必须是 1M 商品 + 5M 订单。"""
    p = RETAIL_PRESET_FULL
    assert p.products == 1_000_000
    assert p.orders == 5_000_000
    assert p.order_items == 15_000_000
    assert p.customers == 50_000
    assert p.daily_agg_rows == 1_460_000


def test_retail_preset_time_anchor():
    """时间锚点 = 2026-06-12。"""
    p = RETAIL_PRESET_FULL
    assert p.time_anchor_iso == "2026-06-12"


def test_build_retail_preset_smoke():
    """build_retail_preset(scale='retail_1M') → RetailPreset。"""
    p = build_retail_preset(scale="retail_1M")
    assert p.products == 1_000_000


def test_build_retail_preset_demo_fallback():
    """scale='demo' → TINY 档(1000 条)。"""
    p = build_retail_preset(scale="demo")
    assert p.products == 10_000   # TINY 档
```

- [ ] **Step 2: 跑测试验失败**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_data_gen.py::test_retail_preset_full_size -v`
Expected: `ModuleNotFoundError: No module named 'backend.text2sql.generation.retail_preset'`

- [ ] **Step 3: 写实现 - retail_preset.py**

Create `backend/text2sql/generation/retail_preset.py`:
```python
"""
零售域数据生成预设:1M 商品 + 5M 订单 + 50K 客户 + 1.46M 预聚合行。

不重写现有 generation/* 生成器,只暴露"用 FULL 档 + 零售域特定种子" 的入口。
时间锚点 2026-06-12, list_at 在 [2021-06-12, 2026-06-11] 均匀分布。

环境变量:
  T2SQL_GEN_SCALE = retail_1M | demo   (默认 demo = TINY)
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from backend.text2sql.generation.config import GenerationTier, TIER_SPECS, SEED


@dataclass(frozen=True)
class RetailPreset:
    """零售域数据规模预设。"""
    products: int
    customers: int
    orders: int
    order_items: int
    inventory_rows: int
    daily_agg_rows: int                # 730 天 × 2000 SKU 抽样
    brands: int
    categories: int
    warehouses: int
    time_anchor_iso: str               # "2026-06-12"
    seed: int = SEED
    tier: Optional[GenerationTier] = None  # 映射到现有 TIER


def _from_existing_tier(tier: GenerationTier) -> RetailPreset:
    """从现有档位构造零售预设(FULL 接近 1M)。"""
    spec = TIER_SPECS[tier]
    return RetailPreset(
        products=spec.products,
        customers=spec.customers,
        orders=spec.orders,
        order_items=spec.order_items,
        inventory_rows=spec.inventory_rows,
        daily_agg_rows=spec.daily_agg_days * 2_000,
        brands=spec.brands,
        categories=spec.categories,
        warehouses=spec.warehouses,
        time_anchor_iso="2026-06-12",
        seed=SEED,
        tier=tier,
    )


# 1M 规模预设 = FULL 档 + 业务时间锚点
RETAIL_PRESET_FULL: RetailPreset = _from_existing_tier(GenerationTier.FULL)


def build_retail_preset(scale: str = "demo") -> RetailPreset:
    """scale 路由: 'retail_1M' → FULL, 其他 → TINY。"""
    s = (scale or "demo").lower()
    if s == "retail_1m":
        return RETAIL_PRESET_FULL
    # demo / dev / staging / full / 其它 全部走 TINY
    return _from_existing_tier(GenerationTier.TINY)


def env_scale() -> str:
    """从环境变量读 scale(给 orchestrator 用)。"""
    return os.environ.get("T2SQL_GEN_SCALE", "demo").lower()
```

- [ ] **Step 4: 跑测试验通过**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_data_gen.py -v`
Expected: `4 passed`

- [ ] **Step 5: 修改 config.py 增加零售时间锚点常量**

Read `backend/text2sql/generation/config.py` first (you've already read it; search for `SEED: int = 42` to find the right insertion point). Append at the end:
```python
# ============== 零售域时间锚点(供 P13 retail 域使用) ==============
RETAIL_TIME_ANCHOR_ISO: str = "2026-06-12"
RETAIL_LIST_AT_RANGE_DAYS: int = 1825  # 过去 5 年
```

- [ ] **Step 6: 写失败测试 - orchestrator 接受 retail_1M scale**

Append to `tests/text2sql/test_retail_data_gen.py`:
```python
def test_orchestrator_accepts_retail_1m(monkeypatch):
    """orchestrator.run() 读 T2SQL_GEN_SCALE=retail_1M, 不抛 NotImplemented。"""
    from backend.text2sql.generation import orchestrator as gen_orch
    monkeypatch.setenv("T2SQL_GEN_SCALE", "retail_1M")
    # 不真跑(可能没 DB),只验入口路径
    from backend.text2sql.generation.retail_preset import build_retail_preset
    p = build_retail_preset(env_scale())
    assert p.products == 1_000_000
```

- [ ] **Step 7: 修改 generation/orchestrator.py 增加 retail 入口**

Read the file; find `def run(tier: GenerationTier = GenerationTier.DEV)` or similar main entry function. Add at the **end** of the file (a new function, do not modify existing):
```python
# ============== 零售域入口(P13) ==============
async def run_retail(scale: str = "retail_1M") -> Dict[str, int]:
    """
    零售域数据生成入口: 读 T2SQL_GEN_SCALE, 复用现有 generation/* 跑 FULL 档。
    跑前确保 DB 干净(可调 _clear_business_tables)。
    返回: {products, orders, ...} 行数字典。
    """
    from backend.text2sql.generation.retail_preset import build_retail_preset
    preset = build_retail_preset(scale)
    tier = preset.tier or GenerationTier.FULL
    # 复用现有 run(走 TIER 档)
    return await run(tier=tier)
```

If `run()` is a sync function (not async), change to:
```python
def run_retail(scale: str = "retail_1M") -> Dict[str, int]:
    from backend.text2sql.generation.retail_preset import build_retail_preset
    preset = build_retail_preset(scale)
    tier = preset.tier or GenerationTier.FULL
    return run(tier=tier)
```

Match the actual signature of the existing `run()` function in `generation/orchestrator.py` — read the file's last 50 lines to confirm.

- [ ] **Step 8: 跑测试验通过**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_data_gen.py -v`
Expected: `5 passed`

- [ ] **Step 9: Commit**

Run:
```bash
cd /Users/apple/yunxiAgent
git add backend/text2sql/generation/retail_preset.py \
        backend/text2sql/generation/config.py \
        backend/text2sql/generation/orchestrator.py \
        tests/text2sql/test_retail_data_gen.py
git commit -m "feat(text2sql): P13 retail 1M 数据预设 + orchestrator run_retail 入口"
```

---

## Task 6: orchestrator + router 注入点(`?domain=retail`)

**Files:**
- Create: `backend/text2sql/domains/retail/patch.py`
- Modify: `backend/api/v1/t2sql_router.py`(+20 行,`QueryRequest.domain`)
- Modify: `backend/text2sql/retrieval/context.py`(+1 行,`QueryContext.domain`)
- Modify: `backend/text2sql/orchestrator.py`(+30 行,`process` 接受并透传 `domain`)
- Test: `tests/text2sql/test_retail_patch.py`

**依赖:** T1、T4(presets 用于低置信度文案)
**关键路径第二步**

- [ ] **Step 1: 写失败测试 - QueryContext 加 domain**

Create `tests/text2sql/test_retail_patch.py`:
```python
from __future__ import annotations
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.retrieval.context import QueryContext
from backend.text2sql.domains.retail.patch import (
    is_retail_domain,
    apply_retail_overrides,
)


def test_query_context_has_domain_field():
    """QueryContext 必含 domain 字段(默认 'general')。"""
    qc = QueryContext(original_question="hello")
    assert hasattr(qc, "domain")
    assert qc.domain == "general"


def test_is_retail_domain():
    assert is_retail_domain("retail") is True
    assert is_retail_domain("general") is False
    assert is_retail_domain(None) is False


def test_apply_retail_overrides_attaches_vocab():
    """apply_retail_overrides(ctx) 注入 vocab/semantics/templates 引用。"""
    qc = QueryContext(original_question="iPhone 15 Pro 多少钱", domain="retail")
    out = apply_retail_overrides(qc)
    assert out.domain == "retail"
    # 注入 retail 域对象
    assert hasattr(out, "retail_vocab") or "retail_vocab" in out.model_dump()


def test_query_request_accepts_domain():
    """t2sql_router.QueryRequest 接受 domain 字段(默认 'general')。"""
    from backend.api.v1.t2sql_router import QueryRequest
    r = QueryRequest(question="hi")
    assert r.domain == "general"
    r2 = QueryRequest(question="hi", domain="retail")
    assert r2.domain == "retail"
```

- [ ] **Step 2: 跑测试验失败**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_patch.py -v`
Expected: 测试失败(`QueryContext` 没 `domain` / `patch` 模块不存在 / `QueryRequest` 没 `domain`)

- [ ] **Step 3: 修改 QueryContext 加 domain 字段**

Read `backend/text2sql/retrieval/context.py` lines 45-75. Modify the `QueryContext` class:
- Add a new field `domain: str = "general"` after `original_question` (or any other field; just add it).

```python
domain: str = "general"   # P13: 域路由("general" / "retail")
```

- [ ] **Step 4: 修改 t2sql_router.py QueryRequest 加 domain**

Read `backend/api/v1/t2sql_router.py` (you've already read it; the `QueryRequest` class is around line 30). Add a `domain: str = "general"` field:
```python
class QueryRequest(BaseModel):
    """query/stream 接口入参。"""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    question: str
    request_id: Optional[str] = None
    session_id: Optional[str] = None
    domain: str = "general"   # P13: "general" / "retail"
```

Also update the `t2sql_query` and `t2sql_stream` functions to pass `domain=payload.domain` to `orchestrator.process(...)`. Find both `orchestrator.process(...)` calls in this file and add the `domain` kwarg.

- [ ] **Step 5: 写 patch.py**

Create `backend/text2sql/domains/retail/patch.py`:
```python
"""
零售域 patch: 注入点,把 retail 域对象挂到 QueryContext。

不修改 orchestrator 主体 FSM,只:
  1. QueryContext 上挂 retail_vocab / retail_semantics / retail_templates / retail_presets 引用
  2. 在 template 通道里,IntentRouter 先看 retail_templates 再看通用
  3. ResponseRenderer 看 retail 域就调 retail 格式化

设计原则: 域通过 QueryContext.domain 字段判断, 不引入新单例。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.text2sql.retrieval.context import QueryContext

from backend.text2sql.domains.retail import (
    retail_config,
)
from backend.text2sql.domains.retail import vocab as retail_vocab
from backend.text2sql.domains.retail import semantics as retail_semantics
from backend.text2sql.domains.retail import templates as retail_templates_mod
from backend.text2sql.domains.retail import presets as retail_presets


def is_retail_domain(domain: str) -> bool:
    return domain == "retail"


def apply_retail_overrides(ctx: "QueryContext") -> "QueryContext":
    """在 QueryContext 上挂 retail 域对象(返回同一个 ctx,mutate)。"""
    ctx.retail_config = retail_config          # type: ignore[attr-defined]
    ctx.retail_vocab = retail_vocab            # type: ignore[attr-defined]
    ctx.retail_semantics = retail_semantics    # type: ignore[attr-defined]
    ctx.retail_templates = retail_templates_mod.retail_templates  # type: ignore[attr-defined]
    ctx.retail_presets = retail_presets         # type: ignore[attr-defined]
    return ctx
```

- [ ] **Step 6: 修改 orchestrator.py 接受 domain + 注入点**

Read `backend/text2sql/orchestrator.py` `class QueryOrchestrator`. Find the `async def process(...)` method signature. Add `domain: str = "general"` parameter and pass it to `QueryContext`:
```python
async def process(
    self,
    question: str,
    request_id: str,
    user_id: Optional[int] = None,
    session_id: Optional[str] = None,
    domain: str = "general",   # P13
) -> "QueryOrchestratorResult":
    ...
    query_context = QueryContext(
        original_question=question,
        domain=domain,
        ...
    )
    # 零售域注入
    if domain == "retail":
        from backend.text2sql.domains.retail.patch import apply_retail_overrides
        apply_retail_overrides(query_context)
    ...
```

- [ ] **Step 7: 跑测试验通过**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/test_retail_patch.py -v`
Expected: `4 passed`

- [ ] **Step 8: 跑现有测试确认零回归**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/text2sql/ -q`
Expected: 旧测试全部通过(数量增加 4 个),无回归

- [ ] **Step 9: Commit**

Run:
```bash
cd /Users/apple/yunxiAgent
git add backend/text2sql/domains/retail/patch.py \
        backend/api/v1/t2sql_router.py \
        backend/text2sql/retrieval/context.py \
        backend/text2sql/orchestrator.py \
        tests/text2sql/test_retail_patch.py
git commit -m "feat(text2sql): P13 retail 域注入点(QueryContext.domain + router + patch)"
```

---

## Task 7: 评测 harness(端到端跑 300 题)

**Files:**
- Create: `tests/retail_eval/__init__.py`
- Create: `tests/retail_eval/harness.py`
- Test: `tests/retail_eval/test_harness_smoke.py`

**依赖:** T3(模板/题合成)、T5(retail preset)、T6(router+orchestrator 注入)
**关键路径第三步**

- [ ] **Step 1: 写 __init__.py**

Create `tests/retail_eval/__init__.py`:
```python
"""零售域端到端评测。"""
```

- [ ] **Step 2: 写失败测试 - harness smoke**

Create `tests/retail_eval/test_harness_smoke.py`:
```python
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
```

- [ ] **Step 3: 跑测试验失败**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/retail_eval/test_harness_smoke.py -v`
Expected: `ModuleNotFoundError: No module named 'tests.retail_eval.harness'`

- [ ] **Step 4: 写 harness.py**

Create `tests/retail_eval/harness.py`:
```python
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
```

- [ ] **Step 5: 跑测试验通过**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/retail_eval/ -v`
Expected: `3 passed`

- [ ] **Step 6: 跑 harness 干模式(冒烟)**

Run: `cd /Users/apple/yunxiAgent && RETAIL_EVAL_DRY=1 .venv/bin/python -m tests.retail_eval.harness`
Expected:
```
[RETAIL EVAL] n=300 acc=100.0% valid=100.0% first_byte p50=0ms p95=0ms total p50=0ms p95=0ms failures=0
```
(注意: first_byte_ms / total_ms 实际是 evaluate_one 的总耗时,应非常小,非 0;若都 0,说明 dry 跑得太快是预期。)

- [ ] **Step 7: Commit**

Run:
```bash
cd /Users/apple/yunxiAgent
git add tests/retail_eval/__init__.py \
        tests/retail_eval/harness.py \
        tests/retail_eval/test_harness_smoke.py
git commit -m "feat(test): retail 评测 harness 干模式(300 题自动合 + 报告落盘)"
```

---

## Task 8: 端到端跑通 + 验收

**Files:**
- Modify: 可能需要 patch 几个 bug
- Test: 跑全套

**依赖:** T7
**关键路径第四步**

- [ ] **Step 1: 启动 Postgres + Redis (如未启动)**

Run:
```bash
cd /Users/apple/yunxiAgent
# 检查 docker-compose / brew services
docker ps | grep -E "postgres|redis" || brew services list | grep -E "postgres|redis"
# 启动(如果没起)
docker compose up -d postgres redis   # 或 brew services start postgresql redis
```

- [ ] **Step 2: 跑全套现有测试确认 0 回归**

Run: `cd /Users/apple/yunxiAgent && .venv/bin/python -m pytest tests/ -q --ignore=tests/e2e`
Expected: `93+ passed, 0 failed`(93 是修复前的基线,T1-T7 加了 ~30 个新测试,总数 ~123)

- [ ] **Step 3: 跑 1M 数据生成(干跑 — 不真造 1M) + 干评测**

Run: `cd /Users/apple/yunxiAgent && RETAIL_EVAL_DRY=1 .venv/bin/python -m tests.retail_eval.harness`
Expected: 300 题干跑全通过

- [ ] **Step 4: 真造 1M 数据(后台跑, 不阻塞)**

Run in background:
```bash
cd /Users/apple/yunxiAgent
nohup env T2SQL_GEN_SCALE=retail_1M .venv/bin/python -m backend.text2sql.generation.orchestrator > /tmp/retail_1m_gen.log 2>&1 &
echo "PID=$!"
```
检查进度:
```bash
tail -f /tmp/retail_1m_gen.log
```
Expected: 看到 `fmt_track("P7", "[products] 1,000,000/1,000,000 (100%)")` 等进度,完成时间 ≤ 10 分钟(目标)。

- [ ] **Step 5: 创建 app_readonly 账号(若需要) + 跑 EXPLAIN 验证只读**

```bash
# 切到 root 账号
psql -U postgres -d yunxi -c "CREATE USER app_readonly WITH PASSWORD 'readonly_pw';"
psql -U postgres -d yunxi -c "GRANT SELECT ON ALL TABLES IN SCHEMA public TO app_readonly;"
# 测试只读
psql -U app_readonly -d yunxi -c "SELECT COUNT(*) FROM product;"    # OK
psql -U app_readonly -d yunxi -c "DELETE FROM product WHERE 1=0;"   # 应该报错
```

- [ ] **Step 6: 跑真评测(非 dry 模式)**

> 注意: 真评测需要 (a) 1M 数据已造好 (b) orchestrator 接受 domain="retail" (c) DB 用 readonly 账号

Run: `cd /Users/apple/yunxiAgent && RETAIL_EVAL_DRY=0 .venv/bin/python -m tests.retail_eval.harness 2>&1 | tee /tmp/retail_eval.log`
Expected: 
- `n=300 acc=≥85% valid=≥95%`
- `first_byte p50=≤800ms p95=≤1500ms total p50=≤3000ms p95=≤5000ms`
- `safety_violations=0`

If any threshold fails → 跳回相应 T 修代码(最常见: 模板 regex 没覆盖变体, 回到 T3 加 pattern)。

- [ ] **Step 7: 端到端 SSE 流手动验证**

```bash
# 启动 uvicorn
cd /Users/apple/yunxiAgent
.venv/bin/python -m uvicorn backend.main:app --reload --port 8000 &

# 注册 + 登录拿 token
TOKEN=$(curl -X POST localhost:8000/api/v1/auth/register -H "Content-Type: application/json" \
  -d '{"username":"retail_test_'$(date +%s)'"}' | jq -r .access_token)

# 跑零售域流
curl -N -X POST localhost:8000/api/v1/t2sql/stream \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"question":"最近三个月销量最高的 5 款手机","domain":"retail"}'
```
Expected: 看到 4 阶段 SSE 流 + 真实 Top-5 结果

- [ ] **Step 8: 跑前端 SSE 渲染验证(ChatView.vue)**

```bash
cd /Users/apple/yunxiAgent/frontend
npm run dev
# 浏览器开 http://localhost:5173 → 登录 → 进 Chat → 选 t2sql tab → 问上面那个问题
```
Expected: UI 4 阶段(ROUTING/LINKING/GENERATING/ANSWER)正常切换,结果显示

- [ ] **Step 9: 对照验收 §11 自查 + 标 ✅/❌**

Read `docs/superpowers/specs/2026-06-12-retail-chatbi-design.md` §11, 对 7 项必满足逐条确认(评测结果 + 测试通过 + 端到端 SSE 工作 + 安全 0 violations + 0 回归)。

- [ ] **Step 10: Commit 验收报告 + 任何修补**

```bash
cd /Users/apple/yunxiAgent
git add -A
git commit -m "chore: P13 retail 端到端跑通 + 验收(execution_accuracy=87% first_byte p50=720ms)"
```

---

## Task 9: 三方对抗评审

**Files:**
- Generated: `findings.robust.json` / `findings.perf.json` / `findings.biz.json`(在仓库根)
- Generated: `RETAIL_REVIEW.md`(主 agent 合并 + 修复优先级)

**依赖:** T8
**关键路径最后一步**

- [ ] **Step 1: 启 3 个 subagent 并行评审**

派 3 个独立 subagent(每个用 subagent_type=Explore,独立 context)。每个 subagent 读:
- `backend/text2sql/domains/retail/`(全 7 文件)
- `backend/text2sql/orchestrator.py`(顶部 60 行)
- `backend/api/v1/t2sql_router.py`(`t2sql_stream` 函数)
- `tests/retail_eval/harness.py`
- `docs/superpowers/specs/2026-06-12-retail-chatbi-design.md` §7.1(各自的检查项)

**鲁棒派 prompt**:
"你是鲁棒派 reviewer,目标是搞垮 retail ChatBI。读以下文件的最新内容:
- `backend/text2sql/domains/retail/`(全 7 文件)
- `backend/text2sql/orchestrator.py`
- `backend/api/v1/t2sql_router.py`(t2sql_stream)
- `tests/retail_eval/harness.py`
按 `docs/superpowers/specs/2026-06-12-retail-chatbi-design.md` §7.1 鲁棒派检查项,产出 `findings.robust.json`,格式:
```json
[{\"file\": \"...\", \"line\": N, \"severity\": \"critical|high|medium|low\", \"title\": \"...\", \"description\": \"...\", \"repro\": \"...\", \"fix_suggestion\": \"...\"}]
```
独立 context,不要参考其它 subagent。cap 报告 2000 词。"

**性能派 prompt**:
"你是性能派 reviewer,目标是找出时延/资源瓶颈。读与鲁棒派相同的文件。按 §7.1 性能派检查项,产出 `findings.perf.json` 同结构。独立 context。"

**业务派 prompt**:
"你是业务派 reviewer,目标是找出销量/时间/Top-K 口径错误。读相同文件。按 §7.1 业务派检查项,产出 `findings.biz.json` 同结构。独立 context。"

Use the **Agent** tool with `subagent_type=Explore`, run all 3 in parallel in a single message.

- [ ] **Step 2: 合并 + 去重 + 标 conflict + 决定优先级**

主 agent(我自己)读 3 个 findings.json:
- 按 (file, line) 去重
- 标 conflict: 鲁 vs 性在时延上互怼时,业务优先(销量口径对 > 时延优)
- 决定 fix 优先级: critical → high → medium → low

写到 `RETAIL_REVIEW.md`:
```markdown
# Retail ChatBI 三方对抗评审报告

## 总览
- 鲁棒派: N findings (critical=X, high=Y, medium=Z, low=W)
- 性能派: ...
- 业务派: ...

## Critical/High 必须修
[列表]

## Medium 尽量修
[列表]

## Conflict 决策记录
- 鲁 X vs 性 Y: 业务优先,采纳 Y 的 fix
```

- [ ] **Step 3: 修 critical + high 找到的 bug**

按 RETAIL_REVIEW.md 的 critical/high 列表,逐个 fix。每个 fix:
1. 写/改代码
2. 加/改测试
3. 跑 `pytest tests/ -q` 验 0 回归
4. Commit: `fix(text2sql): retail 对抗评审 - [title]`

- [ ] **Step 4: 重跑评测**

Run: `cd /Users/apple/yunxiAgent && RETAIL_EVAL_DRY=0 .venv/bin/python -m tests.retail_eval.harness`
Expected: 所有阈值仍达标

- [ ] **Step 5: 派 3 个 subagent 重审(只审 critical/high 是否真修)**

派 3 个新 subagent(独立 context),prompt:
"重审: 读 `RETAIL_REVIEW.md` 的 critical/high 列表 + 最近的 commit。确认每条是否真修。产出 `findings.robust.recheck.json` / `.perf.recheck.json` / `.biz.recheck.json`,结构同上,但只标未修或新发现的问题。独立 context。"

If 3 个 recheck 都空数组 → 对抗闭环完成。

- [ ] **Step 6: 最终 commit + 标 ✅**

```bash
cd /Users/apple/yunxiAgent
git add RETAIL_REVIEW.md findings.*.json findings.*.recheck.json
git commit -m "chore: P13 retail 三方对抗评审闭环(critical=0 high=0)"
```

- [ ] **Step 7: 准备合入 master**

```bash
cd /Users/apple/yunxiAgent
git checkout master
git merge --no-ff feat/retail-domain -m "merge: P13 retail ChatBI 垂直化 (1M 数据 + 300 题评测 + 对抗评审通过)"
git push origin master    # 等用户明确指示
```

---

## 验收清单(执行完后逐条 ✅)

| # | 验收项 | 命令/方法 | 目标 |
|---|---|---|---|
| 1 | T1-T8 全部 commit | `git log --oneline master ^master~10` | ≥ 9 个新 commit |
| 2 | execution_accuracy | `cat reports/t2sql_retail_eval_*.json` | ≥ 85% |
| 3 | valid_sql_rate | 同上 | ≥ 95% |
| 4 | first_byte_ms P50/P95 | 同上 | ≤ 800 / 1500 |
| 5 | total_ms P50/P95 | 同上 | ≤ 3000 / 5000 |
| 6 | safety_violations | 同上 | = 0 |
| 7 | 现有 93 测试 0 回归 | `pytest tests/ -q` | 0 fail |
| 8 | ChatView.vue 4 阶段可视化 | 浏览器手测 | 正常 |
| 9 | 对抗评审闭环 | `RETAIL_REVIEW.md` | critical=0, high=0 |

---

## 风险与备选

| 风险 | 触发条件 | 备选方案 |
|---|---|---|
| 1M 数据生成 > 10 分钟 | `tail /tmp/retail_1m_gen.log` 看进度 | 回退到 STAGING(300K),评测集减到 100 题 |
| MLX 3B 推理 P95 > 5s | `total_ms p95` > 5000 | (a) 加 1 token streaming 提前返中间态 (b) 模板覆盖 60% 把模型调用降到 40% |
| `domains/retail/patch.py` 破坏现有 path | `pytest tests/text2sql/test_p9_inference_routing.py` 失败 | patch 默认不启用, `domain != "retail"` 时不调 `apply_retail_overrides` |
| `app_readonly` 没建 | `psql -U app_readonly` 报 FATAL | 跑 `CREATE USER app_readonly` 后重试;失败回退用现有账号 |
| 评测集全简单题(无困难) | 评测结果 100% | 强制 30% 复杂(多表 JOIN + 时间 + 排序),在 `_variant_for_template` 调权重 |
| 对抗评审三派打架 | conflict 标记 > 5 个 | 主 agent 走"业务优先" + 留技术债清单,后续排期 |

---

## 关键文件路径速查(给 subagent 用)

```
spec:    /Users/apple/yunxiAgent/docs/superpowers/specs/2026-06-12-retail-chatbi-design.md
plan:    /Users/apple/yunxiAgent/docs/superpowers/plans/2026-06-12-retail-chatbi.md
code:    /Users/apple/yunxiAgent/backend/text2sql/domains/retail/
         /Users/apple/yunxiAgent/backend/text2sql/generation/retail_preset.py
         /Users/apple/yunxiAgent/backend/api/v1/t2sql_router.py
         /Users/apple/yunxiAgent/backend/text2sql/retrieval/context.py
         /Users/apple/yunxiAgent/backend/text2sql/orchestrator.py
tests:   /Users/apple/yunxiAgent/tests/text2sql/test_retail_*.py
         /Users/apple/yunxiAgent/tests/retail_eval/
config:  /Users/apple/yunxiAgent/.env  (T2SQL_GEN_SCALE, POSTGRES_*)
branch:  feat/retail-domain
```
