"""
P9: MLX 推理后端(主) + Mock 降级。

- MLXGenerator:封装 mlx_lm.load/generate,懒加载,同步调用走 asyncio.to_thread
  - _ensure_loaded 在第一次 generate / warmup 触发,失败时不抛(让上层降级)
  - model_path 在 lifespan 通过 settings.T2SQL_MODEL_PATH 注入
- MockGenerator:CI / 无 MLX 环境用,固定返回 SELECT 1
- get_generator():工厂,根据 settings.T2SQL_BACKEND 切换
"""
from __future__ import annotations

import asyncio
import os
import threading
from enum import Enum
from typing import Any, Optional, Union

from backend.core.config import settings
from backend.core.logger import logger


class Text2SqlBackend(str, Enum):
    """Text-to-SQL 推理后端枚举。"""

    MLX = "mlx"
    VLLM = "vllm"
    MOCK = "mock"
    MINIMAX = "minimax"


# ============== Mock Generator ==============


class MockGenerator:
    """
    测试/CI 用的固定输出生成器。

    始终返回 "SELECT 1" + 不走 mlx_lm。
    接入到 P9 全链路时,可让 e2e 跑通而不需要真模型 + Metal compile。
    """

    backend: Text2SqlBackend = Text2SqlBackend.MOCK

    def __init__(self, fixed_sql: str = "SELECT 1") -> None:
        self.fixed_sql = fixed_sql

    async def generate(self, prompt: str) -> str:
        """永远返回 fixed_sql(忽略 prompt)。"""
        return self.fixed_sql

    def warmup(self) -> None:
        """Mock 无需 warmup。"""
        return None

    @property
    def is_loaded(self) -> bool:
        return True

    @property
    def model_path(self) -> Optional[str]:
        return None


# ============== MLX Generator ==============


class MLXGenerator:
    """
    封装 mlx_lm 的懒加载生成器。

    关键点:
      - 模块顶层不 import mlx_lm(避免 CI 环境无 mlx 时 import 失败)
      - 第一次调用 generate() 或 warmup() 时 _ensure_loaded() 触发 load
      - 同步 mlx_lm.generate 走 asyncio.to_thread,不阻塞事件循环
      - 加载失败:不抛,标记 _load_failed=True,后续 generate 走空字符串
        (上层 P10 据此走 NEED_CLARIFICATION)

    Py3.9 兼容:全 Optional[X],无 PEP 604。
    """

    backend: Text2SqlBackend = Text2SqlBackend.MLX

    def __init__(
        self,
        model_path: Optional[str] = None,
        max_tokens: int = 512,
        temperature: float = 0.0,
    ) -> None:
        self._model_path = model_path
        self._max_tokens = max_tokens
        self._temperature = temperature

        # 懒加载字段
        self._model: Any = None
        self._tokenizer: Any = None
        self._loaded: bool = False
        self._load_failed: bool = False
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # 公共属性
    # ------------------------------------------------------------------

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    @property
    def model_path(self) -> Optional[str]:
        return self._model_path or getattr(settings, "T2SQL_MODEL_PATH", None)

    # ------------------------------------------------------------------
    # 懒加载
    # ------------------------------------------------------------------

    def _ensure_loaded(self) -> None:
        """
        触发 mlx_lm.load 加载模型 + tokenizer。

        - 已加载:直接返回
        - 失败:打 warning + 标记 _load_failed=True(不抛)
        - 缺 model_path:也走 _load_failed=True
        """
        if self._loaded:
            return
        if self._load_failed:
            return

        with self._lock:
            # 双重检查(防止并发 race)
            if self._loaded:
                return
            if self._load_failed:
                return

            model_path = self.model_path
            if not model_path or not os.path.isdir(model_path):
                logger.warning(
                    f"MLXGenerator: T2SQL_MODEL_PATH 无效或不存在 ({model_path}),"
                    f"将走 MOCK 降级"
                )
                self._load_failed = True
                return

            try:
                # 模块顶层不 import — 这里再 import,保证 mock 测试不污染
                from mlx_lm import load  # type: ignore
            except ImportError as e:
                logger.warning(f"MLXGenerator: mlx_lm 未安装 ({e}),降级到 MOCK")
                self._load_failed = True
                return

            try:
                logger.info(f"MLXGenerator: 加载模型 {model_path} (首次会触发 Metal compile)")
                self._model, self._tokenizer = load(model_path)
                self._loaded = True
                logger.info("MLXGenerator: 模型加载完成")
            except Exception as e:
                logger.error(f"MLXGenerator: 加载失败 {e}", exc_info=True)
                self._load_failed = True
                self._model = None
                self._tokenizer = None

    # ------------------------------------------------------------------
    # 推理
    # ------------------------------------------------------------------

    async def generate(self, prompt: str) -> str:
        """
        异步生成 — 同步 mlx_lm.generate 走 asyncio.to_thread。

        Args:
            prompt: 完整 prompt(系统 + 用户 + few-shot)

        Returns:
            模型原始输出字符串;加载失败/异常时返 ""
        """
        if not prompt:
            return ""

        # 懒加载(失败也不抛)
        self._ensure_loaded()
        if not self._loaded or self._model is None or self._tokenizer is None:
            return ""

        try:
            from mlx_lm import generate as mlx_generate  # type: ignore
        except ImportError:
            # 运行中 mlx_lm 突然消失(理论不会)
            return ""

        try:
            output = await asyncio.to_thread(
                mlx_generate,
                self._model,
                self._tokenizer,
                prompt,
                max_tokens=self._max_tokens,
                temp=self._temperature,
            )
            return output if isinstance(output, str) else str(output)
        except Exception as e:
            logger.error(f"MLXGenerator: generate 失败 {e}", exc_info=True)
            return ""

    # ------------------------------------------------------------------
    # Warmup
    # ------------------------------------------------------------------

    def warmup(self) -> None:
        """
        主动 warmup:lifespan 启动时调一次,触发懒加载 + Metal compile。

        失败不致命(打 warning),不会让进程挂掉。
        """
        try:
            self._ensure_loaded()
            if self._loaded:
                # 跑一个 dummy prompt 让 Metal 完整 compile,后续 generate 就快了
                try:
                    import asyncio as _aio

                    _aio.run(self.generate("SELECT 1"))
                    logger.info("MLXGenerator: warmup 完成")
                except Exception as e:
                    logger.warning(f"MLXGenerator: warmup 跑 dummy 失败 {e}")
        except Exception as e:
            logger.warning(f"MLXGenerator: warmup 异常 {e}")


