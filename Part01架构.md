# YunxiAgent 项目架构与技术栈全景分析

## 1. 项目定位

**YunxiAgent** 是一个可追踪、可扩展的 Agent 服务系统，融合了 **Tool Calling**、**MCP (Model Context Protocol)**、**Semantic Skills** 三大核心机制，通过 **后端服务 + Web 前端 + CLI** 三端架构进行交互。

---

## 2. 技术栈一览

| 层级 | 技术选型 | 版本 / 备注 |
|------|---------|-------------|
| **后端框架** | FastAPI + Uvicorn | SSE 流式推送，Application Factory 模式 |
| **LLM 引擎** | 智谱 GLM-4.7 | `glm-4.7-flash`，通过 `zhipuai` SDK 对接 |
| **前端框架** | Vue 3 (Vite 8) | Script Setup + 组合式 API |
| **UI 组件库** | Element Plus | Apple 风格白色简约主题 |
| **状态管理** | Pinia | 管理会话流、用户状态、性能指标 |
| **Markdown 渲染** | markdown-it + highlight.js | 代码高亮支持 |
| **数据持久化** | SQLite + JSON 双写 | 多用户/多会话隔离 |
| **配置管理** | Pydantic Settings + `.env` | 类型安全的环境变量加载 |
| **MCP 协议** | 自研 Stdio Client | JSON-RPC 2.0 over stdin/stdout |
| **联网搜索** | DuckDuckGo + SearX 多源 Fallback | 退避重试 + 超时保护 |
| **CLI 客户端** | httpx + Rich (规划中) | 独立的 HTTP 客户端 |
| **Python** | 3.9+ (Conda `pyt39`) | |
| **Node.js** | v22.12.0 LTS | |

---

## 3. 系统架构图

```mermaid
graph TD
    classDef client fill:#e1f5fe,stroke:#01579b,stroke-width:2px
    classDef api fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px
    classDef service fill:#fff3e0,stroke:#ef6c00,stroke-width:2px
    classDef core fill:#fce4ec,stroke:#c62828,stroke-width:2px
    classDef data fill:#ede7f6,stroke:#4527a0,stroke-width:2px

    subgraph Clients ["表现层"]
        Vue["Vue 3 Web UI"]:::client
        CLI["Python CLI"]:::client
    end

    subgraph API ["API 层 (FastAPI)"]
        ChatRouter["/api/v1/chat"]:::api
        UserRouter["/api/v1/user"]:::api
        SkillRouter["/api/v1/skill"]:::api
    end

    subgraph Services ["业务服务层"]
        Orchestrator["AgentOrchestrator\nReAct 推理循环"]:::service
        ToolMgr["ToolRegistry\n自动发现引擎"]:::service
        SkillMgr["SkillManager\n语义化技能"]:::service
        MCPMgr["MCPManager\n协议网关"]:::service
        Memory["MemoryManager\n上下文管理"]:::service
    end

    subgraph Core ["核心抽象层"]
        BaseLLM["BaseLLMProvider"]:::core
        BaseTool["BaseTool"]:::core
        ZhipuImpl["ZhipuProvider"]:::core
    end

    subgraph Tools ["工具集"]
        Search["WebSearchTool"]:::service
        System["SystemTools"]:::service
        Dev["DevTools"]:::service
        RAG["RAGTools"]:::service
        MCPProxy["MCPToolProxy"]:::service
    end

    subgraph Data ["数据层"]
        SQLite[("SQLite DB")]:::data
        JSON["JSON 会话备份"]:::data
        Skills["data/skills/\nSKILL.md"]:::data
        MCPConfig["mcp_settings.json"]:::data
    end

    Vue & CLI -->|HTTP/SSE| ChatRouter & UserRouter & SkillRouter
    ChatRouter --> Orchestrator
    Orchestrator --> BaseLLM --> ZhipuImpl -->|API| LLM["智谱 GLM-4.7"]
    Orchestrator --> ToolMgr --> Tools
    Orchestrator --> Memory
    Orchestrator --> SkillMgr
    MCPMgr -->|Stdio JSON-RPC| MCPProxy
    MCPProxy --> ToolMgr
    Memory --> SQLite & JSON
    SkillMgr --> Skills
    MCPMgr --> MCPConfig
```

---

## 4. 目录结构详解

