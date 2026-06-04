# Kafka 归档链路端到端验证 runbook

> 本文档是"Kafka 归档链路从 `KAFKA_ENABLED=false` fallback 模式切换到真链路"的手工验证步骤。
> 基础设施（broker + topic）已在 2026-04-20 由 Claude 设置好；剩下只差 backend 打开开关 + 启 worker + curl 一次 chat。

## 已就绪状态（2026-04-20 Claude 侧完成）

- ✅ `docker-compose.yml` Kafka 段切换到 `apache/kafka:3.7.1`（bitnami/kafka:3.7 镜像 403 的修复）
- ✅ `docker pull apache/kafka:3.7.1` 已成功（608MB）
- ✅ `docker compose up -d kafka` 已起，`yunxi-kafka` 容器 `Up, healthy`
- ✅ `memory.archive` topic 已创建（单分区，副本 1）

验证命令（本地重跑可用）：

```bash
docker ps --filter "name=yunxi-kafka" --format "{{.Names}}: {{.Status}}"
# 期望: yunxi-kafka: Up X minutes (healthy)

MSYS_NO_PATHCONV=1 docker exec yunxi-kafka /opt/kafka/bin/kafka-topics.sh \
    --bootstrap-server localhost:9092 --list
# 期望: memory.archive
```

## 用户手动步骤（按顺序跑）

### Step 1 · 打开 `KAFKA_ENABLED` 环境变量

编辑 `.env`（根目录，**不进 git**），追加或修改：

```bash
KAFKA_ENABLED=true
KAFKA_BOOTSTRAP_SERVERS=localhost:9092
KAFKA_ARCHIVE_TOPIC=memory.archive
```

> **注意**：`backend/core/config.py` 读取 `KAFKA_BOOTSTRAP_SERVERS` 默认值应为 `localhost:9092`，`KAFKA_ARCHIVE_TOPIC` 应为 `memory.archive`。若实际默认不一致，以 `.env` 为准。

### Step 2 · 重启 backend（独立终端 A）

```bash
uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
```

**期望日志**（启动顺序）：

```
INFO | Redis 客户端已连接
INFO | 数据库连接池已初始化
INFO | Kafka 归档生产者已启动 (bootstrap=localhost:9092, topic=memory.archive)
INFO | Application startup complete.
```

**如果日志出现**：`Kafka 归档生产者启动失败，降级为 fallback 模式` → 看 traceback，八成是：
- broker 没起 → `docker ps` 看 yunxi-kafka 状态
- 端口不通 → `telnet localhost 9092`
- `.env` 没加载 → 检查 backend 启动时 `dotenv` 是否读到 KAFKA_ENABLED

### Step 3 · 启 archive_worker（独立终端 B）

```bash
python -m workers.archive_worker
```

**期望日志**：

```
INFO | ArchiveWorker 已就绪 (group_id=archive-worker, topic=memory.archive)
INFO | 等待消息...
```

### Step 4 · 发一次对话触发归档

**独立终端 C** 发 SSE 请求：

```bash
curl -N -X POST http://localhost:8000/api/v1/chat/stream \
    -H "Content-Type: application/json" \
    -d '{"session_id":"kafka-verify-001","user_id":"u-verify","message":"测试归档：请介绍一下 FastAPI 的中间件机制"}'
```

**期望现象**：

| 终端 | 观察点 |
|------|-------|
| C (curl) | SSE 流正常，收到 Token 序列直到 `[DONE]` |
| A (backend) | 对话结束后打 `[归档] publish memory.archive session=kafka-verify-001` |
| B (worker) | 几秒内打 `收到消息 offset=N session=kafka-verify-001` → `归档成功 chunks=M` |

### Step 5 · 交叉验证：kafka-console-consumer 旁路订阅

另起一个终端（**可选但强烈建议**）：

```bash
MSYS_NO_PATHCONV=1 docker exec yunxi-kafka /opt/kafka/bin/kafka-console-consumer.sh \
    --bootstrap-server localhost:9092 \
    --topic memory.archive \
    --from-beginning \
    --max-messages 5
```

应该看到一条 JSON payload，类似：

```json
{"session_id":"kafka-verify-001","user_id":"u-verify","summary":"...","chunks":[...]}
```

### Step 6 · 收工：停服务

```bash
# Ctrl+C 关 backend 和 worker
# 如需彻底停 Kafka（下次复跑再起）
docker compose stop kafka
```

## 证据收集

本轮验证完成后，把以下内容粘到本文件底部的 **"本轮验证日志"** 小节：

- [ ] backend 启动日志中 `Kafka 归档生产者已启动` 那一行
- [ ] worker 启动日志中 `ArchiveWorker 已就绪` 那一行
- [ ] curl 的 SSE 响应最后 10 行
- [ ] worker 中 `归档成功 chunks=N` 那一行（N 的值）
- [ ] kafka-console-consumer 的 JSON payload 首行

这 5 条凑齐，就从"🟡 ready"升到"✅ verified"，可以更新：
- `docs/03_演进路线.md` Kafka 行：🟡 → ✅
- `docs/04_面试话术_压测与调优.md` ROI 清单 #3：删掉"下一步"描述

## 故障排查

### 问题 1 · `aiokafka` 连不上 broker

- 症状：backend 启动日志 `KafkaConnectionError: Unable to bootstrap`
- 排查：
  ```bash
  telnet localhost 9092                  # 本地能连？
  docker logs yunxi-kafka | tail -30    # broker 启动干净？
  ```
- 常见根因：
  - `KAFKA_ADVERTISED_LISTENERS=PLAINTEXT://localhost:9092` —— 外部连进来时 broker 会广播这个地址，必须是 `localhost` 或宿主 IP
  - Docker Desktop 防火墙偶发拦 9092，重启 Docker Desktop 通常解决

### 问题 2 · Worker 消费到但 ES 写入失败

- 症状：worker 日志 `归档失败 es_write_error`
- 根因：ES 客户端 9.x vs 服务 8.17 的版本不匹配（见 `docs/02_不足分析.md` P1-H）
- 处理：这部分**不是 Kafka 问题**，本轮验证允许独立记录，不阻塞"Kafka 链路亮起"结论

### 问题 3 · 旧卷数据冲突导致 CLUSTER_ID mismatch

- 症状：启动时 `Cluster ID in metadata does not match config`
- 处理（**破坏性**）：
  ```bash
  docker compose stop kafka
  rm -rf D:/dockervolume/kafka
  docker compose up -d kafka
  # 重新建 topic
  MSYS_NO_PATHCONV=1 docker exec yunxi-kafka /opt/kafka/bin/kafka-topics.sh \
      --bootstrap-server localhost:9092 --create --topic memory.archive \
      --partitions 1 --replication-factor 1 --if-not-exists
  ```

---

## 本轮验证日志

> 待用户执行 Step 1-6 后填充。

```
[backend 启动]

[worker 启动]

[curl SSE 尾部]

[worker 归档成功]

[kafka-console-consumer JSON 首行]
```

执行人：
执行日期：
结论：[ ] ✅ 全通过 · [ ] 🟡 部分通过（具体标记）· [ ] 🔴 失败（截图 + log）
