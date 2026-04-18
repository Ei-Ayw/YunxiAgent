"""
模块: agent_orchestrator

功能描述: Agent 核心调度总线。
负责协调 LLM 提供商、记忆管理器与工具注册器。
实现 ReAct 推理循环：思考 -> 调用工具 -> 观测 -> 最终回答。
"""
import json
import asyncio
from typing import AsyncGenerator, List, Dict, Any

from backend.core.interfaces.base_llm import BaseLLMProvider
from backend.core.logger import logger
from backend.services.memory.memory_manager import MemoryManager
from backend.services.tool_manager import registry
from backend.services.skill_manager import skill_manager


class AgentOrchestrator:
    """
    Agent 调度总线。

    整合 LLM 模型调用、会话记忆管理与工具执行。
    支持多轮工具调用循环与 SSE 状态实时推送。
    """

    def __init__(self, llm_provider: BaseLLMProvider, memory: MemoryManager):
        """
        初始化 Agent 编排器。
        """
        self.llm = llm_provider
        self.memory = memory
        logger.info("Agent 编排器初始化完成")

    async def handle_chat_stream(
        self, session_id: str, prompt: str, **kwargs
    ) -> AsyncGenerator[str, None]:
        """
        处理用户对话请求，支持 ReAct 循环与 SSE 流式输出。
        """
        # 1. 记录用户意图
        self.memory.add_message(session_id=session_id, role="user", content=prompt)
        
        # 2. 准备工具集 (每次请求都重新绑定以确保最新)
        tool_schemas = registry.get_schemas()
        self.llm.bind_tools(tool_schemas)

        # 3. 进入推理循环 (最大限制 5 轮，防止死循环)
        max_turns = 5
        current_turn = 0
        
        while current_turn < max_turns:
            current_turn += 1
            
            # 获取会话历史
            history = self.memory.get_messages(session_id)
            
            # 5. 组装系统指令 (核心能力 + 动态语法化技能)
            skill_prompts = skill_manager.get_active_prompts()
            system_prompt = "你是由云熙开发的强大 Agent 助手。请遵循 ReAct 思路通过工具回答问题。"
            if skill_prompts:
                system_prompt += f"\n\n{skill_prompts}"
            
            # 将系统指令插入第一条消息
            messages = [{"role": "system", "content": system_prompt}] + history
            
            logger.info(f"会话 {session_id[:8]} 第 {current_turn} 轮推理开始...")

            assistant_text_accumulator = ""
            current_tool_calls = []

            try:
                # 调用 LLM 获取流式响应
                async for chunk in self.llm.chat_stream(messages=messages, **kwargs):
                    # 处理文本内容
                    if chunk["type"] == "text":
                        content = chunk["content"]
                        assistant_text_accumulator += content
                        # 推送给前端
                        yield f"data: {json.dumps({'content': content}, ensure_ascii=False)}\n\n"
                    
                    # 处理工具调用指令
                    elif chunk["type"] == "tool_call":
                        current_tool_calls = chunk["tool_calls"]
                    
                    # 处理错误
                    elif chunk["type"] == "error":
                        yield f"data: {json.dumps({'error': chunk['content']}, ensure_ascii=False)}\n\n"
                        return

                # 4. 判断是否需要执行工具
                if current_tool_calls:
                    # 先将模型的“思考/指令”存入记忆 (OpenAI 规范要求)
                    self.memory.add_message(
                        session_id=session_id,
                        role="assistant",
                        content=assistant_text_accumulator or None,
                        tool_calls=current_tool_calls
                    )

                    # 执行所有工具调用
                    for tool_call in current_tool_calls:
                        func_name = tool_call["function"]["name"]
                        func_args_str = tool_call["function"]["arguments"]
                        
                        # 向前端发送“正在执行”状态提示
                        yield f"data: {json.dumps({'status': f'正在调用工具: {func_name}...'}, ensure_ascii=False)}\n\n"
                        
                        try:
                            args = json.loads(func_args_str)
                            tool = registry.get_tool(func_name)
                            
                            if tool:
                                logger.info(f"执行工具 {func_name}，参数: {args}")
                                observation = await tool.execute(**args)
                            else:
                                observation = f"错误: 工具 '{func_name}' 未找到。"
                            
                        except Exception as e:
                            logger.error(f"工具执行失败: {str(e)}")
                            observation = f"执行出错: {str(e)}"

                        # 将观测结果存入记忆
                        self.memory.add_message_with_tool_result(
                            session_id=session_id,
                            tool_call_id=tool_call["id"],
                            name=func_name,
                            content=str(observation)
                        )
                    
                    # 继续下一轮推理
                    continue

                else:
                    # 没有工具调用，说明是最终回答
                    if assistant_text_accumulator:
                        self.memory.add_message(
                            session_id=session_id, 
                            role="assistant", 
                            content=assistant_text_accumulator
                        )
                    break

            except Exception as e:
                logger.error(f"推理循环异常: {str(e)}")
                yield f"data: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"
                break

        # SSE 流结束标志
        yield "data: [DONE]\n\n"
