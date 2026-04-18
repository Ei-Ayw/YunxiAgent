"""
模块: agent_orchestrator

功能描述: Agent 核心调度总线。
负责协调 LLM 提供商、记忆管理器以及（未来的）工具调用模块，
将用户输入转化为结构化的 SSE 流式响应。
"""
import json
from typing import AsyncGenerator

from backend.core.interfaces.base_llm import BaseLLMProvider
from backend.core.logger import logger
from backend.services.memory.memory_manager import MemoryManager


class AgentOrchestrator:
    """
    Agent 调度总线。

    整合 LLM 模型调用、会话记忆管理与 SSE 流式输出，
    是后端处理用户请求的核心入口。
    """

    def __init__(self, llm_provider: BaseLLMProvider, memory: MemoryManager):
        """
        初始化 Agent 编排器。

        :param llm_provider: 实现了 BaseLLMProvider 接口的 LLM 提供商实例
        :param memory: 会话记忆管理器实例
        """
        self.llm = llm_provider
        self.memory = memory
        logger.info("Agent 编排器初始化完成")

    async def handle_chat_stream(
        self, session_id: str, prompt: str, **kwargs
    ) -> AsyncGenerator[str, None]:
        """
        处理用户对话请求，返回 SSE 格式的流式数据块。

        流程:
        1. 将用户消息存入记忆
        2. 组装完整上下文并调用 LLM
        3. 将 LLM 输出逐块包装为 SSE 格式
        4. 将助手完整回复存入记忆

        :param session_id: 会话唯一标识
        :param prompt: 用户的输入文本
        :param kwargs: 传递给 LLM 的额外参数
        :return: 异步生成器，产出 SSE 格式字符串
        """
        # 1. 将用户消息存入会话记忆
        self.memory.add_message(session_id=session_id, role="user", content=prompt)
        messages = self.memory.get_messages(session_id)
        logger.info(f"处理会话 {session_id[:8]}... 的请求，上下文长度: {len(messages)} 条")

        # 用于收集助手的完整回复文本
        full_assistant_reply = ""

        try:
            # 2. 调用大语言模型，获取流式输出
            async for chunk in self.llm.chat_stream(messages=messages, **kwargs):
                full_assistant_reply += chunk

                # 3. 将每个文本块包装为 SSE 标准格式
                data = json.dumps({"content": chunk}, ensure_ascii=False)
                yield f"data: {data}\n\n"

        except Exception as e:
            logger.error(f"LLM 调用异常: {str(e)}")
            error_data = json.dumps({"error": str(e)}, ensure_ascii=False)
            yield f"data: {error_data}\n\n"

        finally:
            # 4. 将助手的完整回复存入记忆，供后续对话使用
            if full_assistant_reply:
                self.memory.add_message(
                    session_id=session_id,
                    role="assistant",
                    content=full_assistant_reply,
                )

            # SSE 流结束标志
            yield "data: [DONE]\n\n"
