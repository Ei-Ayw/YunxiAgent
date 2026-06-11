# 基于 Text-to-SQL 与语义 Schema Graph 的智能客服技术方案

> 适用读者:项目自家人(后端 + 数据)。本文档分两段,前半是 Text-to-SQL 客服系统主线(章节 1-15),后半是百万级虚拟数据生成方案(章节 16-27)。

---

## 第一段:Text-to-SQL 智能客服系统

### 1. 项目目标

建设面向商品、库存、价格、订单、销售、退货、评论的数据库智能客服,接收中文自然语言问题,完成 7 步链路:**实体识别 → 表/字段检索 → 合法 Join 规划 → SQL 生成 → SQL 安全校验 → 数据库查询 → 结果转客服回复**。

第一阶段**不训练或微调 Text-to-SQL 模型**,直接部署开源模型,通过 Schema Graph + 业务指标 + 实体别名 + 已验证 SQL 四个领域适配模块完成。

### 2. 建设范围

**支持**:商品属性/型号/价格/库存/销量/Top-K/时间区间/品牌/分类/仓库/多表 Join/退款/退货/分组聚合。

**第一阶段不纳入**:模型预训练/LoRA/SFT/RL、数据库写操作、业务指标自动定义、开放式数据分析、无限制多轮推理、知识图谱化、INSERT/UPDATE/DELETE/DDL 执行。

### 3. 总体架构

```
客户端/客服工作台/语音网关
    → API Gateway(FastAPI)
    → Query Orchestrator(状态机)
    → 文本归一化 + 实体识别
    → 混合检索(关键词 + 向量 + 值)
    → Schema Graph 检索 + 路径规划
    → Prompt Builder
    → Text-to-SQL 模型(XiYanSQL-QwenCoder-3B-2504, MLX-LM, 4-bit)
    → 意图路由(高频走模板 / 复杂走 3B 模型)
    → SQL 安全校验(SQLGlot + 白名单)
    → EXPLAIN 成本检查 + 只读 PG 执行
    → 结果校验 + 客服模板回复
    → 流式返回
```

**核心原则**:数据库存业务数据;Graph 只存 Schema/指标/关系;模型只接收**当前问题相关的最小子图**(3-6 表 / 10-30 字段 / 1-5 指标);模型只生成 SELECT/WITH;业务指标由系统提供不由模型猜测;Join 路径由 Graph 约束;SQL 必经 AST 校验;PG 连接**强制只读**;每次请求**最多一次修复**。

### 4. 技术选型

| 层 | 选型 |
|----|------|
| API | Python 3.11 + FastAPI |
| Text-to-SQL | **XiYanSQL-QwenCoder-3B-2504, 4-bit 量化, MLX-LM 推理** |
| 业务库 | PostgreSQL(只读副本) |
| 向量检索 | pgvector(1024 维) |
| 模糊匹配 | PostgreSQL pg_trgm |
| 图计算 | NetworkX 内存图 |
| Graph 持久化 | PG 节点表 + 边表,服务启动时加载 |
| SQL 解析 | SQLGlot |
| 缓存 | Redis |
| 监控 | Prometheus + Grafana |
| 部署 | Docker / Compose(开发)、K8s 或独立 GPU 服务器(生产) |

**第一阶段不部署独立图数据库**。Graph 数据在 PG,启动加载到内存 NetworkX,需要可视化时再接 Neo4j 作为展示层。

**模型选型说明**:**选 3B 4-bit 而非 7B**,因 7B/14B 4-bit 也需 8-15GB 统一内存,与百万商品 PG + Redis 并行紧张;3B 在本方案中已足够——它的输入被 Graph 收缩为 3-6 表 / 10-30 字段 / 1-3 示例 SQL,能力瓶颈不在模型大小,而在 Schema/指标/实体/Join/安全工程链。**选 MLX-LM 而非 vLLM**,因 vLLM 走 CUDA,Apple Silicon 上必须外接 eGPU 才能跑;MLX-LM 是 Apple 官方 Metal 加速框架,M 系列芯片上吞吐明显优于 llama.cpp/Ollama。生产换 Linux + CUDA 时,同一模型切回 vLLM 即可,API 抽象层不感知。

### 5. 数据规模

业务数据规模:商品 100 万(宽表 120-160 字段,属性定义 160-250 个);商品属性值 3000-5000 万;商品别名 200-400 万;品牌 1 万;分类 1000-3000;供应商 2-5 万;仓库 100-500;库存 100-500 万;历史价格 500-1000 万;客户 50-100 万;订单 300 万;订单明细 1000-1500 万;评论 200-500 万;退款 20-50 万。

商品维度设计:30 个通用字段 + 40-60 个数码属性 + 30-40 个家电属性 + 20-30 个服装属性 + 20-30 个食品美妆 + 20-40 个扩展属性,总计 160-250 个属性定义。**单个商品只填所属类别相关属性**,保持真实稀疏性。

### 6. 业务数据库设计(关键表)

完整字段列表见附录 A,核心要点:

- **product**:商品主表,30 通用字段,主键 `product_id`,含 `brand_id`/`category_id`/`supplier_id` 外键,价格 3 档(`sale_price`/`list_price`/`cost_price`),销量字段按窗口预聚合(`sales_7d/30d/90d`)。
- **product_phone_feature / 各类专属属性表**:每类一个,如手机 20+ 字段(屏幕、CPU、RAM、电池、充电、摄像、网络、防水、重量、颜色等)。
- **product_attribute_value**:**EAV 扩展表**承担低频和长尾属性,联合主键 `(product_id, attribute_id)`,值分 5 列(`value_text/number/boolean/date` + `value_unit`)。
- **orders + order_item**:订单 + 明细双表,`order_item` 关联 `orders` 和 `product`,存数量/单价/实付/退款状态。
- **inventory**:`(warehouse_id, product_id)` 联合主键,字段 `available_quantity` / `locked_quantity` / `safety_stock`。
- **product_sales_daily**:**日级销量聚合表**,联合主键 `(stat_date, product_id)`,聚合字段 `paid_quantity` / `paid_amount` / `order_count` / `refund_quantity` / `refund_amount`。**高频销量/销售额查询必须走这张表**,禁止扫订单明细。

### 7. 数据库索引

