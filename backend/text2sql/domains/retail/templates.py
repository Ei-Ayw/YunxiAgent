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

    @property
    def slots(self) -> List[str]:
        """Alias for slot_keys(测试代码用 t.slots)。"""
        return self.slot_keys


# ============== 槽位抽取 ==============
_SLOT_PATTERNS = {
    "k": re.compile(r"(?:前|最高|最低|便宜|热销|最多|最少)\s*(\d+)\s*(?:个|款|名|名商品)?|(\d+)\s*(?:个|款|名|名商品)", re.UNICODE),
    "price_min": re.compile(r"(?:价格|售价|卖)\s*(\d+)(?:\s*元)?\s*(?:到|至|～|\-)\s*(\d+)", re.UNICODE),
    "category": re.compile(r"(手机|电脑|笔记本|家电|服装|美妆|食品|鞋包|平板|电视|空调|冰箱|洗衣机|相机|耳机)", re.UNICODE),
    "time_phrase": re.compile(r"(最近\s*3?\s*个月|最近一个月|最近30天|最近7天|最近一周|最近3天|上周|本周|上周一|本月|上月|上个月|本季度|上季度|近一周|近 7 天|近 30 天)", re.UNICODE),
    "model": re.compile(
        r"\b([A-Za-z][A-Za-z0-9]*(?:\s+(?:Pro|Plus|Max|Ultra|Mini|Lite|Air|Edge|Note))*(?:\s*\d{0,2}(?:\s*Pro)?)?)\b",
        re.UNICODE,
    ),
    "brand_pair": re.compile(r"([一-龥A-Za-z0-9]{2,8})\s*和\s*([一-龥A-Za-z0-9]{2,8})", re.UNICODE),
    "price_budget": re.compile(r"(\d+)\s*(?:块|元)", re.UNICODE),
    "order_id": re.compile(r"(?:订单|单号)\s*(\d+)", re.UNICODE),
    "model_pair": re.compile(r"(.{2,30}?)\s*(?:和|跟|vs|VS)\s*(.{2,30}?)(?:区别|对比|比较|选哪个)", re.UNICODE),
}


def extract_slots(question: str) -> Dict[str, Any]:
    slots: Dict[str, Any] = {}
    if m := _SLOT_PATTERNS["k"].search(question):
        # 第一个或第二个 group 可能是数字
        for g in (m.group(1), m.group(2)):
            if g and g.isdigit():
                slots["k"] = int(g)
                break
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
    # 型号识别 — 优先匹配长串(避免 3 字符垃圾)
    candidates = []
    for m in _SLOT_PATTERNS["model"].finditer(question):
        raw = m.group(1).strip()
        if len(raw) >= 3:
            candidates.append(raw)
    candidates.sort(key=len, reverse=True)
    for raw in candidates:
        matched = match_model(raw)
        if matched:
            slots["model"] = matched
            slots["_raw_model"] = raw
            break
    # 合成商品名(如"极光 Lite 2762")不在 model 词典里,但模板 prefix 可直接作为商品名查询。
    # 避免 model 缺失后退化为 LIKE '%%' 全表扫。
    if "model" not in slots:
        m_model_prefix = re.match(
            r"^(.+?)(?:多少钱|售价|价格|什么价|库存|现货|还有吗|还有没有|有货吗|评分|评价|好评率|几星|口碑|什么时候(?:到货|补货)|多久(?:到货|有货)|到货时间|补货时间)$",
            question,
        )
        if m_model_prefix:
            raw = m_model_prefix.group(1).strip()
            if raw:
                slots["model"] = raw
                slots["_raw_model"] = raw
    # 品牌对(A 和 B)
    if m := _SLOT_PATTERNS["brand_pair"].search(question):
        a, b = m.group(1).strip(), m.group(2).strip()
        # 用 vocab 验证(可能含 量词 等干扰,做去重)
        if a and b and a != b:
            slots["brand_a"] = a
            slots["brand_b"] = b
    # 预算/订单/型号对
    if m := _SLOT_PATTERNS["price_budget"].search(question):
        budget = int(m.group(1))
        slots["target_price"] = budget
        slots["price_min"] = max(0, int(budget * 0.8))
        slots["price_max"] = int(budget * 1.2)
    if m := _SLOT_PATTERNS["order_id"].search(question):
        slots["order_id"] = int(m.group(1))
    if m := _SLOT_PATTERNS["model_pair"].search(question):
        a, b = m.group(1).strip(), m.group(2).strip()
        if a and b and a != b:
            slots["model_a"] = match_model(a) or a
            slots["model_b"] = match_model(b) or b
    return slots


