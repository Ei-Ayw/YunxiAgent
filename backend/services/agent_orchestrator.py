"""
模块: agent_orchestrator

功能描述: Agent 核心调度总线。
负责协调 LLM 提供商、三层记忆系统（用户记忆/会话记忆/历史记忆）、
Token 预算分配器与工具注册器，实现 ReAct 推理循环。

v2.0 改造要点:
- 删除直接调用 memory.get_messages() 获取全量历史的旧逻辑
- 改为通过 ContextAssembler.assemble() 获取预算化的上下文
- 首轮推理使用完整组装（含历史检索），后续轮次使用工具续推组装
- 会话结束后异步归档到历史记忆（ES）
"""
import json
import asyncio
import time
from typing import AsyncGenerator, List, Dict, Any

from backend.core.config import settings
from backend.core.interfaces.base_llm import BaseLLMProvider
from backend.core.logger import logger
from backend.core.token_budget import TokenBudget, create_budget_for_model
from backend.core.tracing import get_tracer
from backend.services.memory.memory_manager import MemoryManager
from backend.services.memory.context_assembler import ContextAssembler
from backend.services.memory.history_retriever import HistoryRetriever
from backend.services.tool_manager import registry
from backend.services.skill_manager import skill_manager

_tracer = get_tracer("agent.orchestrator")


class AgentOrchestrator:
    """
    Agent 调度总线 v2.0。
    核心升级: 集成三层记忆系统 + Token 预算分配。
    """

    def __init__(
        self,
        llm_provider: BaseLLMProvider,
        memory: MemoryManager,
        context_assembler: ContextAssembler,
        history_retriever: HistoryRetriever = None,
    ):
        self.llm = llm_provider
        self.memory = memory
        self.assembler = context_assembler
        self.retriever = history_retriever
        logger.info("Agent 编排器 v2.0 初始化完成 (三层记忆 + Token 预算)")

    async def handle_chat_stream(
        self, session_id: str, prompt: str, **kwargs
    ) -> AsyncGenerator[str, None]:
        # OTel: 用一个 root span 覆盖整轮对话，子调用自动挂在下面
        with _tracer.start_as_current_span("agent.chat_stream") as span:
            span.set_attribute("session.id", session_id[:8])
            span.set_attribute("llm.model", kwargs.get("model", settings.DEFAULT_MODEL))
            span.set_attribute("prompt.length", len(prompt))

            async for chunk in self._do_handle_chat_stream(session_id, prompt, **kwargs):
                yield chunk

    async def _do_handle_chat_stream(
        self, session_id: str, prompt: str, **kwargs
    ) -> AsyncGenerator[str, None]:
        # 0. 获取用户信息并创建 Token 预算
        user_id = self.memory.get_session_user_id(session_id)
        model = kwargs.get("model", settings.DEFAULT_MODEL)
        budget = create_budget_for_model(model)

        # 1. 记录用户消息到持久化存储
        self.memory.add_message(session_id=session_id, role="user", content=prompt)
        
        # 2. 准备工具集
        tool_schemas = registry.get_schemas()
        self.llm.bind_tools(tool_schemas)

        # 3. 推理循环 (ReAct)
        max_turns = 5
        current_turn = 0
        is_first_turn = True
        
        while current_turn < max_turns:
            current_turn += 1
            turn_start_time = time.perf_counter()

            # 4. 组装上下文 (核心升级点)
            if is_first_turn:
                # 首轮: 完整组装（系统提示 + 用户记忆 + 压缩会话 + 历史检索 + 用户输入）
                messages = await self.assembler.assemble(
                    session_id=session_id,
                    user_id=user_id,
                    user_input=prompt,
                    budget=budget,
                )
                is_first_turn = False

                # 向前端发送预算报告
                budget_report = self.assembler.get_budget_report(messages, budget)
                yield f"data: {json.dumps({'budget': budget_report}, ensure_ascii=False)}\n\n"
            else:
                # 后续轮次: 工具续推组装（不重新检索历史，将检索预算让给会话）
                messages = await self.assembler.assemble_for_tool_continuation(
                    session_id=session_id,
                    user_id=user_id,
                    budget=budget,
                )
            
            # 5. 获取当前可用工具定义 (无状态传递)
            tools_def = registry.get_tools_metadata()
            
            logger.info(f"会话 {session_id[:8]} 第 {current_turn} 轮推理开始...")

            assistant_text_accumulator = ""
            current_tool_calls = []
            first_token_time = None

            try:
                # 记录 LLM 开始时间
                llm_start = time.perf_counter()
                async for chunk in self.llm.chat_stream(
                    messages=messages, 
                    tools=tools_def if tools_def else None,
                    **kwargs
                ):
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

        # 6. 异步归档：将会话摘要写入历史记忆 (ES)
        asyncio.create_task(
            self._archive_to_history(session_id, user_id)
        )

    async def _archive_to_history(self, session_id: str, user_id: str):
        """
        会话结束后，异步将压缩摘要归档到历史记忆库。

        B-7 改造: 优先推 Kafka (memory.archive)，由独立 worker 消费；
        Kafka 未启用或发送失败时回落到直调 retriever，保持向下兼容。
        """
        if not self.retriever:
            return

        try:
            from backend.services.memory.database import db

            # 获取该会话的压缩摘要
            row = await db.fetch_one(
                "SELECT summary_text, topic FROM session_summaries WHERE session_id = $1",
                (session_id,)
            )

            if not (row and row.get("summary_text")):
                logger.debug(f"会话 {session_id[:8]} 无压缩摘要，跳过归档")
                return

            # 优先走 Kafka
            from backend.services.kafka_producer import kafka_producer
            published = await kafka_producer.publish_archive(
                user_id=user_id,
                session_id=session_id,
                summary_text=row["summary_text"],
                topic=row.get("topic", ""),
            )

            if published:
                logger.info(f"会话 {session_id[:8]} 归档消息已推 Kafka")
                return

            # Fallback: Kafka 不可用时直调
            chunks_indexed = await self.retriever.index_session_memory(
                user_id=user_id,
                session_id=session_id,
                summary_text=row["summary_text"],
                topic=row.get("topic", ""),
            )
            if chunks_indexed > 0:
                logger.info(
                    f"会话 {session_id[:8]} 已归档到历史记忆 (fallback 直调, {chunks_indexed} chunks)"
                )

        except Exception as e:
            logger.warning(f"历史记忆归档失败 [{session_id[:8]}]: {str(e)}")
