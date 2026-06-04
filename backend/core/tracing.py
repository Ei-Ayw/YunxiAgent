"""
模块: tracing

功能描述: OpenTelemetry 分布式追踪初始化 (C-7)。

自动插桩:
- FastAPI (路由级 span)
- Redis asyncio (缓存 / 限流 / 幂等 的底层命令)
- AsyncPG (DB 操作)
- Elasticsearch (历史检索)

手动插桩:
- AgentOrchestrator.handle_chat_stream: 覆盖整轮对话
- LLM 调用: 模型 / tokens / latency
- 工具执行: 工具名 / 耗时
- 归档链路: session_id / chunks_indexed

导出器:
- otlp (默认): gRPC 发往 Jaeger / Tempo / OTel Collector
- console: 本地调试，直接打到 stdout

环境变量 (全部走 Settings):
    OTEL_ENABLED, OTEL_SERVICE_NAME, OTEL_ENVIRONMENT,
    OTEL_EXPORTER_OTLP_ENDPOINT, OTEL_EXPORTER_TYPE
"""
from typing import Optional

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

from backend.core.config import settings
from backend.core.logger import logger


_tracer_initialized = False


def setup_tracing(app=None):
    """
    初始化 OTel TracerProvider 并启用常用 instrumentor。
    幂等：重复调用自动跳过。
    未启用时为 no-op，不影响服务启动。
    保证了这个函数被调用多少次都没关系。
    一旦初始化成功，_tracer_initialized 就会变成 True，
    后续的调用会直接 return 退出。
    这在一些可能会被多次执行启动流程的框架中非常安全。
    """
    global _tracer_initialized
    if _tracer_initialized:
        return

    if not settings.OTEL_ENABLED:
        logger.info("OpenTelemetry 未启用 (OTEL_ENABLED=false)")
        _tracer_initialized = True
        return

    # Resource 定义服务元数据
    resource = Resource.create({
        "service.name": settings.OTEL_SERVICE_NAME,
        "service.version": "0.3.0",
        "deployment.environment": settings.OTEL_ENVIRONMENT,
    })

    provider = TracerProvider(resource=resource)

    # 选择导出器
    if settings.OTEL_EXPORTER_TYPE.lower() == "console":
        exporter = ConsoleSpanExporter()
    else:
        try:
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
            exporter = OTLPSpanExporter(
                endpoint=settings.OTEL_EXPORTER_OTLP_ENDPOINT,
                insecure=True,
            )
        except ImportError:
            logger.warning("opentelemetry-exporter-otlp 未安装，降级为 Console 导出")
            exporter = ConsoleSpanExporter()

    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)

    # 自动插桩
    _instrument_fastapi(app)
    _instrument_redis()
    _instrument_asyncpg()
    _instrument_elasticsearch()

    _tracer_initialized = True
    logger.info(
        f"OpenTelemetry 已启用: service={settings.OTEL_SERVICE_NAME} "
        f"env={settings.OTEL_ENVIRONMENT} "
        f"exporter={settings.OTEL_EXPORTER_TYPE} "
        f"endpoint={settings.OTEL_EXPORTER_OTLP_ENDPOINT}"
    )


def _instrument_fastapi(app):
    if app is None:
        return
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        # /metrics 与 / 健康检查不追踪 (噪音大)
        FastAPIInstrumentor.instrument_app(app, excluded_urls="/metrics,/")
    except ImportError:
        logger.debug("跳过 FastAPI 自动插桩 (未安装)")


def _instrument_redis():
    try:
        from opentelemetry.instrumentation.redis import RedisInstrumentor
        '''
        当你在代码里执行了 RedisInstrumentor().instrument() 后：
        1、这个工具会在底层偷偷拦截（Hook） Python Redis 客户端的所有操作。
        2、当你的业务代码像平常一样调用 await redis.get("my_key") 时。
        3、工具会自动在后台帮你生成一个追踪记录，记录下：“你执行了 GET 命令、耗时了多少毫秒、有没有报错”。
        4、你的业务代码完全不需要修改，依然保持干净。
        '''
        RedisInstrumentor().instrument()
    except ImportError:
        logger.debug("跳过 Redis 自动插桩 (未安装)")


def _instrument_asyncpg():
    try:
        from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor
        AsyncPGInstrumentor().instrument()
    except ImportError:
        logger.debug("跳过 AsyncPG 自动插桩 (未安装)")


def _instrument_elasticsearch():
    try:
        from opentelemetry.instrumentation.elasticsearch import ElasticsearchInstrumentor
        ElasticsearchInstrumentor().instrument()
    except ImportError:
        logger.debug("跳过 Elasticsearch 自动插桩 (未安装)")

def get_tracer(name: str = "yunxi"):
    """
    获取 Tracer 实例，供业务代码手动打 span (追踪埋点) 使用。
    
    使用示例:
        from backend.core.tracing import get_tracer
        tracer = get_tracer("my_business_module")
        
        async def process_user_msg(msg: str):
            with tracer.start_as_current_span("ai_generation") as span:
                span.set_attribute("llm.model_name", "gpt-4")
                return await llm.chat(msg)
    """
    return trace.get_tracer(name)
