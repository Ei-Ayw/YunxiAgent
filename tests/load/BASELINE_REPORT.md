# 压测基线报告（Stage A-14）

> 本文档记录单机裸机压测结果，作为 Stage A 出场基线与 Stage B/C 回归对照。

## 环境

| 项 | 值 |
|----|---|
| 硬件 | 本机（Windows 11 + Docker Desktop） |
| Python | 3.13.0 |
| 后端 | uvicorn（单 worker），`backend.main:app` |
| 依赖 | PG 16 / Redis 7.2 / ES 8.17（容器）|
| 限流 | 关（`RATE_LIMIT_ENABLED=false`，基线测纯吞吐）|
| 幂等 | 关（`IDEMPOTENCY_ENABLED=false`）|
| LLM | 未纳入本轮压测（避免 LLM 延迟主导）|
| 压测 | Locust 2.43.4，20 用户，5 spawn/s，30s |

## 结果对比（修复前 vs 修复后）

### Round 1 · 初始基线（暴露漏洞）

| 端点 | 请求数 | 失败率 | P50 | P95 | P99 | QPS |
|------|-------:|-------:|----:|----:|----:|----:|
| `POST /chat/session`    |  20 | **100%** | — | — | — | — |
| `GET /chat/sessions`    | 249 | **100%** | — | — | — | — |
| `GET /health`           |  89 | **98.88%** | — | — | — | — |
| **Aggregated**          | 447 | **96.64%** | — | — | — | 14.61 |

**暴露的 Bug**：FK 违例 / Pydantic 不匹配 / 熔断器全局 counter block /health / 熔断阈值太低

### Round 2 · 修 FK+Schema+熔断后

| 端点 | 请求数 | 失败率 | P50 | P95 | P99 | QPS |
|------|-------:|-------:|----:|----:|----:|----:|
| `GET /` (health)              |  90 | 0.00% |  2ms |  7ms | 15ms | 3.08 |
| `GET /chat/sessions`          | 263 | 0.00% |  7ms | 17ms | 30ms | 8.89 |
| `GET /chat/messages`          | 176 | 0.00% |  8ms | 19ms | 50ms | 5.95 |
| `POST /chat/session`          |  20 | 0.00% | **2100ms** | **2300ms** | **2300ms** | 0.68 |
| **Aggregated**                | 550 | **0.00%** | 7ms | 27ms | 2100ms | **18.55** |

### Round 3 · asyncpg `?ssl=disable` + pool 20/10 + `pool_pre_ping=False`

| 端点 | 请求数 | 失败率 | P50 | P95 | P99 | QPS |
|------|-------:|-------:|----:|----:|----:|----:|
| `GET /`                       |  85 | 0.00% |  2ms |  5ms | 18ms | 2.88 |
| `GET /chat/sessions`          | 278 | 0.00% |  5ms |  9ms | 19ms | 9.42 |
| `GET /chat/messages`          | 167 | 0.00% |  6ms | 23ms | 51ms | 5.66 |
| `POST /chat/session`          |  20 | 0.00% | **2100ms** | **2300ms** | **2300ms** | 0.68 |
| **Aggregated**                | 550 | **0.00%** | 5ms | 25ms | 2100ms | **18.63** |

**读接口 P50/P95 继续下降**，但 POST 仍 2100ms — 说明瓶颈**不在 PG 连接**。

### Round 4 · 纯读路径压测 [设计 · 待执行]

> 目的：把 LLM 和 `POST /chat/session` 这类重写路径从压测中剔除，看"**读接口 + 无 LLM**"的单机天花板——等价于"B 阶段 `Redis 热存 + PG` 裸能力"。

- **压测对象**：`GET /chat/sessions`、`GET /chat/messages`、`GET /health` 三端点，Locust 任务权重各 1/3
- **参数**：50 并发、5 spawn/s、60s，LLM 不参与
- **期望**：
  - 单实例 Aggregated QPS **≥ 500**
  - 三个读接口 P99 **< 50ms**（Redis 命中 < 5ms，PG 冷回源 < 30ms）
  - 失败率 0%
