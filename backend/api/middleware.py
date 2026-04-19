"""
模块: middleware

功能描述: FastAPI 中间件增强。
- RequestIdMiddleware: 注入 X-Request-Id，打通全链路 trace。
- GlobalExceptionMiddleware: 未捕获异常统一包装为 500 JSON。
- CircuitBreakerMiddleware: 简单熔断器，当 500 错误过高时暂时拒绝请求以保护下游。
- RateLimitMiddleware: Redis 滑动窗口限流 (B-8)。
- IdempotencyMiddleware: Idempotency-Key 请求去重 (B-9)。
"""
import uuid
import time
import json
import asyncio
from typing import Dict, Any, Tuple
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi.responses import JSONResponse
from backend.core.logger import logger

class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("X-Request-Id", str(uuid.uuid4()))
        request.state.request_id = request_id
        start_time = time.perf_counter()
        response: Response = await call_next(request)
        process_time = time.perf_counter() - start_time
        response.headers["X-Request-Id"] = request_id
        response.headers["X-Process-Time"] = str(process_time)
        return response

class GlobalExceptionMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        try:
            return await call_next(request)
        except Exception as e:
            request_id = getattr(request.state, "request_id", "unknown")
            logger.error(f"[{request_id}] 全局异常拦截: {str(e)}", exc_info=True)
            return JSONResponse(
                status_code=500,
                content={
                    "status": "error",
                    "request_id": request_id,
                    "message": "Internal Server Error",
                    "detail": str(e) if logger.level <= 10 else "服务器繁忙，请稍后再试"
                }
            )

