"""
模块: agent_orchestrator

功能描述: Agent 核心调度总线。
负责协调 LLM 提供商、记忆管理器与工具注册器，实现 ReAct 推理循环。
"""
import json
import asyncio
import time
from typing import AsyncGenerator, List, Dict, Any

from backend.core.config import settings
from backend.core.interfaces.base_llm import BaseLLMProvider
from backend.core.logger import logger
from backend.services.memory.memory_manager import MemoryManager
from backend.services.tool_manager import registry
from backend.services.skill_manager import skill_manager


class AgentOrchestrator:
    """
    Agent 调度总线。
    负责协调 LLM、记忆与工具，实现推理循环。
    """

    def __init__(self, llm_provider: BaseLLMProvider, memory: MemoryManager):
        self.llm = llm_provider
        self.memory = memory
        logger.info("Agent 编排器初始化完成")

    async def handle_chat_stream(
        self, session_id: str, prompt: str, **kwargs
    ) -> AsyncGenerator[str, None]:
        # 1. 记录用户意图
        self.memory.add_message(session_id=session_id, role="user", content=prompt)
        
        # 2. 准备工具集
        tool_schemas = registry.get_schemas()
        self.llm.bind_tools(tool_schemas)

        # 3. 推理循环 (ReAct)
        max_turns = 5
        current_turn = 0
        
        while current_turn < max_turns:
            current_turn += 1
            turn_start_time = time.perf_counter()
            
            history = self.memory.get_messages(session_id)
            
            # 4. 组装系统指令 (核心能力 + 动态技能)
            skill_prompts = skill_manager.get_active_prompts()
            system_prompt = settings.DEFAULT_SYSTEM_PROMPT
            if skill_prompts:
                system_prompt += f"\n\n{skill_prompts}"
            
            messages = [{"role": "system", "content": system_prompt}] + history
            
            logger.info(f"会话 {session_id[:8]} 第 {current_turn} 轮推理开始...")

            assistant_text_accumulator = ""
            current_tool_calls = []
            first_token_time = None

            try:
                # 记录 LLM 开始时间
                llm_start = time.perf_counter()
                async for chunk in self.llm.chat_stream(messages=messages, **kwargs):
                    if not first_token_time:
                        first_token_time = time.perf_counter()
                    
                    if chunk["type"] == "text":
                        content = chunk["content"]
                        assistant_text_accumulator += content
                        yield f"data: {json.dumps({'content': content}, ensure_ascii=False)}\n\n"
                    elif chunk["type"] == "tool_call":
                        current_tool_calls = chunk["tool_calls"]
                    elif chunk["type"] == "error":
                        yield f"data: {json.dumps({'error': chunk['content']}, ensure_ascii=False)}\n\n"
                        return
                
                llm_duration = time.perf_counter() - llm_start
                first_token_latency = (first_token_time - llm_start) if first_token_time else 0

                # 5. 处理工具调用
                tools_duration = 0
                if current_tool_calls:
                    # 记录助手意图
                    self.memory.add_message(
                        session_id=session_id,
                        role="assistant",
                        content=assistant_text_accumulator or None,
                        tool_calls=current_tool_calls
                    )

                    # 并发执行独立工具 (Optimization)
                    async def run_tool(tc):
                        fname = tc["function"]["name"]
                        fargs_str = tc["function"]["arguments"]
                        
                        try:
                            args = json.loads(fargs_str)
                            tool = registry.get_tool(fname)
                            if tool:
                                logger.info(f"并发执行工具 {fname}")
                                observation = await tool.execute(**args)
                            else:
                                observation = f"错误: 工具 '{fname}' 未找到。"
                        except Exception as e:
                            logger.error(f"工具执行异常: {str(e)}")
                            observation = f"出错: {str(e)}"
                        
                        return tc["id"], fname, str(observation)

                    # 向前端提示正在执行
                    tool_names = [tc["function"]["name"] for tc in current_tool_calls]
                    tool_names_str = ", ".join(tool_names)
                    yield f"data: {json.dumps({'status': f'正在并发执行工具: {tool_names_str}...'}, ensure_ascii=False)}\n\n"

                    tools_start = time.perf_counter()
                    # 使用 gather 提升速度
                    results = await asyncio.gather(*(run_tool(tc) for tc in current_tool_calls))
                    tools_duration = time.perf_counter() - tools_start

                    # 统一记录观测结果
                    for tc_id, fname, observation in results:
                        self.memory.add_message_with_tool_result(
                            session_id=session_id,
                            tool_call_id=tc_id,
                            name=fname,
                            content=observation
                        )
                    
                    # 汇报本轮性能指标
                    metrics = {
                        "llm_latency_ms": int(llm_duration * 1000),
                        "first_token_ms": int(first_token_latency * 1000),
                        "tools_latency_ms": int(tools_duration * 1000),
                        "turn": current_turn
                    }
                    yield f"data: {json.dumps({'metrics': metrics}, ensure_ascii=False)}\n\n"
                    
                    continue

                else:
                    # 最终回答
                    if assistant_text_accumulator:
                        self.memory.add_message(
                            session_id=session_id, 
                            role="assistant", 
                            content=assistant_text_accumulator
                        )
                    
                    # 汇报最终性能指标
                    metrics = {
                        "llm_latency_ms": int(llm_duration * 1000),
                        "first_token_ms": int(first_token_latency * 1000),
                        "turn": current_turn
                    }
                    yield f"data: {json.dumps({'metrics': metrics}, ensure_ascii=False)}\n\n"
                    break

            except Exception as e:
                logger.error(f"推理循环异常: {str(e)}")
                yield f"data: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"
                break

        # SSE 流结束标志
        yield "data: [DONE]\n\n"