- **命令**：

  ```bash
  python -m locust -f tests/load/locustfile.py \
      --headless -u 50 -r 5 -t 60s \
      --csv tests/load/round4_readonly \
      --host http://localhost:8000
  ```

- **解读锚点**：
  - 若实测 < 100 QPS，说明 middleware 链路开销在读路径也成主瓶颈 → 佐证 Round 2 "框架层吃 2000ms" 的结论，必须改纯 ASGI middleware
  - 若 ≥ 500 QPS，说明只要把写路径的 2000ms 挤掉，单机"纯业务态"离 1000 QPS 不远

### Round 5 · mock-LLM 写路径压测 [设计 · 待执行]

> 目的：把"LLM 延迟"从写路径里固定为 **mock 200ms**，看在"业务 + Redis + PG + 归档" **全链路**下，写接口真正的单机上限是多少。

- **压测对象**：`POST /chat/stream`（流式），mock LLM 恒定 200ms 首 Token + 10 个 token / 秒稳定输出
- **参数**：20 并发、5 spawn/s、60s，`LLM_MOCK=true` 或走 local mock 适配器
- **期望**：
  - 写接口 QPS **≥ 100**（相比 Round 2 的 0.68 QPS，说明"2100ms 的 2000ms 是框架 + 100ms 是业务 + 0ms 是 LLM"）
  - 首 Token P95 **< 500ms**（200ms mock + 200ms 中间件 + 100ms 业务）
  - 失败率 **< 1%**
- **执行前置**：
  - 在 `ZhipuLLMProvider` 或上层加 `LLM_MOCK` 分支，命中时直接 `yield` 固定 chunk 序列
  - 保留 Redis / PG / 归档调用链，mock 只替换 LLM 一段
- **解读锚点**：
  - 若 < 20 QPS → 说明主要损耗在中间件而非 LLM，等价于 Round 2 的结论在 mock 场景也成立
  - 若 ≥ 100 QPS → 真实 LLM 场景下把首 Token P95 乘回 2000ms，再看端到端

---

## 单机 → 5000 QPS 的外推论据

> 这一节回答的是：**阶段 C 目标 5000 QPS，我当前 18.5 QPS，怎么讲完从 "这里" 到 "那里" 的路径不至于被面试官一戳即破。**
>
> 核心原则是 — **诚实标注实测 vs 推算，不把推算当实测讲**。

### 公式：单机 QPS × 副本数 × 线性度 = 集群 QPS

```
集群总 QPS  =  单 Pod 实测 QPS  ×  副本数 N  ×  线性度 α

α 经验值:
  0.85 ~ 0.95  (无状态 HTTP 服务 + 共享 cache，scale-out 线性)
  0.70 ~ 0.80  (有 Redis / PG 串扰时的 Amdahl 近似)
  < 0.5        (下游依赖已经瓶颈，加副本基本无用)
```

- 若 Round 5 实测写路径单 Pod **100 QPS**、K8s 部署 **10 副本**、α 取 0.8：
  `100 × 10 × 0.8 = 800 QPS`
- 若把中间件改纯 ASGI 后单 Pod 到 **300 QPS**、30 副本：
  `300 × 30 × 0.8 = 7200 QPS`

**结论**：5000 QPS 不是"某一组数字的算术解"，而是由 **单 Pod 能力 × 集群规模 × 下游能吃得下**三者联立出来的。下面三项是真正的天花板。

### 天花板 A · 智谱 GLM-4.7 QPM 限流（**最硬**）

- 智谱官方文档：企业版按 QPM 分档，默认个人开发者约 **1000 QPM ≈ 16 QPS**
- 真实对话 token 成本：单次推理 2-8s 不等，QPM 的口径是"请求入队"而非 "并发数"
- **含 LLM 的 5000 QPS 不是技术问题，是商务问题**：
  - 需要企业版合同 + 多 key 轮询 + 本地缓存（高频 FAQ 命中率 ≥ 30%）
  - 或做 **"LLM 分流"**：确定性问答走缓存 / 本地小模型，非确定性才回源智谱
