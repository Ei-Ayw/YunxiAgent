# P7 百万级虚拟数据生成器

按 `nosql方案.md` §16-§27 实施。三档规模 + Amazon Reviews 2023 子集下载清洗。

## 三档规模

| 档位 | 商品 | 订单 | 明细 | 库存 | 别名 | 退款 | 聚合天数 | 预期耗时(32GB Mac) |
|------|-----:|-----:|-----:|-----:|-----:|-----:|-------:|-----------------:|
| TINY (单元测试) | 1万 | 2万 | 8万 | 1万 | 2万 | 500 | 90 | < 1 分钟 |
| **DEV (日常开发)** | **10万** | **30万** | **120万** | **30万** | **30万** | **1万** | **365** | **30-60 分钟** |
| STAGING (演示) | 30万 | 100万 | 400万 | 100万 | 100万 | 5万 | 540 | 2-4 小时 |
| FULL (全量验收) | 100万 | 300万 | 1200万 | 350万 | 300万 | 20万 | 730 | 4-8 小时 |

**Mac 本地建议**:开发阶段固定在 **DEV 档**,按需切到 FULL 做一次性验收。

## 运行

```bash
# 1) DEV 档(日常默认)
python scripts/run_generation.py --tier DEV

# 2) TINY 烟囱测试(快速验证)
python scripts/run_generation.py --tier TINY

# 3) FULL 全量(切档生成 + 验收)
python scripts/run_generation.py --tier FULL

# 4) 跳表清理(在已有数据上追加,慎用)
python scripts/run_generation.py --tier DEV --no-clear

# 5) 跳过校验(节省时间)
python scripts/run_generation.py --tier DEV --skip-validate

# 6) 只跑校验
python -m backend.text2sql.generation.validator
```

## Amazon 公开数据

```bash
# 下载(每类 6 万条,合计 60 万)
python scripts/download_amazon_subset.py --per-category 60000

# 标准化
python scripts/amazon/standardize.py
```

降级:`huggingface_hub` 不可用 / 网络失败 → 直接用 `--no-amazon` 跳过。

## 模块结构

```
backend/text2sql/generation/
├── __init__.py
├── config.py             # 档位规格 + 全局比例参数
├── rng.py                # 可复现随机源 + Zipf / weighted
├── products.py           # 商品生成器(品牌 Zipf + 6 类变体 + 手机特征 + EAV)
├── customers.py          # 客户生成器(5 层 + 隐私)
├── affinity.py           # 购物篮关联矩阵(30+ 规则)
├── orders.py             # 订单 + 明细(状态机 + 时间线 + 金额一致性)
├── inventory.py          # 库存 + 库存流水
├── refunds.py            # 退款(按分类基础退款率 + 质量/物流/价格系数)
├── aliases.py            # 商品别名(OFFICIAL/NORMALIZED/RULE/TYPO/MANUAL)
├── daily_agg.py          # 日销量聚合表
├── orchestrator.py       # 串联 + 写入 PG + 进度
└── validator.py          # 一致性校验(12 项)

scripts/
├── download_amazon_subset.py
├── run_generation.py
└── amazon/standardize.py

tests/text2sql/
└── test_generation_smoke.py
```

## 关键设计

### 可中断
所有生成器都是 `Iterator[Dict]`,可以提前 break,只生成前 N 条。`start_id` 参数为未来续跑留余地。

### 内存友好
- 商品 + 客户一次性入 PG,内部用 list 暂存(供订单阶段用)
- 订单生成时**用 ProductsView numpy 数组**做 O(1) 采样,不重新读 PG
- 退款 / 别名 / 聚合按需消费已缓存的订单

### 性能
- numpy 随机向量(每个生成器自己持有一个 `Generator`)
- 单条 `db.execute_write` 入 PG(简单可靠,优化版可换 COPY)
- 1000 条烟囱测试 < 30s,DEV 档 30-60 分钟,FULL 档 4-8 小时

### 可复现
- 固定 `SEED=42`,每个生成器 stream_id 不同(派生独立子流)
- 同 seed + 同 tier + 同 with_amazon 状态 → 完全相同数据

### 隐私
- 邮箱用 `@yunxi-mock.cn` 保留域名
- 手机 1380 段不可真实拨通
- 地址到省市 + "某区某路 X 号"
- 不生成身份证 / 银行卡

## 校验项(12 项)

| 校验 | 说明 |
|------|------|
| `table_counts` | 各表行数 sanity |
| `money_invariant` | `cost ≤ sale ≤ list` |
| `inventory_non_negative` | `available ≥ 0, locked ≥ 0` |
| `order_timeline` | `created ≤ paid ≤ shipped ≤ completed` |
| `refund_le_paid` | `refund_amount ≤ order_item.actual_amount` |
| `refund_after_paid` | `refund_applied_at ≥ paid_at` |
| `phone_feature_range` | RAM/存储/电池/充电/刷新率 合理 |
| `launch_before_order` | `launch_date ≤ order.created_at` |
| `orphan_orders` | order.customer_id 存在于 customer |
| `orphan_items` | order_item.product_id 存在于 product |
| `daily_agg_non_negative` | 聚合表无负数 |
| `fk_brand_category` | 品牌/分类主外键(本期宽松) |

## 数据血缘

- `data_source_registry` 记录 Amazon 来源
- 标准化记录保留 `source_id` / `source_record_key` / `transform_version`
- 内部商品**不复用** Amazon 主键(asin),只借用标题/品牌/分类字典
- 不保留可反向关联真实用户的标识

## TODO(P9 注入)

SQL 模板 15-30 条(高频标准查询:查价格/查库存/查单属性/Top-K/销量等)
将在 P9 阶段注入 `sql_template` 表,本期不注入,留 `orchestrator.py` 末尾 TODO 注释。

## 风险

- 32GB Mac 跑 DEV 档预计 30-60 分钟;FULL 档 4-8 小时
- Amazon 真实数据集可能因网络原因无法下载,降级路径:跳过 Amazon,全部用规则生成
- 全量档建议 `fsync=off` + `synchronous_commit=off` 加速(导入完成后必须恢复)
- 中途不要 kill -9(可能留下半截数据),用 Ctrl-C 优雅退出
