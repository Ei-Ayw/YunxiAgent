"""
模块: token_budget

功能描述: Token 预算分配管理器。
实施严格的 Token 预分配策略，像财务总监一样管理上下文窗口的每一个 Token。
每一层（系统提示词、用户记忆、近期会话、历史检索、用户输入、模型输出）
都有独立的 Token 上限，组装时按优先级从高到低填充，从物理上保证永远不超限。
"""
"""
核心特点：

1. 严格分层

系统提示词（System Prompt）
用户偏好记忆（User Memory）
近期会话（Recent Turns）
历史检索（Retrieval）
当前用户输入（Current Input）
模型输出（Output）
每一层都有独立的 Token 上限，层层递减，就像一个多层蛋糕，每一层都切分得明明白白。

2. 动态弹性

最妙的是 retrieval_budget 这个属性。它的计算方式是：

retrieval_budget = total_window - sum(所有其他层)
这意味着检索空间不再是一个固定值，而是一个动态弹性空间。

当使用大窗口模型（如 128K）时：

各层预算不变，但因为总窗口变大了，retrieval_budget 会自动暴涨。
检索可以从以前的几条记录，变成几百条记录，甚至更多。
当使用小窗口模型时：

retrieval_budget 会变小，但永远不会为负。
这就像财务预算，固定开支不变，收入（总窗口）大了，可用于灵活开支（检索）的预算自然就多了。

3. 绝对安全

由于是按优先级从高到低填充，填满一层就进下一层，
检索空间又是最后计算出来的弹性值，物理上不可能超限。
你永远不需要在 assembly_prompt 时去手动截断检索结果，
只需要把 retriever 生成的所有历史都塞进去，预算管理模块会自动帮你刹车。

4. 多模型适配
"""
from dataclasses import dataclass, field
from typing import Dict

from backend.core.config import settings
from backend.core.logger import logger


# 已知模型的上下文窗口大小映射
# 2026-06-06 LLM 切换: MiniMax-M3 走 /anthropic 兼容层,官方文档标注 1,000,000 上下文窗口
MODEL_CONTEXT_WINDOWS: Dict[str, int] = {
    "MiniMax-M3": 1_000_000,   # 1M (官方文档)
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

    # @property 是 Python 中非常著名且好用的一个装饰器（Decorator）。
    # 它的核心作用是：把一个“方法（函数）”伪装成一个普通的“属性（变量）”。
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
        # 各层仍以 settings.TOKEN_* 为基线 + 大窗口上界,避免硬编码与配置漂移
        budget = TokenBudget(
            total_window=window,
            max_output=min(settings.TOKEN_MAX_OUTPUT, 4096),
            system_prompt=min(settings.TOKEN_SYSTEM_PROMPT, 2000),
            user_memory=min(settings.TOKEN_USER_MEMORY, 800),
            recent_turns=min(window // 4, settings.TOKEN_RECENT_TURNS),  # 最多 25% 给近期会话
            current_input=settings.TOKEN_CURRENT_INPUT,
        )

    logger.info(f"Token 预算已创建: {budget.summary()}")
    return budget
