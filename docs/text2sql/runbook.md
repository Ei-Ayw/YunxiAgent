# Text-to-SQL Mac 本地跑通指南

> P12 验收配套文档 — 在 32GB Apple Silicon Mac 上从零跑通 Text-to-SQL 系统。

## 1. 概览

本指南面向**本机开发者**,目标是在一台 32GB 统一内存的 MacBook Pro / Air 上,
**半小时到一小时**内跑通 Text-to-SQL 系统的全链路:数据生成 → Graph 构建 →
MLX 模型推理 → 业务 API → 前端 Tab。涵盖 DEV 档(10 万商品/30 万订单/120 万明细)
的真实数据 + Mock 模式两条路径。

## 2. 前置条件

| 资源 | 要求 | 备注 |
|------|------|------|
| **OS** | macOS 14+ (Sonoma) | Apple Silicon 优先(MLX 加速) |
| **CPU** | Apple M1 / M2 / M3 / M4 | Intel 也行,但 MLX 走 CPU fallback |
| **内存** | 32GB 统一内存 | 16GB 可跑 TINY 档 |
| **磁盘** | 1TB SSD(可用 50GB+) | 数据 + 模型 + Graph snapshot |
| **Python** | 3.9+ | 推荐 3.11(MLX 兼容) |
| **PostgreSQL** | 13+ | 带 `pg_trgm` / `btree_gin` 扩展 |
| **pgvector** | 0.5+ | 可选,无也能跑(走 trigram 降级) |
| **Redis** | 7+ | 可选,本期 P10 暂未强依赖 |
| **Node.js** | 18+ | 前端 |
| **Docker** | 24+ | 推荐用 docker 起 PG/Redis |

## 3. PG 初始化

### 3.1 用 Docker 起 PG(推荐)

```bash
docker run -d --name t2sql-pg \
    -e POSTGRES_USER=postgres \
    -e POSTGRES_PASSWORD=postgres \
    -e POSTGRES_DB=postgres \
    -p 5432:5432 \
    -v t2sql-pg-data:/var/lib/postgresql/data \
    postgres:15

# 装扩展(进容器)
docker exec -it t2sql-pg psql -U postgres -d postgres -c "CREATE EXTENSION IF NOT EXISTS pg_trgm;"
docker exec -it t2sql-pg psql -U postgres -d postgres -c "CREATE EXTENSION IF NOT EXISTS btree_gin;"
docker exec -it t2sql-pg psql -U postgres -d postgres -c "CREATE EXTENSION IF NOT EXISTS vector;"  # 可选
```

### 3.2 用 Homebrew 起 PG(替代)

```bash
brew install postgresql@15
brew services start postgresql@15
psql postgres -c "CREATE USER t2sql WITH PASSWORD 't2sql' SUPERUSER;"
createdb -O t2sql t2sql
psql -U t2sql -d t2sql -c "CREATE EXTENSION pg_trgm;"
psql -U t2sql -d t2sql -c "CREATE EXTENSION btree_gin;"
```

### 3.3 配 `.env`

复制 `.env.example` 到 `.env`,改 DB 连接:

```ini
POSTGRES_HOST=127.0.0.1
POSTGRES_PORT=5432
POSTGRES_USER=postgres
POSTGRES_PASSWORD=postgres
POSTGRES_DB=postgres
T2SQL_BACKEND=mock  # mlx / mock;首次跑通建议 mock
T2SQL_MODEL_PATH=data/models/xiyansql-3b-4bit
KAFKA_BOOTSTRAP_SERVERS=  # 留空=走 mock
REDIS_URL=redis://localhost:6379/0
```

## 4. 模型下载

`XiYanSQL-QwenCoder-3B-2504` 4-bit MLX 量化版,落 `data/models/xiyansql-3b-4bit/`(约 2GB):

```bash
# 一键下载
bash scripts/download_model.sh

# 国内镜像
HF_ENDPOINT=https://hf-mirror.com bash scripts/download_model.sh

# 手动下载(从 mlx-community)
huggingface-cli download mlx-community/XiYanSQL-QwenCoder-3B-2504-4bit \
    --local-dir data/models/xiyansql-3b-4bit
```

> 注:首次跑通可跳过(把 `.env` 里 `T2SQL_BACKEND=mock`),MOCK 通道覆盖 30-50% 流量,够冒烟。

## 5. 数据生成

```bash
# TINY 档(1 万商品/3 万订单/12 万明细,5-10 分钟)
python scripts/run_generation.py --tier TINY

# DEV 档(10 万商品/30 万订单/120 万明细,30-45 分钟)— 推荐
python scripts/run_generation.py --tier DEV

# FULL 档(100 万商品/300 万订单/1200 万明细,4-8 小时)
python scripts/run_generation.py --tier FULL

# 增量(不清表)
python scripts/run_generation.py --tier DEV --no-clear

# 引入 Amazon 公开数据
python scripts/run_generation.py --tier DEV --with-amazon
```

> 数据落 PG 的 `product` / `orders` / `order_item` / `inventory` / `product_sales_daily` 等 14 张业务表。

## 6. Graph 构建

```bash
# DEV 档 + 业务指标 + 别名
python scripts/build_graph.py --tier DEV --with-metrics --with-aliases

# 强制重建(忽略缓存)
python scripts/build_graph.py --tier DEV --with-metrics --with-aliases --no-cache
```

> 产物: `data/graph_snapshots/v1.json` (~50MB,DEV 档)+ `graph_memory` 单例(进程内)。