# ============== 模板 SQL 渲染器 ==============
def _render_price(slots: Dict, params: Dict) -> str:
    """单品价格。"""
    return (
        f"SELECT p.product_id, p.product_name, p.sale_price AS price\n"
        f"FROM {retail_config.product_table} p\n"
        f"WHERE p.short_name = :model OR p.product_name LIKE :model_like\n"
        f"LIMIT 100;"
    )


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
        f"WHERE c.registration_date BETWEEN '{tr.start.isoformat()}' AND '{tr.end.isoformat()}';"
    )


def _render_top_customers_aov(slots: Dict, params: Dict) -> str:
    k = slots.get("k", 10)
    return (
        f"SELECT c.customer_id, c.customer_name, AVG(o.actual_amount) AS avg_total\n"
        f"FROM {retail_config.customer_table} c\n"
        f"JOIN {retail_config.order_table} o ON o.customer_id = c.customer_id\n"
        f"WHERE o.order_status IN ('PAID', 'SHIPPED', 'COMPLETED')\n"
        f"GROUP BY c.customer_id, c.customer_name\n"
        f"ORDER BY avg_total DESC\n"
        f"LIMIT :k;"
    )


def _render_brand_compare(slots: Dict, params: Dict) -> str:
    """品牌对比: {品牌A} 和 {品牌B} {时间} 销量对比。

    不 JOIN brand 表(实际 schema 中 product.brand_id 是裸 int,没有 brand 表),
    改用 short_name LIKE 匹配品牌名(中英文都行)。
    """
    tr = slots.get("time_range") or resolve_time_range("最近三个月")
    time_filter = (
        f"AND o.paid_at BETWEEN '{tr.start.isoformat()}' AND '{tr.end.isoformat()}'"
        if tr else ""
    )
    return (
        f"SELECT side, brand_id, sold_qty FROM (\n"
        f"  SELECT 'A' AS side, p.brand_id, SUM(oi.quantity) AS sold_qty\n"
        f"  FROM {retail_config.order_item_table} oi\n"
        f"  JOIN {retail_config.order_table} o ON o.order_id = oi.order_id\n"
        f"  JOIN {retail_config.product_table} p ON p.product_id = oi.product_id\n"
        f"  WHERE o.order_status IN ('PAID', 'SHIPPED', 'COMPLETED') {time_filter}\n"
        f"    AND p.short_name LIKE :brand_a_like\n"
        f"  GROUP BY p.brand_id\n"
        f"  UNION ALL\n"
        f"  SELECT 'B' AS side, p.brand_id, SUM(oi.quantity) AS sold_qty\n"
        f"  FROM {retail_config.order_item_table} oi\n"
        f"  JOIN {retail_config.order_table} o ON o.order_id = oi.order_id\n"
        f"  JOIN {retail_config.product_table} p ON p.product_id = oi.product_id\n"
        f"  WHERE o.order_status IN ('PAID', 'SHIPPED', 'COMPLETED') {time_filter}\n"
        f"    AND p.short_name LIKE :brand_b_like\n"
        f"  GROUP BY p.brand_id\n"
        f") t LIMIT 100;"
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


def _render_recommend_by_price(slots: Dict, params: Dict) -> str:
    """价格附近商品推荐:5000 块左右的手机。"""
    price = float(params.get("target_price", 5000))
    low = max(0.0, price * 0.8)
    high = price * 1.2
    return (
        f"SELECT p.product_id, p.product_name, p.sale_price AS price, p.rating, p.sales_30d\n"
        f"FROM {retail_config.product_table} p\n"
        f"WHERE p.sale_price BETWEEN {low:.2f} AND {high:.2f}\n"
        f"  AND p.short_name LIKE :cat_like\n"
        f"ORDER BY p.rating DESC, p.sales_30d DESC, p.sale_price ASC\n"
        f"LIMIT :k;"
    )


def _render_product_compare(slots: Dict, params: Dict) -> str:
    """两个型号/关键词横向对比。"""
    return (
        f"SELECT p.product_id, p.product_name, p.sale_price AS price, p.rating, p.sales_30d, p.stock_total\n"
        f"FROM {retail_config.product_table} p\n"
        f"WHERE p.product_name LIKE :model_a_like OR p.product_name LIKE :model_b_like\n"
        f"ORDER BY p.rating DESC, p.sales_30d DESC\n"
        f"LIMIT 100;"
    )


def _render_refund_status(slots: Dict, params: Dict) -> str:
    """订单退款进度。"""
    return (
        f"SELECT r.refund_id, r.order_id, r.product_id, r.refund_amount, r.refund_status,\n"
        f"       r.refund_applied_at, r.refund_completed_at\n"
        f"FROM refund r\n"
        f"WHERE (:order_id = 0 OR r.order_id = :order_id)\n"
        f"ORDER BY r.refund_applied_at DESC\n"
        f"LIMIT :k;"
    )


def _render_refund_rate(slots: Dict, params: Dict) -> str:
    """退款率。"""
    tr = slots.get("time_range") or resolve_time_range("最近一个月")
    time_filter = (
        f"WHERE o.created_at BETWEEN '{tr.start.isoformat()}' AND '{tr.end.isoformat()}'"
        if tr else ""
    )
    return (
        f"SELECT COUNT(DISTINCT r.order_id) AS refund_orders, COUNT(DISTINCT o.order_id) AS total_orders,\n"
        f"       ROUND(COUNT(DISTINCT r.order_id) * 1.0 / NULLIF(COUNT(DISTINCT o.order_id), 0), 4) AS refund_rate\n"
        f"FROM {retail_config.order_table} o\n"
        f"LEFT JOIN refund r ON r.order_id = o.order_id\n"
        f"{time_filter}\n"
        f"LIMIT 100;"
    )


def _render_delivery_eta(slots: Dict, params: Dict) -> str:
    """到货/补货预估:看在途库存。"""
    return (
        f"SELECT p.product_id, p.product_name, COALESCE(SUM(i.in_transit_quantity), 0) AS in_transit_qty,\n"
        f"       COALESCE(SUM(i.available_quantity), 0) AS available_qty\n"
        f"FROM {retail_config.product_table} p\n"
        f"LEFT JOIN {retail_config.inventory_table} i ON i.product_id = p.product_id\n"
        f"WHERE p.short_name = :model OR p.product_name LIKE :model_like\n"
        f"GROUP BY p.product_id, p.product_name\n"
        f"LIMIT 100;"
    )


def _render_product_rating(slots: Dict, params: Dict) -> str:
    """商品评分/评价数。"""
    return (
        f"SELECT p.product_id, p.product_name, p.rating, p.rating_count\n"
        f"FROM {retail_config.product_table} p\n"
        f"WHERE p.short_name = :model OR p.product_name LIKE :model_like\n"
        f"ORDER BY p.rating DESC, p.rating_count DESC\n"
        f"LIMIT 100;"
    )


# ============== 模板注册 ==============
retail_templates: List[RetailTemplate] = [
    RetailTemplate(
        intent_code="retail_query_price",
        patterns=[r"^(.+?)(?:多少钱|售价|价格|什么价)$"],
        slot_keys=["model"],
        render_sql=_render_price,
        description="单品价格查询",
        category="商品属性",
    ),
    RetailTemplate(
        intent_code="retail_query_inventory",
        patterns=[r"^(.+?)(?:有货吗|库存|现货|还有吗|还有没有)$"],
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
    RetailTemplate(
        intent_code="retail_recommend_by_price",
        patterns=[r"^.*?(\d+)\s*(?:块|元).{0,12}(?:左右|以内|上下)?.{0,12}(?:推荐|买|选|有什么)"],
        slot_keys=["price_min", "category", "k"],
        render_sql=_render_recommend_by_price,
        description="按预算推荐商品",
        category="推荐",
    ),
    RetailTemplate(
        intent_code="retail_product_compare",
        patterns=[r"^.*?(\S.{1,20}?)\s*(?:和|跟|vs|VS)\s*(\S.{1,20}?)\s*(?:区别|对比|比较|选哪个)"],
        slot_keys=["model_a", "model_b"],
        render_sql=_render_product_compare,
        description="型号对比",
        category="推荐",
    ),
    RetailTemplate(
        intent_code="retail_refund_status",
        patterns=[r"^.*?(?:退款进度|退款状态|退到哪|退了吗|退款了吗)"],
        slot_keys=["order_id", "k"],
        render_sql=_render_refund_status,
        description="退款进度查询",
        category="售后",
    ),
    RetailTemplate(
        intent_code="retail_refund_rate",
        patterns=[r"^.*?(?:退款率|退货率|退款比例)"],
        slot_keys=["time_phrase"],
        render_sql=_render_refund_rate,
        description="退款率统计",
        category="售后",
    ),
    RetailTemplate(
        intent_code="retail_delivery_eta",
        patterns=[r"^(.+?)(?:什么时候(?:到货|补货)|多久(?:到货|有货)|到货时间|补货时间)$"],
        slot_keys=["model"],
        render_sql=_render_delivery_eta,
        description="到货/补货查询",
        category="物流库存",
    ),
    RetailTemplate(
        intent_code="retail_product_rating",
        patterns=[r"^(.+?)(?:评分|评价|好评率|几星|口碑)$"],
        slot_keys=["model"],
        render_sql=_render_product_rating,
        description="商品评分查询",
        category="评价",
    ),
]


# ============== 模板匹配 + 渲染 ==============
# 预编译 (模板, pattern) 列表 — 模块加载时编译一次,避免热路径 re.search 每次重编译
_COMPILED_TEMPLATE_PATTERNS: List[Tuple[RetailTemplate, "re.Pattern[str]"]] = []
for _t in retail_templates:
    for _p in _t.patterns:
        _COMPILED_TEMPLATE_PATTERNS.append((_t, re.compile(_p)))


def match_template(question: str) -> Optional[RetailTemplate]:
    """顺序遍历 retail_templates, 第一个正则命中 → 返回。使用预编译 pattern,3x 加速。"""
    if not question:
        return None
    for t, pat in _COMPILED_TEMPLATE_PATTERNS:
        if pat.search(question):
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
    # 通用默认值:无 category 时 cat_like 兜底为 '%' (匹配所有),无 model 时也兜底
    params["cat_like"] = "%"
    params["model"] = ""
    params["model_like"] = "%%"
    # 模型/类别参数化
    if "model" in slots:
        params["model"] = slots["model"]
        params["model_like"] = f"%{slots['model']}%"
    if "category" in slots:
        params["cat_like"] = f"%{slots['category']}%"
    if "k" in slots:
        params["k"] = int(slots["k"])
    else:
        params["k"] = 10  # 默认 top 10
    if "n" in slots:
        params["n"] = int(slots["n"])
    else:
        params["n"] = 10  # 默认 10 件
    if "price_min" in slots:
        params["price_min"] = int(slots["price_min"])
    else:
        params["price_min"] = 0
    if "price_max" in slots:
        params["price_max"] = int(slots["price_max"])
    else:
        params["price_max"] = 999999999
    if "target_price" in slots:
        params["target_price"] = int(slots["target_price"])
    else:
        params["target_price"] = 5000
    if "brand_a" in slots:
        params["brand_a"] = slots["brand_a"]
        params["brand_a_like"] = f"%{slots['brand_a']}%"
    else:
        params["brand_a"] = ""
        params["brand_a_like"] = "%%"
    if "brand_b" in slots:
        params["brand_b"] = slots["brand_b"]
        params["brand_b_like"] = f"%{slots['brand_b']}%"
    else:
        params["brand_b"] = ""
        params["brand_b_like"] = "%%"
    if "model_a" in slots:
        params["model_a"] = slots["model_a"]
        params["model_a_like"] = f"%{slots['model_a']}%"
    else:
        params["model_a"] = ""
        params["model_a_like"] = "%%"
    if "model_b" in slots:
        params["model_b"] = slots["model_b"]
        params["model_b_like"] = f"%{slots['model_b']}%"
    else:
        params["model_b"] = ""
        params["model_b_like"] = "%%"
    if "order_id" in slots:
        params["order_id"] = int(slots["order_id"])
    else:
        params["order_id"] = 0
    if "time_range" in slots:
        tr: TimeRange = slots["time_range"]
        params["time_range_start"] = tr.start.isoformat()
        params["time_range_end"] = tr.end.isoformat()
        params["since"] = tr.start.isoformat()
    else:
        # 默认 1970-至今(等于无时间过滤)
        params["time_range_start"] = "1970-01-01"
        params["time_range_end"] = "2099-12-31"
        params["since"] = "1970-01-01"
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

        # 拼 question — review 反馈:把硬编码 if/elif 改为模板可自描述,新增 6 个模板
        # (recommend_by_price / product_compare / refund_status / refund_rate /
        #  delivery_eta / product_rating) 也覆盖评测。slot_keys 决定走哪条拼法。
        sku = slots.get("model", "iPhone 15 Pro")
        k = slots.get("k", 10)
        cat = slots.get("category", "手机")
        if "model_a" in slots and "model_b" in slots:
            question = f"{slots['model_a']} 和 {slots['model_b']} 区别"
        elif t.intent_code == "retail_query_price":
            question = f"{sku} 多少钱"
        elif t.intent_code == "retail_query_inventory":
            question = f"{sku} 库存"
        elif t.intent_code == "retail_top_k_sales":
            tp = slots.get("time_phrase", "最近三个月")
            question = f"{tp} 销量最高 {k} 款 {cat}"
        elif t.intent_code == "retail_top_k_cheap":
            question = f"最便宜的 {k} 款 {cat}"
        elif t.intent_code == "retail_low_stock":
            question = f"哪些商品库存少于 {k}"
        elif t.intent_code == "retail_recent_products":
            question = f"最近上架的 {cat}"
        elif t.intent_code == "retail_new_customers":
            question = "上月新增客户数"
        elif t.intent_code == "retail_top_aov":
            question = f"客单价最高的前 {k} 个客户"
        elif t.intent_code == "retail_brand_compare":
            question = f"{slots.get('brand_a', '小米')} 和 {slots.get('brand_b', '华为')} 销量对比"
        elif t.intent_code == "retail_price_range":
            question = f"联想 {cat} 价格 {slots.get('price_min', 3000)} 到 {slots.get('price_max', 5000)}"
        elif t.intent_code == "retail_recommend_by_price":
            question = f"{slots.get('target_price', 5000)} 块左右的{cat}推荐"
        elif t.intent_code == "retail_refund_status":
            question = "退款进度"
        elif t.intent_code == "retail_refund_rate":
            question = "最近一个月退款率"
        elif t.intent_code == "retail_delivery_eta":
            question = f"{sku} 什么时候到货"
        elif t.intent_code == "retail_product_rating":
            question = f"{sku} 评分"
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
