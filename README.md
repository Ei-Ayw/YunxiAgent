# YunxiAgent

> Vue 3 + FastAPI 全栈 AI Agent，集成 Langfuse 可观测性、MCP 工具、语义化技能、三层记忆系统 + NL2SQL 数据查询 + Kafka 异步归档 + JWT 鉴权。

**当前版本**: master @ 9c1280d · 后端 FastAPI (Python 3.9) · 前端 Vue 3 + Element Plus · LLM: MiniMax-M3

## 特性

- 🧠 **三层记忆** — PostgreSQL(持久化) + Redis(session cache / 限流 / 幂等) + Elasticsearch(历史记忆 BM25 + 向量)
- 🔌 **MCP 工具** — 通过 `data/mcp.json` 配置 stdio 子进程，Agent 自动发现并调用
- 📚 **语义化技能** — 把 `data/skills/<name>/SKILL.md` 装入系统提示词
- 🗄️ **NL2SQL 数据查询** — 自然语言→SQL→执行→结果格式化，含 Schema 自动推断、安全只读执行、数据深度分析两步 Agent 管线
- 🛡 **生产中间件** — RequestId 注入、Idempotency 5min TTL、RateLimit 60 req/min、CircuitBreaker 30s open
- 📊 **Langfuse 可观测性** — 全链路 trace + token + cost(配齐 4 个 env 才启用)
- 📨 **Kafka 异步归档** — 对话写完异步落 ES，前端零等待
- 🔐 **JWT 鉴权** — HS256，`backend/api/dependencies.py:get_current_user` 注入
- 🤖 **LLM: MiniMax-M3** — Anthropic SDK 兼容层 `/anthropic`，流式 SSE + 思维链，**FC 链路打通**(1M 上下文)
- 📥 **嵌入仍走智谱** — `embedding-3`，2048 维，跟历史 ES schema 对齐
- 🔍 **联网搜索** — 智谱 Web Search API，返回结构化网页结果
- 💬 **对话反馈** — 评分 + 评论 + trace_id，闭环质量追踪

## 快速开始(5 分钟)

### 前置依赖

- **Python 3.9+** (本地实测 3.9.6，SQLAlchemy asyncpg 必需)
- **Node.js 20+**
- **Docker / Docker Compose**
- **MiniMax API Key**: https://api.minimaxi.com 注册
- **智谱 API Key** (用于 embedding + 联网搜索): https://open.bigmodel.cn 注册

### 1. 拉起基础设施(全栈)

```bash
docker compose up -d
# 起: elasticsearch + redis(standalone) + postgres + kafka + kafka-ui
# 端口: ES 9200 / Redis 16379 / PG 15432 / Kafka 9092 / Kafka-UI 18080
```

最小栈(只要 PG + Redis):
```bash
docker compose up -d postgres redis
```

Kafka-UI 入口: http://localhost:18080

### 2. 配 .env

```bash
cp .env.example .env
# 编辑 .env:
#   - MiniMax_API_KEY (chat, 必填)
#   - ZHIPU_API_KEY  (embedding + 搜索, 必填)
#   - LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_BASE_URL (可选)
#     默认 region: https://jp.cloud.langfuse.com (日本)
```

### 3. 启后端

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# 装完需补几个隐式依赖(本机实测):
pip install sniffio pyyaml python-multipart greenlet
uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

或一行:`make dev-be`

### 4. 启前端

```bash
cd frontend
npm install
npm run dev
# 打开 http://localhost:5173
```

或:`make dev-fe`

### 5. 健康检查

```bash
make health
# 期望: 后端 200 / 前端 200
```

---

## 架构

