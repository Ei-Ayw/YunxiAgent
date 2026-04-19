"""
模块: token_budget

功能描述: Token 预算分配管理器。
实施严格的 Token 预分配策略，像财务总监一样管理上下文窗口的每一个 Token。
每一层（系统提示词、用户记忆、近期会话、历史检索、用户输入、模型输出）
都有独立的 Token 上限，组装时按优先级从高到低填充，从物理上保证永远不超限。
"""
from dataclasses import dataclass, field
from typing import Dict

from backend.core.config import settings
from backend.core.logger import logger


# 已知模型的上下文窗口大小映射
MODEL_CONTEXT_WINDOWS: Dict[str, int] = {
    "glm-4.7-flash": 8192,
    "glm-4.7": 131072,        # 128K
    "glm-4.7-plus": 131072,   # 128K
    "glm-4-flash": 8192,
    "glm-4": 131072,
}


@dataclass
class TokenBudget:
    """
    Token 预算分配方案。

    设计原则：
    1. 每一层有独立上限，互不侵占
    2. retrieval_budget 是弹性空间，由总窗口减去所有固定分配后得出
    3. 组装时按优先级填充，天然不可能超限
    """

    # 模型上下文窗口总大小
    total_window: int = 8192

    # LLM 输出空间预留 (max_tokens 参数)
    max_output: int = 1500

    # ① 系统提示词 + 动态技能注入（不可压缩，最高优先级）
    system_prompt: int = 600

    # ② 用户偏好记忆（不可压缩，次高优先级）
    user_memory: int = 400

    # ③ 近期会话窗口 — 滑动窗口 + auto compact
    recent_turns: int = 2000

    # ④ 当前用户输入
    current_input: int = 500

    @property
    def retrieval_budget(self) -> int:
        """
        ⑤ 动态历史检索的弹性空间。
        等于总窗口减去所有固定分配和输出预留。
        如果总窗口足够大（如 128K），这里会自动获得大量检索空间。
        """
        fixed = sum([
            self.max_output,
            self.system_prompt,
            self.user_memory,
            self.recent_turns,
            self.current_input,
        ])
        budget = max(0, self.total_window - fixed)
        return budget

    @property
    def input_budget(self) -> int:
        """可用于输入的总 Token 预算（= 总窗口 - 输出预留）"""
        return self.total_window - self.max_output

    def summary(self) -> str:
        """返回人类可读的预算分配摘要"""
        return (
            f"TokenBudget[窗口={self.total_window}, 输出={self.max_output}, "
            f"系统={self.system_prompt}, 用户记忆={self.user_memory}, "
            f"近期会话={self.recent_turns}, 输入={self.current_input}, "
            f"检索弹性={self.retrieval_budget}]"
        )


def create_budget_for_model(model: str = None) -> TokenBudget:
    """
    根据模型名称创建对应的 Token 预算分配方案。

    对于大窗口模型（如 128K），会按比例放大各层预算；
    对于小窗口模型（如 8K），使用紧凑的默认配置。

    :param model: 模型名称，如 "glm-4.7-flash"
    :return: TokenBudget 实例
    """
    if model and model in MODEL_CONTEXT_WINDOWS:
        window = MODEL_CONTEXT_WINDOWS[model]
    else:
        window = settings.TOKEN_WINDOW_SIZE

    if window <= 16384:
        # 小窗口模型：紧凑分配
        budget = TokenBudget(
            total_window=window,
            max_output=settings.TOKEN_MAX_OUTPUT,
            system_prompt=settings.TOKEN_SYSTEM_PROMPT,
            user_memory=settings.TOKEN_USER_MEMORY,
            recent_turns=settings.TOKEN_RECENT_TURNS,
            current_input=settings.TOKEN_CURRENT_INPUT,
        )
    else:
        # 大窗口模型 (>16K)：按比例放大，给予更多会话和检索空间
        budget = TokenBudget(
            total_window=window,
            max_output=4096,
            system_prompt=2000,
            user_memory=800,
            recent_turns=min(window // 4, 32000),      # 最多 25% 给近期会话
            current_input=2000,
        )

    logger.info(f"Token 预算已创建: {budget.summary()}")
    return budget
