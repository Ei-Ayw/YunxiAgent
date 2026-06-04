"""
模块: context_assembler

功能描述: 上下文组装器 — 整个记忆系统的总调度中心。
按 Token 预算严格组装 Prompt，协调用户记忆、会话压缩、历史检索三层记忆，
从物理上保证最终的 Prompt 永远不会超出模型上下文窗口。

组装优先级 (从高到低):
① 系统提示词 + 动态技能 (不可压缩)
② 用户偏好记忆 (不可压缩)
③ 近期会话 (滑动窗口 + auto compact)
④ 动态历史检索 (弹性空间)
⑤ 当前用户输入
"""
from typing import List, Dict, Any, Optional

from backend.core.logger import logger
from backend.core.config import settings
from backend.core.token_counter import count_tokens, count_messages, truncate_to_tokens
from backend.core.token_budget import TokenBudget
from backend.services.memory.user_memory import UserMemoryStore
from backend.services.memory.session_compactor import SessionCompactor
from backend.services.memory.history_retriever import HistoryRetriever
from backend.services.memory.memory_manager import MemoryManager
from backend.services.skill_manager import skill_manager


class ContextAssembler:
    """
    上下文组装器。

    像财务总监一样管理上下文窗口的每一个 Token，
    按优先级从高到低填充各层记忆，天然保证不超限。
    """

    def __init__(
        self,
        memory: MemoryManager,
        user_memory: UserMemoryStore,
        session_compactor: SessionCompactor,
        history_retriever: HistoryRetriever,
    ):
        self.memory = memory
        self.user_memory = user_memory
        self.compactor = session_compactor
        self.retriever = history_retriever
        logger.info("上下文组装器初始化完成")

    async def assemble(
        self,
        session_id: str,
        user_id: str,
        user_input: str,
        budget: TokenBudget,
        routed_skill_block: str = "",
    ) -> List[Dict[str, str]]:
        """
        按 Token 预算严格组装完整的 Prompt 消息列表。

        :param session_id: 当前会话 ID
        :param user_id: 用户 ID
        :param user_input: 用户当前输入文本
        :param budget: Token 预算分配方案
        :return: 组装好的消息列表，可直接传给 LLM
        """
        messages = []
        budget_log = {}  # 记录每层实际使用的 token 数

        # ========== ① 系统提示词 + 动态技能注入 ==========
        system_content = self._build_system_prompt(budget.system_prompt, routed_skill_block)
        messages.append({"role": "system", "content": system_content})
        budget_log["system_prompt"] = count_tokens(system_content)

        # ========== ② 用户偏好记忆 ==========
        user_mem_text = self.user_memory.load(user_id)
        if user_mem_text:
            user_mem_truncated = truncate_to_tokens(user_mem_text, budget.user_memory)
            messages.append({
                "role": "system",
                "content": f"[用户偏好与规则]\n{user_mem_truncated}"
            })
            budget_log["user_memory"] = count_tokens(user_mem_truncated)
        else:
            budget_log["user_memory"] = 0

        # ========== ③ 近期会话 (滑动窗口 + auto compact) ==========
        all_messages = await self.memory.get_messages(session_id)
        all_messages = [m for m in all_messages if m.get("role") in ["user", "assistant", "tool", "system"]]
        compacted = await self.compactor.get_compacted_messages(
            session_id=session_id,
            all_messages=all_messages,
            max_tokens=budget.recent_turns,
        )
        messages.extend(compacted)
        budget_log["recent_turns"] = count_messages(compacted)

        # ========== ④ 动态历史检索 (弹性空间) ==========
        retrieval_budget = budget.retrieval_budget
        if retrieval_budget > 50:  # 至少 50 tokens 才有意义检索
            retrieved_text = await self.retriever.search(
                query=user_input,
                user_id=user_id,
                max_tokens=retrieval_budget,
                session_id=session_id,  # 排除当前会话
            )
            if retrieved_text:
                messages.append({
                    "role": "system",
                    "content": f"[相关历史记忆]\n{retrieved_text}"
                })
                budget_log["history_retrieval"] = count_tokens(retrieved_text)
            else:
                budget_log["history_retrieval"] = 0
        else:
            budget_log["history_retrieval"] = 0

        # ========== ⑤ 当前用户输入 ==========
        input_truncated = truncate_to_tokens(user_input, budget.current_input)
        messages.append({"role": "user", "content": input_truncated})
        budget_log["current_input"] = count_tokens(input_truncated)

        # 输出预算使用报告
        total_used = count_messages(messages)
        budget_log["total_used"] = total_used
        budget_log["total_window"] = budget.total_window
        budget_log["remaining_for_output"] = budget.total_window - total_used

        logger.info(
            f"上下文组装完成 [{session_id[:8]}]: "
            f"系统={budget_log['system_prompt']}, "
            f"用户记忆={budget_log['user_memory']}, "
            f"近期会话={budget_log['recent_turns']}, "
            f"历史检索={budget_log['history_retrieval']}, "
            f"输入={budget_log['current_input']} | "
            f"总计={total_used}/{budget.total_window} tokens "
            f"(剩余 {budget_log['remaining_for_output']} 给输出)"
        )

        return messages

    async def assemble_for_tool_continuation(
        self,
        session_id: str,
        user_id: str,
        budget: TokenBudget,
        routed_skill_block: str = "",
    ) -> List[Dict[str, str]]:
        """
        为 ReAct 循环中的工具调用后续推理组装上下文。
        
        与 assemble() 的区别:
        - 不重新执行历史检索（避免每轮都查 ES）
        - 不重新添加用户输入（已在首轮添加）
        - 仅更新近期会话（包含新的工具调用结果）

        :param session_id: 当前会话 ID
        :param user_id: 用户 ID
        :param budget: Token 预算分配方案
        :return: 更新后的消息列表
        """
        messages = []

        # ① 系统提示词
        system_content = self._build_system_prompt(budget.system_prompt, routed_skill_block)
        messages.append({"role": "system", "content": system_content})

        # ② 用户偏好记忆
        user_mem_text = self.user_memory.load(user_id)
        if user_mem_text:
            user_mem_truncated = truncate_to_tokens(user_mem_text, budget.user_memory)
            messages.append({
                "role": "system",
                "content": f"[用户偏好与规则]\n{user_mem_truncated}"
            })

        # ③ 近期会话 (包含了最新的工具调用和结果)
        # 将更多预算分配给会话，因为不需要检索了
        tool_turn_budget = budget.recent_turns + budget.retrieval_budget
        all_messages = await self.memory.get_messages(session_id)
        all_messages = [m for m in all_messages if m.get("role") in ["user", "assistant", "tool", "system"]]
        compacted = await self.compactor.get_compacted_messages(
            session_id=session_id,
            all_messages=all_messages,
            max_tokens=tool_turn_budget,
        )
        messages.extend(compacted)

        total_used = count_messages(messages)
        logger.info(
            f"工具续推组装完成 [{session_id[:8]}]: "
            f"{total_used}/{budget.total_window} tokens"
        )

        return messages

    def _build_system_prompt(self, max_tokens: int, routed_skill_block: str = "") -> str:
        """
        构建系统提示词，包含核心指令和动态技能注入。
        在预算内尽量保留完整内容。
        """
        base_prompt = settings.DEFAULT_SYSTEM_PROMPT
        
        # 动态注入技能指令（路由开启时仅注入 routed skill block）
        if routed_skill_block:
            skill_prompts = routed_skill_block
        elif settings.SKILL_ROUTING_ENABLED:
            skill_prompts = ""
        else:
            skill_prompts = skill_manager.get_active_prompts()

        if skill_prompts:
            full_prompt = f"{base_prompt}\n\n{skill_prompts}"
        else:
            full_prompt = base_prompt

        # 按预算截断
        return truncate_to_tokens(full_prompt, max_tokens)

    def get_budget_report(
        self, messages: List[Dict], budget: TokenBudget
    ) -> Dict[str, Any]:
        """
        生成预算使用报告，可用于前端 SystemHealth 面板展示。
        """
        total = count_messages(messages)
        return {
            "total_window": budget.total_window,
            "total_used": total,
            "utilization_pct": round(total / budget.total_window * 100, 1),
            "remaining_for_output": budget.total_window - total,
            "budget_breakdown": {
                "system_prompt": budget.system_prompt,
                "user_memory": budget.user_memory,
                "recent_turns": budget.recent_turns,
                "retrieval": budget.retrieval_budget,
                "current_input": budget.current_input,
                "output_reserved": budget.max_output,
            }
        }