```mermaid
flowchart LR
  User[浏览器/Vue 3] -->|HTTP/SSE| FastAPI
  FastAPI -->|中间件链| Orchestrator[Agent 编排器]
  Orchestrator --> LLM[MiniMax-M3<br/>Anthropic 兼容层]
  Orchestrator --> Memory[三层记忆]
  Memory -->|PG| Postgres
  Memory -->|Redis| Redis
  Memory -->|ES 检索| Elasticsearch
  Orchestrator --> Tools[10 内置工具 + MCP]
  Orchestrator --> Langfuse[(Langfuse Cloud)]
  Orchestrator --> NL2SQL[NL2SQL 引擎]
  NL2SQL --> SchemaMgr[Schema 推断 + Redis 缓存]
  NL2SQL --> SQLExec[安全只读 SQL 执行器]
  NL2SQL --> Analysis[数据深度分析<br/>两步 Agent 管线]
  Embed[智谱 embedding-3] -->|2048 维| ES
  Kafka[Kafka Archive Worker] -.->|异步归档| ES
  KafkaUI[Kafka UI :18080] -.->|观察| Kafka
```

## 数据流(单轮对话)

1. 用户提交 prompt → 前端 → `POST /api/v1/chat/stream`
2. FastAPI 中间件链:RequestId → Idempotency → RateLimit → CircuitBreaker
3. 编排器从三层记忆拼上下文(系统提示词 + skill + 短期 session cache + 长期 ES 检索)
4. MiniMax-M3 流式返回 → SSE 事件推前端(`text` / `trace` / `tool_result` / `status` / `metrics`)
5. 若触发 NL2SQL: 推断表 → Schema → 生成 SQL → 安全校验 → 只读执行 → 结果格式化 → (可选)数据深度分析
6. Langfuse 记录 trace + token + cost
7. 写消息到 PG(session 行 + messages 行)
8. Kafka 异步归档到 ES(`memory.archive` topic)

---

## 内置工具(10 个)

| 工具名 | 类 | 说明 |
|--------|-----|------|
| `nl2sql` | NL2SQLTool | 自然语言→SQL→执行→结果表格+摘要 |
| `data_analysis` | DataAnalysisTool | 查询数据两步深度分析(统计摘要→业务洞察) |
| `web_search` | WebSearchTool | 智谱 Web Search API 联网搜索 |
| `get_system_time` | DateTimeTool | 获取当前系统时间 |
| `get_dev_standards` | DevGuideTool | 获取项目开发规范手册 |
| `update_user_memory` | UpdateUserMemoryTool | 更新用户长期记忆摘要 |
| `search_history` | SearchHistoryTool | 搜索用户历史对话记忆 |
| `knowledge_base` | KnowledgeBaseTool | 知识库 RAG 查询 |
| `list_loaded_skills` | ListLoadedSkillsTool | 列出已加载语义化技能 |
| `load_skill_context` | LoadSkillContextTool | 动态加载技能上下文 |

> ⚠️ `SystemShellTool`(execute_shell)已因 RCE 安全风险**彻底删除**。如需服务器命令能力须走白名单+审批流程。

---

## API 端点(共 21 个)

所有 `/api/v1/*` 端点都需要 `Authorization: Bearer <JWT>` 头(除了 `auth/register` / `auth/login` 与 `/docs` / `/openapi.json`)。JWT 通过 `POST /api/v1/auth/login` 获取。