- **product**:`(category_id)`、`(brand_id)`、复合 `(market_status, sale_price)`、`(sales_30d DESC)`、**`product_name` GIN trgm 索引**(模糊匹配)。
- **orders**:`(paid_at, order_status)` 复合。
- **order_item**:`(order_id)`、`(product_id)`、`(product_id, order_id)` 复合。
- **inventory**:`(product_id)`、`(warehouse_id, available_quantity)` 复合。
- **product_sales_daily**:`(product_id, stat_date)`、`(stat_date, paid_quantity DESC)`。

聚合表按小时或按天增量更新。

### 8. Schema Graph 设计

**节点类型**:DATABASE / TABLE / COLUMN / PRIMARY_KEY / FOREIGN_KEY / BUSINESS_ENTITY / BUSINESS_METRIC / DIMENSION / ENUM_VALUE / PRODUCT_ALIAS / QUERY_PATTERN / VERIFIED_SQL。

**边类型**:HAS_TABLE / HAS_COLUMN / PRIMARY_KEY_OF / FOREIGN_KEY_TO / JOINABLE_WITH / BELONGS_TO_ENTITY / SEMANTIC_ALIAS / MEASURED_BY / AGGREGATED_BY / FILTERED_BY / TIME_DIMENSION / DERIVED_FROM / USES_TABLE / USES_COLUMN / USES_METRIC / MATCHES_VALUE / MATCHES_PATTERN。

**存储**:`kg_node` 表存节点(`node_type` + `node_key` + `node_name` + `description` + `metadata JSONB` + `embedding VECTOR(1024)` + `enabled`),`kg_edge` 表存边(`source_node_id` + `target_node_id` + `edge_type` + `edge_weight` + `verified` + `metadata JSONB`)。

**边权设计**:真实主外键 1.0;人工确认业务 Join 1.2;已验证 SQL 用过的 Join 1.3;高频历史 Join 1.5;业务派生关系 2.0;字段名推断 4.0;可能多对多膨胀 5.0;废弃表关系 10.0。**路径规划选总代价最低的合法路径**,不单纯选经过节点最少的路径。

### 9. 业务语义数据

**业务指标表** `business_metric`:`metric_code` + `metric_name` + `description` + `expression` + `aggregation` + `source_table` + `time_column` + `default_filters JSONB` + `aliases JSONB` + `grain` + `enabled`。

**示例**:`paid_sales_quantity` 支付销量,`expression = order_item.quantity`,`aggregation = SUM`,`time_column = orders.paid_at`,`default_filters = [order_status IN (PAID/SHIPPED/COMPLETED), refund_status != FULL_REFUND]`,`aliases = [销量, 销售量, 卖了多少, 售出数量]`。

**第一阶段配置 50-100 个指标**,包括:商品数量、在售商品数量、可售库存、锁定库存、缺货商品数量、支付销量、支付销售额、订单量、客单价、平均售价、退款数量、退款金额、退款率、商品评分、评论数量、库存周转天数、毛利额、毛利率。

### 10. 实体与值检索

**实体类型**:商品、型号、SKU、品牌、分类、仓库、供应商、订单状态、退款状态、颜色、材质、操作系统、地区、时间范围、单位。

**商品别名表** `entity_alias`:字段含 `raw_text` / `normalized_text` / `canonical_value` / `entity_id` / `confidence` / `source` / `embedding`。

**示例别名**:苹果十五pro max → iPhone 15 Pro Max;苹果15PM → iPhone 15 Pro Max;小新十四 → 联想小新 14;小米14u → 小米 14 Ultra;五千毫安 → 5000 mAh;三千到五千块 → 3000-5000 元。

**匹配顺序**:完全匹配 → 标准化后完全匹配 → SKU/型号规则匹配 → trigram 模糊匹配 → 向量相似度匹配 → 分类/品牌约束下重排序。

**文本标准化处理**:全/半角、大小写、中文数字、阿拉伯数字、人民币单位(元/块)、存储单位(GB/G/TB)、mAh/毫安、英寸/寸、英文修饰词(Pro/Plus/Max/Ultra)、日期/相对时间、空格/标点、品牌中英文。

### 11. Graph 离线构建

```
information_schema → 表/字段/主键/外键节点
业务指标 YAML     → 指标/过滤/时间口径节点
商品别名/枚举值    → 实体/值节点
Verified SQL     → 解析提取表/列/Join/指标,建边
节点文本 Embedding
写入 PG
导出 Graph Snapshot
```

**读取**:`information_schema.tables/columns/table_constraints/key_column_usage/constraint_column_usage` + `pg_catalog.pg_indexes`。

**更新机制**:DB Schema 变化时增量更新;指标发布更新对应节点;商品别名每日增量;Verified SQL 审核通过入 Graph;版本以 `graph_version` 标识;服务只加载审核通过的版本;**更新失败保留上一版本**。

### 12. 在线检索算法

**初始召回**(对每个用户问题并行):表/字段关键词、表/字段向量、业务指标、实体/值、相似 Verified SQL。

**节点综合评分** = 0.30 × 关键词 + 0.30 × 向量 + 0.20 × 实体值匹配 + 0.10 × 业务指标匹配 + 0.10 × 历史查询使用。

**Graph 扩展**:从 Top-K 种子两跳扩展——Column → Table → 外键 Table;Metric → Source Column / Default Filter / Time Dimension;Entity → Matched Value;Verified SQL → Used Table/Column。

**Join 路径规划**:① 收集必需表 ② 以真实外键 + 人工确认 Join 为候选边 ③ Dijkstra 求低成本路径 ④ 多表用 Steiner Tree 近似 ⑤ 检查基数关系 ⑥ 排除未加条件的多对多 Join ⑦ 返回一个主路径 + 一个备用路径。

**子图裁剪**(单次模型输入上限):3-6 张表 / 10-30 字段 / 1-5 指标 / 1-3 实体值 / 2-4 条已验证 SQL / 1 条合法 Join 路径。

### 13. Text-to-SQL 模型

**部署**:**MLX-LM 加载 4-bit 量化模型目录**(`mlx_lm.load --hf-path XGenerationLab/XiYanSQL-QwenCoder-3B-2504 --quantize 4-bit`),FastAPI 内单进程持有一个 `MLXGenerator` 实例,请求时同步调用;**生产 Linux+CUDA 时切回 vLLM,API 抽象层不感知**。

**推理参数**:`temperature=0` / `top_p=1` / `max_tokens=512` / `n=1` / `stream=false`。Text-to-SQL 阶段**不需要流式**,生成完整 SQL 后再走安全检查。

**3B 4-bit 的能力边界与对冲**:

