# OpenTelemetry → Jaeger trace 端到端验证 runbook

> 本文档是"OTel span 从 backend 导出到 Jaeger UI"的手工验证步骤。
> 基础设施（Jaeger all-in-one）已在 2026-04-20 由 Claude 设置好；剩下只差 backend 打开开关 + curl 一次 chat。

## 已就绪状态（2026-04-20 Claude 侧完成）

- ✅ `docker-compose.yml` Jaeger 段从 `all-in-one:1.62` 切到 `1.60`（mirror 可拉）
- ✅ `docker pull jaegertracing/all-in-one:1.60` 成功（113MB）
- ✅ `docker compose up -d jaeger` 已起，`yunxi-jaeger` 容器 up
- ✅ Jaeger UI `http://localhost:16686` 返回 200
- ✅ OTLP 端口 4317 (gRPC) / 4318 (HTTP) 已暴露
- ✅ `backend/requirements.txt` 已包含：
  - `opentelemetry-api>=1.27.0`
  - `opentelemetry-sdk>=1.27.0`
  - `opentelemetry-exporter-otlp-proto-grpc>=1.27.0`
  - `opentelemetry-instrumentation-fastapi>=0.48b0`
  - `opentelemetry-instrumentation-redis>=0.48b0`
  - `opentelemetry-instrumentation-asyncpg>=0.48b0`
  - `opentelemetry-instrumentation-elasticsearch>=0.48b0`
- ✅ `backend/core/tracing.py` 已实装：幂等 `setup_tracing`、`ImportError` 兜底、FastAPI/Redis/asyncpg/ES 自动插桩

## 用户手动步骤

### Step 1 · 确认依赖装齐

```bash
pip install -r backend/requirements.txt
# 或者单独装 OTel 7 个包
pip list | grep -i opentelemetry
```

**期望输出** 至少含上面列的 7 个包 + 它们引入的 `opentelemetry-proto / grpcio` 等间接依赖。

### Step 2 · 打开 `OTEL_ENABLED` 环境变量

编辑 `.env`，追加或修改：

```bash
OTEL_ENABLED=true
OTEL_SERVICE_NAME=yunxi-agent
OTEL_ENVIRONMENT=dev
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317
OTEL_EXPORTER_TYPE=otlp
```

> **注意**：`OTEL_EXPORTER_OTLP_ENDPOINT` 没有 `https://`，走明文 gRPC；`backend/core/tracing.py` 里 `insecure=True`。

### Step 3 · 重启 backend

```bash
uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
```

**期望日志**：

```
INFO | OpenTelemetry 已启用: service=yunxi-agent env=dev exporter=otlp endpoint=http://localhost:4317
INFO | FastAPI 已自动插桩 (excluded=/metrics,/)
```

**如果日志出现**：`opentelemetry-exporter-otlp 未安装，降级为 Console 导出` → Step 1 没装齐，重新跑。

### Step 4 · 发一次对话触发 span

```bash
curl -N -X POST http://localhost:8000/api/v1/chat/stream \
    -H "Content-Type: application/json" \
    -d '{"session_id":"otel-verify-001","user_id":"u-verify","message":"测试链路：请生成一段 100 字左右的介绍"}'
```

等 SSE 返回 `[DONE]`。由于 `BatchSpanProcessor` 默认每 **5-10s** 批量导出一次，**不要立即刷 UI**。

### Step 5 · Jaeger UI 检查

等 15s 左右，浏览器打开 **http://localhost:16686**。

**操作**：

1. 左上角 **Service** 下拉 → 应出现 `yunxi-agent`
2. 选中 `yunxi-agent`，**Operation** 下拉会列所有打过 span 的路径（应含 `POST /api/v1/chat/stream`）
3. 点 **Find Traces** → 右侧出现一条 trace 时间线
4. 点进去看 span 树：
   - 根 span：`POST /api/v1/chat/stream`（FastAPI 自动插桩）
   - 子 span（预期）：`AgentOrchestrator.handle_chat_stream` / `ES search` / `Redis set` / `asyncpg execute` / 手动 LLM span