| 模块 | Method | Path | 说明 |
|------|--------|------|------|
| auth | POST | /api/v1/auth/register | 注册新用户，返回 JWT |
| auth | POST | /api/v1/auth/login | 登录(凭 username 颁发 token)，返回 JWT |
| user | GET | /api/v1/user/list | 获取所有用户列表 |
| user | POST | /api/v1/user/create | 创建新用户 |
| user | POST | /api/v1/user/{user_id}/avatar | 上传用户头像(5MB + MIME 白名单) |
| user | GET | /api/v1/user/{user_id}/profile | 获取用户详细配置 |
| user | PUT | /api/v1/user/{user_id}/profile | 更新用户信息 |
| skill | GET | /api/v1/skill/list | 列出 `data/skills/` 下所有 SKILL.md |
| skill | POST | /api/v1/skill/reload | 手动重载技能 + MCP |
| skill | GET | /api/v1/skill/mcp/status | 查看 MCP server 连接状态 |
| skill | GET | /api/v1/skill/tools | 列出所有已注册工具 schema |
| chat | GET | /api/v1/chat/sessions | 获取当前用户所有会话 |
| chat | POST | /api/v1/chat/session | 创建新会话 |
| chat | GET | /api/v1/chat/session/{session_id}/messages | 加载会话历史消息(分页 limit/offset) |
| chat | DELETE | /api/v1/chat/session/{session_id} | 删除会话 |
| chat | DELETE | /api/v1/chat/sessions | 清空当前用户全部会话 |
| chat | POST | /api/v1/chat/stream | **SSE 流式对话**(核心接口) |
| chat | GET | /api/v1/chat/session/{session_id}/feedback | 获取会话反馈记录 |
| chat | POST | /api/v1/chat/session/{session_id}/feedback | 提交反馈(rating + comment + trace_id) |
| misc | GET | /docs | FastAPI Swagger UI |
| misc | GET | /openapi.json | OpenAPI schema |

健康检查在 `/`(GET)，带 DB/Redis ping。

---

## 前端页面与组件

| 页面 | 路径 | 说明 |
|------|------|------|
| ChatView | `/` | 主对话页，Apple 风格 UI |
| LoginView | `/login` | 登录注册页，JWT 鉴权入口 |
| NotFoundView | 404 | 兜底页 |

| 组件 | 位置 | 说明 |
|------|------|------|
| MessageBubble | `components/chat/` | 消息气泡(文本/工具结果/trace) |
| SessionSidebar | `components/layout/` | 左侧会话列表，支持切换/删除 |
| SettingsDrawer | `components/layout/` | 设置抽屉 |
| SkillMarket | `components/layout/` | 技能市场 + MCP 状态面板 |
| SystemHealth | `components/layout/` | 系统健康状态展示 |
| UserSwitcher | `components/layout/` | 用户切换(多身份支持) |

---

## 目录结构

```
yunxiAgent/
├── backend/                          # FastAPI 后端
│   ├── api/
│   │   ├── v1/                       # 路由层 (auth / user / skill / chat)
│   │   ├── middleware.py             # 5 个中间件
│   │   ├── rate_limiter.py           # B-8 限流
│   │   ├── idempotency.py            # B-9 幂等
│   │   └── dependencies.py           # JWT 鉴权 + ctx
│   ├── core/                         # 配置 / 日志 / Langfuse / token
│   │   ├── config.py
│   │   ├── logger.py
│   │   ├── langfuse.py
│   │   ├── token_budget.py
│   │   ├── token_counter.py
│   │   └── interfaces/               # 抽象基类 (LLM / Cache / VectorStore / BaseTool)
│   ├── services/                     # 业务编排
│   │   ├── memory/                   # 三层记忆 (database / session_cache / history_retriever / context_assembler)
│   │   ├── llm_provider/             # zhipu_provider.py (实为 MiniMax 后端)
│   │   ├── mcp/                      # MCP client + manager
│   │   ├── tools/                    # 10 个内置 Agent 工具
│   │   │   ├── sql_tools.py          # NL2SQL 核心(FC 调用入口)
│   │   │   ├── analysis_tools.py     # 数据深度分析(两步 Agent 管线)
│   │   │   ├── search_tools.py       # 智谱联网搜索
│   │   │   ├── memory_tools.py       # 用户记忆读写
│   │   │   ├── rag_tools.py          # 知识库 RAG
│   │   │   ├── skill_tools.py        # 技能上下文管理
│   │   │   ├── dev_tools.py          # 开发规范手册
│   │   │   ├── system_tools.py       # 系统时间
│   │   │   └── search_providers/     # 搜索 provider 抽象
│   │   ├── nl2sql_engine.py          # NL2SQL 专用编排器(单轮模式)
│   │   ├── schema_manager.py         # PG Schema 动态推断 + Redis 缓存
│   │   ├── sql_executor.py           # 安全只读 SQL 执行器(DML/DDL 黑名单)
│   │   ├── agent_orchestrator.py     # ReAct 主循环
│   │   ├── skill_manager.py
│   │   ├── embedding_service.py      # L1+L2 混合缓存 (走智谱)
│   │   ├── cache_service.py
│   │   ├── tool_manager.py           # 工具注册中心
│   │   ├── redis_factory.py          # Redis 客户端工厂
│   │   └── kafka_producer.py         # 异步归档 producer
│   ├── workers/                      # Kafka archive worker
│   ├── models/                       # Pydantic schema
│   └── main.py                       # FastAPI app + lifespan
├── frontend/                         # Vue 3 + Element Plus
│   └── src/
│       ├── api/agent.js              # fetch 封装
│       ├── components/
│       │   ├── chat/                 # MessageBubble
│       │   └── layout/               # SessionSidebar / SettingsDrawer / SkillMarket / SystemHealth / UserSwitcher
│       ├── stores/                   # Pinia (chat / user / settings)
│       ├── views/                    # ChatView / LoginView / NotFoundView
│       ├── composables/
│       └── router/
├── tests/
│   ├── unit/                         # 6 个 (embedding / idempotency / kafka / memory / rate_limit / token)
│   ├── integration/test_api.py       # TestClient fixture
│   ├── chaos/scenarios.md            # Chaos Mesh 演练清单
│   └── load/                         # Locust 压测 + 基线报告
├── docker-compose.yml
├── Makefile
├── .env.example
├── docs/
│   ├── architecture.md               # 架构快照
│   └── superpowers/
│       ├── specs/                    # 设计 spec
│       └── plans/                    # 实施 plan
├── scripts/                          # smoke_test.py / seed.py / healthcheck.sh
└── README.md
```