| 任务 | 由谁完成 | 模型负担 |
|------|----------|----------|
| 找相关表/字段 | Schema Graph 检索 | 0 |
| 找 Join 路径 | Graph 路径搜索 | 0 |
| 理解"销量/退款率"等业务口径 | 业务指标定义 | 0 |
| 匹配商品型号/别名 | 实体和值检索 | 0 |
| 高频标准查询 | DSL/SQL 模板(意图路由命中后直接出 SQL) | 0 |
| 复杂长尾查询 | 3B 模型根据 Graph 收缩后的子图生成 SQL | 主要负担 |
| 简单属性查询(单条件单表) | 模板 + 缺参注入 | 0 |

**3B 在本方案中够用**,因它只承担"把确定信息组合成 SQL"。**典型长尾场景**(3-6 表 Join + 业务指标 + 时间窗口 + 多条件 + 排序 + LIMIT),3B 4-bit 与 7B 表现差距 < 5%。

**模型输入结构**:系统约束 + 数据库方言 + 用户问题 + 命中实体值 + 相关 M-Schema + 合法 Join 路径 + 业务指标 + 已验证 SQL 示例 + 输出格式约束。

**Prompt 核心约束**:① 只允许 SELECT/WITH ② 禁止 INSERT/UPDATE/DELETE/MERGE/DROP/ALTER/CREATE ③ 只能使用提供的表/字段/Join ④ 遵守业务指标和默认过滤 ⑤ 聚合外查询最多 100 行 ⑥ 禁止 `SELECT *` ⑦ 不输出解释/Markdown/代码块 ⑧ 无法生成时输出 `CANNOT_GENERATE_SQL`。

### 13.1 意图路由(高频不走模型)

**目标**:让 20-40% 的请求(查价格、查库存、查单属性、Top-K、销量等高频标准问题)**完全跳过模型调用**,直接出 SQL,降低时延/显存/出错率。

```
用户请求
   ↓
意图路由(规则 + 轻量分类)
   ├── 高频标准 → DSL/SQL 模板(直接出 SQL,只走 SQL 校验/执行)
   └── 复杂长尾 → 3B Text-to-SQL(Graph 收缩 + 模型生成)
```

**模板通道处理**:查商品价格 / 查商品库存 / 查单属性 / 价格区间筛选 / 商品数量统计 / 最大最小值 / 简单 Top-K / 固定时间段销量。

**模板签名示例**:`(intent=query_inventory, product_id, warehouse_id)` → 模板引擎直接拼 `SELECT available_quantity FROM inventory WHERE product_id=? AND warehouse_id=? LIMIT 1`。

**模板注册表** `sql_template`:`intent_code` + `template_sql` + `required_slots` + `optional_slots` + `default_filters` + `fallback_to_model` + `enabled`。第一阶段**配置 15-30 个模板**,覆盖 20-40% 流量。

**路由判定顺序**:① 槽位完整 + 模板匹配 + 意图一致 → 走模板 ② 失败 → 降级到 3B 模型 ③ 模板可设置 `fallback_to_model=false` 强制走模板(无模型)。

### 14. 已验证 SQL 库

**表** `verified_query`:`question` + `normalized_question` + `sql_text` + `intent` + `used_tables/columns/metrics JSONB` + `parameters JSONB` + `embedding` + `verified_by/at` + `enabled`。

**第一阶段 200-1000 条**人工确认问题-SQL。**不用于训练**,作用:相似问题直接复用、Few-shot 检索、Join 路径增强、指标口径增强、回归测试、模板参数化。

**直接复用条件**:意图一致 + 必需槽位完整 + 实体值匹配成功 + 相似度超阈值 + 模板已审核。

### 15. SQL 安全与执行

**AST 校验流程**:去代码块 → SQLGlot 解析 → 语句类型 → 表白名单 → 字段白名单 → 函数白名单 → Join 条件 → LIMIT → 敏感字段 → 复杂度/扫描风险。

**禁止语句**:INSERT / UPDATE / DELETE / MERGE / DROP / ALTER / CREATE / TRUNCATE / GRANT / REVOKE / COPY / CALL / DO。

**强制规则**:只允许单条 SQL、只允许 SELECT/WITH、禁止多语句、禁止注释逃逸、禁止系统表/未授权 Schema、禁止 `SELECT *`、普通结果自动补 `LIMIT 100`、禁止无条件跨大表 Join、限制子查询层数、限制 Join 表数、限制执行时间、限制返回数据量、**PG 强制只读账号**。

**会话级限制**:`SET LOCAL statement_timeout = '800ms'`、`lock_timeout = '100ms'`、`idle_in_transaction_session_timeout = '1000ms'`、`SET TRANSACTION READ ONLY`。

**EXPLAIN 检查**:扫描行数、是否大表顺序扫、Join 类型、预计成本、是否用索引、是否笛卡尔积、聚合/排序数据量。**拒绝条件**:预计扫描超上限、Join 缺失、超过 6 张业务表、出现未授权表、预计返回 > 100 行、SQL 复杂度超阈值、访问敏感客户字段、DB 超时。

**修复**:**最多一次**。触发条件:语法错、字段不存在、类型不匹配、聚合/GROUP BY 错、方言错、执行错。**不重试**:超时、权限、敏感字段、扫描量过大、问题信息不足、实体匹配不确定。

### 16. 结果校验 + 客服回复

**结果校验**:空结果、行数超限、NULL 数值、异常负值、百分比超 [0,100]、单位正确性、重复商品、Top-K 排序、聚合单行、时间范围匹配。空结果分三种返回:确实无数据(标准句)、实体可能错(返回候选)、过滤过严(说明条件)。

**第一阶段用确定性模板**,**不调第二个大模型**。结构化结果含 `query_type` / `metric` / `time_range` / `items[]`(每项 `product_name` + `value` + `unit`)。**流式输出在 SQL 执行完成后才开始**,查询完成前不输出占位文本。

### 17. API 设计

- `POST /api/v1/query`:请求含 `conversation_id` + `question` + `channel` + `user_context`;响应含 `request_id` + `answer` + `data(columns/rows)` + `sql_status` + `confidence` + `latency_ms` 阶段明细。**生产环境默认不向普通客户端返回 SQL 文本**。
- `POST /api/v1/feedback`:`request_id` + `rating` (INCORRECT 等) + `error_type` + `comment`。
- 管理接口:`POST /admin/schema/rebuild`、`/admin/graph/rebuild`、`/admin/graph/reload`、`/admin/metric/publish`、`/admin/verified-query`、`GET /admin/query-log/{request_id}`、健康检查 `/health` + `/ready`。

