# YunxiAgent

> Vue 3 + FastAPI 全栈 AI Agent,集成 Langfuse 可观测性、MCP 工具、语义化技能、三层记忆系统。

## 🚀 Quickstart (5 分钟)

### 1. 准备环境
- **Python**: 3.11+
- **Node.js**: 20+
- **Docker / Docker Compose** (推荐,用于 PG + Redis + ES + Kafka)
- **智谱 API Key**: https://open.bigmodel.cn 注册

### 2. 拉起基础设施
```bash
docker compose up -d postgres redis
```

### 3. 复制环境变量并填入真实 Key
```bash
cp .env.example .env
# 编辑 .env,把 ZHIPU_API_KEY / LANGFUSE_* 填好
```

### 4. 后端
```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn backend.main:app --reload --port 8000
```

### 5. 前端
```bash
cd frontend
npm install
npm run dev
# 打开 http://localhost:5173
```

## 🏗 架构

```mermaid
flowchart LR
  User[浏览器/Vue 3] -->|HTTP/SSE| FastAPI
  FastAPI -->|依赖注入| Orchestrator[Agent 编排器]
  Orchestrator --> LLM[智谱 GLM-4]
  Orchestrator --> Memory[三层记忆]
  Memory -->|PG| Postgres
  Memory -->|Redis| Redis
  Memory -->|ES 检索| Elasticsearch
  Orchestrator --> Tools[MCP / 技能]
  Orchestrator --> Langfuse[(Langfuse Cloud)]
  Kafka[Kafka Archive Worker] -.->|异步归档| ES
```

数据流(单次对话):
1. 用户提交 prompt → 前端 → `/api/v1/chat/stream`
2. FastAPI 调编排器,编排器从三层记忆拼上下文
3. 智谱 LLM 流式返回 → SSE 推送前端
4. 中间件做限流 / 熔断 / 幂等 (B-8/B-9)
5. Langfuse 记录 trace + token + cost
6. Kafka 异步归档到 ES

## 📁 目录

```
yunxiAgent/
├── backend/                 # FastAPI 后端
│   ├── api/v1/             # 路由层
│   ├── core/               # 配置 / 日志 / 鉴权
│   ├── services/           # 业务编排 (memory / llm / mcp)
│   ├── models/             # Pydantic schema
│   ├── workers/            # Kafka 异步归档 worker
│   └── main.py             # FastAPI app + lifespan
├── frontend/                # Vue 3 + Element Plus 前端
│   ├── src/
│   │   ├── api/            # fetch 封装
│   │   ├── components/     # 业务组件
│   │   ├── stores/         # Pinia 状态
│   │   ├── views/          # 页面
│   │   └── router/         # Vue Router
│   └── vite.config.js
├── tests/                   # pytest 单元 / 集成
├── docker-compose.yml
├── .env.example
└── README.md
```

## ⚙️ 环境变量

完整列表见 [.env.example](.env.example)。**生产环境** 必须设置:
- `ZHIPU_API_KEY`
- `DATABASE_URL` (PG)
- `REDIS_URL`
- `LANGFUSE_*` (可选,用于可观测性)

`LANGFUSE_ENVIRONMENT=production` 时,启动会校验必填字段,缺失直接 fail-fast。

## 🛠 开发命令

```bash
# 后端 lint
ruff check backend/

# 前端 lint
cd frontend && npm run lint

# 全栈测试
cd backend && pytest -v
cd frontend && npm run test

# 健康检查
curl http://localhost:8000/api/v1/
```

## 🩹 故障排查

| 现象 | 排查 |
|------|------|
| `401 Unauthorized` | 启动时 LANGFUSE/智谱 Key 未配 |
| SSE 一直 `data: [DONE]` 没内容 | 看后端日志是否有 LLM 调用异常,看 Langfuse trace |
| 前端连不上后端 | 检查 `VITE_API_BASE_URL` 或 vite.config.js proxy 配置 |
| 中文乱码 | 检查终端 LANG,后端 .env 没有 DB encoding 问题时改 client_encoding |

## 🔐 安全

- 鉴权:`X-User-Id` header(生产应替换为 JWT)
- IDOR 防护: 所有 chat 接口强制 user 身份 + session 归属校验
- 上传: 头像扩展名白名单 + magic bytes 嗅探 + 5MB 限制
- CORS: 默认 localhost dev 域名,**禁止 `*` + credentials**

## 📄 License

内部项目
