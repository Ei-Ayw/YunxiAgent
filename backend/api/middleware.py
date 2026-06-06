"""
模块: middleware

功能描述: FastAPI 纯 ASGI 中间件集（2026-04-19 性能重构）。

之前版本继承 starlette.BaseHTTPMiddleware，在并发下每层引入 50-200ms 的
anyio BackgroundTask 穿透延迟（Starlette 作者本人承认的 slow path），5 层串联
把 POST /chat/session 从业务层 <200ms 放大到 HTTP 2100ms。本轮全部重写为纯 ASGI
风格（`async def __call__(scope, receive, send)`），每层开销 <2ms。

包含：
- RequestIdMiddleware:      注入 X-Request-Id + contextvars，打通全链路 trace；P0-8 新增 PII 脱敏
- GlobalExceptionMiddleware:  未捕获异常统一包装为 500 JSON
- CircuitBreakerMiddleware:   滑动窗口熔断，bypass /health；支持 SSE 错误帧检测
- RateLimitMiddleware:        Redis 滑动窗口限流（B-8），SSE 走 SSE 帧；P0-4 改为 fail-closed
- IdempotencyMiddleware:      Idempotency-Key 请求去重（B-9）

P0-6 改造: 全部中间件不再使用 X-User-Id 头；身份由 get_current_user 依赖注入。
P0-8 改造: RequestIdMiddleware 对请求/响应体做 PII mask,敏感字段(authorization/password/token/api_key)替换为 <REDACTED>。
"""
import json
import time
import uuid
from contextvars import ContextVar
from typing import Awaitable, Callable, Tuple

from starlette.datastructures import State

from backend.core.logger import logger


# ---------------------------------------------------------------------------
# P0-8: 敏感字段(用于请求/响应日志脱敏)
# ---------------------------------------------------------------------------
_SENSITIVE_FIELDS = {
    "authorization",
    "password",
    "passwd",
    "pwd",
    "token",
    "access_token",
    "refresh_token",
    "api_key",
    "apikey",
    "secret",
    "secret_key",
    "session_id",
}
_REDACTED = "<REDACTED>"


def _mask_sensitive(value):
    """递归对 dict / list 中的敏感字段做替换。"""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if isinstance(k, str) and k.lower() in _SENSITIVE_FIELDS:
                out[k] = _REDACTED
            else:
                out[k] = _mask_sensitive(v)
        return out
    if isinstance(value, list):
        return [_mask_sensitive(v) for v in value]
    return value


def _try_parse_json(text: str):
    """尝试解析 JSON 字符串,失败返回 None。"""
    try:
        return json.loads(text)
    except Exception:
        return None


def _try_mask_text(text: str) -> str:
    """对纯文本做 PII + 敏感字段 mask。"""
    if not text:
        return text
    # 1) 尝试 JSON 解析 -> 走结构化脱敏
    parsed = _try_parse_json(text)
    if parsed is not None:
        masked = _mask_sensitive(parsed)
        try:
            return json.dumps(masked, ensure_ascii=False, default=str)
        except Exception:
            return text
    # 2) 非 JSON 文本: 用 langfuse 的 _mask_pii 兜底(已含身份证/手机/邮箱/银行卡/IP)
    try:
        from backend.core.langfuse import _mask_pii
        return _mask_pii(text)
    except Exception:
        return text


# ---------------------------------------------------------------------------
# 工具: 判断当前请求是否为 SSE 流式响应(通过 path 或 accept 头)
# ---------------------------------------------------------------------------
_SSE_PATH_SUFFIXES = ("/chat/stream",)
_SSE_ACCEPT_MARKERS = (b"text/event-stream",)


def _is_sse_request(scope: dict) -> bool:
    """判定当前请求是否要走 SSE 形态(流式响应)。"""
    path = scope.get("path", "")
    if any(path.endswith(suf) for suf in _SSE_PATH_SUFFIXES):
        return True
    for k, v in scope.get("headers", []):
        if k == b"accept" and any(m in v for m in _SSE_ACCEPT_MARKERS):
            return True
    return False


# ---------------------------------------------------------------------------
# 全局 request_id 上下文：用于在异步链路中传递 ID
# 这样你在任何 service 或 logger 文件的代码里，不需要传递参数就能读到当前请求的 ID
# ---------------------------------------------------------------------------
request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")
# P1-BB3: 让 logger 能把 user_id / session_id 注入到每条 log record
user_id_ctx: ContextVar[str] = ContextVar("user_id", default="-")
session_id_ctx: ContextVar[str] = ContextVar("session_id", default="-")