## 7. 启动服务

```bash
# 后端
python -m backend.main

# 健康检查
curl http://localhost:8000/api/v1/t2sql/health
# {"status":"ok","backend":"mock","orchestrator_ready":true}
```

服务起在 8000 端口,鉴权用 Bearer Token(走 `get_current_user`)。
DEV 档可临时关鉴权:把 `backend/api/dependencies.py` 里的 `get_current_user` 改为 mock。

## 8. 前端启动

```bash
cd frontend
npm install
npm run dev  # http://localhost:5173

# 切到 Text-to-SQL Tab,输入问题:
#   "iPhone 15 还有多少库存"
#   "客单价"
#   "30 天销量"
```

## 9. 冒烟测试

```bash
# 同步查询(需要 token)
curl -X POST http://localhost:8000/api/v1/t2sql/query \
    -H "Authorization: Bearer $TOKEN" \
    -H "Content-Type: application/json" \
    -d '{"question":"iPhone 15 还有多少库存"}'

# SSE 流式
curl -X POST http://localhost:8000/api/v1/t2sql/stream \
    -H "Authorization: Bearer $TOKEN" \
    -H "Content-Type: application/json" \
    -d '{"question":"热销商品"}'

# 健康
curl http://localhost:8000/api/v1/t2sql/health

# Prometheus
curl http://localhost:8000/api/v1/t2sql/metrics
```

## 10. E2E 跑通

```bash
# 端到端集成测试(13 个 test,全 mock)
pytest tests/e2e/test_t2sql_e2e.py -v
pytest tests/e2e/test_t2sql_acceptance.py -v

# 全量 text2sql 烟囱测
pytest tests/text2sql/ -v
```

## 11. 三档对比表

| 档位 | 商品 | 订单 | 明细 | 磁盘 | 内存 | 生成耗时 | Graph 耗时 | 适用 |
|------|------|------|------|------|------|----------|-----------|------|
| **TINY** | 1 万 | 3 万 | 12 万 | ~500MB | ~2GB | 5-10 分钟 | <1 分钟 | 冒烟 / CI |
| **DEV** | 10 万 | 30 万 | 120 万 | ~5GB | ~8GB | 30-45 分钟 | 5-10 分钟 | 验收 / 演示 |
| **FULL** | 100 万 | 300 万 | 1200 万 | ~50GB | ~32GB | 4-8 小时 | 30-60 分钟 | 生产 / 压测 |

## 12. 故障排查

### 12.1 PG 没启

```
asyncpg.exceptions.CannotConnectNowError
```

**解法**:`brew services start postgresql@15` 或 `docker start t2sql-pg`。

### 12.2 端口 8000 占用

```
ERROR: [Errno 48] Address already in use
```

**解法**:`lsof -i :8000 | grep LISTEN` 找进程,kill 之;或改 `.env` 的 `PORT`。

### 12.3 模型没下载

```
WARNING: T2SQL_MODEL_PATH 无效或不存在
```

**解法**:跑 `bash scripts/download_model.sh`,或把 `T2SQL_BACKEND=mock` 跑 mock 通道。

### 12.4 PG 扩展没装

```
UndefinedColumnError: extension "pg_trgm" is not available
```

**解法**:`docker exec t2sql-pg psql -U postgres -c "CREATE EXTENSION pg_trgm;"`

### 12.5 MLX 加载失败

```
mlx_lm.NotImplementedError: ...
```

**解法**:
1. 确认 Apple Silicon(M1+);Intel Mac 不支持 MLX。
2. `pip install --upgrade mlx-lm`。
3. 实在不行:`T2SQL_BACKEND=mock`。

### 12.6 SSE 断流

**解法**:检查 nginx 反代是否设了 `proxy_buffering off; proxy_read_timeout 300s;`。

### 12.7 模板命中率低

```
template hit: < 30%
```

**解法**:
1. 跑 `python scripts/build_graph.py --tier DEV --with-metrics --with-aliases` 确保 Graph 完整。
2. 跑 `python scripts/generate_eval_set.py --tier DEV` + `eval_t2sql_accuracy.py` 看分布。
3. 增模板:`backend/text2sql/intent/templates.py` 加新 `TemplateSignature`。

### 12.8 EXPLAIN 拒绝

```
state=SQL_REJECTED, error_type=seq_scan_too_large
```

**解法**:SQL 命中大表全表扫描 + 行数 > 10w。检查 Graph 推荐的索引是否齐全,或 LIMIT 调小。

### 12.9 SET TRANSACTION READ ONLY 失败

```
ReadOnlyExecutor: SET TRANSACTION READ_ONLY 失败
```

**解法**:PG 用户需要 `SET` 权限;或临时用超级用户。

### 12.10 query_log 落库失败

```
QueryLogger: INSERT INTO query_log 失败
```

**解法**:检查 `query_log` 表是否存在(P6 DDL);或手动 `python -m backend.text2sql.schemas.runner`。

### 12.11 脚本某步报 ModuleNotFoundError

```
ModuleNotFoundError: No module named 'mimesis'
```

**解法**:`pip install mimesis polars pyarrow networkx sqlglot mlx-lm`。

### 12.12 一键跑通(全流程)

```bash
# 只检查前置(不真跑)
bash scripts/dev_e2e_mac.sh --check
# 期望输出: "all prerequisites ok"

# 真跑全链路(30-60 分钟,适合手动触发)
bash scripts/dev_e2e_mac.sh
```
