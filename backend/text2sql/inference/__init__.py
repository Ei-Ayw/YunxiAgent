"""
P9: MLX 推理后端 + 工厂 + SQL 提取器。

- Text2SqlBackend 枚举:MLX / VLLM / MOCK(本期主用 MLX + MOCK,VLLM 留 P10/P12 stub)
- MLXGenerator:Apple Silicon 走 mlx_lm 3B 4-bit 推理,同步 → asyncio.to_thread
- MockGenerator:CI/无 MLX 环境降级
- SqlExtractor:从模型原始输出(可能含 markdown / SQL: 前缀 / 多行)提取纯 SQL
- get_generator():根据 settings 自动选 backend
"""
from __future__ import annotations

from backend.text2sql.inference.mlx_backend import (
    MockGenerator,
    MLXGenerator,
    Text2SqlBackend,
    get_generator,
    mlx_generator,
)
from backend.text2sql.inference.minimax_backend import MiniMaxGenerator
from backend.text2sql.inference.rule_based_generator import RuleBasedGenerator
from backend.text2sql.inference.sql_extractor import SqlExtractor

__all__ = [
    "MLXGenerator",
    "MiniMaxGenerator",
    "MockGenerator",
    "RuleBasedGenerator",
    "Text2SqlBackend",
    "get_generator",
    "mlx_generator",
    "SqlExtractor",
]
