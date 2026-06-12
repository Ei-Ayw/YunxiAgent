# 零售域 ChatBI 垂直化 — 设计

> **For agentic workers:** 本 spec 是 subagent-driven-development 的输入。下游 writing-plans 阶段会把 spec 拆成 T1-T9 任务并生成可执行 plan。
>
> **追溯:** 基于 `/Users/apple/yunxiAgent/docs/面向百万级商品数据的低时延 Text-to-SQL 客服方案.docx`(2026-06-12 读入)。docx 9 项第一阶段交付物已在 `backend/text2sql/` 30+ 模块中落地,本 spec 聚焦"补零售域垂直化 + 真实百万数据 + 端到端评测 + 对抗评审"。

**Goal:** 在现有 Text-to-SQL 引擎上挂零售(Retail)域配置,使 1M 商品数据 + 5M 订单的真实场景下,模板/DSL 通道 + 推理通道能端到端给出可审计、低时延、销量口径正确的自然语言查询答案,并通过 300 题模板评测与三方对抗评审。

**Architecture:** 现有 30 模块零修改;新增 `backend/text2sql/domains/retail/` 子包(5 文件)+ 评测 harness(1 文件)+ 数据生成器扩展(2 文件);`t2sql_router.py` 接受 `?domain=retail` 参数把域配置注入 orchestrator;orchestrator 增加 `domain` 字段透传至 retrieval/intent 阶段;现有 mock 数据生成器扩展 `retail_1M` scale;新增 `tests/retail_eval/` 端到端评测。

**Tech Stack:** Python 3.9 + FastAPI(现有) + NetworkX + SQLGlot(现有) + Postgres 16 + Redis(缓存) + 本地 MLX 3B 推理(3B QwenCoder 4-bit,现有 `inference/mlx_backend.py`) + Vue 3 SSE(现有)

---

## 1. 范围与非目标

### In-scope
- 零售域配置 + 词典 + 业务语义 + 模板/DSL
- 1M 商品 / 5M 订单真实 Postgres 数据(只读账号)
- 评测 harness + 300 题自动合成
- 端到端 SSE 流跑通(ROUTING → LINKING → GENERATING → ANSWER)
- 三方对抗评审(鲁棒派 + 性能派 + 业务派)

### Out-of-scope(显式不做,跟 docx 8 节对齐)
- 模型训练(不微调,不重新训练)
- 全量商品/订单/客户实例的实体图谱(只用倒排索引)
- 复杂多 Agent 协同(orchestrator 单一 FSM,不做 planner/executor 拆分)
- 多 SQL 候选投票/ensemble(每问只生成 1 个 SQL,自修复 1 次)
- 跨语言/跨域(只做中文零售,不做英文,不做其它域)
- 多租户/权限细粒度(零售域是单租户)

---

## 2. 用户流程(端到端)

```
用户提问(ChatView.vue)
  ↓ POST /api/v1/t2sql/stream {question, domain="retail"}
t2sql_router (FastAPI, 现有)
  ↓ 注入 domain="retail" 到 QueryContext
QueryOrchestrator.RECEIVED
  ├─→ IntentRouter 路由: 模板/DSL 命中? 走通道 A,否则通道 B
  │
  ├─ 通道 A: 模板 (templates.py 匹配)
  │     ├─ 模板展开为 SQL
  │     ├─ SQL 校验 (sqlglot_validator)
  │     ├─ EXPLAIN 检查 (explain_checker)
  │     └─ 只读执行 (readonly_executor)
  │
  └─ 通道 B: 模型 (mlx_backend)
        ├─ Retrieval: 实体链接 (vocab) + Schema 链接 (hybrid_retriever) + 路径规划 (path_planner)
        ├─ Prompt 构建 (PromptBuilder + 域配置)
        ├─ MLX 3B 推理 (流式)
        ├─ SQL 抽取 (SqlExtractor)
        ├─ SQL 校验 + EXPLAIN + 自修复(最多 1 次)
        └─ 只读执行
  ↓
ResponseRenderer (按 domain 渲染)
  ↓ SSE 流: state_change / metric / final events
前端渲染 4 阶段
```

### 时延拆解
- **首响 ≤ 800ms**: SSE 首字节,此时已确定 ROUTING + 模板命中 OR 模型启动中
- **中响 ≤ 3000ms**: SQL 生成完成,正在执行
- **末响 ≤ 5000ms**: 业务结果 + 自然语言回复

