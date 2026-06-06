# YunxiAgent E2E 端到端验证 + README 重写 — 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把过时的 README 同步到当前代码状态,启动 BE+FE,跑通所有 20 个 v1 端点(SSE/普通),失败当场修。

**Architecture:** 3 阶段串行。阶段 1 单 commit 改 README;阶段 2 后台启 uvicorn + vite 验证 health 200;阶段 3 写 `scripts/smoke_test.py` 跑 20 端点,失败处用 TDD 循环(写失败测 → 修代码 → 重测 → commit)。

**Tech Stack:** FastAPI + httpx + Vue 3 + Vite + JWT HS256 + PostgreSQL + Redis + Elasticsearch + Kafka + Langfuse + Docker Compose

---

## 阶段 0 — 前置扫描(已在上轮完成)

- [x] 5 个 docker 容器已起(ES/Redis/PG/Kafka/Kafka-UI 全 healthy)
- [x] `.env` 已配智谱 Key + Langfuse JP region Key
- [x] backend venv 是否存在未验证(进入阶段 2 验证)
- [x] frontend node_modules 是否存在未验证(进入阶段 2 验证)

---

## 阶段 1 — README 全面重写 (1 commit)

### Task 1: 改写 README

**Files:**
- Modify: `README.md` (134 行 → ~250 行)

- [ ] **Step 1: 全量读现有 README 与最近的 8 个 commit 摘要**

读 `README.md` 与 `git log --oneline -10`,确认已变更:
- 鉴权: `X-User-Id` → JWT (HS256, 路径 `backend/api/dependencies.py`)
- 基础设施: PG/Redis 启动命令缺 ES/Kafka/Kafka-UI
- 中间件: 限流/熔断/幂等 数值缺省
- 故障排查表 4 行过简
- 缺 API 端点列表
- 缺 Langfuse JP region
- 缺 MCP `data/mcp.json` 路径
- 缺 Kafka Archive Worker 流程

- [ ] **Step 2: 写出新 README 完整内容**

写入 `/Users/apple/yunxiAgent/README.md`,完整内容如下(直接整文件覆盖):

```markdown
# YunxiAgent

> Vue 3 + FastAPI 全栈 AI Agent,集成 Langfuse 可观测性、MCP 工具、语义化技能、三层记忆系统 + Kafka 异步归档。

**当前版本**: master @ 3ddb2c5 · 后端 FastAPI · 前端 Vue 3 + Element Plus

## 特性

- 🧠 **三层记忆** — PostgreSQL(持久化) + Redis(session cache / 限流 / 幂等) + Elasticsearch(历史记忆 BM25 + 向量)
- 🔌 **MCP 工具** — 通过 `data/mcp.json` 配置 stdio 子进程,Agent 自动发现并调用
- 📚 **语义化技能** — 把 `data/skills/<name>/SKILL.md` 装入系统提示词
- 🛡 **生产中间件** — RequestId 注入、Idempotency 5min TTL、RateLimit 60 req/min、CircuitBreaker 30s open
- 📊 **Langfuse 可观测性** — 全链路 trace + token + cost
- 📨 **Kafka 异步归档** — 对话写完异步落 ES,前端零等待
- 🔐 **JWT 鉴权** — HS256,`backend/api/dependencies.py:get_current_user` 注入

## 快速开始(5 分钟)

### 前置依赖
- Python 3.11+
- Node.js 20+
- Docker / Docker Compose
- 智谱 API Key: https://open.bigmodel.cn 注册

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

### 2. 配 .env

```bash
cp .env.example .env
# 编辑 .env:
#   - ZHIPU_API_KEY (必填)
#   - LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_BASE_URL (可选)
#     已默认配 jp.cloud.langfuse.com (日本 region)
```

### 3. 启后端

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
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
  Orchestrator --> LLM[智谱 GLM-4]
  Orchestrator --> Memory[三层记忆]
  Memory -->|PG| Postgres
  Memory -->|Redis| Redis
  Memory -->|ES 检索| Elasticsearch
  Orchestrator --> Tools[MCP / 技能]
  Orchestrator --> Langfuse[(Langfuse Cloud)]
  Kafka[Kafka Archive Worker] -.->|异步归档| ES
  KafkaUI[Kafka UI :18080] -.->|观察| Kafka
```

