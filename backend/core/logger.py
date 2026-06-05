"""
模块: logger

功能描述: 全局结构化日志管理。
支持控制台与文件的双路输出，并具备日志滚动（Rotation）功能。
文件日志默认存储在 data/logs/ 目录下。

P1-BB3 适配: RequestContextFilter 把 request_id / user_id / session_id 从
contextvars 注入到每条 log record(若可解析)。所有 handler 共享同一个 filter。
"""
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler

try:
    from backend.core.config import settings, BASE_DIR
    LOG_LEVEL = getattr(settings, "LOG_LEVEL", "INFO")
    LOG_DIR = getattr(settings, "LOG_DIR", None) or os.path.join(BASE_DIR, "data", "logs")
except ImportError:
    LOG_LEVEL = "INFO"
    LOG_DIR = "data/logs"


class RequestContextFilter(logging.Filter):
    """
    P1-BB3: 从 contextvars 取 request_id / user_id / session_id,塞进每条 log record。
    """
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            # 延迟 import 避免循环依赖(logger 在 config 之前)
            from backend.api.middleware import request_id_ctx, user_id_ctx, session_id_ctx
            record.request_id = request_id_ctx.get() or "-"
            record.user_id = user_id_ctx.get() or "-"
            record.session_id = session_id_ctx.get() or "-"
        except Exception:
            record.request_id = "-"
            record.user_id = "-"
            record.session_id = "-"
        return True


def setup_logger(name: str = "yunxi_agent") -> logging.Logger:
    """
    配置并返回一个全局日志器。
    """
    _logger = logging.getLogger(name)
    _logger.setLevel(LOG_LEVEL)
    _logger.propagate = False

    if not _logger.handlers:
        # 控制台格式(精简,带 request_id 便于追踪)
        console_formatter = logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [req=%(request_id)s] [uid=%(user_id)s] [sid=%(session_id)s] %(name)s.%(module)s: %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S%z",
        )
        console_formatter.converter = time.gmtime
        # 文件格式(详细,含行号)
        file_formatter = logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [req=%(request_id)s] [uid=%(user_id)s] [sid=%(session_id)s] [%(name)s] [%(module)s:%(lineno)d] - %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S%z",
        )
        file_formatter.converter = time.gmtime

        # 2. 控制台 Handler
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setFormatter(console_formatter)
        _logger.addHandler(console_handler)

        # 3. 文件 Handler (Rotating)
        try:
            if not os.path.exists(LOG_DIR):
                os.makedirs(LOG_DIR, exist_ok=True)

            log_file = os.path.join(LOG_DIR, "app.log")
            file_handler = RotatingFileHandler(
                log_file,
                maxBytes=5 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8",
            )
            file_handler.setFormatter(file_formatter)
            _logger.addHandler(file_handler)
        except Exception as e:
            print(f"无法初始化文件日志系统: {str(e)}")

        # 4. 给所有 handler 装 filter,把 ctx 信息注入 record
        ctx_filter = RequestContextFilter()
        for h in _logger.handlers:
            h.addFilter(ctx_filter)

    return _logger


# 全局唯一实例
logger = setup_logger()