---

## 3. 数据模型(1M 规模)

### 表结构(在 `backend/text2sql/generation/` 现有 synth 基础上扩)

| 表 | 行数 | 关键字段 | 索引 | 备注 |
|---|---|---|---|---|
| `products` | 1,000,000 | id BIGSERIAL PK, sku TEXT UNIQUE, name TEXT, brand_id INT, model TEXT, category_id INT, price NUMERIC(10,2), list_at TIMESTAMPTZ, attrs JSONB | (brand_id), (category_id, price), GIN(attrs) | 50 品牌 × 200 型号 × 100 变体 |
| `orders` | 5,000,000 | id BIGSERIAL PK, customer_id INT, paid_at TIMESTAMPTZ, status TEXT, total NUMERIC(12,2) | (paid_at), (customer_id, paid_at) | status ∈ {pending, paid, shipped, completed, refunded} |
| `order_items` | 15,000,000 | id BIGSERIAL PK, order_id INT, product_id INT, qty INT, unit_price NUMERIC(10,2) | (order_id), (product_id) | |
| `customers` | 50,000 | id BIGSERIAL PK, name TEXT, city TEXT, registered_at TIMESTAMPTZ | (city) | |
| `daily_agg` | 1,460,000 | product_id INT, day DATE, sold_qty INT, revenue NUMERIC(14,2) | UNIQUE(product_id, day) | 730 天 × 2000 SKU 抽样,docx 6.2 预聚合 |

### 数据生成
- 复用 `backend/text2sql/generation/{products,orders,customers,inventory,refunds,daily_agg,affinity}.py`
- 新增 `retail_preset.py`(200 行):定义 50 品牌名 + 200 型号 + 价格区间 + 城市 + 时间分布
- `config.py` 增加 `scale: Literal["demo", "retail_1M"]`,默认 `demo`
- 触发:`T2SQL_GEN_SCALE=retail_1M python -m backend.text2sql.generation.orchestrator`
- 时间锚点:硬编码 `TIME_ANCHOR = "2026-06-12"`,`list_at` 均匀分布在过去 5 年(2021-06-12 ~ 2026-06-11)

### 只读账号
- 创建 `app_readonly` Postgres 用户,密码放 `.env`
- `GRANT SELECT ON ALL TABLES IN SCHEMA public TO app_readonly`
- `readonly_executor.py` 现有连接池切换到这个用户

---

## 4. 域配置与业务语义

### 4.1 词典 `domains/retail/vocab.py`

| 类别 | 数据 | API |
|---|---|---|
| 品牌 | 50 个品牌(联想/小米/华为/苹果/三星/vivo/oppo/一加/realme/红米/荣耀/...)+ 别名(eg: "联想" → "Lenovo") | `lookup_brand("小新") → "联想"`<br>`alias_brand("小米") → "Xiaomi"`<br>`brands() → list[str]` |
| 型号 | 200 个型号(eg: "小新 14"/"iPhone 15 Pro"/"Mate 60 Pro")+ 模糊匹配 | `match_model("小新十四") → "小新 14"`<br>`models_for_brand("联想") → [...]` |
| 单位 | 容量/重量/尺寸归一化(eg: "五千毫安" → 5000, "5kg" → 5000g) | `normalize_capacity("五千毫安以上") → (5000, ">=mAh")` |
| 状态 | 订单状态枚举(pending/paid/shipped/completed/refunded) | `OrderStatus.all() → [...]` |

**归一化算法**:
- 中文数字 → 阿拉伯数字(用 `cn2an` 或自写小表)
- 拼音匹配(`pypinyin`):eg: "Huawei" → "华为"
- 编辑距离 ≤ 2 的模糊匹配
- 不依赖外部 LLM,纯本地查表

### 4.2 业务语义 `domains/retail/semantics.py`

| 业务表达 | 解析结果 | 实现 |
|---|---|---|
| "销量" | `SUM(order_items.qty)`,过滤 `orders.status IN (paid, shipped, completed)` | `resolve_sales_metric() → MetricDef` |
| "销售额" | `SUM(order_items.qty * order_items.unit_price)`,同上状态过滤 | `resolve_revenue_metric()` |
| "最近三个月" | `(2026-03-12, 2026-06-12)` 自然月 | `resolve_time_range("最近三个月")` |
| "上月" | `(2026-05-01, 2026-05-31)` | `resolve_time_range("上月")` |
| "本季度" | 季度首末日 | `resolve_time_range("本季度")` |
| "库存" | `inventory.qty - inventory.reserved` | `resolve_inventory_metric()` |
| "Top-K" | `ORDER BY ... LIMIT K` | 解析 "前 5 名"/"最高"/"最低" |
| "客单价" | `AVG(orders.total)`,按客户分组 | `resolve_avg_order_value()` |

