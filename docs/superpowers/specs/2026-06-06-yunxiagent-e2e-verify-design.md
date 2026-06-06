# YunxiAgent 端到端验证 + README 全面重写 — 设计

**日期**: 2026-06-06
**作者**: Claude (brainstorming)
**状态**: 等待用户 review
**项目分支**: master @ 3ddb2c5

## 目标

三件事,按顺序:

1. **重写 README** — 把过时的 README 同步到当前代码状态,达到新人 onboarding 可用
2. **启动前后端** — uvicorn + vite 后台跑通,`make health` 200
3. **全接口测试 + 边测边修** — 覆盖 4 个 v1 路由的每个端点,失败当场修

## 任务边界

**做**:
- README 全面重写(约 250 行,新增 ~200 / 删除 ~50)
- 启动 BE+FE 验证 `make health` 200
- 12 个端点的 smoke test(写在 `scripts/smoke_test.py`)
- 失败端点就地修,每个修复 1 个 commit
- 测试期间后台进程不停(uvicorn / vite 跑整个阶段 3)

**不做**(用户没要求):
- 性能压测
- 部署文档
- 前端单元测试
- 端到端 Playwright
- 重写测试基础设施(沿用 venv + pytest 路径,不再踩 TestClient fixture 坑)

## 设计方案 A: 严格串行

### 阶段 1 — README 全面重写 (1 commit)

**目标 commit**: `docs: README 全面重写 — 同步 8 个新 commit 后的代码状态`

**当前 README 状态**(134 行,master @ 6536284 状态):
- 鉴权: `X-User-Id` 头(已过时,实际已上 JWT HS256)
- 基础设施启动: `docker compose up -d postgres redis`(漏 ES/Kafka)
- 无 Kafka UI 入口
- 健康检查: `curl /api/v1/`(实际 404)
- 限流/熔断/幂等只一句带过
- 缺接口列表
- 缺 Langfuse region 差异
- 缺 MCP 配置文件说明

**新 README 结构**(目标约 250 行):

```
# YunxiAgent
> 一句话定位
> 状态徽章: master @ 3ddb2c5
## 特性(6-8 条 bullet)
## 快速开始(5 分钟)
  - 前置依赖 / 拉基础设施栈 / 配 .env / 启后端 / 启前端
## 架构(mermaid 重画,加 Kafka→ES 异步归档箭头)
## 数据流
  - 单轮对话(同 README 旧版)
  - 异步归档(Kafka → Kafka Archive Worker → ES)
## 目录树
  - 增 backend/core/interfaces/ backend/services/memory/
  - 增 backend/api/idempotency.py backend/api/rate_limiter.py
  - 删 cli/ k8s/ (上轮 chore 已删)
## API 列表(表格,12 个端点)
  - 标 method / path / 鉴权 / 描述
## 环境变量
  - 必填(ZHIPU_API_KEY / DATABASE_URL / REDIS_URL)
  - 可选(Langfuse 4 个 / Kafka / 限流)
  - .env.example 全量链接
## 中间件默认配置
  - 限流: 60 req/min
  - 熔断: 30s open / 5 失败阈值
  - 幂等: 5min TTL
  - RequestId: 全局注入
## 故障排查表(8 行)
  - 401 / 403 → JWT 失效/缺失
  - 429 → 限流
  - 503 → 熔断 open / 限流 fail-closed
  - SSE 无内容 → 后端日志 + Langfuse
  - 中文乱码 → DB client_encoding
  - 前端 404 → vite proxy / VITE_API_BASE_URL
  - MCP 工具未显示 → data/mcp.json
  - Kafka 不消费 → KAFKA_ENABLED 与 docker 状态
## 安全
  - JWT HS256 / IDOR / 上传白名单 / CORS 策略
## 性能与压测
  - 指向 tests/load/BASELINE_REPORT.md
## 开发命令(make help)
## License
```

**验证标准**:
- `git diff README.md` 至少 +200 / -50 行
- 所有 12 个 v1 端点都有提及
- 鉴权、基础设施、中间件三块与代码完全一致
- mermaid 流程图含 Kafka 异步归档箭头

**Readme 涉及的关键引用**(阶段 1 不实际调,但要列清,阶段 3 验证):
- `backend/api/v1/auth_router.py` — JWT 登录
- `backend/api/v1/user_router.py` — 用户/会话/头像
- `backend/api/v1/skill_router.py` — 技能/MCP
- `backend/api/v1/chat_router.py` — 聊天(普通 + SSE)
- `backend/api/dependencies.py` — `get_current_user` JWT 依赖
- `backend/api/middleware.py` — 中间件链
- `backend/core/config.py` — 环境变量

### 阶段 2 — 启动前后端

**目标**: BE (uvicorn :8000) + FE (vite :5173) 后台跑通

**步骤**:
1. 验证 `backend/.venv` 存在;不存在则 `make install`
2. `uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000` (后台, capture stdout 到 logs/uvicorn.log)
3. `cd frontend && npm run dev -- --host 0.0.0.0 --port 5173` (后台, capture stdout 到 logs/vite.log)
4. 轮询 `curl http://localhost:8000/` 和 `curl http://localhost:5173/` 直到 200(最多 60s)
5. `make health` 验证两个端口都通

**预期坑**:
- venv 缺失 → `make install` 装 100+ 依赖
- 前端 `node_modules` 缺失 → `cd frontend && npm install`
- Langfuse 初始化阻塞 → 看一下 `_safe_setup` 日志
- ES 索引未建 → 看 ES 启动日志,确定 autocreate 位置
- 端口被占 → `lsof -i :8000` / `lsof -i :5173` + 杀进程