---

## NL2SQL 子系统

自然语言→SQL→结果 的完整管线，安全优先设计：

| 模块 | 说明 |
|------|------|
| **SchemaManager** | 从 PG `information_schema` 动态读取表结构，缓存到 Redis(TTL 5min)，关键词匹配推断涉及表 |
| **NL2SQLEngine** | 单轮编排: 推断表→Schema→LLM 生成 SQL→执行→格式化，支持流式中间过程输出 |
| **SQLExecutor** | 安全执行: DML/DDL 黑名单拦截 + `SET TRANSACTION READ ONLY` + LIMIT 保护(1000行) + 超时 30s + 列数上限 50 |
| **NL2SQLTool** | FC 注册入口，LLM 通过 `nl2sql(question, tables?)` 调用 |
| **DataAnalysisTool** | 两步 Agent 箋: Step1 统计摘要(快速模型) → Step2 业务洞察(深度模型) |

### Text-to-SQL 子系统(`backend/text2sql/`,P6-P12 新交付)

7 步链路:实体识别 → Schema Graph 检索 → 合法 Join 规划 → SQL 生成(3B 4-bit MLX)→ SQL 安全校验(11 规则)→ EXPLAIN 成本检查 → 只读执行(`SET TRANSACTION READ ONLY`)→ 客服回复。**意图路由**(20 模板覆盖 20-40% 流量,≤500ms 跳过模型)+ 一次修复 + 降级链路。

