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
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api.v1.chat_router import router as chat_router
from backend.core.logger import logger


def create_app() -> FastAPI:
    """
    应用工厂函数。

    使用工厂模式初始化 FastAPI 实例，便于后续扩展
    （如引入认证中间件、注册更多路由模块等）。

    :return: 配置完成的 FastAPI 应用实例
    """
    application = FastAPI(
        title="YunxiAgent Backend",
        description="可追踪、可扩展的 Agent 服务系统后端接口",
        version="0.2.0",
    )

    # 跨域中间件（开发阶段允许所有源访问，生产环境应收紧 allow_origins）
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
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