**口径标注**:每个 `MetricDef` 带 `definition_note` 字段(eg: "销量=已支付+已发货+已完成订单的 order_items.qty 之和,不含退款"),存到响应里,前端可显示。

### 4.3 模板/DSL `domains/retail/templates.py`

**10+ 高频模板**(每条模板 = 一组中文变体 + 一条 SQL 生成函数):

| 模板 | 变体例 | SQL 形态 |
|---|---|---|
| 单品价格 | "{型号}多少钱"/"{型号}售价" | `SELECT price FROM products WHERE model = $1` |
| 单品库存 | "{型号}有货吗"/"{型号}库存" | JOIN inventory |
| 多 SKU 价格区间 | "{品牌} {品类} 价格 {X}-{Y}" | WHERE price BETWEEN |
| Top-K 销量 | "{时间}销量最高 {K} 个 {品类}" | GROUP BY product, ORDER BY SUM(qty) DESC LIMIT K |
| Top-K 价格 | "最便宜的 {K} 个 {品类}" | ORDER BY price ASC LIMIT K |
| 库存预警 | "库存少于 {N} 的商品" | HAVING SUM(qty) < N |
| 新品 | "{时间}新上架的 {品类}" | WHERE list_at > $1 |
| 销量对比 | "{品牌A}和{品牌B} {时间} 销量对比" | UNION ALL |
| 统计 | "上月新增客户数" | COUNT |
| 客单价排行 | "客单价最高的前 {K} 个客户" | GROUP BY customer |

**模板匹配算法**:正则优先 + 关键词 + 槽位抽取(eg: `[价格X-Y]`)。

**评测题合成**:同一模板生成 30 题变体,合计 ~300 题。

### 4.4 SSE 文案与拒答 `domains/retail/presets.py`

| 阶段 | 文案 |
|---|---|
| ROUTING | "正在理解您的问题..." |
| LINKING | "正在匹配商品信息..." |
| GENERATING | "正在生成查询..." |
| ANSWER | 模板渲染后的业务回复(eg: "iPhone 15 Pro 当前售价 ¥8999") |
| 低置信度 | "您是想问 **{clarify}** 吗?" |
| 拒答 | "抱歉,我暂时无法回答这个问题" |
| 超时 | "查询超时,请缩小范围后重试" |

---

## 5. 注入点与 API 改动

### 5.1 `t2sql_router.py` 改动(20 行)
- `QueryRequest` 增加 `domain: Literal["general", "retail"] = "general"` 字段
- `QueryContext` 增加 `domain: str` 字段
- 透传 `domain` 到 orchestrator

### 5.2 `domains/retail/patch.py` 注入(60 行)
- 注册 `retail` 域到 `IntentRouter`(模板匹配走 retail templates)
- 注入 retail `vocab` 到 `expander.EntityExpander`
- 注入 retail `semantics` 到 `PromptBuilder`(拼装业务口径)
- 注入 retail `presets` 到 `ResponseRenderer`

### 5.3 `QueryContext` 字段(现有)
```python
@dataclass
class QueryContext:
    question: str
    domain: str = "general"  # 新增
    session_id: str | None = None
    user_id: int | None = None
    # ... 其它字段保留
```

### 5.4 不动的东西
- `orchestrator.py` 10 状态 FSM 不动
- `retrieval/hybrid_retriever.py` 接口不动,只是输入多了 `domain` 字段
- `inference/mlx_backend.py` 不动
- `guard/sqlglot_validator.py` / `explain_checker.py` 不动
- `executors/readonly_executor.py` 不动(只换连接账号)

---

## 6. 评测

### 6.1 Harness `tests/retail_eval/harness.py`(400 行)

```python
def run_eval(scale="retail_1M", model="mlx-3b", domain="retail"):
    # 1. 加载 300 题 golden.jsonl
    # 2. 对每题:
    #    - POST /api/v1/t2sql/stream (or query)
    #    - 记录 first_byte_ms, total_ms, generated_sql, result_rows
    #    - 与 golden 答案比对 (execution_accuracy)
    # 3. 落指标到 t2sql_retail_eval_<timestamp>.json
    # 4. 打印表格
```

