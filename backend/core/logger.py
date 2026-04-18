"""
模块: logger

功能描述: 全局结构化日志管理。提供统一的日志格式和输出配置，
所有后端模块应通过 `from backend.core.logger import logger` 引用。
"""
import logging
import sys


def setup_logger(name: str = "yunxi_agent") -> logging.Logger:
    """
    创建并配置一个命名日志器。

    :param name: 日志器名称，默认为 'yunxi_agent'
    :return: 配置完成的 Logger 实例
    """
    _logger = logging.getLogger(name)
    _logger.setLevel(logging.INFO)

    # 避免重复添加 handler（模块被多次导入时的防护）
    if not _logger.handlers:
        formatter = logging.Formatter(
            "[%(asctime)s] %(levelname)s in %(module)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(formatter)
        _logger.addHandler(handler)

    return _logger


# 全局日志实例，供其他模块直接导入使用
logger = setup_logger()
