"""
模块: config

功能描述: 全局配置管理。基于 Pydantic BaseSettings 从 .env 文件中
加载运行时配置项（API Key、模型名称等），供整个后端服务统一引用。
"""
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import AliasChoices, Field
from pathlib import Path

# 获取项目根目录（当前文件位于 yunxiAgent/backend/core/config.py，向上三级即根目录）
BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    """应用全局配置，字段值优先从 .env 文件读取，其次取默认值"""

    # 智谱大模型 API 密钥 (保留: embedding 仍走智谱)
    ZHIPU_API_KEY: str = ""
    # MiniMax 大模型 API 密钥 (2026-06-06 LLM 切换: chat 改走 MiniMax-M3)
    MiniMax_API_KEY: str = ""
    # LLM 默认模型标识
    DEFAULT_MODEL: str = "MiniMax-M3"
    # MiniMax API 端点(走 Anthropic 兼容层 /anthropic,该层完全支持 tools + tool_use + tool_result)
    # 2026-06-06 之前曾切到 /v1/responses (OpenAI Responses),实测该端点不开放 FC,改用 /anthropic
    # 注意: anthropic SDK 会自动在 base_url 后拼 /v1/messages,所以 base_url 要带 /anthropic
    MiniMax_BASE_URL: str = "https://api.minimaxi.com/anthropic"
    MiniMax_ANTHROPIC_PATH: str = "/v1/messages"
    # 持久化存储目录（使用绝对路径，避免受启动目录影响）
    DATA_DIR: str = str(BASE_DIR / "data")
    # 语义化技能目录 (基于 SKILL.md 的文件夹)
    SKILLS_DIR: str = str(BASE_DIR / "data" / "skills")
    # Skills 路由与按需加载
    SKILL_ROUTING_ENABLED: bool = True
    SKILL_ROUTING_MAX_CANDIDATES: int = 3
    SKILL_ROUTED_MAX_TOKENS_TOTAL: int = 1200
    SKILL_CONTEXT_TTL_SEC: int = 900
    SKILL_CONTEXT_CACHE_MAX_ITEMS: int = 64
    SKILL_ROUTING_MIN_SCORE: int = 1

    # Agent 默认系统提示词
    DEFAULT_SYSTEM_PROMPT: str = "你是由云熙开发的强大 Agent 助手。请遵循 ReAct 思路通过工具回答问题。"

    # 日志配置
    LOG_LEVEL: str = "INFO"
    LOG_DIR: str = "data/logs"

    # 安全配置
    CORS_ORIGINS: list[str] = ["*"]

    # ======================== JWT 认证配置 (P0-2) ========================
    # HS256 共享密钥(生产环境必须通过 SECRET_KEY 环境变量覆盖)
    SECRET_KEY: str = "dev-please-change"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 60

    # 联网搜索（智谱 Web Search API）
    ZHIPU_WEB_SEARCH_URL: str = "https://open.bigmodel.cn/api/paas/v4/web_search"
    ZHIPU_WEB_SEARCH_ENGINE: str = "search_std"
    ZHIPU_WEB_SEARCH_INTENT: bool = False
    ZHIPU_WEB_SEARCH_COUNT: int = 10
    ZHIPU_WEB_SEARCH_RECENCY_FILTER: str = "noLimit"
    ZHIPU_WEB_SEARCH_CONTENT_SIZE: str = "medium"
    ZHIPU_WEB_SEARCH_TIMEOUT_SEC: float = 15.0

    # 兼容旧版多源搜索配置（已废弃）
    SEARCH_PROVIDERS_ORDER: str = "ddg,searx"
    SEARX_BASE_URLS: str = "https://paulgo.io;https://priv.au;https://searx.be"

    # ======================== 记忆系统配置 ========================
    # Token 预算配置
    TOKEN_WINDOW_SIZE: int = 8192        # 模型上下文窗口大小
    TOKEN_MAX_OUTPUT: int = 1500         # LLM 输出预留 Token 数
    TOKEN_SYSTEM_PROMPT: int = 600       # 系统提示词预算
    TOKEN_USER_MEMORY: int = 400         # 用户偏好记忆预算
    TOKEN_RECENT_TURNS: int = 2000       # 近期会话窗口预算
    TOKEN_CURRENT_INPUT: int = 500       # 当前用户输入预算

    # 用户记忆配置
    USER_MEMORY_DIR: str = "data/user_memory"
    USER_MEMORY_MAX_LINES: int = 200     # 用户记忆最大行数
    USER_MEMORY_MAX_LINE_LENGTH: int = 200  # 每行最大字符数

    # 向量化与 Embedding 配置
    EMBEDDING_MODEL: str = "embedding-3"  # 智谱 Embedding 模型
    # 智谱 LLM HTTP 超时（秒），给 4096 tokens 流留余量
    ZHIPU_LLM_TIMEOUT_SEC: int = 60
    # ========== P0-3 新增：LLM 分阶段超时 + 重试退避 ==========
    ZHIPU_CONNECT_TIMEOUT_SEC: int = 5   # TCP connect 超时
    # 2026-06-06: MiniMax 推理慢,read 30s 太短易超时;默认 120s 容纳流式 + 长推理
    ZHIPU_READ_TIMEOUT_SEC: int = 120
    ZHIPU_LLM_MAX_RETRIES: int = 2      # LLM 重试次数(从 3 降为 2,避免 189s 等待)
    ZHIPU_LLM_RETRY_BACKOFF: float = 1.5  # 指数退避基数(秒)

    # ========== P0-2 新增：活跃会话分布式锁 ==========
    ACTIVE_SESSION_LOCK_TTL_SEC: int = 1800  # 30 分钟自动过期,防泄漏

    # ========== P0-6 新增:PostgreSQL 连接池 ==========
    POSTGRES_POOL_SIZE: int = 20  # SQLAlchemy pool_size,与 max_overflow 共同决定并发上限

    # ========== P0-5 新增:历史消息分页 ==========
    SESSION_HISTORY_DEFAULT_LIMIT: int = 200  # chat_router 默认 limit
    SESSION_HISTORY_MAX_LIMIT: int = 1000     # 防爆内存上限

    # Elasticsearch 配置
    ES_URL: str = "http://localhost:9200"
    ES_INDEX_PREFIX: str = "yunxi_memory"  # ES 索引前缀

    # 数据库配置
    DATABASE_URL: str = "postgresql+asyncpg://yunxi:yunxi_password@localhost:5432/yunxi_agent"
    
    # Redis 配置
    REDIS_MODE: str = "standalone"                     # standalone | cluster
    REDIS_URL: str = "redis://localhost:6379/0"        # standalone 用
    REDIS_CLUSTER_NODES: str = "localhost:7001,localhost:7002,localhost:7003,localhost:7004,localhost:7005,localhost:7006"  # cluster 用 (任一节点即可发现拓扑)
    SESSION_CACHE_TTL: int = 3600  # 活跃会话缓存 1 小时

    # 限流配置 (B-8)
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_PER_MINUTE: int = 60                    # 每分钟最大请求数
    RATE_LIMIT_WINDOW_SEC: int = 60                    # 滑动窗口秒数
    RATE_LIMIT_PATHS: str = "/api/v1/chat"             # 保护路径前缀，逗号分隔

    # 幂等配置 (B-9)
    IDEMPOTENCY_ENABLED: bool = True
    IDEMPOTENCY_TTL_SEC: int = 300                     # 响应快照缓存时长 (5 分钟)
    IDEMPOTENCY_INFLIGHT_TTL: int = 30                 # in-flight 锁时长

    # Kafka 配置 (B-7 异步归档)
    KAFKA_ENABLED: bool = True                        # 未开启时回落 retriever 直调
    KAFKA_BOOTSTRAP_SERVERS: str = "localhost:9092"
    KAFKA_ARCHIVE_TOPIC: str = "memory.archive"
    KAFKA_ARCHIVE_DLQ: str = "memory.archive.dlq"
    KAFKA_CONSUMER_GROUP: str = "yunxi-archive-worker"
    KAFKA_MAX_RETRY: int = 3                           # 消费失败重试次数，超过进入 DLQ

    # Langfuse LLM 可观测性（Cloud SaaS）
    # 三个变量全部设置时启用；任一缺失则进入 no-op 模式
    # LANGFUSE_HOST 兼容旧命名；LANGFUSE_BASE_URL 为新标准命名
    LANGFUSE_PUBLIC_KEY: str = ""
    LANGFUSE_SECRET_KEY: str = ""
    LANGFUSE_HOST: str = Field(
        default="https://cloud.langfuse.com",
        validation_alias=AliasChoices("LANGFUSE_BASE_URL", "LANGFUSE_HOST"),
    )
    LANGFUSE_SERVICE_NAME: str = "yunxi-agent"
    LANGFUSE_ENVIRONMENT: str = "dev"
    # 部署版本：优先读 LANGFUSE_RELEASE env；fallback 到 git short SHA
    LANGFUSE_RELEASE: str = ""
    # trace 采样率 0.0~1.0；1.0 = 全量
    LANGFUSE_SAMPLE_RATE: float = 1.0
    # 是否在 client 层启用 PII 脱敏
    LANGFUSE_MASK_PII: bool = True
    # 成本货币换算：1 USD = ? CNY（Langfuse 假设 USD，我们用 ¥ 算的 cost 要除以这个）
    USD_CNY_RATE: float = 7.2

    # 历史记忆检索配置
    MEMORY_CHUNK_SIZE: int = 512          # 文本分块大小 (tokens)
    HISTORY_RETRIEVAL_TOP_K: int = 5      # 最终返回的检索结果数
    HISTORY_RETRIEVAL_CANDIDATES: int = 20  # 粗召回候选数
    TIME_DECAY_LAMBDA: float = 0.01       # 时间衰减因子

    # 指向项目根目录的 .env 文件
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


# 全局单例配置对象，在模块加载时即完成初始化
settings = Settings()
