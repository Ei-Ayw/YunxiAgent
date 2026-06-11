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
import asyncio
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.api.v1.chat_router import router as chat_router
from backend.api.v1.user_router import router as user_router
from backend.api.v1.skill_router import router as skill_router
from backend.api.v1.auth_router import router as auth_router
from backend.api.v1.t2sql_router import router as t2sql_router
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
    # 0. 初始化 Langfuse 客户端（env 缺失时 no-op）
    # 必须在 db.initialize_tables 之前,这样建表期间的 langfuse_span 也能正确接入 trace
    from backend.core.langfuse import init_langfuse
    init_langfuse()
    # 1. 初始化数据库
    await db.initialize_tables()
    # 1b. 初始化 Text-to-SQL 业务表 + Graph/Metric/Alias 库
    from backend.text2sql.schemas.runner import ensure_business_tables
    await ensure_business_tables()
    # 2. 初始化核心依赖 (工具发现、LLM、三层记忆系统)
    await initialize_global_dependencies()
    # 3. 初始化 MCP 连接 & 映射工具
    await mcp_manager.initialize_all()
    # 4. 初始化语义化技能系统
    skill_manager.reload_skills()
    # 5. 启动 Kafka 归档生产者 (B-7) —— 未启用时 no-op
    await kafka_producer.start()
    # 6. P3: 启动 FlywheelConsumer (消费 sql.trace / feedback.events)
    try:
        from backend.services.kafka_consumer import FlywheelConsumer
        from backend.services.feedback_scorer import upload_feedback_score
        # P4 会注入 on_sql_trace_event;若该符号不存在则仅启用 feedback 通道
        on_sql = None
        try:
            from backend.training.dataset_builder import on_sql_trace_event as on_sql
        except ImportError:
            pass

        async def _on_fb(ev):
            await upload_feedback_score(ev)

        async def _on_sql(ev):
            if on_sql is not None:
                await on_sql(ev)

        flywheel_consumer = FlywheelConsumer(
            on_sql_trace=_on_sql, on_feedback=_on_fb,
        )
        app.state.flywheel_consumer = flywheel_consumer
        app.state.flywheel_task = asyncio.create_task(
            flywheel_consumer.start(), name="flywheel-consumer"
        )
    except Exception as _e:
        logger.debug(f"FlywheelConsumer 启动失败(降级): {_e}")

    yield

    # --- 停止阶段 ---
    logger.info("正在关闭服务连接...")
    # P3: 停止 FlywheelConsumer
    fc = getattr(app.state, "flywheel_consumer", None)
    if fc is not None:
        fc.stop()
    task = getattr(app.state, "flywheel_task", None)
    if task is not None:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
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
    # 最后 flush Langfuse 缓冲的 trace（必须在所有 span end 之后）
    try:
        from backend.core.langfuse import flush_langfuse
        flush_langfuse()
    except Exception as e:
        logger.warning(f"flush_langfuse 失败(已吞): {e}")


from backend.api.middleware import RequestIdMiddleware, GlobalExceptionMiddleware, CircuitBreakerMiddleware, RateLimitMiddleware, IdempotencyMiddleware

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

    # 1. 注册全局异常拦截
    application.add_middleware(GlobalExceptionMiddleware)
    # 2. 注册幂等中间件 (B-9) —— 挂在异常外侧（add_middleware 顺序倒序执行,先 add 的在最外层）;
    #    GlobalExceptionMiddleware 异常时也要返回幂等缓存(否则 5xx 被 GE 接管,无法重放)
    if settings.IDEMPOTENCY_ENABLED:
        application.add_middleware(
            IdempotencyMiddleware,
            ttl_sec=settings.IDEMPOTENCY_TTL_SEC,
            inflight_ttl=settings.IDEMPOTENCY_INFLIGHT_TTL,
        )
    # 3. 注册限流中间件 (B-8) —— 挂在熔断外侧，使限流先于熔断判断(限流是预期行为,不应计入熔断失败)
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
    # P3-BBBB1: 关闭 StaticFiles 目录索引,即便有人塞了 index.html 也不会被渲染
    # html=False 防止 SPA 误命中,check_dir=False 防止目录不存在时抛错
    application.mount(
        "/data/avatars",
        StaticFiles(directory=avatar_dir, html=False, check_dir=False),
        name="avatars",
    )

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

    # P0-2: 注册认证路由
    application.include_router(
        auth_router,
        prefix="/api/v1/auth",
        tags=["auth"],
    )

    # P10: Text-to-SQL 业务路由
    application.include_router(
        t2sql_router,
        prefix="/api/v1/t2sql",
        tags=["text2sql"],
    )

    @application.get("/", tags=["健康检查"])
    async def health_check():
        """
        服务健康检查接口，用于验证后端是否正常运行。
        P0-5:依赖错误详情进 logger.exception,响应体只返 db:"error"。
        """
        checks: dict = {}
        overall_ok = True

        # DB ping
        try:
            await db.fetch_one("SELECT 1 AS ok")
            checks["db"] = "ok"
        except Exception:
            logger.exception("health_check: DB ping 失败")
            checks["db"] = "error"
            overall_ok = False

        # Redis ping
        try:
            redis_client = await session_cache.get_client()
            await redis_client.ping()
            checks["redis"] = "ok"
        except Exception:
            logger.exception("health_check: Redis ping 失败")
            checks["redis"] = "error"
            overall_ok = False

        payload = {
            "status": "ok" if overall_ok else "degraded",
            "message": "YunxiAgent 后端服务运行中" if overall_ok else "依赖不健康",
            "checks": checks,
        }
        # 依赖不健康时返回 503,便于 K8s/负载均衡做 readiness 判断
        from fastapi.responses import JSONResponse
        return JSONResponse(
            status_code=200 if overall_ok else 503,
            content=payload,
        )

    logger.info("FastAPI 应用初始化完成")
    return application


# 创建全局应用实例
app = create_app()

if __name__ == "__main__":
    # 使用 uvicorn 在开发模式下启动服务
    uvicorn.run("backend.main:app", host="0.0.0.0", port=8000, reload=True)
