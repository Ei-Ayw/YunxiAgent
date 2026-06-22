"""
P10: MiniMax API Text2SQL 生成器。

包装 ZhipuLLMProvider.complete() (走 MiniMax /anthropic 兼容层),
适配 Text2SQL 管线的 generate(prompt: str) -> str 接口。

Prompt 格式: PromptBuilder 产出的单字符串(含 system + mschema + few-shot + question),
直接作为 user message 传给 MiniMax API。
"""

from __future__ import annotations

from typing import Optional

from backend.core.config import settings
from backend.core.logger import logger
from backend.text2sql.inference.mlx_backend import Text2SqlBackend


class MiniMaxGenerator:
    """
    MiniMax API 生成器。

    复用 ZhipuLLMProvider (内部走 anthropic SDK → MiniMax /anthropic 端点),
    将 Text2SQL prompt 打包为单条 user message 调用 complete()。
    """

    backend: Text2SqlBackend = Text2SqlBackend.MINIMAX

    def __init__(
        self,
        model: Optional[str] = None,
        max_tokens: int = 512,
        temperature: float = 0.0,
    ) -> None:
        # 懒加载 ZhipuLLMProvider,避免 import 时初始化 anthropic client
        self._client = None
        self.model = model or settings.DEFAULT_MODEL
        self._max_tokens = max_tokens
        self._temperature = temperature

    def _ensure_client(self):
        if self._client is None:
            from backend.services.llm_provider.zhipu_provider import ZhipuLLMProvider
            self._client = ZhipuLLMProvider()

    @property
    def model_path(self) -> Optional[str]:
        return self.model

    @property
    def is_loaded(self) -> bool:
        return True

    def warmup(self) -> None:
        pass

    async def generate(self, prompt: str) -> str:
        """
        调用 MiniMax API 生成 SQL。

        Args:
            prompt: PromptBuilder.build() 产出的完整 prompt 字符串

        Returns:
            模型原始输出;异常时返回空字符串(上游 SqlExtractor 会处理)
        """
        if not prompt:
            return ""

        self._ensure_client()

        try:
            result = await self._client.complete(
                messages=[{"role": "user", "content": prompt}],
                model=self.model,
                max_tokens=self._max_tokens,
                temperature=self._temperature,
            )
            return result.get("content", "")
        except Exception as e:
            logger.error(f"MiniMaxGenerator: API 调用失败: {e}")
            return ""