| 子模块 | 路径 | 职责 |
|--------|------|------|
| `schemas/` | business_tables.py / runner.py | 15 张业务表 + 30+ 索引 + GIN trgm |
| `generation/` | products/customers/orders/inventory/refunds/aliases/daily_agg/orchestrator/validator.py | 百万级数据生成器(4 档)+ 一致性校验 |
| `graph/` | builder.py / metrics.py / aliases.py / exporter.py | 离线构建:信息抽取 + 52 业务指标 + 200-400 万别名 |
| `retrieval/` | hybrid_retriever / expander / path_planner / mschema / context.py | 在线检索:混合召回 + 2 跳扩展 + Dijkstra/Steiner Tree + M-Schema |
| `inference/` | mlx_backend.py / sql_extractor.py | 3B 4-bit MLX 推理(懒加载 + Mock fallback) |
| `prompts/` | builder.py / feishot.py | Prompt Builder(M-Schema + 1-3 few-shot) |
| `intent/` | router / templates / slots / render.py | 意图路由 + 20 模板签名 + 槽位提取 |
| `guard/` | sqlglot_validator / explain_checker.py | SQL 安全 11 规则 + EXPLAIN 成本预检 |
| `executors/` | readonly_executor.py | `SET TRANSACTION READ ONLY` + statement_timeout=800ms |
| `validation/` | result_validator / response_renderer.py | 结果校验 + 客服模板 |
| `observability/` | query_logger / metrics / kafka_emitter.py | query_log 落库 + Prometheus + SqlTraceEvent |
| `orchestrator.py` | 顶层 | 10 状态机(RECEIVED→...→ANSWER_RENDERED)+ 一次修复 + 降级 |

业务路由: `/api/v1/t2sql/{query, stream, feedback, health, metrics}` (5 端点,前缀 `/api/v1/t2sql`)。前端 Tab 嵌进 `ChatView`(顶部"对话"/"Text-to-SQL"切换)。

---

## P12 验收 (Text-to-SQL)

Text-to-SQL 子系统(P6-P12)已完整交付。P12 验收配套:

- **E2E 集成测试**: `tests/e2e/test_t2sql_e2e.py` — 7 个 test,覆盖状态机全链路(模板/模型/一次修复/NEED_CLARIFICATION/SQL_REJECTED/query_log/Kafka)
- **验收指标测试**: `tests/e2e/test_t2sql_acceptance.py` — 6 个 test,对照 entity 命中率/表召回/危险 SQL/P95 延迟/模板覆盖率
- **准确率评测脚本**: `scripts/eval_t2sql_accuracy.py` — 支持 dryrun / 真 PG,输出 `data/reports/t2sql_accuracy_{ts}.json`
- **Mac 跑通指南**: [`docs/text2sql/runbook.md`](docs/text2sql/runbook.md) — 12 章节,从 PG 初始化到故障排查
- **一键跑通脚本**: `bash scripts/dev_e2e_mac.sh --check`(前置检查) / `bash scripts/dev_e2e_mac.sh`(真跑全链路,30-60 分钟)

累计 73 + 13 + 5 = **91 个 text2sql 测过**。跑 `pytest tests/text2sql/ tests/e2e/test_t2sql_*.py -q` 验证。

---

## 环境变量

完整列表见 [.env.example](.env.example)。

**必填**:
- `MiniMax_API_KEY` (chat)
- `ZHIPU_API_KEY` (embedding + 联网搜索)
- `DATABASE_URL` (PG 异步连接串，默认 `postgresql+asyncpg://yunxi:yunxi_password@localhost:15432/yunxi_agent?ssl=disable`)
- `REDIS_URL` (默认 `redis://localhost:16379/0`)

**可选但推荐**:
- `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` / `LANGFUSE_BASE_URL` / `LANGFUSE_ENVIRONMENT`
  - 四个都设置才启用 LLM 观测，任一缺失则 no-op
  - 默认 region: `https://jp.cloud.langfuse.com` (日本)
- `ES_URL` (默认 `http://localhost:9200`)
- `KAFKA_ENABLED` (`false` 时 producer 静默)
- `DATA_DIR` (默认 `data/`)
- `NL2SQL_SCHEMA_CACHE_TTL` (Schema Redis 缓存 TTL，默认 300s)
- `NL2SQL_MAX_RESULT_ROWS` (查询结果行数上限，默认 1000)
- `NL2SQL_QUERY_TIMEOUT_SEC` (查询超时秒数，默认 30)

`LANGFUSE_ENVIRONMENT=production` 启动会校验必填字段，缺失直接 fail-fast。

---

## 中间件默认配置

