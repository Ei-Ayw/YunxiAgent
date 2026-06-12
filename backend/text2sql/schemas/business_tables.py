"""
P6: 业务数据库表 DDL

按 nosql方案 §6 §7 实现 14 个业务表 + 索引 + 扩展:
- 核心:product / product_phone_feature / product_attribute_value(EAV) / orders / order_item / inventory / product_sales_daily
- Graph:kg_node / kg_edge / business_metric / entity_alias / sql_template
- 流程:verified_query / query_log / data_source_registry

所有 DDL 使用 `CREATE TABLE IF NOT EXISTS` / `CREATE INDEX IF NOT EXISTS`,与 db.initialize_tables 风格一致。
依赖扩展:pg_trgm(GIN 模糊匹配)、vector(pgvector,1024 维 embedding)、btree_gin(联合索引)。

执行入口:`backend/text2sql/schemas/runner.py:ensure_business_tables()`
"""
from __future__ import annotations
from typing import List


# ============= 扩展(pg_trgm / vector / btree_gin) =============
EXTENSION_STATEMENTS: List[str] = [
    'CREATE EXTENSION IF NOT EXISTS pg_trgm',
    'CREATE EXTENSION IF NOT EXISTS btree_gin',
    # pgvector 不是 P0 强制;如未安装则跳过(用 try/except 包裹)
    # 见 runner.py
]


# ============= 业务表 DDL(IF NOT EXISTS 兼容老库) =============