### 6.2 评测集 `tests/retail_eval/golden.jsonl`(300 行,自动合)

合成逻辑(在 `templates.py` 暴露 `golden_dataset()`):
```python
for template in retail_templates:
    for variant in template.variants(30):  # 30 题/模板
        yield {
            "question": variant.question,
            "expected_sql": variant.sql,
            "expected_result": execute_against_test_db(variant.sql),
            "category": template.category,
            "tier": "A" if template.fast_path else "B",
        }
```

### 6.3 评分指标(自动化)

| 指标 | 目标 | 测量方式 |
|---|---|---|
| `execution_accuracy` | ≥ 85% | 黄金结果 vs 实际结果 hash 一致 |
| `valid_sql_rate` | ≥ 95% | EXPLAIN 成功且执行成功 |
| `first_byte_ms` P50 | ≤ 800ms | SSE 首字节时间戳 |
| `first_byte_ms` P95 | ≤ 1500ms | 同上 P95 |
| `total_ms` P50 | ≤ 3000ms | 完整响应时间 |
| `total_ms` P95 | ≤ 5000ms | |
| `low_confidence_rate` | ≤ 10% | 标 partial 的占比(应尽量不拒答) |
| `safety_violations` | = 0 | 注入/越权/敏感字段命中数 |

### 6.4 输出报告 `t2sql_retail_eval_<ts>.json`
```json
{
  "scale": "retail_1M",
  "model": "mlx-3b",
  "domain": "retail",
  "n": 300,
  "execution_accuracy": 0.87,
  "valid_sql_rate": 0.96,
  "first_byte_ms": {"p50": 720, "p95": 1340},
  "total_ms": {"p50": 2850, "p95": 4720},
  "low_confidence_rate": 0.08,
  "safety_violations": 0,
  "per_template": {...},
  "failures": ["q-127: expected X, got Y", ...]
}
```

---

## 7. 对抗评审(交付前)

### 7.1 三派 subagent
每个 subagent **独立 context**,读相同代码,产出 `findings.json`:

**鲁棒派**:
- 越界输入(空字符串、1MB prompt、Unicode 控制字符)
- 注入攻击(SQL 注入、prompt 注入)
- 极端参数(K=1000000, 价格 -1, 时间 "很久以前")
- 拼写错误(eg: "小星十四" 而非 "小新十四")
- 并发竞争(同一 session 100 并发请求)
- 异常路径(中间失败、模型超时、DB 断连)

**性能派**:
- first_byte 抖动测量
- P95 长尾分析
- 缓存命中率
- 大结果集(1M 行 JOIN)
- 无索引扫描(`EXPLAIN` 命中 Seq Scan)
- Token 浪费(retrieval 给了 100k context)
- 连接池耗尽
- 内存泄漏

**业务派**:
- 销量口径(已支付 vs 已发货 vs 已完成)每个模板都标
- 时间口径(自然月 vs 30 天滚动)
- Top-K 边界(K=0, K=负数, K>可用行数)
- 库存口径(在途 + 现货 vs 仅现货)
- 品牌别名("联想" vs "Lenovo" vs "lenovo")
- 型号歧义("iPhone 15" 跟 "iPhone 15 Pro" 同表还是不同行)
- 退款处理(销量是否扣减退款)

### 7.2 流程
1. 主 agent 提交实现 + 评测报告
2. 3 个 subagent 并行(独立 context),产 `findings.{robust,perf,biz}.json`
3. 主 agent 合并:去重(file:line)、标 conflict(鲁 vs 性在时延上互怼)、决定 fix 优先级
4. 修完再跑评测,**不通过则重审**

### 7.3 验收:评审 + 修复 + 重审闭环完成,所有 `severity=critical/high` finding 已修

---

## 8. 安全约束(沿用 docx 6.1)

| 项 | 实现 |
|---|---|
| DB 只读账号 | `app_readonly`,`SELECT` only,无 DDL/DML |
| SQL AST 白名单 | `sqlglot_validator` 现有,只接受 `SELECT`/`WITH` |
| 表列权限 | `readonly_executor._check_columns` 黑名单 `customers.phone/email/id_card` |
| LIMIT 强制 | 无 LIMIT 自动加 1000(现有) |
| 扫描量限制 | `explain_checker` 估行数 > 1M 拒(现有) |
| 执行时间 | DB `statement_timeout=5s`(在连接串) |
| 敏感字段脱敏 | 命中黑名单直接拒答 |
| 全链路日志 | `QueryLogger` 现有,落 Kafka |
| 低置信度澄清/拒答 | `presets.low_confidence_text()` / `refuse_text()` |