### 18. 服务模块划分

第一阶段除模型服务外,所有模块部署在**一个 FastAPI 应用**内,以 Python 包隔离,模型服务独立。

| 模块 | 职责 |
|------|------|
| api-service | REST 接口 + 鉴权 + 流式响应 |
| query-orchestrator | 状态机 + 路由 + 错误处理 |
| normalization-service | 文本标准化 + 时间解析 + 单位转换 |
| entity-linking-service | 商品/品牌/枚举值匹配 |
| schema-retrieval-service | 关键词 + 向量 + 重排序 |
| graph-service | 子图扩展 + Join 路径规划 + M-Schema |
| text-to-sql-service | Prompt 构建 + 模型调用 |
| sql-guard-service | AST 解析 + 安全规则 + EXPLAIN |
| query-executor | 只读连接池 + 结果读取 |
| response-service | 结果结构化 + 客服模板 |

### 19. 查询状态机

正常流:RECEIVED → NORMALIZED → ENTITY_LINKED → SCHEMA_RETRIEVED → GRAPH_PLANNED → SQL_GENERATED → SQL_VALIDATED → QUERY_EXECUTED → RESULT_VALIDATED → ANSWER_RENDERED。

异常流:NEED_CLARIFICATION / ENTITY_NOT_FOUND / SCHEMA_NOT_FOUND / SQL_REJECTED / SQL_EXECUTION_FAILED / QUERY_TIMEOUT / NO_RESULT / SYSTEM_ERROR。

### 20. 缓存设计

**Redis 缓存**键:`query:{normalized_question}:{graph_version}:{data_version}`。TTL:商品静态属性 30 分钟;库存 10-30 秒;价格 30-60 秒;销量聚合 1-5 分钟;Schema 检索 24 小时;Graph 路径 24 小时;Verified SQL 匹配 24 小时。

**Graph 全量加载到应用内存**。更新流程:管理服务生成新版本 → Graph 服务加载新快照 → 健康检查通过 → 原子切换 → 清理旧版本。

### 21. 会话上下文

**只保存最近 3-5 轮结构化业务实体**:`current_product_ids` / `current_brand_id` / `current_category_id` / `current_time_range` / `last_metric`。**不保存模型隐藏推理内容**。

例:用户问"iPhone 15 Pro Max 还有多少库存"→ 追问"北京仓库呢",第二轮解析为商品继承、仓库=北京、指标继承可售库存。

### 22. 日志与可观测(简版)

**查询日志表** `query_log`:字段含 `request_id` / `session_id` / 原始+归一化问题 / 命中实体 / 检索节点 / 选中表/字段/指标 / join_path / 生成+最终 SQL / 执行状态 / 结果摘要 / 错误类型 / 阶段时延 / `graph_version` / `model_name` / 模板或模型通道标识。

**Prometheus 核心指标**:请求总数、成功率、实体/Schema 召回率、SQL 解析/拒绝/执行失败率、查询超时率、空结果率、缓存命中率、模型首 token/生成时延、DB 时延、端到端 P50/P95/P99、**模板命中率**(意图路由关键 KPI)。

**错误分类**:`ENTITY/VALUE/SCHEMA_TABLE/SCHEMA_COLUMN/JOIN/METRIC/TIME_RANGE/SQL_SYNTAX/SQL_DIALECT/AGGREGATION/DB_TIMEOUT/RESULT_RENDER/AMBIGUOUS_QUESTION`。

### 23. 部署与硬件(Mac 本地优先)

**核心原则**:第一阶段**直接在 macOS 运行**,不把数据库塞进重量级 VM。模型走 MLX-LM(M 系列 Metal 加速),数据库走 macOS 原生 PG(共享统一内存)。

**macOS 本地进程布局**:

```
macOS
├── PostgreSQL(原生 brew install,启用 pgvector + pg_trgm)
├── Redis(原生 brew)
├── FastAPI(uvicorn,单进程)
├── NetworkX Graph(应用内存)
└── MLX-LM 模型服务(同进程持有,无需独立 server)
```

**启动顺序**:① PostgreSQL ② Redis ③ 加载 Schema Graph ④ 启动 MLX 模型 ⑤ 启动 FastAPI ⑥ 运行查询测试。

**按 Mac 统一内存分档**(注意是统一内存/内存,不是硬盘):

| Mac 统一内存 | 推荐方案 |
|------:|----------|
| 8GB | 不建议同时跑全量数据库 + 模型;走模型 API 或 1.5B 模型 |
| 16GB | 3B 4-bit 模型 + 开发档(10 万商品)|
| 24GB | 3B 4-bit 模型 + 中档(20-30 万商品)|
| 32GB | **3B 4-bit 模型 + 百万商品全量档可运行** |
| 48GB+ | 3B 或 7B 量化模型 + 全量数据库 |
| 64GB+ | 全量开发与压测从容 |

**3B 4-bit 模型显存/内存预算**:权重 ≈ 2GB + 推理 KV 缓存 + 框架开销,**预留 5-8GB 统一内存**;PG 在 32GB Mac 上 `shared_buffers=4GB / effective_cache_size=12GB` 是合理起步(不要按 64GB 服务器配置照搬 16GB `shared_buffers`)。

**PG 配置起步**(32GB 统一内存示例):`shared_buffers=4GB`、`effective_cache_size=12GB`、`work_mem=16MB`、`maintenance_work_mem=1GB`、`max_connections=30`。

**生产环境**(后续):负载均衡 → API Service × 2 + Query Orchestrator × 2 + Graph/Retrieval × 2 + **Model Service × 1-N GPU(切回 vLLM,同一 3B 模型,API 不变)** + Redis 主从 + PG 主库 + **PG 只读副本**(业务查询全部走只读副本)。生产端可在评估后换 7B/14B 量化版,代码接口已抽象。

**第一阶段固定 3B 4-bit 模型**;7B 量化作为后续替换选项(需要 48GB+ 统一内存或 Linux+GPU)。

**1TB SSD 空间规划**:

| 内容 | 空间 |
|------|-----:|
| PostgreSQL 数据库 + 索引(全量档) | 80-160GB |
| Parquet 中间文件(ZSTD) | 50-120GB |
| 3B 模型 + 缓存 | 5-15GB |
| Docker/开发环境(若用容器) | 20-50GB |
| 临时导入/索引 | 50-100GB |
| 预留 | 150GB+ |
| **合计建议** | **300-500GB** |

