# Chaos 故障注入剧本（手工执行版）

> 本文档是面向**单机 docker-compose 环境**的故障演练清单。
> 生产级 Chaos Mesh 注入版见 `k8s/70-chaos-experiments.yaml`（骨架，未在真 K8s 集群 apply）。
>
> 降级矩阵参考 `docs/03_演进路线.md` C.4.3 节。

## 总览

| ID | 场景 | 预期降级路径 | 执行模式 |
|----|------|------------|--------|
| [C-A](#c-a--停-elasticsearch) | 停 ES | 跳过 HistoryRetriever，主链路正常 | ✅ 本轮真跑 |
| [C-B](#c-b--停-kafka) | 停 Kafka | Producer 降级 fallback，worker 不崩 | ✅ 本轮真跑 |
| [C-C](#c-c--停-redis) | 停 Redis | 读穿到 PG，限流/幂等短期失效 | 🟡 设计 |
| [C-D](#c-d--重启-pg-主库) | 重启 PG 主库 | 连接池重连，期间偶发 503 | 🟡 设计 |
| [C-E](#c-e--mcp-子进程崩溃) | MCP 子进程崩 | 该工具从 Registry 下线，其他工具正常 | 🟡 设计 |

**执行前置**：
1. `docker compose up -d`，确认所有健康检查绿
2. `uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload` 在独立终端起后端
3. 准备好 `curl -N -X POST http://localhost:8000/api/v1/chat/stream` 的"生成流量"命令
4. 准备好 `docker logs -f yunxi-backend`（若后端也在容器）或 `tail -f logs/app.log`（本机直跑）

---

## C-A · 停 Elasticsearch

**场景假设**：ES 集群磁盘满 / 网络分区，客户端 9.x 直接连不上服务 8.17。

### 故障注入

```bash
docker stop yunxi-es
```

### 预期降级路径

- `HistoryRetriever` 日志：`ES 客户端未就绪，跳过检索`
- `ContextAssembler.assemble()` 动态检索层 token 配额归零，仅用近期会话 + 用户记忆
- 主对话链路正常返回，**用户感知：模型"失忆"但仍能对话**
- `Metrics`: `yunxi_retrieval_skipped_total` 应递增（若未实装，加日志 counter）

### 验证步骤

```bash
# 1. 故障前基线：正常调一次
curl -N -X POST http://localhost:8000/api/v1/chat/stream \
    -H "Content-Type: application/json" \
    -d '{"session_id":"chaos-a","user_id":"u1","message":"你还记得我上次问的 FastAPI 限流吗"}'

# 2. 停 ES
docker stop yunxi-es

# 3. 再调一次，对比行为
curl -N -X POST http://localhost:8000/api/v1/chat/stream \
    -H "Content-Type: application/json" \
    -d '{"session_id":"chaos-a","user_id":"u1","message":"你还记得我上次问的 FastAPI 限流吗"}'

# 4. 观察后端日志应出现 "ES 客户端未就绪，跳过检索"
# 5. 响应仍 200，SSE 正常返回 Token

# 6. 恢复
docker start yunxi-es
# 等 30s，healthcheck 绿后 HistoryRetriever 自动重连
```

### 观测点

- [ ] 后端日志中出现降级关键字
- [ ] HTTP 响应码仍为 200（不应 500）
- [ ] `GET /metrics` 中 `yunxi_history_retrieval_failed_total` 递增

### 本轮执行日志

> 执行时把 `before / after / recover` 三段日志粘这里。

```
[before ES stop] ...
[after ES stop]  ...
[recover]        ...
```

---

## C-B · 停 Kafka

**场景假设**：Kafka broker 崩 / 镜像 403 未启 / 网络中断。归档 producer 拿不到连接。

### 故障注入

```bash
docker stop yunxi-kafka
```

### 预期降级路径

- `KafkaArchiveProducer.publish_archive()` 异常捕获 → 走 fallback 直调 `index_session_memory`
- `AgentOrchestrator` SSE 流**不被阻塞**，归档变成同步写 ES（多耗几十 ms）
- 若同时 ES 也挂 → 归档直接丢弃，日志 WARN 但对话不倒
- `ArchiveWorker`（独立进程）消费端侧：连 Kafka 失败指数退避，不崩

### 验证步骤

```bash
# 1. 启 backend + archive_worker（两个终端）
uvicorn backend.main:app --port 8000 --reload           # 终端 A
python -m workers.archive_worker                          # 终端 B

# 2. 基线：正常调一次，终端 B 应打 "归档成功 [xxx] chunks=N"
curl -N -X POST http://localhost:8000/api/v1/chat/stream -d '{...}'

# 3. 停 Kafka
docker stop yunxi-kafka

# 4. 再调一次
curl -N -X POST http://localhost:8000/api/v1/chat/stream -d '{...}'
# 预期：
#   - 响应仍 200，SSE 完整
#   - 终端 A 日志出现 "Kafka 归档失败，fallback 直写 ES" 或 "归档 producer 不可用"
#   - 终端 B 消费者端日志出现 "Kafka 连接失败，重试..."

# 5. 恢复
docker start yunxi-kafka
# 等 40s healthcheck 绿 → producer 端自动重连 → 新消息走 Kafka 路径
```

### 观测点

- [ ] 后端响应码 200（不应 500）
- [ ] Orchestrator 日志出现 fallback 关键字
- [ ] Worker 不 crash，重试指数退避
- [ ] `GET /metrics` 中 `yunxi_kafka_publish_failed_total` 递增

### 本轮执行日志

```
[before Kafka stop] worker 日志 "归档成功 [xxx] chunks=N"
[after Kafka stop]  ...
[recover]           ...
```

---

## C-C · 停 Redis

**场景假设**：Redis standalone 崩 / 内存打满 OOM。

### 故障注入

```bash
docker stop yunxi-redis
```

### 预期降级路径

- `SessionCache.get()` Connection refused → catch → 读穿到 `MemoryManager` → PG 回源
- 用户感知：P99 从 <5ms 升到 <50ms（PG 回源代价）
- **限流 / 幂等中间件受影响**：`RateLimitMiddleware` 若走 Redis slowapi，短期失效；应在配置里打开 `RATE_LIMIT_FAIL_OPEN=true` 让限流降级为"放行 + 告警"而非"拒绝"
- `LLMCache` / `EmbeddingCache` 降级直接 miss，所有请求回源模型

### 观测点

- [ ] 日志出现 "Redis 不可用，回源 PG"
- [ ] P99 读延迟从 <5ms 升到 < 50ms
- [ ] 限流不误杀（`fail-open` 生效）

### 风险

- 如果 `RATE_LIMIT_FAIL_OPEN=false`（默认可能是），Redis 挂后**所有请求限流检查失败 → 可能直接 500**，这是一个生产隐患。本场景演练意义之一就是暴露这个 fail-open / fail-close 的选择。

---

## C-D · 重启 PG 主库

**场景假设**：PG 主库 Patroni 自动切主 / 例行重启。

### 故障注入

```bash
docker restart yunxi-postgres
```

### 预期降级路径

- SQLAlchemy 连接池在连接中断时批量 `ConnectionRefusedError`，触发 `pool_pre_ping=False` 的"每次 checkout 不检测" → 旧连接用到一次就炸，新连接直到 PG 起来才能握手成功
- 期间写请求重试 1-2 次可通（asyncpg 底层超时 ~5s）
- **读请求**：Redis 命中的不受影响；回源的会 503 几秒

### 观测点

- [ ] PG 重启窗口 ~10-15s
- [ ] 失败窗口内 `yunxi_db_errors_total` 快速递增
- [ ] 恢复后失败率回 0

### 风险

- **当前单主库 = 单点故障**，C-6 Patroni 主从未在真 K8s 跑通；生产必须至少 primary + replica + 自动 failover

---

## C-E · MCP 子进程崩溃

**场景假设**：某个 MCP Server（如 sqlite）由于依赖库 Bug 崩掉。

### 故障注入

```bash
# 找到 MCP 子进程
ps aux | grep mcp-server-sqlite
# 或 Windows:
tasklist | findstr python

# kill
kill -9 <PID>      # Linux
taskkill /F /PID <PID>   # Windows
```

### 预期降级路径

- `MCPManager._listen_stderr` 检测到 stdio 断开 → 触发 `_on_exit` → 从 `ToolRegistry` 注销该 MCP 的所有工具
- 后续 `tool_call("mcp_sqlite_query", ...)` → ToolRegistry 返回 `tool_not_found`
- Agent 收到错误 → 走 fallback prompt："该工具暂时不可用，尝试其他方式回答"
- 其他 MCP 工具正常

### 观测点

- [ ] 后端日志出现 "MCP server <name> exited, deregistering tools"
- [ ] `GET /api/v1/tools` 响应里该 MCP 工具消失
- [ ] 其他工具（filesystem / github）仍可调用

### 已知 Bug

- Python 3.13 下 `StreamWriter.at_eof` API 变更，`_listen_stderr` 在并发 stderr 写入时会抛 `RuntimeError`（详见 `docs/02_不足分析.md` P1-6）
- **短期**：降级到 Python 3.11 容器跑 MCP 子进程
- **长期**：重写 `_listen_stderr` 适配 3.13 的 `transport.write_eof()` 语义

---

## 跨场景的通用 checklist

每个场景跑完都该拿到：

- [ ] 故障前基线日志（至少一次成功请求）
- [ ] 注入故障后的首次请求行为（日志 + HTTP 状态码）
- [ ] 恢复后的验证（确认链路回到健康态）
- [ ] `GET /metrics` 前后 diff（至少截图）
- [ ] 一个结论性判断：**降级是否符合设计预期**，不符合的话记为 P1 Bug 补丁

## 下一步

本轮只手工执行 C-A 和 C-B。剩余三个场景的真实执行要等：
- C-C：打开 `RATE_LIMIT_FAIL_OPEN=true` 再测（先改代码）
- C-D：至少有 PG replica 才有意义（等 C-6 真部署）
- C-E：先把 Python 3.11 降级容器做出来（或 3.13 兼容补丁合入）

生产级 Chaos Mesh 注入（Pod kill / 网络延迟 / ES 不可达）见 `k8s/70-chaos-experiments.yaml`——仍是骨架。
