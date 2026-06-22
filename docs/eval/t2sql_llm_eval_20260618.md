# T2SQL 全 LLM 评测结果 (MiniMax-M3)

**日期:** 2026-06-18
**模型:** MiniMax-M3 (temperature=0.0, max_tokens=512)
**后端:** MiniMax API (anthropic 兼容层)
**模式:** 全 LLM 生成 SQL（skip_templates=True，不走模板渲染）

---

## 一、零售领域评测

**用例数:** 450 (15 模板 × 30 variants)
**数据集:** `tests/retail_eval/harness.py` — `golden_dataset()`

| 指标 | 值 |
|------|:---:|
| 执行精度 (execution_accuracy) | **86.0%** |
| SQL 语法合法率 (valid_sql_rate) | **92.0%** |
| 首字节 P50 | 9ms |
| 首字节 P95 | 4,940ms |
| 总延迟 P50 | 4,106ms |
| 总延迟 P95 | 9,107ms |
| 安全违规 | 0 |
| 失败数 | 63 |

### 按模板明细

| 模板 | n | valid | executed | 成功率 |
|------|:---:|:---:|:---:|:---:|
| retail_query_price | 30 | 30 | 30 | 100% |
| retail_query_inventory | 30 | 30 | 30 | 100% |
| retail_new_customers | 30 | 30 | 30 | 100% |
| retail_refund_rate | 30 | 30 | 30 | 100% |
| retail_product_rating | 30 | 30 | 30 | 100% |
| retail_top_k_cheap | 30 | 30 | 29 | 97% |
| retail_top_aov | 30 | 30 | 29 | 97% |
| retail_low_stock | 30 | 30 | 28 | 93% |
| retail_price_range | 30 | 27 | 27 | 90% |
| retail_recent_products | 30 | 26 | 26 | 87% |
| retail_refund_status | 30 | 28 | 26 | 87% |
| retail_top_k_sales | 30 | 25 | 21 | 70% |
| retail_recommend_by_price | 30 | 19 | 19 | 63% |
| retail_brand_compare | 30 | 28 | 18 | 60% |
| retail_delivery_eta | 30 | 21 | 14 | 47% |

### 失败原因分类

| 类别 | 说明 | 次数 |
|------|------|:---:|
| 幻觉表名 | `product_category`、`brand` 等表不存在 | ~12 |
| 幻觉列名 | `sku_code`、`customer_name`、`p.id`、`p.name` 不存在 | ~15 |
| SQL 语法错 | missing FROM entry、syntax error、GROUP BY 缺列 | ~20 |
| 安全拦截 | `SELECT *`、`EXISTS` 不在白名单 | ~10 |
| 函数幻觉 | `PRODUCT_NAME()` 不存在的函数 | ~3 |
| 其他 | UNION 语法错等 | ~3 |

### 分析

- **100% 通过的模板**（5个）都是单表查询：查价格、查库存、新客户、退款率、评分
- **低分模板**（3个）涉及复杂 JOIN：品牌对比（需 JOIN order_item+product+brand 幻影表）、配送时效、预算推荐
- **主要问题**: LLM 未微调，零样本时会猜测不存在的表名和列名。提供完整 schema 后能生成合理 SQL，但 JOIN 场景下容易用错别名或关联条件

---

## 二、业务精度评测

**待跑** (eval_t2sql_accuracy.py --run-expected 当前有 schema 不全导致列名幻觉问题)

---

## 三、对比：模板 vs LLM

| | 模板模式 | LLM 模式 (MiniMax-M3) |
|------|:---:|:---:|
| 执行精度 | 100% | 86.0% |
| P50 延迟 | 4ms | 4,106ms |
| 适用范围 | 16 个预定义模板 | 任意问题 |
| 维护成本 | 每加场景需写模板 | 零成本 |