- 验收口径建议：
  > "5000 QPS 指**非 LLM 路径**（会话 CRUD、历史检索、工具元数据）的整体吞吐；含 LLM 部分按 QPM 额度设背压，用 LLM 缓存拉高有效容量。"

### 天花板 B · PostgreSQL 连接池 + WAL fsync IOPS

- 单 Pod 默认 `pool_size=20`，10 副本即 **200 连接**，PG 默认 `max_connections=100` 会爆
- 方案：PGBouncer transaction pooling，把 200 逻辑连接复用到 20 物理连接
- WAL 天花板：单主库 `wal_sync_method=fdatasync` + NVMe 约 **3000-5000 写 IOPS**，对应 ~2000-3000 写 QPS
- **所以"写 5000 QPS" 必然走读写分离 + 分库分片**，PGBouncer + WAL fsync 调优 + 应用层读写路由是必备项，实测值需在真集群跑起来后给出

### 天花板 C · Elasticsearch 写入吞吐

- 归档链路每次对话 → 1 次 summary embedding + 1 次 `index` → ES 写 IOPS
- 单节点 ES 写入参考值：`indices.memory.index_buffer_size = 10%` + `refresh_interval = 30s`，约 **3000-5000 docs/s**
- 归档 topic 消费是异步，可通过调 `refresh_interval` / batch bulk 降低写放大
- 阶段 C-5 三节点集群后写 QPS ×3，基本能覆盖 5000 QPS 的归档需求

### 口径统一

| 指标 | 当前实测 | 纯业务预期（纯 ASGI 后单 Pod） | 10 副本集群预期（含外推） | 5000 QPS 需额外满足的条件 |
|------|---------|------------------------------|-------------------------|------------------------|
| 写 QPS（含 LLM） | 0.68 | 5-8 | 40-60 | 智谱企业版 + 缓存命中 ≥ 30% |
| 写 QPS（mock LLM） | — | 100 (期望 Round 5) | 800 (α=0.8, 10副本) | PGBouncer + 读写分离 |
| 读 QPS | 19 | 500 (期望 Round 4) | 4000 (α=0.8, 10副本) | Redis 集群 + PG replica |
| 总体吞吐 | 18.5 | — | — | 真 K8s 集群 + 压测复测 |

### 面试口径建议

> "单机我实测 18.5 QPS，定位到主要瓶颈在中间件层。下一步改纯 ASGI middleware 预期到 60-90。写路径和读路径的单独上限我用 Round 4 / Round 5 拆开设计，纯读预期 500，mock LLM 写预期 100。**集群 5000 QPS 不是线性扩 N 倍的结果，要过三道天花板**：智谱 QPM 限流得靠企业版 + 缓存、PG 主库得靠 PGBouncer + 读写分离、ES 写入得靠集群化。**K8s 清单我给了 13 个 YAML 骨架但没在真集群 apply 过，所以 5000 QPS 这个数字我当前只能说是 "设计推算" 而不是 "实测"**——这部分我写在 BASELINE_REPORT 里，没藏着。"



## 深挖：真根因是什么？

### 业务 timing 探针数据（修复后）

单请求 curl（冷热）：
```
post1=286ms (冷启动, 业务 total=41ms)
post2=226ms (业务 total=11ms)
post3=220ms (业务 total= 7ms)
```

并发 20 压测中的业务 timing：
```
ensure_user=3-22ms, insert_session=2-12ms, redis_set=0-23ms, total=7-172ms
```

**核心发现**：**业务 total 7-172ms，但 HTTP 总 2100ms → 前端差值 ~2000ms 来自框架层而非业务层**。

### 真根因 = Starlette `BaseHTTPMiddleware` 并发陷阱

项目叠了 5 层中间件（全部继承 `BaseHTTPMiddleware`）：
- `CORSMiddleware`
- `RequestIdMiddleware`
- `CircuitBreakerMiddleware`
- `RateLimitMiddleware`（关）
- `IdempotencyMiddleware`（关）
- `GlobalExceptionMiddleware`

`BaseHTTPMiddleware` 使用 `anyio.BackgroundTask` 包装请求/响应流，对每个请求创建额外的 task group。**这是 starlette 团队已知的性能陷阱**——高并发下每层 middleware 会引入 ~50-200ms 的 ASGI send/receive 穿透延迟，5 层串联放大到秒级。