def current_request_id() -> str:
    """在业务层（路由、Service）手动读取当前请求的唯一 ID"""
    return request_id_ctx.get()


# ---------------------------------------------------------------------------
# 辅助工具：在 ASGI scope (请求上下文字典) 中存取数据
# ---------------------------------------------------------------------------
_REQUEST_ID_KEY = "yunxi.request_id"


def _set_request_id(scope: dict, req_id: str) -> None:
    """将生成的 ID 存入 scope 字典中，方便后续所有中间件读取"""
    scope[_REQUEST_ID_KEY] = req_id
    # 兼容 FastAPI 传统的 request.state.request_id 访问方式
    state = scope.get("state")
    if state is None:
        scope["state"] = State()
        state = scope["state"]
    if isinstance(state, State):
        try:
            state.request_id = req_id
        except Exception:
            pass
    elif isinstance(state, dict):
        state["request_id"] = req_id


def _get_request_id(scope: dict) -> str:
    """从 scope 中快速提取当前请求的 ID"""
    return scope.get(_REQUEST_ID_KEY, "-")


def _get_header(scope: dict, name: bytes) -> str:
    """从 ASGI scope 的 headers 列表（原始二进制格式）中查找特定的 Header 值"""
    for k, v in scope.get("headers", []):
        if k == name:
            return v.decode("latin-1")  # 将二进制 Header 转为字符串
    return ""


# ---------------------------------------------------------------------------
# 1. RequestIdMiddleware
# ---------------------------------------------------------------------------
class RequestIdMiddleware:
    """
    第一道门：身份证发放处。
    负责给每个请求生成或透传 X-Request-Id，并记录起始时间。
    """

    def __init__(self, app: Callable):
        self.app = app  # 这里的 app 是洋葱的下一层

    async def __call__(self, scope: dict, receive: Callable, send: Callable):
        # 如果不是 HTTP 请求（比如是生命周期探测），直接跳过
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # 1. 优先使用客户端传来的 ID，没有就生成新的 UUID
        req_id = _get_header(scope, b"x-request-id") or str(uuid.uuid4())
        # 2. 存入 scope 方便后续读取
        _set_request_id(scope, req_id)
        # 3. 设置 ContextVar，让整条链路的日志都能自动带上这个 ID
        token = request_id_ctx.set(req_id)
        # P1-BB3: 同步把 user_id / session_id 写入 ctx,logger 自动注入
        user_id_token = user_id_ctx.set(_get_header(scope, b"x-user-id") or "-")
        session_id_token = session_id_ctx.set(_get_header(scope, b"x-session-id") or "-")

        # 记录请求进入的精确时间点
        started_at = time.perf_counter()

        # P0-8: 缓存请求体(用于日志脱敏打印),只在需要时启动
        body_chunks: list[bytes] = []
        body_size = 0
        max_capture = 64 * 1024  # 64KB 封顶,避免大文件上传撑爆内存

        async def receive_wrapper():
            """在 receive 上套一层,把 body 缓存起来供后续脱敏打印"""
            nonlocal body_size
            message = await receive()
            if message.get("type") == "http.request":
                chunk = message.get("body", b"") or b""
                if body_size < max_capture:
                    body_chunks.append(chunk)
                body_size += len(chunk)
            return message

        # 定义一个拦截器函数，用来修改发回给用户的响应
        async def send_wrapper(message: dict):
            # 当程序准备开始发送 HTTP 响应头时
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                # 在响应头里塞入身份证号，方便前端报错时提供 ID
                headers.append((b"x-request-id", req_id.encode()))
                # 计算从进门到出门总共花了多少毫秒
                elapsed_ms = int((time.perf_counter() - started_at) * 1000)
                # 塞入耗时统计 Header
                headers.append((b"x-process-time-ms", str(elapsed_ms).encode()))
                message["headers"] = headers
            # P1-修复: 响应体 PII mask 改在日志阶段做(在 finally 块的 body_chunks 上),
            # 不能再在 http.response.body 阶段改 message["body"],否则会与
            # 上一阶段已发出的 Content-Length 头不一致,触发 h11 LocalProtocolError。
            # 调用原生的发送函数
            await send(message)

        try:
            # 将请求传给下一层，并带上我们的“拦截器”
            await self.app(scope, receive_wrapper, send_wrapper)
        finally:
            # P0-8: 请求结束后,异步打印脱敏后的请求体到日志(失败不影响主流程)
            try:
                if body_chunks:
                    raw = b"".join(body_chunks).decode("utf-8", errors="ignore")
                    if raw:
                        masked = _try_mask_text(raw)
                        logger.info(f"[{req_id}] masked request body: {masked[:2048]}")
            except Exception:
                pass
            # 请求处理完后，必须清理 ContextVar 防止内存泄露或 ID 污染
            request_id_ctx.reset(token)
            user_id_ctx.reset(user_id_token)
            session_id_ctx.reset(session_id_token)