```text
yunxiAgent/
├── backend/                          # FastAPI 后端服务
│   ├── main.py                       # 应用入口 (Application Factory + Lifespan)
│   ├── api/
│   │   ├── dependencies.py           # 依赖注入：LLM、Memory、ToolRegistry 初始化
│   │   └── v1/
│   │       ├── chat_router.py        # 对话 SSE 流接口
│   │       ├── user_router.py        # 用户管理 (多用户支持)
│   │       └── skill_router.py       # 技能市场 & MCP 状态查询
│   ├── core/
│   │   ├── config.py                 # Pydantic Settings 全局配置
│   │   ├── logger.py                 # 生产级日志 (文件滚动 + 双路输出)
│   │   └── interfaces/
│   │       ├── base_llm.py           # LLM 抽象基类
│   │       └── base_tool.py          # 工具抽象基类
│   ├── services/
│   │   ├── agent_orchestrator.py     # ⭐ ReAct 推理循环核心
│   │   ├── tool_manager.py           # 工具注册中心 + 自动发现引擎
│   │   ├── skill_manager.py          # 语义化技能 (SKILL.md 热重载)
│   │   ├── llm_provider/
│   │   │   └── zhipu_provider.py     # 智谱 GLM 流式接入实现
│   │   ├── mcp/
│   │   │   ├── manager.py            # MCP Server 生命周期管理
│   │   │   └── client.py             # JSON-RPC 2.0 Stdio 客户端
│   │   ├── memory/
│   │   │   ├── memory_manager.py     # SQLite + JSON 混合持久化
│   │   │   └── database.py           # SQLite 连接与 DDL
│   │   └── tools/
│   │       ├── search_tools.py       # 联网搜索 (DDG + SearX 多源)
│   │       ├── system_tools.py       # 系统工具 (时间、天气等)
│   │       ├── dev_tools.py          # 开发辅助工具
│   │       ├── rag_tools.py          # RAG 检索工具
│   │       └── search_providers/     # 搜索后端实现
│   ├── models/
│   │   └── chat_schemas.py           # Pydantic 请求/响应模型
│   └── utils/                        # 通用工具函数
│
├── frontend/                         # Vue 3 前端
│   ├── src/
│   │   ├── App.vue                   # 根组件
│   │   ├── main.js                   # 入口 (Vue Router + Pinia + Element Plus)
│   │   ├── views/
│   │   │   └── ChatView.vue          # 主对话视图
│   │   ├── components/
│   │   │   ├── chat/
│   │   │   │   └── MessageBubble.vue # 消息气泡 (含 Markdown 渲染)
│   │   │   └── layout/
│   │   │       ├── SessionSidebar.vue    # 会话列表侧边栏
│   │   │       ├── SettingsDrawer.vue    # 设置抽屉
│   │   │       ├── SkillMarket.vue       # 技能市场面板
│   │   │       ├── SystemHealth.vue      # 系统健康监控
│   │   │       └── UserSwitcher.vue      # 多用户切换
│   │   ├── stores/
│   │   │   ├── chatStore.js          # 会话 & 消息流状态管理
│   │   │   └── userStore.js          # 用户状态管理
│   │   └── api/                      # API 封装层
│   └── vite.config.js
│
├── cli/                              # 命令行客户端
│   ├── main.py                       # CLI 入口
│   └── client.py                     # HTTP 客户端封装
│
├── data/                             # 运行时数据目录
│   ├── yunxi_agent.db                # SQLite 数据库 (28KB)
│   ├── mcp_settings.json             # MCP Server 配置
│   ├── skills/                       # 语义化技能包
│   ├── avatars/                      # 用户头像
│   └── logs/                         # 滚动日志
│
├── .env                              # 环境变量 (API Key 等)
├── DEV_STANDARDS.md                  # 开发规范手册
└── implementation_plan.md            # 项目实施计划
```

---

## 5. 核心设计模式解析

### 5.1 ReAct 推理循环 (Agent Orchestrator)

```mermaid
flowchart TD
    A["用户输入"] --> B["记录到 Memory"]
    B --> C["组装 System Prompt\n+ 动态 Skill 注入"]
    C --> D["LLM 流式推理"]
    D --> E{有工具调用?}
    E -->|是| F["并发执行工具\nasyncio.gather"]
    F --> G["记录 Observation"]
    G --> H{达到最大轮次?}
    H -->|否| D
    H -->|是| I["输出最终回答"]
    E -->|否| I
    I --> J["SSE data: DONE"]
```

- **最大推理轮次**: 5 轮
- **工具并发**: 使用 `asyncio.gather` 并行执行多个工具
- **性能指标**: 每轮记录 LLM 延迟、首 Token 时间、工具执行耗时