**下载策略**:**不要下载完整 Amazon Reviews**,只下几个相关类别的商品元数据 + 抽样 60 万商品记录。原始下载处理完移到移动硬盘,PG 只保留 Serving 层。

### 24. 时延预算

| 阶段 | P95 目标 |
|------|----------|
| 文本标准化 | 30ms |
| 实体/值匹配 | 80ms |
| Schema 混合检索 | 80ms |
| Graph 路径规划 | 30ms |
| Prompt 构建 | 20ms |
| 模型 SQL 生成(3B 4-bit MLX) | 600ms |
| SQL 安全检查 | 40ms |
| EXPLAIN + 执行 | 500ms |
| 结果转换 | 50ms |
| **总时延(模板通道)** | **≤ 500ms(不调模型)** |
| **总时延(模型通道)** | **≤ 1.5 秒** |

实现要求:Graph 常驻内存、Embedding 提前生成、商品别名建索引、固定短 Prompt、SQL 不输出推理、高频查询走意图路由模板(20-40% 流量)、复杂查询走 3B 模型、销量查询走日级聚合表、合理 DB 索引、单请求最多一次修复。**修复请求不承诺时延目标**,单独统计。

### 25. 准确率评测与验收

**测试集规模** 1000-3000 条独立问题,按类型分布:单商品属性 15% / 条件筛选 15% / 库存 10% / 价格 10% / 聚合 15% / Top-K 10% / 时间 10% / 多表 Join 10% / 歧义拒答 5%。

**评测指标**:实体识别/值匹配/表召回/字段召回/Join 路径/业务指标/SQL 执行成功率/执行结果准确率/危险 SQL 拦截率/P50/P95/P99。

**验收标准**:

| 指标 | 验收值 |
|------|--------|
| 实体匹配准确率 | ≥ 97% |
| 表召回率 | ≥ 97% |
| 字段召回率 | ≥ 95% |
| 简单问题结果准确率 | ≥ 95% |
| 多表问题结果准确率 | ≥ 75% |
| SQL 执行成功率 | ≥ 95% |
| 危险 SQL 拦截率 | 100% |
| P95 正常查询时延(模板) | ≤ 500ms |
| P95 正常查询时延(模型) | ≤ 1.5 秒 |
| P95 DB 执行时间 | ≤ 500ms |
| 服务可用性 | ≥ 99.9% |

### 26. 项目目录

```
text2sql-customer-service/
├── apps/        # api / admin
├── src/         # normalization / entity_linking / schema_retrieval / graph / intent_router /
│                # templates / prompt / text_to_sql(MLX) / sql_guard / executor /
│                # response / observability
├── configs/     # metrics / entities / graph / prompts / templates / security
├── scripts/     # build_schema_graph / build_embeddings / generate_mock_data /
│                # load_mock_data / download_amazon_subset / benchmark
├── migrations/
├── tests/       # unit / integration / security / benchmark
├── deployment/  # docker(可选) / launchd(macOS)
└── README.md
```

**注意**:`text_to_sql` 模块在 Mac 上是 MLX-LM 推理器(`MLXGenerator` 同步类),生产 Linux+CUDA 是 vLLM 客户端(API 形态相同),通过工厂模式 `TextToSqlBackend.MLX | .VLLM` 切换。

### 27. 实施阶段

- **阶段一(数据库与数据)**:业务 DB Schema、10-30 万日常档商品(验收时切 100 万)、120-160 维宽表、300 万订单、1000 万+ 明细、DB 索引、日聚合表、500 条测试问题。
- **阶段二(Graph + 实体检索)**:Schema 自动抽取、Graph 节点/边表、NetworkX 加载、Join 路径规划、50 个业务指标、商品/品牌/分类别名、pgvector + trigram 索引。
- **阶段三(模型 + 意图路由)**:MLX-LM 加载 3B 4-bit 模型、Prompt Builder、M-Schema 序列化、SQLGlot 安全、EXPLAIN 检查、只读执行器、结果模板、**15-30 个 SQL 模板 + 意图路由器**。
- **阶段四(Verified SQL + 性能)**:200-1000 条 Verified SQL、相似检索、查询缓存、聚合表优化、模板命中率统计、P95 性能测试、安全攻击测试、准确率评测报告。
- **阶段五(客服接入)**:查询 API、流式响应、会话上下文、用户反馈、查询审计、监控大盘、灰度发布、生产 Linux+vLLM 切换演练。

### 28. 最终交付闭环

```
用户中文问题
→ 实体和值识别
→ 意图路由(高频/复杂分叉)
   ├─ 高频 → SQL 模板 → SQL 校验/执行
   └─ 复杂 → Schema 与业务 Graph 检索 → 合法 Join 规划
         → 3B 4-bit MLX 模型生成 SQL
→ SQL AST 安全检查
→ EXPLAIN 成本检查
→ 只读数据库执行
→ 结果校验
→ 客服模板回复
```

模型不训练。领域能力由 Schema Graph + 业务指标 + 商品实体索引 + 字段中文描述 + 合法 Join + Verified SQL + SQL 模板 + SQL 安全规则 + DB 索引与聚合表 九个数据/模块提供。

第一版固定技术组合:**XiYanSQL-QwenCoder-3B-2504(4-bit)+ MLX-LM(本地 Mac)/ vLLM(生产 Linux)+ FastAPI + PostgreSQL + pgvector + pg_trgm + NetworkX + SQLGlot + Redis**。

---

## 第二段:百万级虚拟数据生成

### 16. 建设目标

公开电商数据 + 规则化虚拟数据,共同构建满足下述条件的客服查询数据库:**商品 100 万、属性定义 160-250 个、单商品有效属性 20-70、商品宽表 120-160 字段、订单 300 万、订单明细 1000-1500 万、支持商品/价格/库存/销量/订单/退款/评论查询**。数据具有真实长尾分布、业务关联和时间变化,所有主外键/聚合指标/业务规则一致,固定随机种子可复现,**不包含真实身份和敏感信息**。

公开数据**不直接作为最终业务库**,只提供:商品标题/描述/分类/属性字典/价格参考/评论评分的真实性;订单量/复购/取消模式/批发差异;购物篮关联;多表 Schema 参考。库存/供应商/成本/促销/订单状态/退款/业务指标由虚拟数据生成器统一生成。