**后台任务管理**:
- 用 Bash tool 的 `run_in_background: true`
- 拿到 task_id 后用 TaskOutput 轮询
- 阶段 3 结束前不 TaskStop
- 阶段 3 全部跑通后,顺序 TaskStop 收尾

### 阶段 3 — 全接口测试 + 边测边修

**测试入口**: 新建 `scripts/smoke_test.py`,独立于 `tests/`,绕过 pytest fixture 路径。
- 用 `httpx.Client` 或 `httpx.AsyncClient`
- 12 个端点一个一个跑
- 失败抛异常 + 打印 traceback + 退出码非 0
- 阶段 3 跑通后再考虑是否纳入 CI

**测试矩阵**:

| # | 路由 | 方法 | 端点 | 预期 | 关键校验 |
|---|------|------|------|------|----------|
| 1 | auth | POST | /api/v1/auth/login | 200 | 返回 JWT token |
| 2 | user | GET | /api/v1/user/sessions | 200 | 数组,可能空 |
| 3 | user | GET | /api/v1/user/avatars | 200 | 数组,可能空 |
| 4 | user | POST | /api/v1/user/avatars | 200/201 | 上传后能 GET 出来 |
| 5 | user | DELETE | /api/v1/user/clear-sessions | 200 | 删完后 GET 为空 |
| 6 | user | PATCH | /api/v1/user/api-key | 200 | 设置/清除 |
| 7 | skill | GET | /api/v1/skill/list | 200 | 数组,SKILL.md 扫描结果 |
| 8 | skill | POST | /api/v1/skill/reload | 200 | 重载后数量变化或不变 |
| 9 | skill | GET | /api/v1/skill/mcp-status | 200 | servers 数组 + connected 字段 |
| 10 | chat | GET | /api/v1/chat/stream-test | 200 | SSE: 至少 1 个 ping 帧 |
| 11 | chat | POST | /api/v1/chat/stream | 200 | SSE: text / trace / [DONE] 至少 1 个 |
| 12 | misc | GET | /docs 或 /openapi.json | 200 | FastAPI 自动生成 |

**SSE 测试方法**:
```python
with httpx.stream("POST", url, json=payload, headers=auth_headers, timeout=30) as r:
    for line in r.iter_lines():
        if not line: continue
        if line.startswith("data:"):
            chunk = line[5:].strip()
            if chunk == "[DONE]": break
            # 解析 event
```

**修复循环**(每个失败端点):
1. 看 uvicorn 日志(读 logs/uvicorn.log)
2. 看 HTTP 响应 body
3. 定位代码:`backend/api/v1/<router>.py` / `backend/services/<service>.py`
4. 修代码 + ruff format
5. `--reload` 自动重启,或手动重启
6. 重跑 smoke_test.py 对应端点
7. 跑通后 `git add -p` + commit(`fix(<area>): <描述>`)
8. 进下一个端点

**已知风险点**(可能踩的坑,提前记):
- 之前的 test fixture 跟 TestClient 不兼容,沿用 venv + 直接 import 路径
- Langfuse 真实网络 → 如果 .env 没配,no-op 不影响功能;但首次 LLM 调用若没装 zhipuai SDK 会 ImportError
- MCP 启动可能慢 / 失败(memory_tools 上轮改过 user_id ctx 强制);这是 user_id_ctx.get() 取不到时的 fallback
- JWT 登录如果 demo 用户是硬编码,要用 .env 里的 SECRET_KEY

**收口标准**:
- 12 个端点全通
- SSE 至少 1 个 text event 流出
- `scripts/smoke_test.py` 可重跑
- 修复 commits 按"小步、单一职责、含 P0/P1 标签"原则
- 后台 uvicorn/vite 在阶段 3 收尾时 TaskStop,日志保留

## 范围之外(显式不做)

- 性能压测(locust): 不在任务范围
- 部署到生产: 不在任务范围
- 前端单测: 不在任务范围
- Playwright E2E: 不在任务范围
- 任何对 `tests/integration/test_api.py` 的修复(上轮已 reset,不在本轮)

## 假设

- 用户希望我现场 commit(8 个 commit 节奏的延续)
- 后端依赖 .env 中的 ZHIPU_API_KEY 真实可调 LLM(已配)
- Langfuse 配的是日本 region(`jp.cloud.langfuse.com`),README 需要反映
- 本地 5 个 docker 容器已起(已确认 healthy)
- 修改不主动推远端(用户没明说就只本地 master 推进)

## 风险与缓解

| 风险 | 缓解 |
|------|------|
| uvicorn 启动后 Langfuse 卡住 | 启动时 30s 拉不到 /health 就 TaskStop 看日志 |
| 真实 LLM 调用 token 消耗 | 阶段 3 用 1-2 条短 prompt 验证 SSE |
| MCP server 启动失败 | smoke_test 中 mcp-status 期望 503 也要返回结构化响应 |
| README 写得太长反而难用 | 控制在 250 行,每节都有目的 |
| smoke_test.py 自己写错 | 阶段 3 跑通后,作为后续回归用 |
| 修复连环 commit 太多 | 阶段 3 收口时按"原子化"原则重读,合并能合并的 |

## 时间预算(预估)

- 阶段 1 README: 15-20 分钟
- 阶段 2 启动: 5-10 分钟(如果 venv 已有)/ 30+ 分钟(如果 install)
- 阶段 3 测+修: 30-90 分钟(取决于失败数量)
- 总计: 1-2 小时

## 完成后产出

- `README.md` 全面重写(1 commit)
- `scripts/smoke_test.py` 新增(1 commit)
- 1-5 个 `fix(...)` commits(按需,原子化)
- 后台进程停掉
- 给用户一份 12 端点全通的报告 + 修复清单
