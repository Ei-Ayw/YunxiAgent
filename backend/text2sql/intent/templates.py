"""
P9: SQL 模板注册表(内存版 + sql_template 表热加载)。

覆盖 20 个 intent:
  库存类:query_inventory / query_inventory_low / query_out_of_stock_count
  价格类:query_price / query_attribute
  品类类:query_category_count / query_brand_count
  销售类:query_top_seller / query_bottom_seller /
         query_sales_30d / query_sales_7d
  退款类:query_refund_count / query_refund_rate
  订单类:query_order_count / query_average_order_value
  评价类:query_rating / query_review_count
  筛选:query_low_stock_products / query_recent_orders

模板里 :product_id 等用 named placeholder(render 时参数化,不拼字面值);
{optional_block} 形式表达可选 filter(在 render 时按 optional_slots 是否填来选)。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.core.logger import logger


# ============== TemplateSignature ==============


class TemplateSignature(BaseModel):
    """
    单个 SQL 模板的签名。

    Fields:
      - intent_code:唯一标识
      - template_sql:带占位符的 SQL
        - :name → 参数化(render 时从 slots 提)
        - {optional_block} → 整块可选(无 slot 时整块移除)
        - {{ }} → 字面 {/} 转义
      - required_slots:必需槽位名(都不填 → 走 model 通道)
      - optional_slots:可选槽位
      - default_filters:默认 SQL 片段(总是拼)
      - fallback_to_model:模板不能渲染时是否降级 model
      - description:人类可读
      - enabled:是否启用
    """

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    intent_code: str
    template_sql: str
    required_slots: List[str] = Field(default_factory=list)
    optional_slots: List[str] = Field(default_factory=list)
    default_filters: Dict[str, str] = Field(default_factory=dict)
    fallback_to_model: bool = True
    description: str = ""
    enabled: bool = True


# ============== 20 个模板签名(内存版) ==============

_TS = TemplateSignature  # alias

TEMPLATE_SIGNATURES: List[TemplateSignature] = [
    # ============== 库存类 ==============
    _TS(
        intent_code="query_inventory",
        template_sql=(
            "SELECT COALESCE(SUM(i.available_quantity), 0) AS available_quantity\n"
            "FROM inventory i\n"
            "WHERE i.product_id = :product_id {warehouse_filter}\n"
            "LIMIT 100;"
        ),
        required_slots=["product_id"],
        optional_slots=["warehouse_id"],
        description="查询商品可售库存(单仓/全仓)",
    ),
    _TS(
        intent_code="query_inventory_low",
        template_sql=(
            "SELECT p.id AS product_id, p.name,\n"
            "       COALESCE(SUM(i.available_quantity), 0) AS available_quantity\n"
            "FROM product p\n"
            "LEFT JOIN inventory i ON i.product_id = p.id\n"
            "GROUP BY p.id, p.name\n"
            "HAVING COALESCE(SUM(i.available_quantity), 0) < :threshold\n"
            "ORDER BY available_quantity ASC\n"
            "LIMIT 100;"
        ),
        required_slots=["threshold"],
        default_filters={"threshold": "10"},
        description="查询低库存商品(默认阈值 10)",
    ),
    _TS(
        intent_code="query_out_of_stock_count",
        template_sql=(
            "SELECT COUNT(*) AS out_of_stock_count\n"
            "FROM (\n"
            "  SELECT p.id\n"
            "  FROM product p\n"
            "  LEFT JOIN inventory i ON i.product_id = p.id\n"
            "  GROUP BY p.id\n"
            "  HAVING COALESCE(SUM(i.available_quantity), 0) = 0\n"
            ") t\n"
            "LIMIT 100;"
        ),
        required_slots=[],
        description="缺货商品数量",
    ),
    # ============== 价格类 ==============
    _TS(
        intent_code="query_price",
        template_sql=(
            "SELECT p.id, p.name, p.price, p.currency\n"
            "FROM product p\n"
            "WHERE p.id = :product_id\n"
            "LIMIT 100;"
        ),
        required_slots=["product_id"],
        description="查询商品价格",
    ),
    _TS(
        intent_code="query_attribute",
        template_sql=(
            "SELECT p.id, p.name, p.brand_id, p.category_id,\n"
            "       p.attributes\n"
            "FROM product p\n"
            "WHERE p.id = :product_id\n"
            "LIMIT 100;"
        ),
        required_slots=["product_id"],
        description="查询商品属性",
    ),
    # ============== 品类/品牌数 ==============
    _TS(
        intent_code="query_category_count",
        template_sql=(
            "SELECT COUNT(*) AS category_count\n"
            "FROM category c\n"
            "WHERE c.parent_id IS NULL\n"
            "LIMIT 100;"
        ),
        required_slots=[],
        description="一级品类数量",
    ),
    _TS(
        intent_code="query_brand_count",
        template_sql=(
            "SELECT COUNT(*) AS brand_count\n"
            "FROM brand b\n"
            "WHERE b.enabled = TRUE\n"
            "LIMIT 100;"
        ),
        required_slots=[],
        description="启用品牌数量",
    ),
    # ============== 销售类 ==============
    _TS(
        intent_code="query_top_seller",
        template_sql=(
            "SELECT p.id, p.name, COALESCE(SUM(oi.quantity), 0) AS sold_qty\n"
            "FROM product p\n"
            "JOIN order_item oi ON oi.product_id = p.id\n"
            "JOIN \"order\" o ON o.id = oi.order_id\n"
            "WHERE o.status = 'completed'\n"
            "  {time_filter}\n"
            "GROUP BY p.id, p.name\n"
            "ORDER BY sold_qty DESC\n"
            "LIMIT :top_k;"
        ),
        required_slots=["top_k"],
        default_filters={"top_k": "10"},
        description="销量 top N 商品",
    ),
    _TS(
        intent_code="query_bottom_seller",
        template_sql=(
            "SELECT p.id, p.name, COALESCE(SUM(oi.quantity), 0) AS sold_qty\n"
            "FROM product p\n"
            "LEFT JOIN order_item oi ON oi.product_id = p.id\n"
            "LEFT JOIN \"order\" o ON o.id = oi.order_id\n"
            "  AND o.status = 'completed'\n"
            "  {time_filter}\n"
            "GROUP BY p.id, p.name\n"
            "ORDER BY sold_qty ASC\n"
            "LIMIT :top_k;"
        ),
        required_slots=["top_k"],
        default_filters={"top_k": "10"},
        description="销量 bottom N 商品",
    ),
    _TS(
        intent_code="query_sales_30d",
        template_sql=(
            "SELECT COALESCE(SUM(oi.quantity * oi.unit_price), 0) AS gmv_30d,\n"
            "       COUNT(DISTINCT o.id) AS order_count_30d\n"
            "FROM \"order\" o\n"
            "JOIN order_item oi ON oi.order_id = o.id\n"
            "WHERE o.status = 'completed'\n"
            "  AND o.created_at >= CURRENT_DATE - INTERVAL '30 days'\n"
            "  {product_filter}\n"
            "LIMIT 100;"
        ),
        required_slots=[],
        optional_slots=["product_id"],
        description="近 30 天 GMV/订单数",
    ),
    _TS(
        intent_code="query_sales_7d",
        template_sql=(
            "SELECT COALESCE(SUM(oi.quantity * oi.unit_price), 0) AS gmv_7d,\n"
            "       COUNT(DISTINCT o.id) AS order_count_7d\n"
            "FROM \"order\" o\n"
            "JOIN order_item oi ON oi.order_id = o.id\n"
            "WHERE o.status = 'completed'\n"
            "  AND o.created_at >= CURRENT_DATE - INTERVAL '7 days'\n"
            "  {product_filter}\n"
            "LIMIT 100;"
        ),
        required_slots=[],
        optional_slots=["product_id"],
        description="近 7 天 GMV/订单数",
    ),
    # ============== 退款类 ==============
    _TS(
        intent_code="query_refund_count",
        template_sql=(
            "SELECT COUNT(*) AS refund_count\n"
            "FROM \"order\" o\n"
            "WHERE o.status = 'refunded'\n"
            "  {time_filter}\n"
            "LIMIT 100;"
        ),
        required_slots=[],
        description="退款订单数",
    ),
    _TS(
        intent_code="query_refund_rate",
        template_sql=(
            "SELECT\n"
            "  COUNT(*) FILTER (WHERE o.status = 'refunded')::numeric\n"
            "    / NULLIF(COUNT(*), 0) AS refund_rate\n"
            "FROM \"order\" o\n"
            "WHERE o.created_at >= :time_start\n"
            "  AND o.created_at < :time_end\n"
            "LIMIT 100;"
        ),
        required_slots=["time_range_start", "time_range_end"],
        description="退款率(指定时间范围)",
    ),
    # ============== 订单类 ==============
    _TS(
        intent_code="query_order_count",
        template_sql=(
            "SELECT COUNT(*) AS order_count\n"
            "FROM \"order\" o\n"
            "WHERE o.status = 'completed'\n"
            "  {time_filter}\n"
            "LIMIT 100;"
        ),
        required_slots=[],
        description="已完成订单数",
    ),
    _TS(
        intent_code="query_average_order_value",
        template_sql=(
            "SELECT COALESCE(AVG(o.total_amount), 0) AS aov\n"
            "FROM \"order\" o\n"
            "WHERE o.status = 'completed'\n"
            "  {time_filter}\n"
            "LIMIT 100;"
        ),
        required_slots=[],
        description="客单价(已完成订单均值)",
    ),
    # ============== 评价类 ==============
    _TS(
        intent_code="query_rating",
        template_sql=(
            "SELECT p.id, p.name,\n"
            "       COALESCE(AVG(r.rating)::numeric, 0) AS avg_rating,\n"
            "       COUNT(r.id) AS review_count\n"
            "FROM product p\n"
            "LEFT JOIN review r ON r.product_id = p.id\n"
            "WHERE p.id = :product_id\n"
            "GROUP BY p.id, p.name\n"
            "LIMIT 100;"
        ),
        required_slots=["product_id"],
        description="商品平均评分",
    ),
    _TS(
        intent_code="query_review_count",
        template_sql=(
            "SELECT COUNT(*) AS review_count\n"
            "FROM review r\n"
            "WHERE r.product_id = :product_id\n"
            "LIMIT 100;"
        ),
        required_slots=["product_id"],
        description="商品评价数",
    ),
    # ============== 辅助 ==============
    _TS(
        intent_code="query_low_stock_products",
        template_sql=(
            "SELECT p.id, p.name,\n"
            "       COALESCE(SUM(i.available_quantity), 0) AS available_quantity\n"
            "FROM product p\n"
            "LEFT JOIN inventory i ON i.product_id = p.id\n"
            "GROUP BY p.id, p.name\n"
            "HAVING COALESCE(SUM(i.available_quantity), 0) < :threshold\n"
            "ORDER BY available_quantity ASC\n"
            "LIMIT :top_k;"
        ),
        required_slots=["threshold", "top_k"],
        default_filters={"threshold": "10", "top_k": "20"},
        description="低库存商品列表(带阈值和 top_k)",
    ),
    _TS(
        intent_code="query_recent_orders",
        template_sql=(
            "SELECT o.id, o.user_id, o.total_amount, o.status, o.created_at\n"
            "FROM \"order\" o\n"
            "WHERE o.user_id = :user_id\n"
            "  {time_filter}\n"
            "ORDER BY o.created_at DESC\n"
            "LIMIT :top_k;"
        ),
        required_slots=["user_id", "top_k"],
        default_filters={"top_k": "10"},
        description="用户最近订单",
    ),
    _TS(
        intent_code="query_warehouse_inventory_total",
        template_sql=(
            "SELECT w.id, w.name,\n"
            "       COALESCE(SUM(i.available_quantity), 0) AS warehouse_total\n"
            "FROM warehouse w\n"
            "LEFT JOIN inventory i ON i.warehouse_id = w.id\n"
            "WHERE w.enabled = TRUE\n"
            "GROUP BY w.id, w.name\n"
            "ORDER BY warehouse_total DESC\n"
            "LIMIT :top_k;"
        ),
        required_slots=["top_k"],
        default_filters={"top_k": "20"},
        description="各仓库库存总量排名",
    ),
]


# ============== Registry ==============


class SqlTemplateRegistry:
    """
    模板注册表 — 内存 + sql_template 表(可选热加载)。

    线程安全:本类不假定高并发(读多写少),暂不加锁;P10 写时再加。
    """

    def __init__(self) -> None:
        self._by_code: Dict[str, TemplateSignature] = {}
        for ts in TEMPLATE_SIGNATURES:
            self._by_code[ts.intent_code] = ts
        self._hot_loaded = False

    def get(self, intent_code: str) -> Optional[TemplateSignature]:
        ts = self._by_code.get(intent_code)
        if ts is None:
            return None
        if not ts.enabled:
            return None
        return ts

    def all(self) -> List[TemplateSignature]:
        return [t for t in self._by_code.values() if t.enabled]

    def codes(self) -> List[str]:
        return list(self._by_code.keys())

    def register(self, ts: TemplateSignature) -> None:
        """注册/覆盖单个模板(供 sql_template 表热加载用)。"""
        self._by_code[ts.intent_code] = ts

    async def hot_load_from_db(self) -> int:
        """
        从 sql_template 表热加载(P6 DDL 已有)。

        异常不致命 — 启动期 DB 不可用时仍用内存版。
        Returns:实际加载条数(0 表示未加载或表不存在)
        """
        try:
            from backend.services.memory.database import db

            rows = await db.fetch_all(
                """
                SELECT intent_code, template_sql, required_slots, optional_slots,
                       default_filters, fallback_to_model, description, enabled
                FROM sql_template
                WHERE enabled = TRUE
                """
            )
        except Exception as e:
            logger.warning(f"SqlTemplateRegistry: 热加载失败 {e}")
            self._hot_loaded = False
            return 0

        loaded = 0
        for r in rows:
            try:
                # required_slots / optional_slots:JSON 数组或逗号字符串
                req = r.get("required_slots") or []
                opt = r.get("optional_slots") or []
                if isinstance(req, str):
                    req = [s.strip() for s in req.split(",") if s.strip()]
                if isinstance(opt, str):
                    opt = [s.strip() for s in opt.split(",") if s.strip()]
                dfl = r.get("default_filters") or {}
                if isinstance(dfl, str):
                    # 简单 k=v;k=v 解析(项目里大概率存 JSONB)
                    dfl = {}

                ts = TemplateSignature(
                    intent_code=r["intent_code"],
                    template_sql=r["template_sql"],
                    required_slots=list(req) if req else [],
                    optional_slots=list(opt) if opt else [],
                    default_filters=dict(dfl) if dfl else {},
                    fallback_to_model=bool(r.get("fallback_to_model", True)),
                    description=r.get("description") or "",
                    enabled=bool(r.get("enabled", True)),
                )
                self._by_code[ts.intent_code] = ts
                loaded += 1
            except Exception as e:
                logger.warning(f"hot_load: 解析模板 {r.get('intent_code')} 失败 {e}")

        self._hot_loaded = True
        if loaded:
            logger.info(f"SqlTemplateRegistry: 从 sql_template 热加载 {loaded} 条")
        return loaded


# 全局单例
template_registry: SqlTemplateRegistry = SqlTemplateRegistry()