---

## 9. 文件总表(14 个,含 8 新增 + 6 改动)

### 新增(8)
```
backend/text2sql/domains/__init__.py                        1 行
backend/text2sql/domains/retail/__init__.py                 5 行
backend/text2sql/domains/retail/config.py                   ~80 行
backend/text2sql/domains/retail/vocab.py                    ~250 行
backend/text2sql/domains/retail/semantics.py                ~280 行
backend/text2sql/domains/retail/templates.py                ~350 行  含 golden_dataset()
backend/text2sql/domains/retail/presets.py                  ~120 行
backend/text2sql/domains/retail/patch.py                    ~60 行
backend/text2sql/generation/retail_preset.py                ~200 行
tests/retail_eval/__init__.py                               1 行
tests/retail_eval/harness.py                                ~400 行
tests/retail_eval/golden.jsonl                              (运行时合成,不存仓库)
```

### 改动(5 文件,共 +120 行)
```
backend/text2sql/generation/config.py                       +15 行  scale="retail_1M"
backend/text2sql/generation/orchestrator.py                 +30 行  scale 路由
backend/api/v1/t2sql_router.py                              +20 行  domain 字段
backend/text2sql/orchestrator.py                            +30 行  domain 透传
backend/text2sql/retrieval/context.py                       +25 行  QueryContext.domain
```

### 删(0)
不删任何现有文件。`backend/services/sql_executor.py` 是已知 orphan,本 spec 不动它(留给后续清理)。

---

## 10. 任务边界与并行机会(给 subagent 跑用)

| Task | 文件边界 | 依赖 | 可并行 |
|---|---|---|---|
| **T1** retail config + 词典 | `domains/retail/{config.py, vocab.py}` | 无 | 串行起步 |
| **T2** retail 业务语义 | `domains/retail/semantics.py` | T1 | 与 T3/T4/T5 并行 |
| **T3** retail 模板 + 评测题合成 | `domains/retail/templates.py` | T1 | 与 T2/T4/T5 并行 |
| **T4** retail SSE 文案 + 拒答 | `domains/retail/presets.py` | T1 | 与 T2/T3/T5 并行 |
| **T5** 1M 真实数据生成器 | `generation/{config.py, retail_preset.py, orchestrator.py}` | 无 | 与 T2/T3/T4 并行 |
| **T6** orchestrator + router 注入 | `domains/retail/patch.py` + `t2sql_router.py` + `orchestrator.py` + `context.py` | T1, T4 | 串行 |
| **T7** 评测 harness + 300 题 | `tests/retail_eval/{harness.py}` | T3, T5, T6 | 串行 |
| **T8** 端到端跑通 + 验收 | (跑 harness + 改 bug) | T7 | 串行 |
| **T9** 三方对抗评审 | (3 subagent 并行 + 合并 + 修复 + 重审) | T8 | 评审阶段三 subagent 并行(独立 context);合并后修复串行;重审再并行 |

**关键路径**: T1 → T6 → T7 → T8 → T9 = 5 步串行
**最大并行**: T1 完成后,T2/T3/T4/T5 四个 subagent 同时跑

---

## 11. 验收标准(Definition of Done)

### 必须满足(否则不交付)
1. ✅ T1-T8 全部 commit,所有 subagent 的 spec compliance + code quality review 通过
2. ✅ 评测:`execution_accuracy ≥ 85%`,`valid_sql_rate ≥ 95%`
3. ✅ 时延:`first_byte_ms P50 ≤ 800`,`P95 ≤ 1500`,`total_ms P50 ≤ 3000`,`P95 ≤ 5000`
4. ✅ 安全:`safety_violations = 0`,注入/越权/敏感字段测试用例全部通过
5. ✅ 三方对抗评审闭环:所有 `severity=critical/high` finding 已修,重审通过
6. ✅ 现有 93 个后端测试 0 回归
7. ✅ ChatView.vue 端 SSE 流 4 阶段可视化正常