**业界修复**：写**纯 ASGI middleware**（直接 `async def __call__(self, scope, receive, send)`），**不要继承 BaseHTTPMiddleware**。社区有多篇文章证明纯 ASGI 实现下同样逻辑的中间件延迟降到 <5ms/层。

### 次根因 = Windows + asyncpg SSL 探测 (已修复)

初轮压测触发 `WinError 10055 缓冲区空间不足`：
- asyncpg 默认走 SSL 协商，每次新建连接都要握手 → TCP 端口快速耗尽
- Windows 非分页池在浏览器等桌面进程常驻下很容易打满
- **修复**：URL 加 `?ssl=disable` + `pool_pre_ping=False` + `pool_size=20`
- **效果**：10055 不再复现，timing 探针显示 PG 操作稳定 <25ms

## 和 A 阶段验收指标对比

| 指标 | 目标 | 实测 | 达标 |
|------|------|------|------|
| 单实例吞吐 | ≥ 50 QPS | 18.6 QPS | ❌ |
| 读接口 P50 | — | 5-8ms | ✅ |
| 读接口 P95 | < 1.5s | 9-23ms | ✅ |
| 读接口 P99 | < 3s | 19-51ms | ✅ |
| POST 写 P50 | 期望 < 500ms | 2100ms（业务层 7-172ms，**2000ms 在中间件**）| ❌ |
| 失败率 | < 1% | **0%** | ✅ |

## 已在本轮修复的 Bug 清单

| ID | 问题 | 修复 |
|----|------|------|
| P0-B | `create_session` 不 ensure user → FK 违例 | `INSERT ... ON CONFLICT DO NOTHING` |
| P0-C | `SessionSchema` 字段与 DB 列不匹配 | `title/datetime/Optional` + `from_attributes` |
| P0-D | `user_router.py` 全模块未 `await` + SQLite `?` 占位符 | 全模块重写，5 个端点适配 PG |
| P0-E | 熔断全局 counter + `/health` 也被熔 | 加 bypass 白名单 + 滑动窗口 |
| P0-G | asyncpg SSL 探测 + pool_pre_ping 导致 TCP 风暴 | `?ssl=disable` + `pool_pre_ping=False` + `pool_size=20` |
| P1-H | ES 客户端 9.x ≠ 服务 8.17 | `requirements.txt` 锁 `elasticsearch>=8.17,<9.0` |
| Locust | `stream=True` 缺 `catch_response=True` + 路径错 | 重写为 CRUD + LLM 双 Profile |

## 仍需后续处理（按 ROI 排序）

1. **[高 ROI]** 把 5 层 BaseHTTPMiddleware 改为纯 ASGI middleware — 预期 QPS 直接 3-5x 提升（18 → 60-90）
2. **[高 ROI]** 修 SSE `'coroutine' object is not iterable`（chat_router.py:101）— chat/stream 才能真用
3. **[中 ROI]** 启动 Kafka（换镜像源，如 nexus-intl 或 ghcr.io）；可观测性已统一走 Langfuse Cloud，无需再起 Jaeger
4. **[中 ROI]** 解决 MCP Python 3.13 兼容：降级 3.11 或重写 `_listen_stderr`
5. **[低 ROI]** 加 LLM Profile 压测（`LLM_LOAD=true`）拿端到端首 Token P99
6. **[低 ROI]** 开限流+幂等做对比压测验证中间件损耗具体数字

## 本轮关键学习

1. **"看延迟不够，要看 timing 探针到每一步"**：如果没加 `logger.info("[timing] ...")`，根本无法区分业务 vs 框架开销
2. **Windows + Python asyncio 的三重陷阱**：Proactor event loop + 桌面进程占 socket + asyncpg SSL 探测，生产应直接用 Linux 容器，Windows 只做开发
3. **BaseHTTPMiddleware 是 Starlette 的 known slow path**：2024 年之后的最佳实践都是纯 ASGI middleware，这个知识点是 30k 级别架构师和 25k 级别开发的分水岭