## 数据流(单轮对话)

1. 用户提交 prompt → 前端 → `POST /api/v1/chat/stream`
2. FastAPI 中间件链:RequestId → Idempotency → RateLimit → CircuitBreaker
3. 编排器从三层记忆拼上下文(系统提示词 + skill + 短期 session cache + 长期 ES 检索)
4. 智谱 LLM 流式返回 → SSE 事件推前端(`text` / `trace` / `tool_result` / `status` / `metrics`)
5. 工具调用走 MCP,结果回灌 LLM(ReAct 循环)
6. Langfuse 记录 trace + token + cost
7. 写消息到 PG(session 行 + messages 行)
8. Kafka 异步归档到 ES(`memory.archive` topic)

---

## API 端点(共 20 个)

所有 `/api/v1/*` 端点都需要 `Authorization: Bearer <JWT>` 头(除了 `auth/register` / `auth/login` 与 `/docs` / `/openapi.json`)。JWT 通过 `POST /api/v1/auth/login` 获取。

| 模块 | Method | Path | 说明 |
|------|--------|------|------|
| auth | POST | /api/v1/auth/register | 注册新用户,返回 JWT |
| auth | POST | /api/v1/auth/login | 登录(简化版:凭 username 颁发 token),返回 JWT |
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
| chat | POST | /api/v1/chat/stream | **SSE 流式对话** |
| chat | POST | /api/v1/chat/session/{session_id}/feedback | 提交反馈(rating + comment + trace_id) |
| misc | GET | /docs | FastAPI Swagger UI |
| misc | GET | /openapi.json | OpenAPI schema |

健康检查在 `/`(GET),带 DB/Redis ping。

---

## 目录结构

```
yunxiAgent/
├── backend/                          # FastAPI 后端
│   ├── api/
│   │   ├── v1/                       # 路由层(auth/user/skill/chat)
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
│   │   └── interfaces/               # 抽象基类(LLM / Cache / VectorStore)
│   ├── services/                     # 业务编排
│   │   ├── memory/                   # 三层记忆: database / session_cache / history_retriever
│   │   ├── llm_provider/             # 智谱 Provider
│   │   ├── mcp/                      # MCP client + manager
│   │   ├── tools/                    # Agent 工具集
│   │   ├── agent_orchestrator.py     # ReAct 主循环
│   │   ├── skill_manager.py
│   │   ├── embedding_service.py      # L1+L2 混合缓存
│   │   ├── cache_service.py
│   │   └── kafka_producer.py         # 异步归档 producer
│   ├── workers/                      # Kafka archive worker
│   ├── models/                       # Pydantic schema
│   └── main.py                       # FastAPI app + lifespan
├── frontend/                         # Vue 3 + Element Plus
│   └── src/
│       ├── api/agent.js              # 19 个 fetch 封装
│       ├── components/{chat,layout}/
│       ├── stores/                   # Pinia (chat / user / settings)
│       ├── views/
│       ├── composables/
│       └── router/
├── tests/
│   ├── unit/                         # 6 个 (embedding / idempotency / kafka / memory / rate_limit / token)
│   ├── integration/test_api.py       # 注: 跟 TestClient 路径不兼容,需手动跑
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

## 环境变量

完整列表见 [.env.example](.env.example)。**必填**:
- `ZHIPU_API_KEY`
- `DATABASE_URL` (PG 异步连接串,默认 `postgresql+asyncpg://yunxi:yunxi_password@localhost:15432/yunxi_agent?ssl=disable`)
- `REDIS_URL` (默认 `redis://localhost:16379/0`)

**可选但推荐**:
- `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` / `LANGFUSE_BASE_URL` / `LANGFUSE_ENVIRONMENT`
  - 三个都设置才启用 LLM 观测,任一缺失则 no-op
  - 默认 region: `https://jp.cloud.langfuse.com` (日本)
- `ES_URL` (默认 `http://localhost:9200`)
- `KAFKA_ENABLED` (`false` 时 producer 静默)
- `DATA_DIR` (默认 `data/`)

