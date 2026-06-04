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
from typing import AsyncGenerator, List, Dict, Any, Optional

from opentelemetry.trace import Span, set_span_in_context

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
        span = _tracer.start_span("agent.chat_stream")
        span.set_attribute("session.id", session_id[:8])
        span.set_attribute("llm.model", kwargs.get("model", settings.DEFAULT_MODEL))
        span.set_attribute("prompt.length", len(prompt))

        try:
            async for chunk in self._do_handle_chat_stream(session_id, prompt, parent_span=span, **kwargs):
                yield chunk
        finally:
            span.end()

    async def _do_handle_chat_stream(
        self,
        session_id: str,
        prompt: str,
        parent_span: Optional[Span] = None,
        **kwargs,
    ) -> AsyncGenerator[str, None]:
        # 0. 获取用户信息并创建 # 1. 基础配置
        parent_ctx = set_span_in_context(parent_span) if parent_span is not None else None

        init_span = _tracer.start_span("agent.turn.initialize", context=parent_ctx)
        try:
            user_id = await self.memory.get_session_user_id(session_id)
            model = kwargs.get("model", "glm-4-flash")
            kwargs["model"] = model
            budget = create_budget_for_model(model)
            if parent_span is not None:
                parent_span.set_attribute("user.id", str(user_id)[:32])
        finally:
            init_span.end()

        # 1. 记录用户消息到持久化存储
        mem_span = _tracer.start_span("agent.memory.add_user_message", context=parent_ctx)
        try:
            await self.memory.add_message(session_id=session_id, role="user", content=prompt)
        finally:
            mem_span.end()

        # 首条消息后自动生成会话标题
        try:
            title_span = _tracer.start_span("agent.session.ensure_title", context=parent_ctx)
            try:
                msg_count = await self.memory.get_message_count(session_id)
                if msg_count <= 1:
                    await self.memory.try_generate_session_title(session_id, prompt)
            finally:
                title_span.end()
        except Exception as e:
            logger.warning(f"会话标题生成失败 [{session_id[:8]}]: {e}")

        # 2. 技能路由：每个用户回合都执行一次，并在本次 ReAct 轮次内复用
        routed_skill_block = ""
        try:
            skill_span = _tracer.start_span("agent.skill.route", context=parent_ctx)
            try:
                routed_skill_block, routed_details = skill_manager.build_routed_skill_block(
                    user_input=prompt,
                    total_token_cap=settings.SKILL_ROUTED_MAX_TOKENS_TOTAL,
                )
                skill_span.set_attribute("skill.route.hit_count", len(routed_details or []))
            finally:
                skill_span.end()
            if routed_details:
                details_text = json.dumps(routed_details, ensure_ascii=False)
                yield f"data: {json.dumps({'trace': {'type': 'skill_route', 'title': '技能路由命中', 'content': details_text}}, ensure_ascii=False)}\n\n"
        except Exception as e:
            logger.warning(f"技能路由失败 [{session_id[:8]}]: {e}")

        # 3. 无状态化：tools 在 chat_stream 时作为参数传递，这里不再 bind_tools
        # （历史 bind_tools 会污染共享 LLM 实例，P0-3 已废弃）

        # 4. 推理循环 (ReAct)
        max_turns = 5
        current_turn = 0
        is_first_turn = True
        final_response_emitted = False

        # 提前告知前端正在准备上下文，避免长压缩阶段无感知
        yield f"data: {json.dumps({'status': '正在准备上下文...'}, ensure_ascii=False)}\n\n"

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
                    routed_skill_block=routed_skill_block,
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
                    routed_skill_block=routed_skill_block,
                )
            
            # 5. 获取当前可用工具定义 (无状态传递)
            tools_def = registry.get_schemas()
            
            logger.info(f"会话 {session_id[:8]} 第 {current_turn} 轮推理开始...")
            trace_start = {
                "round": current_turn,
                "stage": "reasoning_start",
                "status": "running",
                "title": f"第 {current_turn} 轮推理",
                "content": "开始推理"
            }
            yield f"data: {json.dumps({'trace': trace_start}, ensure_ascii=False)}\n\n"
            await self.memory.add_trace_event(
                session_id=session_id,
                round_num=current_turn,
                stage="reasoning_start",
                title=f"第 {current_turn} 轮推理",
                content="开始推理",
                status="running",
            )

            assistant_text_accumulator = ""
            reasoning_text_accumulator = ""
            current_tool_calls = []
            first_token_time = None

            try:
                # 记录 LLM 开始时间
                llm_span = _tracer.start_span("agent.llm.call", context=parent_ctx)
                try:
                    llm_span.set_attribute("llm.model", kwargs.get("model", settings.DEFAULT_MODEL))
                    llm_span.set_attribute("agent.turn", current_turn)
                    llm_span.set_attribute("llm.request.prompt.chars", len(prompt))
                    llm_span.set_attribute("llm.request.message_count", len(messages))
                    llm_span.add_event(
                        "llm.request",
                        {
                            "prompt": prompt,
                            "session_id": session_id,
                            "turn": current_turn,
                        },
                    )
                    llm_start = time.perf_counter()
                    llm_span.set_attribute("llm.request.start_unix_ms", int(time.time() * 1000))

                    llm_finish_reason = ""
                    llm_usage = None

                    async for chunk in self.llm.chat_stream(
                        messages=messages,
                        tools=tools_def if tools_def else None,
                        **kwargs
                    ):
                        if not first_token_time:
                            first_token_time = time.perf_counter()

                        if chunk["type"] == "text":
                            content = chunk["content"]
                            is_reasoning = chunk.get("reasoning", False)

                            if is_reasoning:
                                reasoning_text_accumulator += content
                                # 发送思维链，但不累加到最终回复
                                yield f"data: {json.dumps({'content': content, 'reasoning': True}, ensure_ascii=False)}\n\n"
                            else:
                                # 先缓存正文，等本轮结束确定无 tool_call 后再输出，避免顺序错乱
                                assistant_text_accumulator += content

                            if first_token_time is None:
                                first_token_time = time.perf_counter()
                        elif chunk["type"] == "tool_call":
                            current_tool_calls = chunk["tool_calls"]
                            if first_token_time is None:
                                first_token_time = time.perf_counter()
                        elif chunk["type"] == "meta":
                            llm_finish_reason = str(chunk.get("finish_reason") or "")
                            llm_usage = chunk.get("usage") if isinstance(chunk.get("usage"), dict) else None
                        elif chunk["type"] == "error":
                            llm_span.set_attribute("llm.status", "error")
                            llm_span.add_event(
                                "llm.error",
                                {
                                    "error": str(chunk.get("content") or ""),
                                    "turn": current_turn,
                                },
                            )
                            yield f"data: {json.dumps({'error': chunk['content']}, ensure_ascii=False)}\n\n"
                            return

                    llm_duration = time.perf_counter() - llm_start
                    first_token_latency = (first_token_time - llm_start) if first_token_time else 0
                    llm_span.set_attribute("llm.duration.ms", int(llm_duration * 1000))
                    llm_span.set_attribute("llm.first_token.ms", int(first_token_latency * 1000))
                    llm_span.set_attribute("llm.tool_calls.count", len(current_tool_calls))
                    llm_span.set_attribute("llm.status", "success")
                    if llm_finish_reason:
                        llm_span.set_attribute("llm.response.finish_reason", llm_finish_reason)
                    if llm_usage:
                        llm_span.set_attribute("llm.usage.prompt_tokens", int(llm_usage.get("prompt_tokens", 0) or 0))
                        llm_span.set_attribute("llm.usage.completion_tokens", int(llm_usage.get("completion_tokens", 0) or 0))
                    llm_span.add_event(
                        "llm.response",
                        {
                            "finish_reason": llm_finish_reason or "",
                            "assistant_text": assistant_text_accumulator,
                            "reasoning_text": reasoning_text_accumulator,
                            "turn": current_turn,
                        },
                    )
                finally:
                    llm_span.end()

                # 5. 处理工具调用
                tools_duration = 0
                if current_tool_calls:
                    # 记录助手意图
                    await self.memory.add_message(
                        session_id=session_id,
                        role="assistant",
                        content=assistant_text_accumulator or None,
                        tool_calls=current_tool_calls
                    )

                    # 并发执行独立工具 (Optimization)
                    async def run_tool(tc):
                        fname = tc["function"]["name"]
                        fargs_str = tc["function"]["arguments"]

                        tool_span = _tracer.start_span(f"agent.tool.{fname}", context=parent_ctx)
                        try:
                            tool_span.set_attribute("tool.name", fname)
                            tool_span.set_attribute("agent.turn", current_turn)
                            tool_span.set_attribute("tool.call_id", tc.get("id", ""))
                            tool_span.set_attribute("tool.args.length", len(fargs_str or ""))
                            tool_span.add_event(
                                "tool.request",
                                {
                                    "tool_name": fname,
                                    "tool_call_id": str(tc.get("id", "") or ""),
                                    "arguments": fargs_str or "{}",
                                    "turn": current_turn,
                                },
                            )
                            try:
                                args = json.loads(fargs_str)
                                tool = registry.get_tool(fname)
                                if tool:
                                    logger.info(f"并发执行工具 {fname}")
                                    observation = await tool.execute(**args)
                                    tool_span.set_attribute("tool.status", "success")
                                    tool_span.add_event(
                                        "tool.response",
                                        {
                                            "tool_name": fname,
                                            "tool_call_id": str(tc.get("id", "") or ""),
                                            "result": str(observation),
                                            "status": "success",
                                            "turn": current_turn,
                                        },
                                    )
                                else:
                                    observation = f"错误: 工具 '{fname}' 未找到。"
                                    tool_span.set_attribute("tool.status", "not_found")
                                    tool_span.add_event(
                                        "tool.response",
                                        {
                                            "tool_name": fname,
                                            "tool_call_id": str(tc.get("id", "") or ""),
                                            "result": observation,
                                            "status": "not_found",
                                            "turn": current_turn,
                                        },
                                    )
                            except Exception as e:
                                logger.error(f"工具执行异常: {str(e)}")
                                tool_span.set_attribute("tool.status", "error")
                                tool_span.set_attribute("tool.error", str(e)[:200])
                                observation = f"出错: {str(e)}"
                                tool_span.add_event(
                                    "tool.response",
                                    {
                                        "tool_name": fname,
                                        "tool_call_id": str(tc.get("id", "") or ""),
                                        "result": observation,
                                        "status": "error",
                                        "error": str(e),
                                        "turn": current_turn,
                                    },
                                )
                        finally:
                            tool_span.end()

                        return tc["id"], fname, str(observation)

                    # 向前端提示正在执行
                    tool_names = [tc["function"]["name"] for tc in current_tool_calls]
                    tool_names_str = ", ".join(tool_names)
                    yield f"data: {json.dumps({'status': f'正在并发执行工具: {tool_names_str}...'}, ensure_ascii=False)}\n\n"
                    trace_tool_batch = {
                        "round": current_turn,
                        "stage": "tool_call",
                        "status": "running",
                        "title": f"第 {current_turn} 轮推理",
                        "content": f"执行工具: {tool_names_str}"
                    }
                    yield f"data: {json.dumps({'trace': trace_tool_batch}, ensure_ascii=False)}\n\n"
                    await self.memory.add_trace_event(
                        session_id=session_id,
                        round_num=current_turn,
                        stage="tool_call",
                        title=f"第 {current_turn} 轮推理",
                        content=f"执行工具: {tool_names_str}",
                        status="running",
                    )

                    for tc in current_tool_calls:
                        yield f"data: {json.dumps({'trace': {'type': 'tool_call', 'title': tc['function']['name'], 'content': tc['function']['arguments']}}, ensure_ascii=False)}\n\n"

                    tools_span = _tracer.start_span("agent.tools.batch", context=parent_ctx)
                    try:
                        tools_span.set_attribute("agent.turn", current_turn)
                        tools_span.set_attribute("tools.count", len(current_tool_calls))
                        tools_start = time.perf_counter()
                        # 使用 gather 提升速度
                        results = await asyncio.gather(*(run_tool(tc) for tc in current_tool_calls))
                        tools_duration = time.perf_counter() - tools_start
                        tools_span.set_attribute("tools.batch.ms", int(tools_duration * 1000))
                    finally:
                        tools_span.end()

                    # 统一记录观测结果，并实时回传给前端
                    for tc_id, fname, observation in results:
                        await self.memory.add_message_with_tool_result(
                            session_id=session_id,
                            tool_call_id=tc_id,
                            name=fname,
                            content=observation
                        )
                        yield f"data: {json.dumps({'tool_result': {'tool_call_id': tc_id, 'name': fname, 'content': observation, 'round': current_turn, 'stage': 'tool_result', 'status': 'success'}}, ensure_ascii=False)}\n\n"
                        trace_tool_result = {
                            "round": current_turn,
                            "stage": "tool_result",
                            "status": "success",
                            "title": f"第 {current_turn} 轮推理",
                            "content": f"{fname}: {observation}"
                        }
                        yield f"data: {json.dumps({'trace': trace_tool_result}, ensure_ascii=False)}\n\n"
                        await self.memory.add_trace_event(
                            session_id=session_id,
                            round_num=current_turn,
                            stage="tool_result",
                            title=f"第 {current_turn} 轮推理",
                            content=f"{fname}: {observation}",
                            status="success",
                        )

                    # 汇报本轮性能指标
                    metrics = {
                        "llm_latency_ms": int(llm_duration * 1000),
                        "first_token_ms": int(first_token_latency * 1000),
                        "tools_latency_ms": int(tools_duration * 1000),
                        "turn": current_turn
                    }
                    yield f"data: {json.dumps({'metrics': metrics}, ensure_ascii=False)}\n\n"
                    trace_time_cost = {
                        "round": current_turn,
                        "stage": "time_cost",
                        "status": "success",
                        "title": f"第 {current_turn} 轮推理",
                        "content": json.dumps(metrics, ensure_ascii=False)
                    }
                    yield f"data: {json.dumps({'trace': trace_time_cost}, ensure_ascii=False)}\n\n"
                    await self.memory.add_trace_event(
                        session_id=session_id,
                        round_num=current_turn,
                        stage="time_cost",
                        title=f"第 {current_turn} 轮推理",
                        content=json.dumps(metrics, ensure_ascii=False),
                        status="success",
                    )
                    trace_end = {
                        "round": current_turn,
                        "stage": "reasoning_end",
                        "status": "success",
                        "title": f"第 {current_turn} 轮推理",
                        "content": "本轮结束，进入下一轮"
                    }
                    yield f"data: {json.dumps({'trace': trace_end}, ensure_ascii=False)}\n\n"
                    await self.memory.add_trace_event(
                        session_id=session_id,
                        round_num=current_turn,
                        stage="reasoning_end",
                        title=f"第 {current_turn} 轮推理",
                        content="本轮结束，进入下一轮",
                        status="success",
                    )

                    continue

                else:
                    # 最终回答
                    final_text = assistant_text_accumulator
                    if not final_text.strip() and reasoning_text_accumulator.strip():
                        logger.info(f"会话 {session_id[:8]} 第 {current_turn} 轮命中 reasoning-only 回退输出")
                        final_text = reasoning_text_accumulator.strip()

                    if final_text.strip():
                        yield f"data: {json.dumps({'content': final_text}, ensure_ascii=False)}\n\n"
                        final_response_emitted = True
                        await self.memory.add_message(
                            session_id=session_id,
                            role="assistant",
                            content=final_text
                        )
                    else:
                        yield f"data: {json.dumps({'error': 'LLM 未返回可展示正文，请检查上游响应'}, ensure_ascii=False)}\n\n"

                    # 汇报最终性能指标
                    metrics = {
                        "llm_latency_ms": int(llm_duration * 1000),
                        "first_token_ms": int(first_token_latency * 1000),
                        "turn": current_turn
                    }
                    yield f"data: {json.dumps({'metrics': metrics}, ensure_ascii=False)}\n\n"
                    trace_end = {
                        "round": current_turn,
                        "stage": "reasoning_end",
                        "status": "success",
                        "title": f"第 {current_turn} 轮推理",
                        "content": "本轮结束"
                    }
                    yield f"data: {json.dumps({'trace': trace_end}, ensure_ascii=False)}\n\n"
                    await self.memory.add_trace_event(
                        session_id=session_id,
                        round_num=current_turn,
                        stage="reasoning_end",
                        title=f"第 {current_turn} 轮推理",
                        content="本轮结束",
                        status="success",
                    )
                    break

            except Exception as e:
                logger.error(f"推理循环异常: {str(e)}")
                yield f"data: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"
                break

        if not final_response_emitted:
            yield f"data: {json.dumps({'error': '多轮推理未产出最终回答，请缩小问题范围或检查工具返回'}, ensure_ascii=False)}\n\n"

        # SSE 流结束标志
        yield "data: [DONE]\n\n"

        # 6. 异步归档：将会话摘要写入历史记忆 (ES)
        asyncio.create_task(
            self._archive_to_history(session_id, user_id, parent_span=parent_span)
        )

    async def _archive_to_history(self, session_id: str, user_id: str, parent_span: Optional[Span] = None):
        """
        会话结束后，异步将压缩摘要归档到历史记忆库。

        B-7 改造: 优先推 Kafka (memory.archive)，由独立 worker 消费；
        Kafka 未启用或发送失败时回落到直调 retriever，保持向下兼容。
        """
        if not self.retriever:
            return

        try:
            parent_ctx = set_span_in_context(parent_span) if parent_span is not None else None
            archive_span = _tracer.start_span("agent.archive.session", context=parent_ctx)
            try:
                archive_span.set_attribute("session.id", session_id[:8])
                archive_span.set_attribute("user.id", str(user_id)[:32])

                from backend.services.memory.database import db

                # 获取该会话的压缩摘要
                load_span = _tracer.start_span("agent.archive.load_summary", context=parent_ctx)
                try:
                    row = await db.fetch_one(
                        "SELECT summary_text, topic FROM session_summaries WHERE session_id = :session_id",
                        {"session_id": session_id}
                    )
                finally:
                    load_span.end()

                if not (row and row.get("summary_text")):
                    archive_span.set_attribute("archive.skipped", True)
                    logger.debug(f"会话 {session_id[:8]} 无压缩摘要，跳过归档")
                    return

                # 优先走 Kafka
                from backend.services.kafka_producer import kafka_producer
                kafka_span = _tracer.start_span("agent.archive.kafka_publish", context=parent_ctx)
                try:
                    published = await kafka_producer.publish_archive(
                        user_id=user_id,
                        session_id=session_id,
                        summary_text=row["summary_text"],
                        topic=row.get("topic", ""),
                    )
                    kafka_span.set_attribute("archive.kafka.published", bool(published))
                finally:
                    kafka_span.end()

                if published:
                    archive_span.set_attribute("archive.path", "kafka")
                    logger.info(f"会话 {session_id[:8]} 归档消息已推 Kafka")
                    return

                # Fallback: Kafka 不可用时直调
                es_span = _tracer.start_span("agent.archive.es_fallback", context=parent_ctx)
                try:
                    chunks_indexed = await self.retriever.index_session_memory(
                        user_id=user_id,
                        session_id=session_id,
                        summary_text=row["summary_text"],
                        topic=row.get("topic", ""),
                    )
                    es_span.set_attribute("archive.es.chunks", int(chunks_indexed))
                finally:
                    es_span.end()

                archive_span.set_attribute("archive.path", "es_fallback")
                if chunks_indexed > 0:
                    logger.info(
                        f"会话 {session_id[:8]} 已归档到历史记忆 (fallback 直调, {chunks_indexed} chunks)"
                    )
            finally:
                archive_span.end()

        except Exception as e:
            logger.warning(f"历史记忆归档失败 [{session_id[:8]}]: {str(e)}")
