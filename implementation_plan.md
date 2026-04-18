# YunxiAgent 项目概念与实施计划

本项目旨在构建一个**可追踪**、**可扩展**的 Agent 服务系统——**YunxiAgent**。系统不仅具备对话能力，还深度融合 Tool Calling（工具调用）、MCP（Model Context Protocol）、Skill（技能管理）等技术，通过“后端服务 + Web前端 / 命令行客户端”的综合架构进行展现和交互。

## 架构概览与数据流

为更清晰地展示 YunxiAgent 的各个模块职责及其交互过程，以下为项目的系统架构图与核心数据流图（MVP 阶段）。

### 1. 系统架构图 (Architecture Diagram)

```mermaid
graph TD
    classDef client fill:#e1f5fe,stroke:#01579b,stroke-width:2px;
    classDef server fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px;
    classDef engine fill:#fff3e0,stroke:#ef6c00,stroke-width:2px;
    classDef storage fill:#ede7f6,stroke:#4527a0,stroke-width:2px;

    subgraph ClientLayer ["表现层 (Client Layer)"]
        Web["Vue 3 Web UI<br>Browser"]:::client
        CLI["Python CLI<br>Terminal"]:::client
    end

    subgraph AppLayer ["应用层 (FastAPI Backend)"]
        FastAPI["FastAPI Server<br>SSE / REST"]:::server
        
        subgraph Services ["核心业务与 Agent 引擎"]
            Agent["Agent Orchestrator<br>意图分发/上下文组装"]:::server
            MCP["MCP Interface<br>模型上下文协议"]:::server
            Tools["Tool Calling<br>本地技能执行"]:::server
        end
        FastAPI --> Agent
        Agent --> MCP
        Agent --> Tools
    end

    subgraph LLMEngine ["大模型引擎"]
        Zhipu["Zhipu GLM-4.7 API<br>大本营"]:::engine
    end

    subgraph DataLayer ["数据与持久层 (后续演进)"]
        Redis[("Redis<br>会话状态/限流")]:::storage
        ES[("Elasticsearch<br>记忆检索/轨迹留存")]:::storage
    end

    %% Client to Server
    Web <--> |HTTP / SSE| FastAPI
    CLI <--> |HTTP / SSE| FastAPI

    %% Server to LLM
    Agent <--> |"API Keys / REST Stream"| Zhipu

    %% Server to Storage
    Agent -.-> |获取/保存会话| Redis
    Agent -.-> |读/写向量与日志| ES
```

### 2. 核心数据流图 - MVP 对话阶段 (Data Flow Diagram)

描述了用户发送一条消息，到最终以 SSE (Server-Sent Events) 的形式获取打字机效果响应的完整时序。

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant C as Frontend (Vue) / CLI
    participant S as FastAPI Server
    participant L as Zhipu (GLM-4.7) API
    
    U->>C: 输入问题 (e.g. "为我的产品创作...")
    C->>C: 组装历史上下文消息 (MVP 在前端维护)
    
    C->>S: POST /api/v1/chat/stream <br> {"messages": [..], "model": "glm-4.7-flash"}
    
    S->>S: 鉴权与请求校验 (Pydantic Models)
    S->>L: 发起异步流式请求<br>Authorization: Bearer ***
    
    Note over S,L: 建立 TCP 长连接等待流式响应
    
    loop Stream Generation
        L-->>S: yield chunks (JSON)
        S->>S: 包装/重组内部对象结构
        S-->>C: yield "data: {content: '当'} \n\n" (SSE 协议)
        C-->>U: UI 实时打字机渲染
    end
    
    L-->>S: [DONE]
    S-->>C: [DONE]
    C-->>U: 对话结束，等待下一次输入
