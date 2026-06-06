# YunxiAgent 架构

> 状态: 当前 snapshot (master @ 6536284)
> 最后更新: 2026-06-05

## 总体架构

```mermaid
flowchart TB
  User[Browser<br/>Vue 3 + Pinia]
  subgraph BE[Backend / FastAPI]
    Middleware[中间件链<br/>RequestId / Idempotency / RateLimit / CircuitBreaker]
    Router[API v1 路由层<br/>chat / user / skill]
    Orch[AgentOrchestrator<br/>ReAct 主循环]
    Ctx[ContextAssembler]
    Mem[MemoryManager<br/>三层记忆]
  end
  subgraph Infra
    PG[(PostgreSQL<br/>会话/消息/反馈)]
    Redis[(Redis<br/>Session cache / 限流 / 幂等)]
    ES[(Elasticsearch<br/>历史记忆检索)]
    Kafka[(Kafka<br/>异步归档)]
  end
  subgraph Ext
    LLM[智谱 GLM-4<br/>流式 LLM]
    MCP[MCP Servers<br/>stdio 子进程]
    Langfuse[Langfuse Cloud<br/>trace + score]
  end

  User -->|HTTP/SSE| Middleware
  Middleware --> Router
  Router --> Orch
  Orch --> Ctx
  Orch --> LLM
  Ctx --> Mem
  Mem -->|session cache| Redis
  Mem -->|持久化| PG
  Mem -->|ES 检索| ES
  Orch -->|工具调用| MCP
  Orch -->|trace + score| Langfuse
  Kafka -.->|归档消费| ES
```

## 数据流:单轮对话

1. 用户在 `ChatView` 输入 prompt → `chatStore.sendMessage`
2. `POST /api/v1/chat/stream` →
   - `RequestIdMiddleware` 注入 X-Request-Id
   - `IdempotencyMiddleware` 检查 in-flight 锁
   - `RateLimitMiddleware` Redis 滑动窗口检查
   - `CircuitBreakerMiddleware` 故障隔离
3. `AgentOrchestrator.handle_chat_stream`:
   - 从 `ContextAssembler` 拼系统提示词 + 三层记忆
   - 调 LLM 流式 → SSE events (text / trace / tool_result / status / metrics / langfuse)
   - 收到 tool_call 时调 MCP tool,结果回灌 LLM
4. 流式 SSE 帧 yield 回前端 → `fetchAgentStream` 解析
5. Langfuse 记录 trace + token + cost
6. 后台 `KafkaProducer` 异步归档到 ES (B-7)

## 三层记忆

| 层 | 存储 | 用途 | TTL |
|----|------|------|-----|
| **Session 缓存** | Redis (LRU sorted set) | 当前会话微秒级响应 | 1h |
| **会话持久化** | PostgreSQL `messages` | 历史回放 / 跨设备 | 永久 |
| **历史检索** | ES + Embedding | 跨会话长期记忆 | 永久 |

## 中间件链(请求顺序)

1. `RequestIdMiddleware` — X-Request-Id 注入 + 链路 ctx
2. `GlobalExceptionMiddleware` — 兜底 5xx JSON
3. `IdempotencyMiddleware` — Idempotency-Key 去重(B-9)
4. `RateLimitMiddleware` — Redis 滑动窗口(B-8)
5. `CircuitBreakerMiddleware` — 滑动窗口熔断
6. ... 业务路由 ...

## 关键目录

```
backend/
├── api/
│   ├── v1/             # chat_router / user_router / skill_router
│   ├── middleware.py   # 上面 5 个中间件
│   ├── dependencies.py # Depends 注入 + 鉴权
│   └── rate_limiter.py
├── core/
│   ├── config.py       # Pydantic Settings,启动 fail-fast
│   ├── logger.py       # 结构化日志 + ctx 注入
│   └── langfuse.py     # 可观测性 client
├── services/
│   ├── agent_orchestrator.py  # ReAct 主循环
│   ├── memory/
│   │   ├── memory_manager.py  # 协调 PG/Redis
│   │   ├── session_cache.py   # Redis LRU
│   │   ├── context_assembler.py
│   │   └── history_retriever.py  # ES 检索
│   ├── llm_provider/zhipu_provider.py
│   ├── mcp/                   # MCP stdio client
│   └── tool_manager.py        # 工具注册
├── models/
│   ├── chat_schemas.py
│   └── events.py              # SSE event / stage 枚举
└── main.py
```

## 已知约束

- 单进程 `_active_sessions` 锁,多 pod 需要 Redis 锁(P2 已规划)
- CircuitBreaker 进程内,多 worker 各自维护(P2 已规划)
- 鉴权(P0-2):已切换到 JWT(HS256,依赖注入 `get_current_user`),废弃 `X-User-Id` / `?user_id=` 等任意头/查询注入。Secret 在 `SECRET_KEY`,需在生产环境通过 secret manager 注入
