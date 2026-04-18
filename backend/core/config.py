"""
模块: config

功能描述: 全局配置管理。基于 Pydantic BaseSettings 从 .env 文件中
加载运行时配置项（API Key、模型名称等），供整个后端服务统一引用。
"""
from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path

# 获取项目根目录（当前文件位于 yunxiAgent/backend/core/config.py，向上三级即根目录）
BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    """应用全局配置，字段值优先从 .env 文件读取，其次取默认值"""

    # 智谱大模型 API 密钥
    ZHIPU_API_KEY: str = ""
    # LLM 默认模型标识
    DEFAULT_MODEL: str = "glm-4.7-flash"
    # 持久化存储目录
    DATA_DIR: str = "data"
    # 语义化技能目录 (基于 SKILL.md 的文件夹)
    SKILLS_DIR: str = "data/skills"

    # Agent 默认系统提示词
    DEFAULT_SYSTEM_PROMPT: str = "你是由云熙开发的强大 Agent 助手。请遵循 ReAct 思路通过工具回答问题。"

    # 日志配置
    LOG_LEVEL: str = "INFO"
    LOG_DIR: str = "data/logs"

    # 联网搜索 Provider 触发顺序（逗号分隔，主源在前）
    SEARCH_PROVIDERS_ORDER: str = "ddg,searx"
    # SearX 公共实例列表（分号分隔），按顺序尝试直至成功；公共实例波动较大，建议自托管覆盖
    SEARX_BASE_URLS: str = "https://paulgo.io;https://priv.au;https://searx.be"

    # 指向项目根目录的 .env 文件
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


# 全局单例配置对象，在模块加载时即完成初始化
settings = Settings()
