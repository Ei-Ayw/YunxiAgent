"""
模块: logger

功能描述: 全局结构化日志管理。
支持控制台与文件的双路输出，并具备日志滚动（Rotation）功能。
文件日志默认存储在 data/logs/ 目录下。
"""
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler

# 注意：由于 logger 在 config 之前加载可能会有路径问题，
# 这里采用硬编码默认值或延迟加载策略。
# 但通常 backend.core.config 会先于业务代码加载。
# 通常情况下，框架启动的第一句代码就会把 config 准备好。
# 所以上面那个 except 分支在实际生产运行中大概率是不会触发的。
# 写这个只是为了兜底，买个保险以防万一。
try:
    from backend.core.config import settings, BASE_DIR
    LOG_LEVEL = getattr(settings, "LOG_LEVEL", "INFO")
    # LOG_DIR 优先用 config,缺失时拼 BASE_DIR 绝对路径
    LOG_DIR = getattr(settings, "LOG_DIR", None) or os.path.join(BASE_DIR, "data", "logs")
except ImportError:
    LOG_LEVEL = "INFO"
    LOG_DIR = "data/logs"


def setup_logger(name: str = "yunxi_agent") -> logging.Logger:
    """
    配置并返回一个全局日志器。
    """
    _logger = logging.getLogger(name)
    _logger.setLevel(LOG_LEVEL)
    # 防止日志事件冒泡到 root logger(避免被 uvicorn/其他库重复输出)
    _logger.propagate = False

    if not _logger.handlers:
        # 1. 定义格式 —— UTC ISO 8601 + %z
        # 控制台格式（精简）
        console_formatter = logging.Formatter(
            "[%(asctime)s] %(levelname)s in %(module)s: %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S%z",
        )
        console_formatter.converter = time.gmtime
        # 文件格式（详细，含行号）
        file_formatter = logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [%(name)s] [%(module)s:%(lineno)d] - %(message)s",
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
            # 每个文件 5MB，保留 5 个备份
            # Python 3.10+ 才支持 utc=True，这里手动用 utcformatter 处理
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

    return _logger


# 全局唯一实例
logger = setup_logger()