# 1. 商品主表(30 通用字段,主键 product_id)
PRODUCT_DDL = """
CREATE TABLE IF NOT EXISTS product (
    product_id BIGSERIAL PRIMARY KEY,
    sku_code TEXT UNIQUE NOT NULL,
    product_name TEXT NOT NULL,
    short_name TEXT,
    brand_id BIGINT,
    category_id BIGINT,
    supplier_id BIGINT,
    market_status TEXT NOT NULL DEFAULT 'ON_SALE',
    sale_price NUMERIC(12,2) NOT NULL DEFAULT 0,
    list_price NUMERIC(12,2) NOT NULL DEFAULT 0,
    cost_price NUMERIC(12,2) NOT NULL DEFAULT 0,
    rating NUMERIC(3,2) DEFAULT 0,
    rating_count INTEGER DEFAULT 0,
    stock_total INTEGER DEFAULT 0,
    sales_7d INTEGER DEFAULT 0,
    sales_30d INTEGER DEFAULT 0,
    sales_90d INTEGER DEFAULT 0,
    launch_date DATE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

# 2. 商品手机属性表(示例类别专属;其他类别 *_feature 类似)
PRODUCT_PHONE_FEATURE_DDL = """
CREATE TABLE IF NOT EXISTS product_phone_feature (
    product_id BIGINT PRIMARY KEY,
    screen_size NUMERIC(4,2),
    screen_resolution TEXT,
    screen_type TEXT,
    refresh_rate INTEGER,
    cpu_brand TEXT,
    cpu_model TEXT,
    ram_gb INTEGER,
    storage_gb INTEGER,
    battery_mah INTEGER,
    charge_w INTEGER,
    wireless_charge BOOLEAN,
    main_cam_mp INTEGER,
    front_cam_mp INTEGER,
    has_5g BOOLEAN,
    has_nfc BOOLEAN,
    bluetooth_ver TEXT,
    wifi_ver TEXT,
    os TEXT,
    waterproof TEXT,
    weight_g INTEGER,
    thickness_mm NUMERIC(4,2),
    color TEXT
)
"""

# 3. EAV 属性值表
PRODUCT_ATTRIBUTE_VALUE_DDL = """
CREATE TABLE IF NOT EXISTS product_attribute_value (
    product_id BIGINT NOT NULL,
    attribute_id INTEGER NOT NULL,
    value_text TEXT,
    value_number NUMERIC,
    value_boolean BOOLEAN,
    value_date DATE,
    value_unit TEXT,
    PRIMARY KEY (product_id, attribute_id)
)
"""

# 4. 订单主表
ORDERS_DDL = """
CREATE TABLE IF NOT EXISTS orders (
    order_id BIGSERIAL PRIMARY KEY,
    customer_id BIGINT NOT NULL,
    order_status TEXT NOT NULL DEFAULT 'CREATED',
    order_amount NUMERIC(12,2) NOT NULL DEFAULT 0,
    actual_amount NUMERIC(12,2) NOT NULL DEFAULT 0,
    freight_amount NUMERIC(12,2) DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    paid_at TIMESTAMP,
    shipped_at TIMESTAMP,
    completed_at TIMESTAMP
)
"""

# 5. 订单明细
ORDER_ITEM_DDL = """
CREATE TABLE IF NOT EXISTS order_item (
    order_item_id BIGSERIAL PRIMARY KEY,
    order_id BIGINT NOT NULL,
    product_id BIGINT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1,
    unit_price NUMERIC(12,2) NOT NULL DEFAULT 0,
    actual_amount NUMERIC(12,2) NOT NULL DEFAULT 0,
    refund_status TEXT DEFAULT 'NONE'
)
"""

# 6. 库存(INVENTORY)
INVENTORY_DDL = """
CREATE TABLE IF NOT EXISTS inventory (
    warehouse_id BIGINT NOT NULL,
    product_id BIGINT NOT NULL,
    available_quantity INTEGER NOT NULL DEFAULT 0,
    locked_quantity INTEGER NOT NULL DEFAULT 0,
    in_transit_quantity INTEGER NOT NULL DEFAULT 0,
    safety_stock INTEGER NOT NULL DEFAULT 0,
    reorder_point INTEGER DEFAULT 0,
    maximum_stock INTEGER DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (warehouse_id, product_id),
    CHECK (available_quantity >= 0),
    CHECK (locked_quantity >= 0)
)
"""

# 7. 日销量聚合表(高频销量查询走此表)
PRODUCT_SALES_DAILY_DDL = """
CREATE TABLE IF NOT EXISTS product_sales_daily (
    stat_date DATE NOT NULL,
    product_id BIGINT NOT NULL,
    paid_quantity INTEGER NOT NULL DEFAULT 0,
    paid_amount NUMERIC(14,2) NOT NULL DEFAULT 0,
    order_count INTEGER NOT NULL DEFAULT 0,
    refund_quantity INTEGER NOT NULL DEFAULT 0,
    refund_amount NUMERIC(14,2) NOT NULL DEFAULT 0,
    PRIMARY KEY (stat_date, product_id)
)
"""

# 8. Graph 节点表
KG_NODE_DDL = """
CREATE TABLE IF NOT EXISTS kg_node (
    node_id BIGSERIAL PRIMARY KEY,
    node_type TEXT NOT NULL,
    node_key TEXT NOT NULL,
    node_name TEXT,
    description TEXT,
    metadata JSONB DEFAULT '{}'::jsonb,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (node_type, node_key)
)
"""

# 9. Graph 边表
KG_EDGE_DDL = """
CREATE TABLE IF NOT EXISTS kg_edge (
    edge_id BIGSERIAL PRIMARY KEY,
    source_node_id BIGINT NOT NULL REFERENCES kg_node(node_id) ON DELETE CASCADE,
    target_node_id BIGINT NOT NULL REFERENCES kg_node(node_id) ON DELETE CASCADE,
    edge_type TEXT NOT NULL,
    edge_weight NUMERIC(6,2) NOT NULL DEFAULT 1.0,
    verified BOOLEAN NOT NULL DEFAULT FALSE,
    metadata JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (source_node_id, target_node_id, edge_type)
)
"""

# 10. 业务指标
BUSINESS_METRIC_DDL = """
CREATE TABLE IF NOT EXISTS business_metric (
    metric_id BIGSERIAL PRIMARY KEY,
    metric_code TEXT UNIQUE NOT NULL,
    metric_name TEXT NOT NULL,
    description TEXT,
    expression TEXT,
    aggregation TEXT,
    source_table TEXT,
    time_column TEXT,
    default_filters JSONB DEFAULT '{}'::jsonb,
    aliases JSONB DEFAULT '[]'::jsonb,
    grain TEXT,
    enabled BOOLEAN NOT NULL DEFAULT TRUE
)
"""

# 11. 实体别名
ENTITY_ALIAS_DDL = """
CREATE TABLE IF NOT EXISTS entity_alias (
    alias_id BIGSERIAL PRIMARY KEY,
    entity_type TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    normalized_text TEXT,
    canonical_value TEXT,
    entity_id BIGINT,
    confidence NUMERIC(4,3) DEFAULT 1.0,
    source TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

# 12. SQL 模板(意图路由高频通道)
SQL_TEMPLATE_DDL = """
CREATE TABLE IF NOT EXISTS sql_template (
    template_id BIGSERIAL PRIMARY KEY,
    intent_code TEXT UNIQUE NOT NULL,
    template_sql TEXT NOT NULL,
    required_slots JSONB NOT NULL DEFAULT '[]'::jsonb,
    optional_slots JSONB NOT NULL DEFAULT '[]'::jsonb,
    default_filters JSONB NOT NULL DEFAULT '{}'::jsonb,
    fallback_to_model BOOLEAN NOT NULL DEFAULT TRUE,
    description TEXT,
    enabled BOOLEAN NOT NULL DEFAULT TRUE
)
"""

# 13. 已验证 SQL 库
VERIFIED_QUERY_DDL = """
CREATE TABLE IF NOT EXISTS verified_query (
    verified_query_id BIGSERIAL PRIMARY KEY,
    question TEXT NOT NULL,
    normalized_question TEXT,
    sql_text TEXT NOT NULL,
    intent TEXT,
    used_tables JSONB DEFAULT '[]'::jsonb,
    used_columns JSONB DEFAULT '[]'::jsonb,
    used_metrics JSONB DEFAULT '[]'::jsonb,
    parameters JSONB DEFAULT '{}'::jsonb,
    verified_by TEXT,
    verified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    enabled BOOLEAN NOT NULL DEFAULT TRUE
)
"""

# 14. 查询日志
QUERY_LOG_DDL = """
CREATE TABLE IF NOT EXISTS query_log (
    request_id TEXT PRIMARY KEY,
    session_id TEXT,
    user_id TEXT,
    original_question TEXT,
    normalized_question TEXT,
    channel TEXT DEFAULT 'template',
    matched_entities JSONB DEFAULT '[]'::jsonb,
    retrieved_nodes JSONB DEFAULT '[]'::jsonb,
    selected_tables JSONB DEFAULT '[]'::jsonb,
    selected_columns JSONB DEFAULT '[]'::jsonb,
    selected_metrics JSONB DEFAULT '[]'::jsonb,
    join_path JSONB DEFAULT '[]'::jsonb,
    generated_sql TEXT,
    final_sql TEXT,
    execution_status TEXT,
    result_summary JSONB DEFAULT '{}'::jsonb,
    error_type TEXT,
    latency_detail JSONB DEFAULT '{}'::jsonb,
    graph_version TEXT,
    model_name TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

# 15. 公开数据源合规登记
DATA_SOURCE_REGISTRY_DDL = """
CREATE TABLE IF NOT EXISTS data_source_registry (
    source_id BIGSERIAL PRIMARY KEY,
    source_name TEXT UNIQUE NOT NULL,
    source_type TEXT NOT NULL,
    license_name TEXT,
    usage_scope TEXT,
    source_version TEXT,
    downloaded_at TIMESTAMP,
    checksum TEXT,
    approval_status TEXT NOT NULL DEFAULT 'PENDING',
    notes TEXT
)
"""


# ============= 索引(§7 索引设计) =============
INDEX_STATEMENTS: List[str] = [
    # product
    'CREATE INDEX IF NOT EXISTS idx_product_category ON product (category_id)',
    'CREATE INDEX IF NOT EXISTS idx_product_brand ON product (brand_id)',
    'CREATE INDEX IF NOT EXISTS idx_product_market_price ON product (market_status, sale_price)',
    'CREATE INDEX IF NOT EXISTS idx_product_sales30d ON product (sales_30d DESC)',
    'CREATE INDEX IF NOT EXISTS idx_product_launch ON product (launch_date)',
    # GIN trgm 模糊匹配 product_name
    'CREATE INDEX IF NOT EXISTS idx_product_name_trgm ON product USING GIN (product_name gin_trgm_ops)',
    # product_phone_feature
    'CREATE INDEX IF NOT EXISTS idx_phonefeature_brand ON product_phone_feature (cpu_brand)',
    # EAV
    'CREATE INDEX IF NOT EXISTS idx_attr_value_product ON product_attribute_value (product_id)',
    'CREATE INDEX IF NOT EXISTS idx_attr_value_attr ON product_attribute_value (attribute_id)',
    # orders
    'CREATE INDEX IF NOT EXISTS idx_orders_paid_status ON orders (paid_at, order_status)',
    'CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders (customer_id)',
    'CREATE INDEX IF NOT EXISTS idx_orders_created ON orders (created_at DESC)',
    # order_item
    'CREATE INDEX IF NOT EXISTS idx_orderitem_order ON order_item (order_id)',
    'CREATE INDEX IF NOT EXISTS idx_orderitem_product ON order_item (product_id)',
    'CREATE INDEX IF NOT EXISTS idx_orderitem_product_order ON order_item (product_id, order_id)',
    # inventory
    'CREATE INDEX IF NOT EXISTS idx_inventory_product ON inventory (product_id)',
    'CREATE INDEX IF NOT EXISTS idx_inventory_warehouse_avail ON inventory (warehouse_id, available_quantity)',
    # product_sales_daily(高频销量查询)
    'CREATE INDEX IF NOT EXISTS idx_sales_daily_product_date ON product_sales_daily (product_id, stat_date)',
    'CREATE INDEX IF NOT EXISTS idx_sales_daily_date_qty ON product_sales_daily (stat_date, paid_quantity DESC)',
    'CREATE INDEX IF NOT EXISTS idx_sales_daily_date_amount ON product_sales_daily (stat_date, paid_amount DESC)',
    # kg_node / kg_edge
    'CREATE INDEX IF NOT EXISTS idx_kgnode_type ON kg_node (node_type)',
    'CREATE INDEX IF NOT EXISTS idx_kgnode_enabled ON kg_node (enabled)',
    'CREATE INDEX IF NOT EXISTS idx_kgedge_source ON kg_edge (source_node_id)',
    'CREATE INDEX IF NOT EXISTS idx_kgedge_target ON kg_edge (target_node_id)',
    'CREATE INDEX IF NOT EXISTS idx_kgedge_type ON kg_edge (edge_type)',
    # business_metric
    'CREATE INDEX IF NOT EXISTS idx_bm_code ON business_metric (metric_code)',
    'CREATE INDEX IF NOT EXISTS idx_bm_enabled ON business_metric (enabled)',
    # entity_alias
    'CREATE INDEX IF NOT EXISTS idx_alias_entity_type ON entity_alias (entity_type)',
    'CREATE INDEX IF NOT EXISTS idx_alias_raw ON entity_alias (raw_text)',
    'CREATE INDEX IF NOT EXISTS idx_alias_normalized_trgm ON entity_alias USING GIN (normalized_text gin_trgm_ops)',
    # sql_template
    'CREATE INDEX IF NOT EXISTS idx_template_intent ON sql_template (intent_code)',
    'CREATE INDEX IF NOT EXISTS idx_template_enabled ON sql_template (enabled)',
    # verified_query
    'CREATE INDEX IF NOT EXISTS idx_vq_intent ON verified_query (intent)',
    'CREATE INDEX IF NOT EXISTS idx_vq_enabled ON verified_query (enabled)',
    # query_log
    'CREATE INDEX IF NOT EXISTS idx_ql_session_created ON query_log (session_id, created_at DESC)',
    'CREATE INDEX IF NOT EXISTS idx_ql_user_created ON query_log (user_id, created_at DESC)',
    'CREATE INDEX IF NOT EXISTS idx_ql_status ON query_log (execution_status)',
    'CREATE INDEX IF NOT EXISTS idx_ql_channel ON query_log (channel)',
    # data_source_registry
    'CREATE INDEX IF NOT EXISTS idx_dsr_status ON data_source_registry (approval_status)',
]


# ============= 业务表清单(用于初始化校验/查询) =============
BUSINESS_TABLES: List[str] = [
    'product',
    'product_phone_feature',
    'product_attribute_value',
    'orders',
    'order_item',
    'inventory',
    'inventory_transaction',
    'product_sales_daily',
    'customer',
    'refund',
    'warehouse',
    'kg_node',
    'kg_edge',
    'business_metric',
    'entity_alias',
    'sql_template',
    'verified_query',
    'query_log',
    'data_source_registry',
]