```

## 目标与技术栈

*   **核心语言**: Python 3.9 (Conda)`pyt39`
*   **后端服务**: FastAPI (高性能、原生支持异步与SSE推送)
*   **Web 前端**: Vue 3 (Vite + Vue Router + TailwindCSS/ElementPlus)
*   **命令行客户端 (CLI)**: Python CLI (推荐使用 `Typer` 或 `Click` + `Rich` 呈现美观终端交互)
*   **状态与缓存**: Redis (用于持久化会话状态、上下文窗口管理、Rate limiting)
*   **持久化与检索**: Elasticsearch (用于长期记忆、知识库向量检索、Agent执行轨迹日志追踪)
*   **LLM 引擎**: 智谱 `glm-4.7-flash`（通过提供 API-Key 集成）

---

## 3. 项目文件目录结构 (Project Structure)

基于单一代码库（Monorepo）思想或紧凑的工程结构，建立在 `f:\project_for_work\yunxiAgent` 目录下:

```text
yunxiAgent/
│
├── backend/                  # FastAPI 后端服务 (核心)
│   ├── main.py               # FastAPI 应用入口
│   ├── api/                  # 路由组
│   │   └── v1/
│   │       └── chat.py       # 对话接口 (包含 SSE Streaming)
│   ├── core/                 # 核心配置与基础组件
│   │   ├── config.py         # 环境变量加载 (API Key, DB URI)
│   │   └── exceptions.py     # 全局异常处理
│   ├── services/             # 业务逻辑层
│   │   ├── llm_provider/     # LLM 接口封装 (智谱 API 对接)
│   │   ├── agent/            # Agent 核心执行逻辑 (解析意图、路由)
│   │   └── tools/            # Tool Calling 具体工具实现目录
│   ├── models/               # 数据模型 (Pydantic Schemas 用于请求/响应验证)
│   ├── utils/                # 通用工具函数 (如日志、HTTP 请求)
│   └── requirements.txt      # 后端依赖
│
├── frontend/                 # Vue 3 前端界面
│   ├── src/
│   │   ├── components/       # 可复用组件 (聊天气泡、侧边栏)
│   │   ├── views/            # 页面 (ChatView)
│   │   ├── services/         # API 封装 (Axios、EventSource)
│   │   └── App.vue           # 根组件
│   ├── package.json
│   └── index.html
│
├── cli/                      # 命令行交互工具
│   ├── main.py               # CLI 入口
│   ├── client.py             # HTTP 客户端封装 (调用 Backend)
│   └── requirements.txt      # CLI 独立依赖 (如 typer, rich, httpx)
│
├── docker-compose.yml        # (后期加入) Redis, Elasticsearch 等基础设施编排
├── README.md                 # 项目文档
└── .env                      # 统一环境变量配置 (包含智谱 API KEY)
```

---

## 4. Part 01：MVP (最小可行性产品) 设计

MVP 的目标是**打通数据流链路**：确保用户在前端或 CLI 输入文本，经过 FastAPI 后端转发给智谱大模型，模型生成的回复能够以流式（SSE）实时推送到呈现端。

### 核心功能范围 (Part 01)
1.  **后端 (FastAPI)**:
    *   搭建基础应用框架，配置 CORS（跨域）。
    *   实现智谱大模型 API 的流式调用封装（将智谱的返回流转为 FastAPI 的 `StreamingResponse`）。
    *   提供 `/api/v1/chat/stream` 接口，接收 JSON (历史消息 + 新消息)，返回 SSE (`text/event-stream`)。
2.  **前端 (Vue 3)**:
    *   极简的对话界面：一个消息列表，一个输入框+发送按钮。
    *   使用原生 `fetch` 处理流式响应或 `EventSource`/自定义解析，将返回的 token 逐字拼接到最后一条气泡中，实现打字机效果。
3.  **客户端 (CLI)**:
    *   基于 `httpx` (支持异步流) 发起 POST 请求至本地后端。
    *   在终端中流式打印返回的内容。

### 暂不实现（放入后续迭代）
*   Redis 与 ES 的引入（MVP 阶段将历史对话保存在前端组件或 CLI 内存中，每次请求携带上下文）。
*   复杂的工具调用与技能系统。
*   用户身份认证与鉴权。

---

## 5. 开发流程与项目管理

我们将采取敏捷与分层迭代的策略逐步落实系统：

- **阶段一 (Phase 1): MVP 基础通道打通 (当前目标)**
  1. 初始化代码仓库 `f:\project_for_work\yunxiAgent`。
  2. 后端：完成智谱接口封装和 FastAPI SSE 路由开发，并在本地测试（`curl` / `uvicorn`）。
  3. 前端与 CLI：完成基本工程初始化及流式对话接入联调。
  - **验收标准**: 前端和命令行均能流畅进行带有前文记忆和打字机效果的对话。

- **阶段二 (Phase 2): Agent 雏形与 Tool Calling**
  1. 在后端 `services/tools` 定义标准工具接口。
  2. 利用智谱大模型的 Function Calling 功能，让模型决定是否调用本地工具（例如：获取时间、查询天气、执行某段脚本）。
  3. 后端截获工具调用请求，执行后将结果返回给模型，最终输出给前端。

- **阶段三 (Phase 3): 记忆持久化与状态管理**
  1. 引入 Redis 集中管理多用户/多 Session 的短期上下文（Session Context）。
  2. 减轻前端携带历史记录的负担，接口改为只需传入 `session_id` 和新问题。

- **阶段四 (Phase 4): 高级技能与 MCP/ES 整合 **
  1. 引入 Elasticsearch 构建长效记忆库或知识库检索（RAG）。
  2. 定义 Model Context Protocol 标准，规范化 Agent 获取环境上下文的方式。实现“追踪”特性，记录 Agent 推理的核心逻辑与执行流以供可视化分析。

---

> [!IMPORTANT]
> ## User Review Required
> 在开始编写代码前，请检查上述设计是否符合您的预期：
> 1.  目录结构中，将 后端、前端、CLI 拆分在同一个仓库的不同子目录，您是否同意？
> 2.  MVP 阶段为了快速搭建原型，我们将暂时不连接 Redis 和 ES 等依赖组件，仅将上下文由客户端发给后端，后端作为纯业务与流式转发节点，能否接受？
> 3.  CLI 端是希望作为一个轻量级 HTTP Client 请求本地 FastAPI 服务，还是说希望能直接在 CLI 内嵌 Agent 逻辑脱离服务端运行？（目前设计为前者，即 C/S 架构，CLI 和 Vue 角色一致）。