| 中间件 | 默认值 | 作用 |
|--------|--------|------|
| RequestIdMiddleware | 全局 | 注入 `X-Request-Id` 响应头 + 计时 |
| IdempotencyMiddleware | TTL 300s, in-flight 30s | 同 `Idempotency-Key` 5min 内返缓存结果 |
| RateLimitMiddleware | 60 req/min, 路径 `/api/v1/chat` | Redis 滑动窗口 |
| CircuitBreakerMiddleware | OPEN 30s, 5 失败阈值 | 故障隔离，503 |
| GlobalExceptionMiddleware | 全局 | 兜底异常 → JSON 响应，带 trace_id |

顺序(由内到外):`GlobalException` → `Idempotency` → `RateLimit` → `CircuitBreaker` → `RequestId`

---

## 故障排查

| 现象 | 排查 |
|------|------|
| `401 Unauthorized` | JWT 缺失/过期；前端自动拦截跳 `/login`，或手动 `POST /api/v1/auth/login` 拿 token |
| `403 Forbidden` | session 归属校验失败(别人的 session_id 拒访) |
| `429 Too Many Requests` | 限流触发，等 60s 或调 `RATE_LIMIT_PER_MINUTE` |
| `503 Service Un Available` | 熔断 OPEN(后端连续失败)或限流 fail-closed；看 `X-Request-Id` 找日志 |
| SSE 一直 `data: [DONE]` 没内容 | 看后端日志 `langfuse_*` trace，或 `langfuse trace_id` 上 Langfuse Cloud 看 |
| 前端 404 | 检查 vite proxy (`frontend/vite.config.js`) 或 `VITE_API_BASE_URL` |
| 中文乱码 | DB client_encoding；`.env` 加 `?client_encoding=utf8` |
| MCP 工具没显示 | 检查 `data/mcp.json` 配置，日志看 `mcp_manager.initialize_all` |
| Kafka 不归档 | `KAFKA_ENABLED=true` 且 Kafka 容器 healthy；Kafka-UI :18080 观察 |
| Langfuse 无 trace | 检查 4 个 env 是否全设；启动日志会显示 `Langfuse 初始化完成` / `no-op` |
| NL2SQL 返回空结果 | 检查 SchemaManager 日志是否成功加载表结构；Redis 缓存是否过期 |
| NL2SQL 执行被拦截 | SQL 含 DML/DDL 关键词被黑名单拦截；只允许 SELECT/WITH 起始 |
| `MiniMax HTTP 400 unknown model` | DEFAULT_MODEL 配错，应该 `MiniMax-M3` |
| `sniffio / pyyaml / multipart / greenlet` ImportError | 装 venv 后漏装隐式依赖，见"快速开始 step 3" |

---

## 安全

- **鉴权**: JWT HS256，密钥在 `SECRET_KEY`(默认 `dev-please-change`，**生产必须改**)
- **IDOR 防护**: 所有 chat 端点强制 `user_id` + `session_id` 归属校验
- **上传**: 头像白名单(`png/jpeg/webp`) + magic bytes 嗅探 + 5MB 限制
- **CORS**: 默认 localhost dev 域名，**禁止 `*` + credentials** 组合
- **限流**: 60 req/min(可调)；超过返 503(限流 fail-closed)或 429
- **SQL 安全**: NL2SQL 只允许 SELECT(WITH)，DML/DDL 黑名单拦截 + 只读事务 + LIMIT 保护 + 超时 30s
- **Shell 工具已删除**: `SystemShellTool`(RCE 漏洞)彻底移除，不再暴露任意 shell 执行

---

## LLM 切换说明(2026-06-06)

chat 路径已从智谱 GLM-4 切到 **MiniMax-M3**(Anthropic SDK 兼容层 `/anthropic`)。