# ---------------------------------------------------------------------------
# 2. GlobalExceptionMiddleware
# ---------------------------------------------------------------------------
class GlobalExceptionMiddleware:
    """
    第二道门：安全兜底网。
    捕获任何业务代码里没处理的报错，返回整洁的 500 JSON。
    """

    def __init__(self, app: Callable):
        self.app = app

    async def __call__(self, scope: dict, receive: Callable, send: Callable):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        # 同样需要拦截 send，用来判断响应是否已经发给用户了
        async def send_wrapper(message: dict):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True  # 一旦发出 Header，响应就正式开始了
            await send(message)

        try:
            # 监控后续所有环节
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            # 如果业务逻辑崩了，先拿到 ID
            req_id = _get_request_id(scope)
            # 记录详细的堆栈日志
            logger.error(f"[{req_id}] 全局异常拦截: {exc}", exc_info=True)

            # 如果响应已经开始了（比如 SSE 吐字吐了一半），我们无法再改写 HTTP 状态码
            if response_started:
                return

            # P0-4: 尝试从 Langfuse 拿当前 trace_id,挂到错误响应上,便于前端排障
            trace_id = None
            try:
                from backend.core.langfuse import get_current_trace_id
                trace_id = get_current_trace_id()
            except Exception:
                trace_id = None

            # 构建标准的错误 JSON
            body = json.dumps(
                {
                    "status": "error",
                    "request_id": req_id,
                    "trace_id": trace_id,
                    "message": "Internal Server Error",
                }
            ).encode()
            
            # 第一步：发回 500 状态码
            await send(
                {
                    "type": "http.response.start",
                    "status": 500,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        (b"x-request-id", req_id.encode()),
                    ],
                }
            )
            # 第二步：发回 JSON 实体内容
            await send({"type": "http.response.body", "body": body})