### 5.2 工具自注册机制 (Hermes 风格)

```mermaid
sequenceDiagram
    participant App as main.py (Lifespan)
    participant Discover as discover_tools()
    participant Module as search_tools.py
    participant Registry as ToolRegistry

    App->>Discover: 启动时调用
    Discover->>Discover: pkgutil 扫描 tools/ 目录
    Discover->>Module: importlib 动态导入
    Module->>Registry: registry.register(WebSearchTool())
    Note over Registry: 全局单例存储所有工具
```

### 5.3 MCP 协议集成

- **配置驱动**: `mcp_settings.json` 声明式配置 MCP Server
- **进程管理**: 通过 `asyncio.create_subprocess_exec` 管理子进程生命周期
- **透明代理**: `MCPToolProxy` 将 MCP 工具包装为标准 `BaseTool`，对 Agent 完全透明
- **资源回收**: Lifespan shutdown 时自动 terminate/kill 残留进程

### 5.4 语义化技能系统

- **文件夹式技能包**: `data/skills/<skill_id>/SKILL.md`
- **YAML Front-matter**: 元数据 (name, description) + Markdown 正文 (指令)
- **动态注入**: 活跃技能的指令在每次推理时注入到 System Prompt
- **热重载**: 通过 API 触发 `reload_skills()` 无需重启

---

## 6. 迭代进度状态

| 阶段 | 描述 | 状态 |
|------|------|------|
| Phase 1 | MVP 基础通道打通 (SSE 流式对话) | ✅ 完成 |
| Phase 2 | Agent 雏形 & Tool Calling | ✅ 完成 |
| Phase 3 | 记忆持久化 & 多用户隔离 | ✅ 完成 |
| Phase 4 | MCP 协议集成 | ✅ 完成 |
| Phase 5 | 语义化技能系统 | ✅ 完成 |
| Phase 6 | 联网搜索 (DDG + SearX 多源) | ✅ 完成 |
| Phase 7 | 生产级日志系统 | ✅ 完成 |
| Phase 8 | 前端 UI 精修 (Apple 风格) | ✅ 完成 |
| Phase 9-11 | 企业级重构 (会话隔离、异步工具、监控) | 🔄 进行中 |

> [!NOTE]
> 基于最新的 20 条 Git 提交记录分析，项目已经从 MVP 原型成长到具备完整 Agent 能力的系统，当前处于**企业级工程化**阶段 (Phase 9-11)。

---

## 7. 已实现的关键能力

| 能力 | 实现方式 |
|------|---------|
| **流式对话** | FastAPI SSE + 前端增量解析 |
| **ReAct 推理** | 多轮 Tool Calling 循环 |
| **工具自发现** | `pkgutil` 扫描 + 自注册 |
| **MCP 集成** | Stdio JSON-RPC + 透明代理 |
| **语义化技能** | SKILL.md 解析 + 动态 Prompt 注入 |
| **多用户隔离** | SQLite 多会话 + user_id 关联 |
| **混合持久化** | SQLite (主存) + JSON (备份可读) |
| **联网搜索** | DuckDuckGo + SearX 多源 Fallback |
| **性能监控** | LLM/工具延迟指标 → 前端仪表盘 |
| **进程管理** | MCP 子进程 PID 追踪 + 强制回收 |

---

## 8. 潜在改进方向

> [!TIP]
> 以下是基于当前代码审查识别出的主要改进方向：

### 8.1 架构层面
- **Redis 引入**: 计划中的会话状态缓存与 Rate Limiting 尚未实现
- **Elasticsearch**: RAG 知识库向量检索仍在规划阶段
- **WebSocket 替代 SSE**: 可考虑双向通信以支持实时中断/取消

### 8.2 工程化
- **`base_tool.py` 接口不一致**: 基类用 `@property @abstractmethod` 定义属性，但 `MCPToolProxy` 在 `__init__` 中使用实例属性赋值 — 存在子类覆盖冲突
- **缺少测试**: 无单元测试和集成测试目录
- **API 版本化**: 已有 `/api/v1/` 前缀，但缺少版本策略文档
- **Docker 化**: `docker-compose.yml` 在规划中但尚未创建
- **`.env` 安全**: API Key 已明文存储在 `.env` 中（已在 `.gitignore` 中排除）

### 8.3 前端
- **路由系统**: 目前仅单页面 (`ChatView`)，无路由守卫
- **错误边界**: 缺少全局错误处理
- **国际化 (i18n)**: 界面全中文，暂无多语言支持