### Step 6 · 交叉验证：/metrics

```bash
curl -s http://localhost:8000/metrics | grep -i "otel\|span" | head -5
```

若有 `opentelemetry_exporter_otlp_span_*` 之类指标，说明 exporter 工作正常。

## 证据收集

本轮验证完成后，把以下内容粘到本文件底部 **"本轮验证日志"**：

- [ ] backend 启动日志中 `OpenTelemetry 已启用` 那一行
- [ ] Jaeger UI 截图：Service 下拉里有 `yunxi-agent`
- [ ] Jaeger UI 截图：一条完整 trace 的 span 树（至少 3 层嵌套）
- [ ] 如果手动 LLM span 已打通，截图应包含 `llm.zhipu.chat_stream` 之类 span

3 条凑齐就从"🟡 ready"升到"✅ verified"，可更新：
- `docs/03_演进路线.md` Jaeger 行、C-7 行：🟡 → ✅
- `docs/04_面试话术_压测与调优.md` 删掉"OTEL_ENABLED=false"的过期表述

## 故障排查

### 问题 1 · UI 的 Service 下拉看不到 `yunxi-agent`

- 可能原因（按概率排）：
  1. `BatchSpanProcessor` 还没 flush → 再等 15s，或关 backend 让 shutdown flush
  2. OTLP endpoint 端口不对 → Step 2 检查，`4317` 是 gRPC，`4318` 是 HTTP；当前配置 `otlp-proto-grpc` 必须用 4317
  3. `OTEL_ENABLED` 没生效 → Step 3 的启动日志必须有 "OpenTelemetry 已启用"
  4. Jaeger OTLP receiver 没启 → `docker logs yunxi-jaeger | grep -i otlp`，应含 `OTLP gRPC on 0.0.0.0:4317`

### 问题 2 · Trace 里只有根 span，子 span 缺失

- 根因：自动插桩没装齐或没生效
- 排查：
  ```bash
  python -c "from opentelemetry.instrumentation.redis import RedisInstrumentor; print(RedisInstrumentor)"
  python -c "from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor; print(AsyncPGInstrumentor)"
  ```
  任何一个 ImportError → `pip install` 对应包

### 问题 3 · backend 启动直接 crash，traceback 指向 otlp exporter

- 症状：`grpc._channel._InactiveRpcError` 或 `DNS resolution failed`
- 根因：endpoint 格式错误，常见是写成 `grpc://...` 或 `localhost:4317` 没带协议
- 处理：确保 `OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317` 带 `http://`

### 问题 4 · Service 列表里出现但 span 延迟超过 1 分钟

- 根因：BatchSpanProcessor 默认 schedule_delay=5000ms，export_timeout=30000ms，高并发下可能积压
- 处理（**仅调试**）：设 `OTEL_EXPORTER_TYPE=console` 让 span 直接打 stdout，排除网络因素

## 性能影响评估

BatchSpanProcessor 默认配置：
- 每 5s flush 一次
- 每批最多 512 span
- 异步后台线程导出，不阻塞请求

**对单机 18.5 QPS 的影响**：<5% 延迟增加，可接受。

生产环境（≥ 500 QPS）应考虑：
- 采样率：`OTEL_TRACES_SAMPLER=parentbased_traceidratio` + `OTEL_TRACES_SAMPLER_ARG=0.1`（10% 采样）
- 异常请求强采样：`trace.get_current_span().set_attribute("error", True)` 配合 tail-based sampling（需 OTel Collector 中转）

---

## 本轮验证日志

> 待用户执行 Step 1-6 后填充。

```
[backend 启动 OTel 行]

[Jaeger UI Service 列表截图路径]

[Jaeger UI span 树截图路径]

[span 数量 / 耗时分位数]
```

执行人：
执行日期：
结论：[ ] ✅ 全通过 · [ ] 🟡 部分通过（具体标记）· [ ] 🔴 失败（截图 + log）