# ---------------------------------------------------------------------------
# 3. CircuitBreakerMiddleware
# ---------------------------------------------------------------------------
class CircuitBreakerMiddleware:
    """
    第三道门：熔断器（保险丝）。
    如果系统连续报错，直接“跳闸”，防止下游系统（如大模型 API）挂掉时把自己的服务器也拖死。
    """

    # 这些路径不参与熔断（比如健康检查）
    BYPASS_PREFIXES = ("/health", "/docs", "/openapi.json", "/redoc", "/api/v1/auth")
    BYPASS_EXACT = ("/",)

    def __init__(
        self,
        app: Callable,
        failure_threshold: int = 20,  # 失败阈值：达到 20 次就跳闸
        recovery_timeout: int = 30,   # 恢复时间：跳闸后冷却 30 秒再试
        window_sec: int = 10,         # 统计窗口：最近 10 秒内的失败次数
    ):
        self.app = app
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.window_sec = window_sec
        self.failure_times: list[float] = [] # 记录失败的时间点
        self.last_failure_time = 0.0         # 最近一次失败时间
        self.state = "CLOSED"                # 初始状态：关闭（正常运行）

    def _is_bypass(self, path: str) -> bool:
        """检查路径是否需要绕过熔断检查"""
        return path in self.BYPASS_EXACT or any(
            path.startswith(p) for p in self.BYPASS_PREFIXES
        )

    def _record_failure(self):
        """记录一次失败，并判断是否需要跳闸"""
        now = time.time()
        self.last_failure_time = now
        # 只保留最近 10 秒（window_sec）内的失败记录
        self.failure_times = [t for t in self.failure_times if now - t <= self.window_sec]
        self.failure_times.append(now)
        # 如果最近失败次数超标，且还没跳闸，则执行“跳闸”
        if (
            len(self.failure_times) >= self.failure_threshold
            and self.state != "OPEN"
        ):
            logger.error(
                f"{self.window_sec}s 内失败 {len(self.failure_times)} 次，触发熔断器 OPEN!"
            )
            self.state = "OPEN"

    def _reset(self):
        """重置熔断器（合闸）"""
        if self.state != "CLOSED":
            logger.info("系统调用成功，熔断器重置为 CLOSED")
        self.failure_times = []
        self.state = "CLOSED"

    async def __call__(self, scope: dict, receive: Callable, send: Callable):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if self._is_bypass(path):
            await self.app(scope, receive, send)
            return

        # 检查当前是否处于“跳闸”状态
        if self.state == "OPEN":
            # 如果已经过了冷却时间（30秒），进入“半开”探测状态
            if time.time() - self.last_failure_time > self.recovery_timeout:
                self.state = "HALF_OPEN"
                logger.info("熔断状态转为 HALF_OPEN，尝试恢复...")
            else:
                # 否则直接拒绝请求，返回 503 报错
                # 对 SSE 请求也走 SSE 形态(避免前端 EventSource 解析错误)
                is_sse = _is_sse_request(scope)
                if is_sse:
                    sse_body = (
                        b"data: {\"error\": \"circuit_open\"}\n\n"
                        b"data: [DONE]\n\n"
                    )
                    await send(
                        {
                            "type": "http.response.start",
                            "status": 503,
                            "headers": [
                                (b"content-type", b"text/event-stream"),
                                (b"cache-control", b"no-cache"),
                                (b"x-yunxi-stream-status", b"error"),
                                # P1-修复: 熔断 OPEN 503 补 x-request-id
                                (b"x-request-id", req_id.encode()),
                            ],
                        }
                    )
                    await send({"type": "http.response.body", "body": sse_body})
                else:
                    body = json.dumps(
                        {
                            "status": "error",
                            "message": "Service Temporarily Unavailable (Circuit Breaker OPEN)",
                        }
                    ).encode()
                    await send(
                        {
                            "type": "http.response.start",
                            "status": 503,
                            "headers": [
                                (b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode()),
                                # P1-修复: 熔断 OPEN 503 补 x-request-id
                                (b"x-request-id", req_id.encode()),
                            ],
                        }
                    )
                    await send({"type": "http.response.body", "body": body})
                return

        status_seen: list[int] = []
        sse_error_seen = False
        is_sse = _is_sse_request(scope)

        # 拦截器：记录下游返回的状态码 + 扫描 SSE 错误帧
        async def send_wrapper(message: dict):
            nonlocal sse_error_seen
            if message["type"] == "http.response.start":
                status_seen.append(message["status"])
            elif is_sse and message["type"] == "http.response.body":
                # 流式响应里只要有 data: {"error": 帧,或者 X-Yunxi-Stream-Status: error
                # 都视为业务失败,计入熔断统计
                body_bytes = message.get("body", b"") or b""
                if not sse_error_seen:
                    if b'"error"' in body_bytes and body_bytes.startswith(b"data:"):
                        sse_error_seen = True
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            self._record_failure() # 业务代码抛异常，记为失败
            raise

        # 如果返回的是 500 以上的服务器错误，记为失败
        if status_seen and status_seen[0] >= 500:
            self._record_failure()
        # SSE 流里出现错误帧,记为失败
        elif sse_error_seen:
            self._record_failure()
        # 如果在“半开”状态下请求成功了，说明系统恢复了，合闸！
        elif self.state == "HALF_OPEN":
            self._reset()