### 17. 数据源分工

| 数据源 | 用途 | 使用方式 |
|--------|------|----------|
| Amazon Reviews 2023 | 商品标题/描述/分类/品牌/属性字典/价格参考/评论 | 只提取元数据和必要统计,不做用户/ID 复用,做标准化和中文化 |
| UCI Online Retail II | 订单时间/数量/单价/取消/批发分布 | 提取分布参数生成新订单,不要求逐行复制 |
| Instacart | 单用户连续购买/购物篮/复购/时段 | 仅用于研发和分布分析,最终数据集不保留原始记录 |
| TheLook eCommerce | 用户/订单/库存多表关系参考、Text-to-SQL 原型 | 开发验证用,关系模型映射到本项目 Schema,最终使用自有生成器扩容 |

**Amazon 选取类别**:手机配件、消费电子、家电、家居、美妆、服装鞋包、食品、办公、运动、工具。

### 18. 数据合规分级

| 等级 | 数据类型 | 使用方式 |
|------|----------|----------|
| A | 明确允许复用和改编 | 可清洗、转换、保留来源说明 |
| B | 研究/非商业 | 只用于分布分析和内部研发 |
| C | 许可不明确 | 不进入最终交付数据集 |
| D | 真实业务敏感 | 脱敏后单独审批 |

数据落库时增加 `data_source_registry` 表,记录 `source_name` / `source_type` / `license_name` / `usage_scope` / `source_version` / `downloaded_at` / `checksum` / `approval_status`。标准化商品记录保留数据血缘(`source_id` / `source_record_key` / `transform_version`)。**最终对外库不保留可反向关联真实用户的标识**。

### 19. 数据分层

四层目录:

- **raw/**:原始下载文件,只读,保存下载时间和 checksum,不人工修改,与生成数据隔离。
- **standardized/**:字段标准化、单位统一、商品去重、分类映射、属性键归一化、缺失值处理、统计分布生成。
- **synthetic/**:生成内部商品/用户/订单,扩展库存/价格/退款/促销,注入业务关联,生成中文实体别名,生成异常和边界数据。
- **serving/**:生成 PG 导入文件、Parquet 文件、索引、聚合表、Graph 元数据、测试集。

### 20. 数据档位

| 档位 | 商品 | 订单 | 明细 | DB+索引空间 | 用途 |
|------|-----:|-----:|-----:|---------:|------|
| Tiny | 1 万 | 2 万 | 8 万 | < 5GB | 单元测试 |
| Dev(日常开发) | **10 万** | **30 万** | **120 万** | **15-35GB** | **日常开发(CI/本机默认)** |
| Staging(演示) | **30 万** | **100 万** | **400 万** | **35-80GB** | **演示/压测** |
| Full(全量验收) | **100 万** | **300 万** | **1200 万** | **80-160GB** | **性能与验收(切档生成)** |

**Mac 本地使用建议**:开发阶段固定在 **Dev 档(10 万商品)**,按需切到 Full 做验收。**不日常用 Full**——百万级 + 3B 4-bit + 索引,在 32GB Mac 上会触发内存换页。

所有档位**同一 Schema + 同一规则**,只改规模参数。

### 21. Full 档目标行数

商品 100 万 / 商品别名 300 万 / 商品宽表 100 万 / 属性定义 200 / 属性值 4000 万 / 客户 80 万 / 订单 300 万 / 订单明细 1200 万 / 库存 350 万 / 历史价格 800 万 / 促销 10 万 / 评论 300 万 / 退款 35 万 / **日销量聚合表 2000-5000 万**。

### 22. 商品数据生成

**来源比例**:公开商品元数据清洗 60 万 + 公开商品变体 30 万 + 规则生成 10 万 = 100 万。**公开记录经清洗后转内部商品,不用原始主键**。

**分类占比**(示例,可通过 YAML 配):手机数码 20% / 电脑办公 15% / 家用电器 15% / 家居家装 12% / 服装鞋包 12% / 美妆个护 8% / 食品饮料 8% / 运动户外 5% / 母婴用品 3% / 其他 2%。

**品牌分布**(Zipf `a=1.25`,上限裁剪):头部 1% 占 30-40%,中部 19% 占 40-50%,尾部 80% 占 15-25%。每个分类独立品牌池,少部分跨分类。**品牌热度影响销量、价格、评论数**。

**商品变体**:基础型号生成颜色/容量/内存/尺寸/套装/区域版本 6 类变体,共享 `product_family_id` + `model_code` + `brand_id` + `category_id`,独立 SKU。

**名称生成**:模板 `{品牌} {系列} {型号} {核心规格} {颜色} {套装说明}`。同时生成短名、搜索名、口语别名。

### 23. 上百维属性

**属性体系约 200 个标准属性**:通用 30 + 手机数码 45 + 电脑办公 35 + 家电 35 + 服装 25 + 食品 20 + 美妆 20 + 扩展 20。

**宽表设计** `product_feature_wide`:120-160 字段,**高频属性直接做列、低频和类别专属进 EAV 表**。不适用当前分类的字段 NULL,语义上区分"缺失"和"不适用"。建议增加元字段 `attribute_coverage_count` / `data_quality_score` / `source_completeness`。

**关联约束**(不可独立随机):手机价格↑→ 高端 CPU↑ / RAM↑ / 存储↑ / 充电↑ / 刷新率↑;冰箱容量↑→ 重量↑ / 功耗↑ / 价格↑;服装分类→ 用服装尺码,无电池电压功率;食品生产日期 < 到期日期,冷冻 → storage_condition=冷冻。

**缺失率按分类配置**(YAML),`1.00` 表示不适用,非数据质量异常。

### 24. 价格生成

**基础价格** 用对数正态分布 `rng.lognormal(mean=category_price_mean, sigma=category_price_sigma)`。手机 500-1.5 万、笔记本 2000-3 万、家电 300-3 万、服装 30-3000、食品 5-1000。

**价格约束**:`cost_price ≤ sale_price ≤ list_price`;实际支付价 ≤ sale_price;折扣率合理;高端规格期望价高于基础规格;同系列按规格单调变化。

**历史价格**:每商品 1-15 条,普通 1-5、季节 3-10、热门 5-15。字段含 `effective_from/to` + `list_price` + `sale_price` + `promotion_id` + `change_reason`(新品上市/日常调价/促销/库存清理/供应成本变化/季节调整)。

### 25. 客户数据(全虚拟)

**隐私原则**:不用真实姓名/邮箱/电话,地址只到省市区域级,邮箱用保留测试域名,手机用不可真实拨通格式,**不生成身份证/银行卡**。

**分层**:新客 35% / 普通 45% / 活跃 15% / 高价值 4% / 批发 1%。分层影响下单频率、订单商品数、客单价、优惠使用率、退货率、复购率。

**地区分布**:省/市/区域结构,订单和仓库距离相关,同区域优先分配仓库,一线城市订单密度高,偏远区域运输时间较长,**不存储精确住址**。

### 26. 订单生成

**Full 档**:300 万订单、1200 万明细,平均每单 4 件。

**商品数分布**:1 件 30% / 2 件 22% / 3 件 16% / 4 件 11% / 5 件 8% / 6-10 件 10% / 11+ 3%。批发客户用单独分布。

**商品热度**(Zipf `a=1.10`,长尾):`weights = 1/np.power(arange(1, n+1), 1.10)`,归一化后加权调整品牌/评分/价格/促销/库存/上市/季节/客户偏好。**最终权重 = popularity × brand × rating × price × promotion × stock × seasonal**。

**时间分布**:工作日 vs 周末、上午/午间/晚高峰、月初月底、节假日、促销峰值、季节性。日内示例:00-06 5% / 06-10 12% / 10-14 22% / 14-18 20% / 18-23 37% / 23-24 4%。

**订单状态分布**:COMPLETED 70% / SHIPPED 8% / PAID 8% / CREATED 3% / CANCELLED 6% / PARTIAL_REFUND 2% / FULL_REFUND 3%。**时间顺序必须**:`created_at ≤ paid_at ≤ shipped_at ≤ completed_at`,取消订单不生成完成时间。

**金额一致性**:`line_amount = quantity × unit_price`;`actual_amount = line_amount - discount`;订单 `actual = order_amount - discount + freight`;**退款金额 ≤ 实际支付金额**。

### 27. 购物篮关联

**不能完全独立抽商品**,建立 `product_affinity` 表:`(source_category_id, target_category_id, affinity_score, relation_type)`。生成订单时:① 抽主商品 ② 按关联矩阵抽配套类别 ③ 配套类别内按热度选品 ④ 校验库存和价格 ⑤ 生成明细。

示例:手机 → 手机壳/充电器/耳机;笔记本 → 鼠标/电脑包/扩展坞;相机 → 存储卡/相机包/电池;咖啡机 → 咖啡豆/滤纸;婴儿奶粉 → 奶瓶/清洁用品。

### 28. 库存生成

**仓库约 300 个**:中心/区域/城市/前置/退货。商品按分类/地区/销量分配。

**字段**:`available_quantity` / `locked_quantity` / `in_transit_quantity` / `safety_stock` / `reorder_point` / `maximum_stock` / `updated_at`。**约束**:`available ≥ 0`、`locked ≥ 0`、`safety ≥ 0`、`total = available + locked + in_transit`。

**状态分布**:正常 72% / 低库存 12% / 缺货 5% / 预售 3% / 下架 5% / 积压 3%。**高销量商品补货频率高 + 安全库存高 + 仍可能短期缺货**。

**库存流水** `inventory_transaction`:`(warehouse_id, product_id, transaction_type, quantity_change, reference_type/id, occurred_at)`。类型:PURCHASE_IN / SALE_LOCK / SALE_OUT / CANCEL_RELEASE / RETURN_IN / TRANSFER_IN / TRANSFER_OUT / STOCK_ADJUST。

### 29. 退款与评论

**退款概率** = 基础退款率(手机数码 3-8% / 家电 2-6% / 服装鞋包 8-20% / 美妆 3-8% / 食品 1-3%)× 质量等级 × 物流时长 × 价格区间 × 客户历史 × 商品评分 × 促销力度。

**状态机**:APPLIED → APPROVED/REJECTED → RETURNING → REFUNDED → CLOSED。**约束**:`refund_quantity ≤ purchased_quantity`、`refund_amount ≤ order_item.actual_amount`、`refund_applied_at ≥ paid_at`、`refund_completed_at ≥ refund_applied_at`。**退款原因**:不喜欢/尺码不合适/商品损坏/与描述不符/物流超时/质量问题/重复购买/价格变化。

**评论**:评分分布 5 星 55% / 4 星 22% / 3 星 11% / 2 星 6% / 1 星 6%。模板按类别:手机(续航/屏幕/拍照/性能/充电)、家电(噪声/能耗/容量/安装/售后)、服装(尺码/材质/颜色/做工/舒适度)、食品(口味/日期/包装/分量/配送)。**评论文本只作为查询补充,不作为 Text-to-SQL 必需数据**。

### 30. 商品别名

每个商品 1-5 个别名,目标 300 万条。类型:官方全名/短名称/品牌+型号/去空格型号/中英文混写/数字中文化/口语名称/常见错别字/拼音首字母/规格省略。来源:`OFFICIAL` / `NORMALIZED` / `RULE_GENERATED` / `TYPO_GENERATED` / `MANUAL`。**错别字别名只用于检索,不写入商品正式名称**。

### 31. 数据质量与异常

**质量评分**:`0.25 × 核心字段完整率 + 0.25 × 分类属性完整率 + 0.20 × 单位标准化率 + 0.15 × 实体一致性 + 0.15 × 来源可信度`。等级 A ≥ 0.90 / B 0.80-0.90 / C 0.65-0.80 / D < 0.65。**客服查询默认只使用 A/B/C 级**,D 级仅用于缺失/异常测试。

**必须注入的异常**:非关键属性缺失 5-15% / 无评论 10% / 临时缺货 5% / 已下架 5% / 价格历史单条 20% / 同名不同型号 2% / 不同品牌同型号 1% / 全额退款 3% / 部分退款 2% / 取消订单 6%。**禁止注入**:破坏主外键、无法解释负金额、时间错序、真实个人敏感信息。错误测试数据放独立 Schema,不入正常客服库。

### 32. 性能与一致性

**性能**:不用 Pandas 逐行循环,统一 NumPy 随机向量 + Polars 批量转换/Join + PyArrow Parquet 读写 + Faker 低频文本 + PG COPY 批量入库。批次大小建议:商品 10 万/批,订单 10 万/批,明细 50 万/批,属性值 100 万/批。

**主外键校验**:所有 `brand_id`/`category_id`/`order_id`/`product_id`/`warehouse_id`/`order_item_id` 必须存在。

**金额校验**:`sale ≥ cost`、`list ≥ sale`、`actual ≥ 0`、`refund ≤ paid`、聚合与明细一致。

**库存校验**:库存不出现负值、已售数与流水一致、取消订单释放锁定库存、退款入库生成流水。

**时间校验**:`launch_date ≤ order.created_at`、`created_at ≤ paid_at ≤ shipped_at ≤ completed_at`、退款时间不早于支付时间、价格有效期不重叠。

**属性校验**:RAM/存储在允许规格、电池容量在合理范围、重量尺寸不出现负值、食品到期日 > 生产日、类别不适用属性保持 NULL。

### 33. SQL 评测数据

**不训练模型,但必须准备** Verified SQL + 测试数据,作用:Verified 检索/Few-shot/回归/Graph 召回/性能/安全测试。

**SQL 优先生成**:先 SQL 模板 → 参数采样 → DB 执行 → 确认结果非异常 → 生成标准中文问句 → 生成口语改写 → 人工抽检。**不得先自由生成问题再猜 SQL**。

**第一阶段规模**:人工确认 Verified SQL 500-1000 条 / 自动生成回归问题 5000-10000 条 / 独立验收问题 1000-3000 条 / 安全攻击问题 500 条 / 歧义拒答问题 300-500 条。

**类型覆盖**:商品属性、价格区间、库存、多条件、时间范围、Top-K、销售额聚合、品牌/分类对比、仓库库存、退款统计、评论评分、多表 Join、NULL 处理、去重、口语表达、错别字、多轮追问。

**数据集隔离**:同一 SQL 模板参数化实例不随机拆分;同一商品系列只在一个数据集;测试集保留未见过的口语表达;测试集包含新商品和新品牌;Verified SQL 库与隐藏测试集隔离。

### 34. PG 导入策略

**中间文件** Parquet(ZSTD 压缩、128MB 行组、明确类型、按日期/分类分区)。

**导入顺序**:维度表 → 商品表 → 属性表 → 客户表 → 订单表 → 订单明细 → 库存 → 价格历史 → 退款 → 评论 → 聚合表。**导入期间**:暂缓创建非必要二级索引,使用 COPY,按分区批量写入,导入后建索引,执行 `VACUUM ANALYZE`。

**分区**:订单表按月分区(`orders_2024_01` 等);订单明细按订单创建月分区;销售日聚合表按月/季度分区。

**Mac 本地导入优化**:关掉 PG `fsync` 加速(`fsync=off` + `synchronous_commit=off`)+ `maintenance_work_mem=2GB` + `max_wal_size=4GB`,Full 档导入从 6-8 小时压到 2-3 小时;**导入完成后必须恢复默认配置再启服务**。

### 35. 数据版本与验收

每次生成数据产生独立版本:`dataset_version` / `schema_version` / `generator_version` / `graph_version` / `seed`。保存 `manifest.json` + `generation_config.yaml` + `source_registry.csv` + `table_statistics.json` + `quality_report.json` + `checksum.sha256`。

**验收标准**:

| 指标 | 验收值 |
|------|--------|
| 商品数量 | ≥ 100 万 |
| 商品属性定义 | ≥ 160 |
| 商品宽表字段 | ≥ 120 |
| 订单数量 | ≥ 300 万 |
| 订单明细 | ≥ 1000 万 |
| 主外键完整率 | 100% |
| 金额一致率 | 100% |
| 时间关系一致率 | 100% |
| 核心商品字段完整率 | ≥ 98% |
| 类别属性合理率 | ≥ 99% |
| 商品别名覆盖率 | ≥ 95% |
| 可执行测试 SQL 比例 | 100% |
| 数据生成可重复率 | 100% |
| 真实个人敏感信息 | 0 条 |

### 36. 最终数据组合

```
公开商品元数据     → 真实商品标题、属性、分类结构
公开交易数据       → 订单量、复购、时间分布
公开虚构电商数据   → 关系模型、多表结构参考
内部虚拟数据生成器 → 价格、库存、订单、退款、供应商、促销
领域规则           → 属性、金额、库存、时间一致性
SQL 模板           → Verified SQL、系统测试问题
```

**最终交付**:100 万商品 + 160-250 属性定义 + 120-160 列宽表 + 300 万订单 + 1200 万明细 + 300 万别名 + 350 万库存 + 800 万历史价格 + 300 万评论 + 35 万退款 + 500-1000 条 Verified SQL + 1000-3000 条验收问题。

**Mac 本地三档对应**:开发 10 万商品 / 30 万订单 / 120 万明细;演示 30 万 / 100 万 / 400 万;全量验收 100 万 / 300 万 / 1200 万。**日常默认开发档**,验收前切 Full 一次性跑完验收再切回 Dev。

---

**附录 A — 关键表清单**(完整字段见 `migrations/0001_init.sql`,此处只列用途):

| 表 | 用途 |
|----|------|
| **product** | 商品主表,30 通用字段,主键 `product_id`,含三档价格 + 7/30/90 天销量预聚合 |
| **product_phone_feature / *_feature** | 各类专属属性表(如手机 22 列),仅该类商品有行 |
| **product_attribute_value** | EAV 扩展表,联合主键 `(product_id, attribute_id)`,承担低频长尾属性 |
| **orders** | 订单主表,含 `paid_at`/`shipped_at`/`completed_at` 时间线 |
| **order_item** | 订单明细,关联 `order_id` + `product_id`,存数量/单价/实付/退款状态 |
| **inventory** | 库存,联合主键 `(warehouse_id, product_id)`,含 available/locked/safety |
| **product_sales_daily** | **日级销量聚合表**,高频销量/销售额查询走此表,禁止扫明细 |
| **kg_node / kg_edge** | Schema Graph 节点 + 边,`kg_node.embedding` 1024 维 |
| **business_metric** | 业务指标定义(表达式/聚合/时间口径/默认过滤/别名) |
| **entity_alias** | 商品/品牌/型号/分类/枚举值别名,带 embedding |
| **sql_template** | 意图路由的 SQL 模板(`intent_code`+槽位+`fallback_to_model` 标志) |
| **verified_query** | 人工确认的问题-SQL 对,用于 Few-shot 检索/回归/模板参数化 |
| **query_log** | 完整查询日志(含模型通道、模板命中、阶段时延) |
| **data_source_registry** | 公开数据源合规登记 |
| **flywheel_samples** | P4 训练样本(已建在 `backend/services/memory/database.py`) |