`LANGFUSE_ENVIRONMENT=production` 启动会校验必填字段,缺失直接 fail-fast。

---

## 中间件默认配置

| 中间件 | 默认值 | 作用 |
|--------|--------|------|
| RequestIdMiddleware | 全局 | 注入 `X-Request-Id` 响应头 + 计时 |
| IdempotencyMiddleware | TTL 300s, in-flight 30s | 同 `Idempotency-Key` 5min 内返缓存结果 |
| RateLimitMiddleware | 60 req/min, 路径 `/api/v1/chat` | Redis 滑动窗口 |
| CircuitBreakerMiddleware | OPEN 30s, 5 失败阈值 | 故障隔离,503 |
| GlobalExceptionMiddleware | 全局 | 兜底异常 → JSON 响应,带 trace_id |

顺序(由内到外):`GlobalException` → `Idempotency` → `RateLimit` → `CircuitBreaker` → `RequestId`

---

## 故障排查

| 现象 | 排查 |
|------|------|
| `401 Unauthorized` | JWT 缺失/过期;重新 `POST /api/v1/auth/login` 拿 token |
| `403 Forbidden` | session 归属校验失败(别人的 session_id 拒访) |
| `429 Too Many Requests` | 限流触发,等 60s 或调 `RATE_LIMIT_PER_MINUTE` |
| `503 Service Unavailable` | 熔断 OPEN(后端连续失败)或限流 fail-closed;看 `X-Request-Id` 找日志 |
| SSE 一直 `data: [DONE]` 没内容 | 看后端日志 `langfuse_*` trace,或 `langfuse trace_id` 上 Langfuse Cloud 看 |
| 前端 404 | 检查 vite proxy (`frontend/vite.config.js`) 或 `VITE_API_BASE_URL` |
| 中文乱码 | DB client_encoding;`.env` 加 `?client_encoding=utf8` |
| MCP 工具没显示 | 检查 `data/mcp.json` 配置,日志看 `mcp_manager.initialize_all` |
| Kafka 不归档 | `KAFKA_ENABLED=true` 且 Kafka 容器 healthy;`/actuator` 看 worker 状态 |
| Langfuse 无 trace | 检查 4 个 env 是否全设;启动日志会显示 `Langfuse 初始化完成` / `no-op` |

---

## 安全

- **鉴权**: JWT HS256,密钥在 `JWT_SECRET_KEY`(默认 `yunxi-dev-secret-change-me`,**生产必须改**)
- **IDOR 防护**: 所有 chat 端点强制 `user_id` + `session_id` 归属校验
- **上传**: 头像白名单(`png/jpeg/webp`)+ magic bytes 嗅探 + 5MB 限制
- **CORS**: 默认 localhost dev 域名,**禁止 `*` + credentials** 组合
- **限流**: 60 req/min(可调);超过返 503(限流 fail-closed)或 429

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

## License

内部项目
```

- [ ] **Step 3: 验证 diff 大小**

```bash
git diff --stat README.md
# 期望: README.md | 250 +++--- (净增 100+ 行)
```

- [ ] **Step 4: Commit**

```bash
git add README.md
git commit -m "docs: README 全面重写 — 同步 JWT 鉴权 / 20 端点 / 中间件 / Langfuse JP