class CircuitBreakerMiddleware(BaseHTTPMiddleware):
    """
    熔断器中间件 (B-10)。
    
    状态说明:
    - CLOSED: 正常运行。
    - OPEN: 熔断开启，直接返回 503。
    - HALF_OPEN: 尝试恢复。
    """
    def __init__(self, app, failure_threshold: int = 20, recovery_timeout: int = 30):
        super().__init__(app)
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        
        self.failure_count = 0
        self.last_failure_time = 0
        self.state = "CLOSED" # CLOSED, OPEN, HALF_OPEN

    async def dispatch(self, request: Request, call_next):
        # 1. 判断是否处于熔断状态
        if self.state == "OPEN":
            if time.time() - self.last_failure_time > self.recovery_timeout:
                self.state = "HALF_OPEN"
                logger.info("熔断状态转为 HALF_OPEN，尝试恢复...")
            else:
                return JSONResponse(
                    status_code=503,
                    content={"status": "error", "message": "Service Temporarily Unavailable (Circuit Breaker OPEN)"}
                )

        # 2. 执行请求
        try:
            response = await call_next(request)
            
            # 3. 检查响应码
            if response.status_code >= 500:
                self._record_failure()
            elif self.state == "HALF_OPEN":
                # HALF_OPEN 期间成功，则关闭熔断
                self._reset()
            
            return response

        except Exception as e:
            self._record_failure()
            raise e

    def _record_failure(self):
        self.failure_count += 1
        self.last_failure_time = time.time()
        if self.failure_count >= self.failure_threshold:
            if self.state != "OPEN":
                logger.error(f"失败次数达到阈值 ({self.failure_count})，触发熔断器 OPEN!")
                self.state = "OPEN"

    def _reset(self):
        if self.state != "CLOSED":
            logger.info("系统调用成功，熔断器重置为 CLOSED")
        self.failure_count = 0
        self.state = "CLOSED"


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    基于 Redis 滑动窗口的限流中间件 (B-8)。

    Key 策略: X-User-Id header 优先，客户端 IP 兜底。
    仅拦截 protected_prefixes 指定的路径；读接口默认不限流。
    """

    def __init__(
        self,
        app,
        limit: int = 60,
        window_sec: int = 60,
        protected_prefixes: Tuple[str, ...] = ("/api/v1/chat",),
    ):
        super().__init__(app)
        self.limit = limit
        self.window_sec = window_sec
        self.protected_prefixes = tuple(p.strip() for p in protected_prefixes if p.strip())

    async def dispatch(self, request: Request, call_next):
        # 仅保护配置的路径前缀
        path = request.url.path
        if not any(path.startswith(p) for p in self.protected_prefixes):
            return await call_next(request)

        # 取限流标识
        user_id = request.headers.get("X-User-Id")
        if user_id:
            identifier = f"uid:{user_id}"
        else:
            client_ip = request.client.host if request.client else "unknown"
            identifier = f"ip:{client_ip}"

        # 延迟导入避免循环
        from backend.api.rate_limiter import rate_limiter
        allowed, remaining = await rate_limiter.check(
            identifier, self.limit, self.window_sec
        )

        if not allowed:
            request_id = getattr(request.state, "request_id", "unknown")
            logger.warning(
                f"[{request_id}] 限流触发: {identifier} 达 {self.limit}/{self.window_sec}s"
            )
            return JSONResponse(
                status_code=429,
                content={
                    "status": "error",
                    "message": "Rate limit exceeded",
                    "retry_after": self.window_sec,
                },
                headers={
                    "Retry-After": str(self.window_sec),
                    "X-RateLimit-Limit": str(self.limit),
                    "X-RateLimit-Remaining": "0",
                },
            )

        response = await call_next(request)
        if remaining >= 0:
            response.headers["X-RateLimit-Limit"] = str(self.limit)
            response.headers["X-RateLimit-Remaining"] = str(remaining)
        return response


class IdempotencyMiddleware(BaseHTTPMiddleware):
    """
    请求幂等中间件 (B-9)。

    生效条件 (全部满足):
    1. 请求方法为 POST / PUT / PATCH / DELETE
    2. 请求头包含 Idempotency-Key
    3. 非流式响应（SSE 不可重放，跳过）

    流程:
    - 命中缓存 → 直接重放，加 Idempotent-Replayed: true
    - in-flight 并发 → 返回 409
    - 新请求 → 执行后缓存 2xx 响应
    """

    MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

    def __init__(
        self,
        app,
        ttl_sec: int = 300,
        inflight_ttl: int = 30,
    ):
        super().__init__(app)
        self.ttl_sec = ttl_sec
        self.inflight_ttl = inflight_ttl

    async def dispatch(self, request: Request, call_next):
        # 方法过滤
        if request.method not in self.MUTATING_METHODS:
            return await call_next(request)

        # 头部过滤
        client_key = request.headers.get("Idempotency-Key")
        if not client_key:
            return await call_next(request)

        # 按用户 / IP 隔离，避免跨身份撞 key
        identity = request.headers.get("X-User-Id") or (
            request.client.host if request.client else "unknown"
        )
        cache_key = f"idempotency:{identity}:{request.method}:{request.url.path}:{client_key}"

        from backend.api.idempotency import idempotency_store

        # 1. 查缓存
        cached = await idempotency_store.get(cache_key)
        if cached:
            headers = cached.get("headers", {})
            headers["Idempotent-Replayed"] = "true"
            return Response(
                content=cached.get("body", ""),
                status_code=cached.get("status_code", 200),
                headers=headers,
                media_type=headers.get("content-type"),
            )

        # 2. in-flight 锁，防并发同 key 重复执行
        locked = await idempotency_store.try_lock(cache_key, self.inflight_ttl)
        if not locked:
            return JSONResponse(
                status_code=409,
                content={
                    "status": "error",
                    "message": "Duplicate request in flight, please retry after previous finishes",
                },
            )

        try:
            response = await call_next(request)

            # 3. 流式响应不缓存
            content_type = response.headers.get("content-type", "")
            if "text/event-stream" in content_type:
                return response

            # 4. 仅缓存 2xx
            if not (200 <= response.status_code < 300):
                return response

            # 5. 收集 body，回放给客户端 + 写缓存
            body_chunks = []
            async for chunk in response.body_iterator:
                body_chunks.append(chunk)
            body_bytes = b"".join(body_chunks)

            try:
                body_text = body_bytes.decode("utf-8")
            except UnicodeDecodeError:
                # 二进制响应不缓存
                return Response(
                    content=body_bytes,
                    status_code=response.status_code,
                    headers=dict(response.headers),
                )

            snapshot = {
                "status_code": response.status_code,
                "headers": {k: v for k, v in response.headers.items() if k.lower() != "content-length"},
                "body": body_text,
            }
            await idempotency_store.set(cache_key, snapshot, self.ttl_sec)

            return Response(
                content=body_bytes,
                status_code=response.status_code,
                headers=dict(response.headers),
            )
        finally:
            await idempotency_store.unlock(cache_key)