# ============== 全局单例 ==============

# 在 lifespan 时把 settings.T2SQL_MODEL_PATH 注入给 mlx_generator.model_path
mlx_generator: MLXGenerator = MLXGenerator(model_path=None)


def configure_mlx_generator(model_path: str) -> None:
    """
    lifespan 钩子:在应用启动时调用,把 settings 里的模型路径注入全局单例。

    不在模块顶层读 settings.T2SQL_MODEL_PATH,以避免:
      - 测试时污染
      - 多份 settings 实例不一致
    """
    mlx_generator._model_path = model_path  # type: ignore[attr-defined]
    mlx_generator._loaded = False  # 强制下次重新加载
    mlx_generator._load_failed = False
    logger.info(f"mlx_generator 已配置 model_path={model_path}")


# ============== 工厂 ==============


def get_generator() -> Union[MLXGenerator, MockGenerator]:
    """
    工厂:根据 settings.T2SQL_BACKEND 返回对应生成器。

    优先级:
      1. settings.T2SQL_BACKEND == "mock" → MockGenerator
      2. settings.T2SQL_BACKEND == "mlx" 且 T2SQL_MODEL_PATH 有效 → MLXGenerator(单例)
      3. 缺 mlx_lm 或 model_path 无效 → 降级 MockGenerator
      4. 显式 "vllm" → 暂返 MockGenerator(P10/P12 再实现 VLLMClient)
    """
    backend_str = str(getattr(settings, "T2SQL_BACKEND", "mlx") or "mlx").lower()
    model_path = getattr(settings, "T2SQL_MODEL_PATH", None)

    if backend_str == "mock":
        logger.info("Text2Sql 工厂: 使用 MOCK 后端")
        return MockGenerator()

    if backend_str == "minimax":
        from backend.text2sql.inference.minimax_backend import MiniMaxGenerator

        logger.info(f"Text2Sql 工厂: 使用 MiniMax 后端 (model={settings.DEFAULT_MODEL})")
        return MiniMaxGenerator()

    if backend_str == "vllm":
        # 本期不实现 vLLM 客户端 — 留 stub,P10/P12 接 OpenAI 兼容 server 时再补
        logger.warning(
            "Text2Sql 工厂: T2SQL_BACKEND=vllm 但本期未实现 VLLMClient,降级 MOCK"
        )
        return MockGenerator()

    # MLX(默认)
    if not model_path or not os.path.isdir(model_path):
        logger.warning(
            f"Text2Sql 工厂: T2SQL_MODEL_PATH 无效 ({model_path}),降级 MOCK"
        )
        return MockGenerator()

    # 检查 mlx_lm 是否可导入(动态 import 防止模块顶层污染)
    try:
        import mlx_lm  # type: ignore  # noqa: F401
    except ImportError:
        logger.warning("Text2Sql 工厂: mlx_lm 未安装,降级 MOCK")
        return MockGenerator()

    # 用全局单例 — lifespan 期间 model_path 可能已被 configure_mlx_generator 注入
    if mlx_generator._model_path != model_path:  # type: ignore[attr-defined]
        configure_mlx_generator(model_path)
    logger.info(f"Text2Sql 工厂: 使用 MLX 后端 ({model_path})")
    return mlx_generator
