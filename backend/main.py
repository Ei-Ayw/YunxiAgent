"""
模块: main

功能描述: FastAPI 应用入口。
采用 Application Factory 模式创建应用实例，
注册 CORS 中间件与模块化路由，并提供健康检查接口。
"""
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# 确保项目根目录在 PYTHONPATH 中，以便识别 backend 包。
# 无论是在项目根目录运行（python -m backend.main）
# 还是在 backend/ 目录下运行（python main.py），都能正确导入。
# ---------------------------------------------------------------------------
root_path = str(Path(__file__).resolve().parent.parent)
if root_path not in sys.path:
    sys.path.insert(0, root_path)

import uvicorn
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.api.v1.chat_router import router as chat_router
from backend.api.v1.user_router import router as user_router
from backend.api.v1.skill_router import router as skill_router
from backend.core.logger import logger
from backend.core.config import settings


from contextlib import asynccontextmanager
from backend.services.mcp.manager import mcp_manager
from backend.services.skill_manager import skill_manager

from backend.services.memory.database import db
from backend.services.memory.session_cache import session_cache
from backend.services.cache_service import global_cache
from backend.services.kafka_producer import kafka_producer
from backend.api.dependencies import initialize_global_dependencies, global_history_retriever

@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- 启动阶段 ---
    logger.info("正在执行异步初始化任务...")
    # 0. 初始化数据库
    await db.initialize_tables()
    # 1. 初始化核心依赖 (工具发现、LLM、三层记忆系统)
    await initialize_global_dependencies()
    # 2. 初始化 MCP 连接 & 映射工具
    await mcp_manager.initialize_all()
    # 3. 初始化语义化技能系统
    skill_manager.reload_skills()
    # 4. 启动 Kafka 归档生产者 (B-7) —— 未启用时 no-op
    await kafka_producer.start()

    yield

    # --- 停止阶段 ---
    logger.info("正在关闭服务连接...")
    await mcp_manager.stop_all()
    # 关闭 Kafka 归档生产者 (B-7)
    await kafka_producer.stop()
    # 关闭全局缓存
    await global_cache.close()
    # 关闭限流器 Redis 连接 (B-8)
    from backend.api.rate_limiter import rate_limiter
    await rate_limiter.close()
    # 关闭幂等存储 Redis 连接 (B-9)
    from backend.api.idempotency import idempotency_store
    await idempotency_store.close()
    # 关闭 Redis 缓存
    await session_cache.close()
    # 关闭数据库连接
    await db.close()
    # 关闭 ES 连接
    if global_history_retriever:
        await global_history_retriever.close()


from backend.api.middleware import RequestIdMiddleware, GlobalExceptionMiddleware, CircuitBreakerMiddleware, RateLimitMiddleware, IdempotencyMiddleware
from backend.core.tracing import setup_tracing
from prometheus_fastapi_instrumentator import Instrumentator

def create_app() -> FastAPI:
    """
    应用工厂函数。
    """
    application = FastAPI(
        title="YunxiAgent Backend",
        description="可追踪、可扩展的 Agent 服务系统后端接口（三层记忆架构）",
        version="0.3.0",
        lifespan=lifespan
    )

    # OpenTelemetry 追踪 (C-7) —— 必须在路由注册前 instrument
    setup_tracing(application)

    # 0. 注册 Prometheus 监控 (A-13)
    Instrumentator().instrument(application).expose(application, endpoint="/metrics", tags=["监控"])

    # 1. 注册全局异常拦截
    application.add_middleware(GlobalExceptionMiddleware)
    # 2. 注册幂等中间件 (B-9) —— 挂在异常内侧，仅缓存 2xx；异常由 GE 兜底
    if settings.IDEMPOTENCY_ENABLED:
        application.add_middleware(
            IdempotencyMiddleware,
            ttl_sec=settings.IDEMPOTENCY_TTL_SEC,
            inflight_ttl=settings.IDEMPOTENCY_INFLIGHT_TTL,
        )
    # 3. 注册限流中间件 (B-8) —— 挂在熔断之内，使 429 不计入熔断失败
    if settings.RATE_LIMIT_ENABLED:
        application.add_middleware(
            RateLimitMiddleware,
            limit=settings.RATE_LIMIT_PER_MINUTE,
            window_sec=settings.RATE_LIMIT_WINDOW_SEC,
            protected_prefixes=tuple(settings.RATE_LIMIT_PATHS.split(",")),
        )
    # 4. 注册熔断降级 (B-10)
    application.add_middleware(CircuitBreakerMiddleware)
    # 5. 注册请求 ID 追踪
    application.add_middleware(RequestIdMiddleware)

    # 跨域中间件：从配置读取
    allow_origins = settings.CORS_ORIGINS
    allow_credentials = True
    
    # 解决 '*' 与 credentials=True 的互斥问题
    if "*" in allow_origins:
        allow_credentials = False
        logger.warning("CORS 探测到 '*'，已自动关闭 allow_credentials 以保证兼容性")

    application.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=allow_credentials,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 静态文件挂载：允许通过 /data/avatars 访问上传的头像
    avatar_dir = os.path.join(settings.DATA_DIR, "avatars")
    os.makedirs(avatar_dir, exist_ok=True)
    application.mount("/data/avatars", StaticFiles(directory=avatar_dir), name="avatars")

    # 注册用户模块路由
    application.include_router(
        user_router,
        prefix="/api/v1/user",
        tags=["user"],
    )

    # 注册技能与 MCP 模块路由
    application.include_router(
        skill_router,
        prefix="/api/v1/skill",
        tags=["skill"],
    )

    # 注册对话模块路由
    application.include_router(
        chat_router,
        prefix="/api/v1/chat",
        tags=["对话与 Agent 流"],
    )

    @application.get("/", tags=["健康检查"])
    def health_check():
        """服务健康检查接口，用于验证后端是否正常运行"""
        return {"status": "ok", "message": "YunxiAgent 后端服务运行中"}

    logger.info("FastAPI 应用初始化完成")
    return application


# 创建全局应用实例
app = create_app()

if __name__ == "__main__":
    # 使用 uvicorn 在开发模式下启动服务
    uvicorn.run("backend.main:app", host="0.0.0.0", port=8000, reload=True)