- Provider 类名 `ZhipuLLMProvider` **保留** 以避免 4 个调用方改动，内部实现已替换
- embedding **仍走智谱** `embedding-3`(跟历史 ES schema 维度对齐)
- 联网搜索 **走智谱** Web Search API
- **Function Calling 链路打通**: 走 `/anthropic` 端点(MiniMax 官方提供的 Anthropic API 兼容层)，完整支持 `tools` + `tool_use` + `tool_result` content blocks。LLM 主动调工具 → 后端执行本地工具(10 内置工具 + MCP 子进程) → 结果回传 LLM
- **上下文窗口 1,000,000**(官方文档)
- 已知依赖: backend 需装 `sniffio / pyyaml / python-multipart / greenlet`(隐式依赖)，以及 `anthropic>=0.40.0`(`requirements.txt` 已加)

---

## 性能与压测

基线报告: [tests/load/BASELINE_REPORT.md](tests/load/BASELINE_REPORT.md)
Locust 脚本: [tests/load/locustfile.py](tests/load/locustfile.py)
混沌演练: [tests/chaos/scenarios.md](tests/chaos/scenarios.md)

---

## 开发命令(`make help`)

```bash
make install   # 装 venv + npm + 拷 .env
make dev       # 并行起 BE+FE
make dev-be    # 只起后端
make dev-fe    # 只起前端
make test      # 跑 pytest
make test-cov  # 跑 pytest + 覆盖率
make lint      # ruff + 前端 lint
make fmt       # ruff format + 前端 prettier
make health    # curl 健康检查
make clean     # 清缓存 / venv / node_modules
```

---

## 完整文档索引

设计阶段产出、实施方案、运行手册、状态机说明 — 全部链齐。

### 顶层技术方案与调整说明

| 文档 | 说明 | 行数 |
|------|------|------|
| [`nosql方案.md`](nosql方案.md) | **主技术方案**(从 3210 行精炼到 642 行):Schema Graph + 意图路由 + 3B 4-bit MLX + 11 规则 SQL 校验 + `SET TRANSACTION READ ONLY`,面向项目团队阅读 | 642 |
| [`调整.md`](调整.md) | **4 大调整方向源**:Text-to-SQL 模型 3B 4-bit / MLX-LM 推理 / Mac 统一内存分档 / 意图模板高频通道 | 16 |

### Text-to-SQL 子系统运行手册(`docs/text2sql/`)

| 文档 | 章节 | 关键内容 |
|------|------|----------|
| [`docs/text2sql/runbook.md`](docs/text2sql/runbook.md) | 12 章节 | **Mac 本地跑通指南**:环境准备 → 权重下载(`scripts/download_xiyansql.sh`)→ DB 初始化 → Graph 构建 → 数据生成(4 档)→ 服务启动 → 5 端点冒烟 → 故障排查 |
| [`docs/text2sql/orchestrator.md`](docs/text2sql/orchestrator.md) | 状态机 | **10 状态流水线**`RECEIVED → NORMALIZED → GRAPH_PLANNED → SQL_GENERATED → SQL_VALIDATED → QUERY_EXECUTED → RESULT_VALIDATED → ANSWER_RENDERED`;一次修复点 + 降级路径;延迟分摊图 |
| [`docs/text2sql/generation.md`](docs/text2sql/generation.md) | 数据生成 | **百万级数据生成器**(products/customers/orders/inventory/refunds/aliases/daily_agg);Zipf 品牌分布;4 档规模(TINY/DEV/STAGING/FULL);FK/金额/时间/EAV 4 类一致性校验 |

### 实施计划

| 文档 | 说明 |
|------|------|
| [`docs/superpowers/plans/2026-06-11-data-agent-platform.md`](docs/superpowers/plans/2026-06-11-data-agent-platform.md) | 4 大方向 P1-P12 完整 plan:每阶段文件清单 + TDD 步骤 + 验收标准;按"并行程序员分工"组织 |

### 路线图

| 文档 | 说明 |
|------|------|
| [`docs/superpowers/specs/2026-06-11-data-agent-platform-design.md`](docs/superpowers/specs/2026-06-11-data-agent-platform-design.md) | 设计 spec(已交付,4 方向) |

---

## License

内部项目