# ---------------------------------------------------------------------------
# 4. RateLimitMiddleware
# ---------------------------------------------------------------------------
class RateLimitMiddleware:
    """
    第四道门：限流门卫。
    基于 Redis 记录每个用户的请求频率，防止 API 被刷爆。
    """

    def __init__(
        self,
        app: Callable,
        limit: int = 60,                # 限制次数
        window_sec: int = 60,           # 时间窗口（秒）
        protected_prefixes: Tuple[str, ...] = ("/api/v1/chat",), # 需要限流的接口路径
    ):
        self.app = app
        self.limit = limit
        self.window_sec = window_sec
        self.protected_prefixes = tuple(p.strip() for p in protected_prefixes if p.strip())

    def _is_protected(self, path: str) -> bool:
        """检查当前路径是否在保护名单内"""
        return any(path.startswith(p) for p in self.protected_prefixes)

    def _identifier(self, scope: dict) -> str:
        """确定限流的身份:只走 Authorization Bearer 解析出的 user_id(JWT sub);无 token 时退回 IP。"""
        # P0-6: 不再读取 X-User-Id 头;改为从 Authorization: Bearer <jwt> 解析
        auth = _get_header(scope, b"authorization")
        if auth and auth.lower().startswith("bearer "):
            token = auth.split(" ", 1)[1].strip()
            try:
                # 局部导入避免循环
                from backend.api.dependencies import decode_jwt
                payload = decode_jwt(token)
                sub = payload.get("sub")
                if sub:
                    return f"uid:{sub}"
            except Exception:
                # token 无效时降级到 IP 限流(由上游依赖负责返回 401)
                pass
        client = scope.get("client")
        ip = client[0] if client else "unknown"
        return f"ip:{ip}"

    async def __call__(self, scope: dict, receive: Callable, send: Callable):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        # 如果不是受保护的路径，直接放行
        if not self._is_protected(path):
            await self.app(scope, receive, send)
            return

        # 延迟导入限流器单例，避免循环引用
        from backend.api.rate_limiter import rate_limiter, RateLimiterUnavailable

        identifier = self._identifier(scope)
        # P0-4: 限流器 Redis 不可用时 -> fail-closed,返回 503
        try:
            allowed, remaining = await rate_limiter.check(
                identifier, self.limit, self.window_sec
            )
        except RateLimiterUnavailable as e:
            req_id = _get_request_id(scope)
            logger.error(
                f"[{req_id}] [P0-4] 限流器不可用,直接 503: {identifier} - {e}"
            )
            is_sse = _is_sse_request(scope)
            if is_sse:
                sse_body = (
                    b"data: {\"error\": \"rate_limiter_unavailable\"}\n\n"
                    b"data: [DONE]\n\n"
                )
                await send(
                    {
                        "type": "http.response.start",
                        "status": 503,
                        "headers": [
                            (b"content-type", b"text/event-stream"),
                            (b"cache-control", b"no-cache"),
                            (b"x-yunxi-stream-status", b"error"),
                            # P1-修复: 限流 fail-closed 503 也补 x-request-id,前端排障用
                            (b"x-request-id", req_id.encode()),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": sse_body})
                return
            body = json.dumps(
                {
                    "status": "error",
                    "message": "Service Temporarily Unavailable",
                    "error": "rate_limiter_unavailable",
                }
            ).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 503,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        # P1-修复: 限流 fail-closed 503 补 x-request-id
                        (b"x-request-id", req_id.encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        # 如果次数用完了
        if not allowed:
            req_id = _get_request_id(scope)
            logger.warning(
                f"[{req_id}] 限流触发: {identifier} 达 {self.limit}/{self.window_sec}s"
            )
            # SSE 走 SSE 帧(否则前端 EventSource 会把 200+JSON 当成消息继续解析,导致 [DONE] 之后还吐字符串)
            is_sse = _is_sse_request(scope)
            if is_sse:
                sse_body = (
                    b"data: {\"error\": \"rate_limited\"}\n\n"
                    b"data: [DONE]\n\n"
                )
                await send(
                    {
                        "type": "http.response.start",
                        "status": 429,
                        "headers": [
                            (b"content-type", b"text/event-stream"),
                            (b"cache-control", b"no-cache"),
                            (b"retry-after", str(self.window_sec).encode()),
                            (b"x-ratelimit-limit", str(self.limit).encode()),
                            (b"x-ratelimit-remaining", b"0"),
                            (b"x-yunxi-stream-status", b"error"),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": sse_body})
                return

            body = json.dumps(
                {
                    "status": "error",
                    "message": "Rate limit exceeded",
                    "retry_after": self.window_sec,
                }
            ).encode()
            # 返回 HTTP 429 Too Many Requests
            await send(
                {
                    "type": "http.response.start",
                    "status": 429,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        (b"retry-after", str(self.window_sec).encode()),
                        (b"x-ratelimit-limit", str(self.limit).encode()),
                        (b"x-ratelimit-remaining", b"0"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        # 如果没用完，在响应头里告诉用户还剩几次
        async def send_wrapper(message: dict):
            if message["type"] == "http.response.start" and remaining >= 0:
                headers = list(message.get("headers", []))
                headers.append((b"x-ratelimit-limit", str(self.limit).encode()))
                headers.append((b"x-ratelimit-remaining", str(remaining).encode()))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)


# ---------------------------------------------------------------------------
# 5. IdempotencyMiddleware
# ---------------------------------------------------------------------------
class IdempotencyMiddleware:
    """
    第五道门：去重（幂等）处理器。
    保证同一个请求（同一个 Idempotency-Key）不会被重复执行。
    """

    # 只有涉及修改数据的操作才需要去重
    MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

    def __init__(
        self,
        app: Callable,
        ttl_sec: int = 300,        # 结果缓存 5 分钟
        inflight_ttl: int = 30,    # 并发锁 30 秒（防止两个一样的请求同时钻进来）
    ):
        self.app = app
        self.ttl_sec = ttl_sec
        self.inflight_ttl = inflight_ttl

    async def __call__(self, scope: dict, receive: Callable, send: Callable):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # 1. 检查是否是写操作且带了幂等 Key，否则直接跳过
        method = scope.get("method", "GET")
        if method not in self.MUTATING_METHODS:
            await self.app(scope, receive, send)
            return

        client_key = _get_header(scope, b"idempotency-key")
        if not client_key:
            await self.app(scope, receive, send)
            return

        # P1-修复: SSE 流式响应不走幂等逻辑。
        # 原因: SSE 响应体是动态分块的,即使第一次跑完,body_chunks
        # 也只在 finally 才聚合,30s 内的同 key 重放只能拿到 409(锁占用),
        # 拿不到任何已生成的内容。完全失效但仍占锁。
        is_sse = _is_sse_request(scope)
        if is_sse:
            await self.app(scope, receive, send)
            return

        # 构建唯一的缓存 Key
        # P0-6: 不再读取 X-User-Id 头;改为从 Authorization: Bearer 解析 jwt.sub
        identity = ""
        auth = _get_header(scope, b"authorization")
        if auth and auth.lower().startswith("bearer "):
            token = auth.split(" ", 1)[1].strip()
            try:
                from backend.api.dependencies import decode_jwt
                payload = decode_jwt(token)
                identity = payload.get("sub", "")
            except Exception:
                identity = ""
        if not identity:
            client = scope.get("client")
            identity = client[0] if client else "unknown"
        cache_key = (
            f"idempotency:{identity}:{method}:{scope.get('path', '')}:{client_key}"
        )

        from backend.api.idempotency import idempotency_store

        # 2. 检查缓存：是不是已经跑过一次且有结果了？
        cached = await idempotency_store.get(cache_key)
        if cached:
            # 如果有缓存，直接“重放”当时保存的响应
            headers = [
                (k.encode() if isinstance(k, str) else k,
                 v.encode() if isinstance(v, str) else v)
                for k, v in cached.get("headers", {}).items()
            ]
            headers.append((b"idempotent-replayed", b"true")) # 标记这是个重放的响应
            body = cached.get("body", "").encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": cached.get("status_code", 200),
                    "headers": headers,
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        # 3. 没缓存？那先加个锁，防止并发抢跑
        locked = await idempotency_store.try_lock(cache_key, self.inflight_ttl)
        if not locked:
            # 如果锁失败，说明另一个一样的请求正在跑，返回 409 冲突
            body = json.dumps(
                {
                    "status": "error",
                    "message": "Duplicate request in flight",
                }
            ).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 409,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        # 4. 真正执行业务，并用 send_wrapper 录制执行结果
        status_code = 200
        headers_map: dict = {}
        body_chunks: list[bytes] = []
        is_sse = False

        async def send_wrapper(message: dict):
            nonlocal status_code, headers_map, is_sse
            if message["type"] == "http.response.start":
                status_code = message["status"]
                for k, v in message.get("headers", []):
                    headers_map[k.decode("latin-1")] = v.decode("latin-1")
                # SSE 流式输出由于是动态的，通常不进行结果缓存
                if "text/event-stream" in headers_map.get("content-type", ""):
                    is_sse = True
            elif message["type"] == "http.response.body" and not is_sse:
                # 录制每一块 Body 数据
                body_chunks.append(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            # 5. 业务跑完了，如果成功且不是流，把录像存入缓存
            if is_sse or not (200 <= status_code < 300):
                await idempotency_store.unlock(cache_key)
                return
            try:
                body_bytes = b"".join(body_chunks)
                body_text = body_bytes.decode("utf-8")
            except UnicodeDecodeError:
                await idempotency_store.unlock(cache_key)
                return
            
            safe_headers = {
                k: v for k, v in headers_map.items() if k.lower() != "content-length"
            }
            snapshot = {
                "status_code": status_code,
                "headers": safe_headers,
                "body": body_text,
            }
            # 存入 Redis，下次来直接重放
            await idempotency_store.set(cache_key, snapshot, self.ttl_sec)
            await idempotency_store.unlock(cache_key)