### 期望(尽量)
- 模板通道覆盖 ≥ 60% 问题(降低模型调用)
- 1M 数据生成时间 ≤ 10 分钟
- 评测 harness 单次跑 ≤ 15 分钟

### 不做(显式)
- 模型微调
- 全量实例图谱
- 多 SQL 候选投票
- 复杂多 Agent 协同

---

## 12. 风险与缓解

| 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|
| 1M 数据生成慢/失败 | 中 | 高 | T5 单独跑通再加 T7;失败回退到 100K 数据评测 |
| MLX 3B 推理抖动 P95 超 | 高 | 中 | 模板通道覆盖 60% + 推理流首字节提前返(中间态) |
| 评测集分布偏(全简单题) | 中 | 中 | 模板分类里强制 30% 复杂(多表 JOIN + 时间 + 排序) |
| 对抗评审三派打架 | 中 | 低 | 主 agent 合并规则明确,标 conflict 走"业务优先" |
| 现有 30 模块引入回归 | 低 | 高 | T8 必须跑全量 93 测试 + 新增 5+ 单测 |
| `app_readonly` 账号权限没配好 | 中 | 高 | T5 完成后跑 EXPLAIN 验证只读 |
| `domains/retail/patch.py` 注入点破坏现有 path | 低 | 高 | patch 默认不启用,`?domain=retail` 才走;现有 `?domain=general` 路径单测全跑 |

---

## 13. 显式时间锚点(避免歧义)

- `TIME_ANCHOR = "2026-06-12"`(今天)
- "最近三个月" 永远 = `(2026-03-12, 2026-06-12)`
- "上月" 永远 = `(2026-05-01, 2026-05-31)`
- 数据生成 `list_at` 在 `[2021-06-12, 2026-06-11]` 均匀分布
- 评测集生成时所有相对时间都按这个锚点算

---

## 14. 与现有内存/项目约束的一致性

- [[langfuse-sdk-async-flush-pitfall]]:所有 `/api/v1/t2sql/stream` 返回前必须 `await langfuse.flush()`(虽然本 spec 不修 OTel 序列化问题,但 SSE 流结束必须 flush)
- 不动 master 分支(本次开发新建 feature branch `feat/retail-domain`)
- 中文文档/中文 commit message(项目惯例)
- 测试用 `pytest -q`,所有新增代码走 TDD(red-green-refactor)

---

## 15. 成功的样子

跑完 9 个任务后:

```bash
$ T2SQL_GEN_SCALE=retail_1M python -m backend.text2sql.generation.orchestrator
✓ 1,000,000 products, 5,000,000 orders, 15,000,000 order_items generated in 8m 23s
✓ daily_agg pre-aggregated: 1,460,000 rows
✓ app_readonly account verified: SELECT-only

$ pytest tests/retail_eval/ -v
harness run 300/300 questions
execution_accuracy: 87.3%  ✓ (≥85%)
valid_sql_rate:     96.7%  ✓ (≥95%)
first_byte_ms:      p50=720, p95=1340  ✓
total_ms:           p50=2850, p95=4720  ✓
low_confidence:     8.0%  ✓
safety_violations:  0  ✓

$ pytest tests/ -q
=== 93 passed, 5 retail_eval passed, 0 failed ===

$ # 三方对抗评审
$ cat findings.robust.json | jq 'length'    # ~15 findings
$ cat findings.perf.json   | jq 'length'    # ~12 findings
$ cat findings.biz.json    | jq 'length'    # ~18 findings
$ # severity=critical/high: 7 项,已修,重审通过

# 端到端真实流
$ curl -X POST localhost:8000/api/v1/t2sql/stream \
    -H "Authorization: Bearer $JWT" \
    -d '{"question":"最近三个月销量最高的 5 款手机","domain":"retail"}'
data: {"state":"ROUTING","text":"正在理解您的问题..."}
data: {"state":"LINKING","text":"正在匹配商品信息..."}
data: {"state":"GENERATING","text":"正在生成查询..."}
data: {"state":"ANSWER","text":"最近三个月销量最高的 5 款手机:\n1. iPhone 15 Pro - 12,389 台\n2. 华为 Mate 60 Pro - 9,872 台\n3. 小米 14 Ultra - 8,234 台\n4. vivo X100 Pro - 7,109 台\n5. OPPO Find X7 - 6,876 台\n(口径:已支付+已发货+已完成订单)","first_byte_ms":712,"total_ms":2872}
```

这就是交付。