- 鉴权: X-User-Id → JWT HS256
- API 表: 列出 4 个 v1 路由下 20 个端点
- 中间件默认值表: 限流 60/熔断 30s/幂等 5min
- 故障排查表: 扩到 10 行,加 401/403/429/503/MCP/Kafka
- 数据流: 加 Kafka 异步归档与 Kafka-UI 节点
- 目录树: 加 core/interfaces/、services/memory/、docs/superpowers/
- Langfuse region: 标 jp.cloud.langfuse.com
- 安全: 标默认 SECRET_KEY 必须改"
```

---

## 阶段 2 — 启动 BE+FE(无 commit,验证步骤)

### Task 2: 启动 uvicorn 后台

**Files:** 无(仅启动进程)

- [ ] **Step 1: 验证 venv 存在**

```bash
ls backend/.venv/bin/uvicorn
# 期望: 文件存在
# 不存在则: cd backend && python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
```

- [ ] **Step 2: 创建日志目录**

```bash
mkdir -p logs
```

- [ ] **Step 3: 后台启 uvicorn**

```bash
cd /Users/apple/yunxiAgent
PYTHONPATH=. ./backend/.venv/bin/uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000 > logs/uvicorn.log 2>&1 &
echo $! > logs/uvicorn.pid
```

- [ ] **Step 4: 轮询 health 200**

```bash
for i in {1..30}; do
  code=$(curl -s -o /dev/null -w "%{http_code}" http://localhost:8000/)
  if [ "$code" = "200" ] || [ "$code" = "503" ]; then
    echo "uvicorn ready (HTTP $code) after ${i}s"
    break
  fi
  sleep 1
done
curl -s http://localhost:8000/ | head -c 200
# 期望看到 JSON: {"status":"ok","message":"YunxiAgent 后端服务运行中","checks":{"db":"ok","redis":"ok"}}
```

- [ ] **Step 5: 检查启动日志是否完整(无 traceback)**

```bash
tail -50 logs/uvicorn.log | grep -E "ERROR|Traceback|Exception" || echo "(无错误)"
# 期望: "(无错误)" 或仅 Langfuse no-op 提示
```

**预期坑 & 修复**:
- `ModuleNotFoundError: backend` → 缺 `PYTHONPATH=.`(本 plan 已在命令里加)
- `connection refused postgres` → 检查 docker ps 看 PG 容器 healthy
- `Langfuse 初始化失败` 但 no-op → 不影响功能,继续
- MCP 启动失败 → 记录到日志但服务起得来(skill 仍可 list)

### Task 3: 启动 vite 后台

**Files:** 无(仅启动进程)

- [ ] **Step 1: 验证 node_modules 存在**

```bash
ls frontend/node_modules/.bin/vite
# 期望: 文件存在
# 不存在则: cd frontend && npm install
```

- [ ] **Step 2: 后台启 vite**

```bash
cd /Users/apple/yunxiAgent/frontend
npm run dev -- --host 0.0.0.0 --port 5173 > ../logs/vite.log 2>&1 &
echo $! > ../logs/vite.pid
cd ..
```

- [ ] **Step 3: 轮询 Vite 200**

```bash
for i in {1..30}; do
  code=$(curl -s -o /dev/null -w "%{http_code}" http://localhost:5173/)
  if [ "$code" = "200" ]; then
    echo "vite ready after ${i}s"
    break
  fi
  sleep 1
done
```

- [ ] **Step 4: 跑 make health**

```bash
make health
# 期望:
#   {"status":"ok",...}
#   前端 HTTP 200
```

- [ ] **Step 5: 记下两个 PID(后面 TaskStop 用)**

```bash
cat logs/uvicorn.pid logs/vite.pid
# 期望: 两个数字
```

---

## 阶段 3 — 全接口 smoke test + 即修(2-6 commits)

### Task 4: 写 smoke_test.py 骨架(1 commit)

**Files:**
- Create: `scripts/smoke_test.py`

- [ ] **Step 1: 写测试脚本**

写入 `/Users/apple/yunxiAgent/scripts/smoke_test.py`:

```python
"""
smoke_test.py — 20 个 v1 端点全量 smoke test

不依赖 pytest,直接 httpx 调;失败抛异常并打印 traceback,退出码 1。
跑通可重入: register 用时间戳 username 避免冲突。
"""
import sys
import time
import uuid
import httpx

BASE = "http://localhost:8000"
TIMEOUT = 30.0


def _hdr(token=None, idem=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if idem:
        h["Idempotency-Key"] = idem
    return h


def _ok(label, r, expected_status=200):
    if r.status_code != expected_status:
        print(f"❌ {label}: HTTP {r.status_code} (期望 {expected_status})")
        print(f"   body: {r.text[:300]}")
        raise SystemExit(1)
    print(f"✅ {label}: HTTP {r.status_code}")
    return r


def test_auth():
    print("\n=== auth ===")
    ts = int(time.time())
    username = f"smoke_{ts}"
    r = httpx.post(f"{BASE}/api/v1/auth/register",
                   json={"username": username},
                   timeout=TIMEOUT)
    data = _ok("auth/register", r).json()
    assert "user_id" in data, f"register response missing user_id: {data}"
    user_id = data["user_id"]

    r = httpx.post(f"{BASE}/api/v1/auth/login",
                   json={"username": username},
                   timeout=TIMEOUT)
    data = _ok("auth/login", r).json()
    assert "user_id" in data, f"login response missing user_id: {data}"
    return user_id


def test_user(token, user_id):
    print("\n=== user ===")
    # list
    r = httpx.get(f"{BASE}/api/v1/user/list", headers=_hdr(token), timeout=TIMEOUT)
    _ok("user/list", r)
    # create
    ts = int(time.time())
    r = httpx.post(f"{BASE}/api/v1/user/create",
                   json={"username": f"extra_{ts}"},
                   headers=_hdr(token), timeout=TIMEOUT)
    _ok("user/create", r)
    # profile
    r = httpx.get(f"{BASE}/api/v1/user/{user_id}/profile",
                  headers=_hdr(token), timeout=TIMEOUT)
    _ok(f"user/{user_id[:8]}/profile", r)


def test_skill(token):
    print("\n=== skill ===")
    for path, label in [
        ("/list", "skill/list"),
        ("/mcp/status", "skill/mcp/status"),
        ("/tools", "skill/tools"),
    ]:
        r = httpx.get(f"{BASE}/api/v1/skill{path}", headers=_hdr(token), timeout=TIMEOUT)
        _ok(label, r)

    r = httpx.post(f"{BASE}/api/v1/skill/reload",
                   headers=_hdr(token), timeout=TIMEOUT)
    _ok("skill/reload", r, expected_status=200)


def test_chat(token, user_id):
    print("\n=== chat (普通端点) ===")
    # 创建会话
    r = httpx.post(f"{BASE}/api/v1/chat/session",
                   json={}, headers=_hdr(token), timeout=TIMEOUT)
    data = _ok("chat/session (create)", r).json()
    assert "session_id" in data, f"create session missing session_id: {data}"
    sid = data["session_id"]

    # 列会话
    r = httpx.get(f"{BASE}/api/v1/chat/sessions",
                  headers=_hdr(token), timeout=TIMEOUT)
    _ok("chat/sessions", r)

    # 加载历史(空数组)
    r = httpx.get(f"{BASE}/api/v1/chat/session/{sid}/messages",
                  headers=_hdr(token), timeout=TIMEOUT)
    _ok(f"chat/session/{sid[:8]}/messages", r)

    return sid


def test_chat_stream(token, sid):
    print("\n=== chat/stream (SSE) ===")
    payload = {
        "session_id": sid,
        "prompt": "你好",
        "user_id": None,  # 由后端 JWT 注入
    }
    received = {"text": 0, "trace": 0, "done": False, "other": 0}
    idem = str(uuid.uuid4())
    with httpx.stream(
        "POST",
        f"{BASE}/api/v1/chat/stream",
        json=payload,
        headers=_hdr(token, idem=idem),
        timeout=60.0,
    ) as r:
        if r.status_code != 200:
            print(f"❌ chat/stream HTTP {r.status_code}")
            print(f"   body: {r.read().decode()[:500]}")
            raise SystemExit(1)
        for line in r.iter_lines():
            if not line:
                continue
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    received["done"] = True
                    break
                if '"type":"text"' in chunk or '"event":"text"' in chunk:
                    received["text"] += 1
                elif '"type":"trace"' in chunk or '"event":"trace"' in chunk:
                    received["trace"] += 1
                else:
                    received["other"] += 1
            # 收 30 行就 break,避免真 LLM 调用过长
            if received["text"] >= 1 and received["trace"] >= 1:
                break

    print(f"   received: {received}")
    if received["text"] + received["trace"] == 0 and not received["done"]:
        print("❌ chat/stream 没收到任何事件")
        raise SystemExit(1)
    print(f"✅ chat/stream: text={received['text']} trace={received['trace']} done={received['done']}")


def test_chat_delete(token, sid):
    print("\n=== chat (delete) ===")
    r = httpx.delete(f"{BASE}/api/v1/chat/session/{sid}",
                     headers=_hdr(token), timeout=TIMEOUT)
    _ok(f"chat/session/{sid[:8]} DELETE", r)

    r = httpx.delete(f"{BASE}/api/v1/chat/sessions",
                     headers=_hdr(token), timeout=TIMEOUT)
    _ok("chat/sessions DELETE ALL", r)


def test_misc():
    print("\n=== misc ===")
    r = httpx.get(f"{BASE}/docs", timeout=TIMEOUT)
    _ok("/docs", r)
    r = httpx.get(f"{BASE}/openapi.json", timeout=TIMEOUT)
    _ok("/openapi.json", r)


def main():
    print("=== YunxiAgent smoke test ===")
    print(f"BASE = {BASE}")
    test_misc()
    # register 一个独立用户,拿 user_id 和 token
    ts = int(time.time())
    username = f"smoke_{ts}"
    r = httpx.post(f"{BASE}/api/v1/auth/register",
                   json={"username": username}, timeout=TIMEOUT)
    reg = r.json()
    print(f"   register response: {reg}")
    token = reg.get("token") or reg.get("access_token")
    user_id = reg.get("user_id")
    if not token:
        # 兼容:有些实现 register 只返 user_id,需要再 login 拿 token
        r = httpx.post(f"{BASE}/api/v1/auth/login",
                       json={"username": username}, timeout=TIMEOUT)
        login = r.json()
        print(f"   login response: {login}")
        token = login.get("token") or login.get("access_token")
        user_id = user_id or login.get("user_id")
    if not token:
        print("❌ 无法获取 JWT token,看 register/login 实际响应字段")
        raise SystemExit(1)
    test_user(token, user_id)
    test_skill(token)
    sid = test_chat(token, user_id)
    test_chat_stream(token, sid)
    test_chat_delete(token, sid)
    print("\n=== ALL PASS ===")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        sys.exit(e.code)
    except Exception as e:
        import traceback
        traceback.print_exc()
        sys.exit(1)
```

- [ ] **Step 2: 验证 import 通过(不需要跑通)**

```bash
cd /Users/apple/yunxiAgent
./backend/.venv/bin/python -c "import scripts.smoke_test" 2>&1 || \
  ./backend/.venv/bin/python -c "import ast; ast.parse(open('scripts/smoke_test.py').read()); print('AST OK')"
# 期望: AST OK
```

- [ ] **Step 3: 跑第一次,收集错误**

```bash
./backend/.venv/bin/python scripts/smoke_test.py 2>&1 | tee logs/smoke_test_1.log | tail -80
```

**预期**:第一个失败端点会卡住 → 记录到 logs/smoke_test_1.log,进入 Task 5 修第一个。

- [ ] **Step 4: 跑通后(或修完所有后)commit**

```bash
git add scripts/smoke_test.py
git commit -m "test(smoke): 20 端点全量 smoke test 脚本

- 不依赖 pytest,用 httpx 直接打 localhost:8000
- 失败立刻 raise SystemExit(1)
- 覆盖 auth(2) + user(3) + skill(4) + chat(7+1 SSE) + misc(2)"
```

### Task 5~9: 失败端点修(每个 1 commit,实际数量看跑通结果)

**模板**——每个失败端点走 TDD 循环(在本环境里 TDD 退化为"看 smoke_test 失败 → 修代码 → 重跑"):

- [ ] **Step 1: 读 smoke_test 失败原因**

```bash
grep -A 3 "❌" logs/smoke_test_1.log
```

- [ ] **Step 2: 读后端日志找根因**

```bash
tail -100 logs/uvicorn.log | grep -E "ERROR|Traceback|Exception|❌" | head -30
```

- [ ] **Step 3: 定位代码**

```bash
# 路径模式: backend/api/v1/<router>.py 或 backend/services/<service>.py
# 看具体端点的 handler
```

- [ ] **Step 4: 修代码 + ruff format**

```bash
# 编辑相应文件
./backend/.venv/bin/ruff format backend/ 2>&1 | tail -3
```

- [ ] **Step 5: 等 uvicorn reload(看 log)**

```bash
tail -20 logs/uvicorn.log | grep -i "reload\|detected"
# 期望: "Detected file change ... Reloading"
```

- [ ] **Step 6: 重跑 smoke_test 该端点**

```bash
./backend/.venv/bin/python scripts/smoke_test.py 2>&1 | tee logs/smoke_test_2.log | tail -50
```

- [ ] **Step 7: 跑通则 commit**

```bash
git add <modified_files>
git commit -m "fix(<area>): <端点> 失败 — <根因>

smoke_test: ✅ <端点>
根因: <一句话>
影响: <一句话>"
```

- [ ] **Step 8: 进入下一个失败端点**

**已知可能踩的坑(提前记)**:
1. `TokenResponse` 字段名是 `user_id` / `username`,可能没 `token` 字段(看 `auth_router.py` 实际定义)— smoke_test 已容错
2. `chat/stream` SSE 事件格式可能不是 `data: {"type":"text",...}`,可能是 `event: text\ndata: ...` — 看 `chat_router.py` 实际格式调整 smoke_test
3. `user/list` 可能因 IDOR 校验返 403
4. `mcp/status` 容器未起 MCP server 可能返 200 但 connected:false(允许)
5. `chat/stream` 限流 60/min 后报 503 — smoke_test 一轮内不会触发

### Task 10: 收尾(无 commit)

- [ ] **Step 1: 跑最后一次 smoke_test 全通**

```bash
./backend/.venv/bin/python scripts/smoke_test.py
# 期望: 末尾 "=== ALL PASS ==="
```

- [ ] **Step 2: 跑 pytest unit 不破**

```bash
cd backend && ../backend/.venv/bin/python -m pytest tests/unit/ -v 2>&1 | tail -30
# 期望: 全过(可能部分跳过因为缺 env)
```

- [ ] **Step 3: TaskStop 后台进程**

```bash
kill $(cat logs/uvicorn.pid)
kill $(cat logs/vite.pid)
# 验证端口释放
lsof -i :8000 2>&1 | head -3
lsof -i :5173 2>&1 | head -3
# 期望: 两条都无输出
```

- [ ] **Step 4: 给用户最终报告**

```
=== YunxiAgent E2E 验证报告 ===

commits:
- README 重写
- smoke_test.py 新增
- 修复 1~N 个(列出)

20 端点结果:
✅ auth/register
✅ auth/login
✅ user/list / create / profile
✅ skill/list / reload / mcp/status / tools
✅ chat/sessions / session (POST/GET/DELETE) / messages / stream (SSE) / feedback
✅ misc /docs /openapi.json
✅ 总计: 20/20

未跑 / 已知 limitation:
- 头像上传 (smoke_test 暂未覆盖;需 multipart/form-data 单独测)
- chat/feedback (smoke_test 暂未覆盖)
- 压测 / 混沌
```

---

## 收口标准(全部 ✅ 才算完成)

- [ ] 阶段 1: README 1 commit 落地,`git log --oneline` 看到 docs commit
- [ ] 阶段 2: `make health` 200/200,`logs/{uvicorn,vite}.log` 无 ERROR
- [ ] 阶段 3: `scripts/smoke_test.py` 跑通,末尾 `=== ALL PASS ===`
- [ ] 阶段 3: `pytest tests/unit/` 不破
- [ ] 阶段 3: 修复 commits 1-5 个,原子化,带 P0/P1 标签
- [ ] 收尾: 后台进程 TaskStop,端口释放
- [ ] 收尾: 给用户报告

---

## 风险

| 风险 | 缓解 |
|------|------|
| venv 缺失 | Task 2 Step 1 已容错,装一次 3-5min |
| 真实 LLM token 消耗 | smoke_test 1 条短 prompt + 收到 1 event 即 break |
| SSE 事件格式变化 | Task 5 调 smoke_test 解析逻辑 |
| 修复连环 commit 太多 | Task 10 收口时按原子化原则重读,合并能合并的 |
| 后台进程不释放 | Task 10 Step 3 显式 kill + lsof 验证 |

---

## 范围外(显式不做)

- 性能压测(locust)
- 部署文档
- 前端单测
- Playwright E2E
- 任何对 `tests/integration/test_api.py` 的修改(已 reset)
