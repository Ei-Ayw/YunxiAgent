"""
模块: middleware

功能描述: FastAPI 中间件。
- RequestIdMiddleware: 为每个请求生成唯一的 X-Request-Id，便于链路追踪。
- GlobalExceptionMiddleware: 拦截所有未处理异常，返回结构化的 JSON 响应并记录日志。
"""
import uuid
import time
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from backend.core.logger import logger

class RequestIdMiddleware(BaseHTTPMiddleware):
    """
    请求追踪中间件。
    """
    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("X-Request-Id", str(uuid.uuid4()))
        # 将 request_id 存入 request 状态，方便后续逻辑获取
        request.state.request_id = request_id
        
        start_time = time.perf_counter()
        response: Response = await call_next(request)
        process_time = time.perf_counter() - start_time
        
        # 将 ID 返回给客户端
        response.headers["X-Request-Id"] = request_id
        response.headers["X-Process-Time"] = str(process_time)
        
        return response

class GlobalExceptionMiddleware(BaseHTTPMiddleware):
    """
    全局异常捕获中间件。
    """
    async def dispatch(self, request: Request, call_next):
        try:
            return await call_next(request)
        except Exception as e:
            request_id = getattr(request.state, "request_id", "unknown")
            logger.error(f"[{request_id}] 全局异常拦截: {str(e)}", exc_info=True)
            
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=500,
                content={
                    "status": "error",
                    "request_id": request_id,
                    "message": "Internal Server Error",
                    "detail": str(e) if logger.level <= 10 else "服务器内部错误，请联系管理员"
                }
            )
