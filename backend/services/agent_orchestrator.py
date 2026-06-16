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

v2.1 P0 性能改造:
- P0-1 ReAct 一次 25 次串行 PG 写 -> 批量 (add_messages_bulk)
- P0-2 _active_sessions 进程内 dict -> Redis SETNX 分布式锁

v3.0 NL2SQL 改造:
- NL2SQL 作为 ReAct 循环内的工具(通过 ToolRegistry 注册)
- LLM 可通过 FC 调用 nl2sql 工具 → 拿到数据 → 继续推理 → 最终回答
- 多轮 ReAct 保证客服场景需要: 数据查询 → 结果分析 → 追加查询 → 综合回答
- NL2SQL_ENABLED 控制工具是否注册,不影响 ReAct 循环本身
"""
import json
import re
import asyncio
import time
import uuid
from typing import AsyncGenerator, List, Dict, Any, Optional

from backend.core.config import settings
from backend.core.interfaces.base_llm import BaseLLMProvider
from backend.core.langfuse import (
    langfuse_trace,
    langfuse_span,
    langfuse_generation,
    update_current_trace,
    get_current_trace_id,
    record_llm_call,
    flush_langfuse,
)
from backend.core.logger import logger
from backend.core.token_budget import TokenBudget, create_budget_for_model
from backend.services.memory.memory_manager import MemoryManager
from backend.services.memory.session_cache import session_cache
from backend.services.memory.context_assembler import ContextAssembler
from backend.services.memory.history_retriever import HistoryRetriever
from backend.services.tool_manager import registry
from backend.services.tools.registry_v2 import registry_v2
from backend.services.skill_manager import skill_manager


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
        # P0-2: 用 Redis SETNX 替代进程内 dict,实现跨进程互斥
        # 本进程 uuid 作为 lock owner,释放时做 compare-and-delete 防止误删
        self._instance_owner_id: str = str(uuid.uuid4())
        # P0-11: 强引用所有后台 archive task,避免被 GC 提前回收导致异常静默丢失
        self._archive_tasks: "set[asyncio.Task]" = set()
        logger.info(
            f"Agent 编排器 v2.0 初始化完成 (三层记忆 + Token 预算, owner_id={self._instance_owner_id[:8]})"
        )

    def safe_create_task(
        self,
        coro,
        name: str = "bg_task",
        track_in_archive: bool = False,
    ) -> asyncio.Task:
        """
        P0-9: 包一层 asyncio.create_task,内部 add_done_callback,
        让 background task 的异常能被 logger.exception 捕获,不再静默丢失。
        P0-11: 当 track_in_archive=True 时,把 task 强引用进 self._archive_tasks,
        回调里再 discard,避免被 GC 提前回收。

        等价于:asyncio.create_task(coro) + add_done_callback(_on_done)
        推荐用法:
            self.safe_create_task(coro, name="foo")
            # 等价 raw 写法 (不再使用):
            # task = asyncio.create_task(coro)
            # task.add_done_callback(_log_task_exception)
        """
        # 真正调用 asyncio.create_task 处
        task = asyncio.create_task(coro, name=name)

        def _on_done(t: asyncio.Task) -> None:
            try:
                exc = t.exception()
                if exc is not None:
                    logger.exception(
                        f"Background task failed: {name} exc={exc!r}"
                    )
            except asyncio.CancelledError:
                # task 被取消是正常路径,不要当异常
                pass
            except Exception as cb_err:
                logger.warning(f"_on_done 回调异常(已吞): {cb_err}")
            finally:
                if track_in_archive:
                    self._archive_tasks.discard(t)

        task.add_done_callback(_on_done)
        if track_in_archive:
            self._archive_tasks.add(task)
        return task

    async def handle_chat_stream(
        self, session_id: str, prompt: str, **kwargs
    ) -> AsyncGenerator[str, None]:
        # P0-2: Redis SETNX 分布式锁 (跨进程)
        # owner 串入 session_id 让不同 session 不互相干扰
        lock_owner = f"{self._instance_owner_id}:{session_id}"
        acquired = await session_cache.acquire_session_lock(session_id, lock_owner)
        if not acquired:
            logger.warning(
                f"会话 {session_id[:8]} 正在处理中,拒绝并发请求 (Redis 锁失败)"
            )
            yield f"data: {json.dumps({'error': 'session is processing, retry later'}, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
            return
        try:
            model = kwargs.get("model", settings.DEFAULT_MODEL)
            # trace name 包含用户提问摘要,让 Langfuse 列表视图一眼可辨
            # 截取前 40 字避免超长 name;strip 换行/空格让 UI 显示干净
            _prompt_excerpt = prompt.replace("\n", " ").strip()[:40]
            _trace_name = f"chat · {_prompt_excerpt}" if _prompt_excerpt else "chat"
            with langfuse_trace(
                _trace_name,
                input={"prompt": prompt},  # 用户问题显示在顶层 trace input
                session_id=session_id,
                as_type="agent",  # 触发 Langfuse Agent Graphs 视图
                tags=["feature:chat", f"model:{model}"],
                metadata={
                    "session.id": session_id[:8],
                    "llm.model": model,
                    "prompt.length": len(prompt),
                },
            ) as trace:
                # 第一时间把 trace_id 通过 SSE 推给前端,前端可以展示"在 Langfuse 中查看"链接
                tid = get_current_trace_id()
                if tid:
                    yield f"data: {json.dumps({'langfuse': {'trace_id': tid}}, ensure_ascii=False)}\n\n"

                # P13: 数据查询问题直接走 T2SQL,不要消耗 LLM / web_search。
                # 背景:MiniMax / web_search 经常 429,而 retail 模板通道本身已经 200 并发稳定。
                # 所以 Chat tab 里问"极光 Lite 2762 多少钱"也应直接查库并返回,
                # 不要求用户切 Text-to-SQL tab。
                if self._should_bypass_to_t2sql(prompt):
                    async for chunk in self._stream_t2sql_answer(session_id, prompt, kwargs.get("user_id")):
                        yield chunk
                else:
                    # 常规 ReAct:LLM 选择工具/最终回答
                    async for chunk in self._do_handle_chat_stream(session_id, prompt, lf_trace=trace, **kwargs):
                        yield chunk

                # P0-LF: 在 with 块退出前主动 flush,把 trace 同步推上云端。
                # 否则 SDK 默认 batch flush 可能 5-15s 才推一次,前端收到 [DONE]
                # 立刻点 Langfuse 链接会 404 (trace not found) — 用户报告的"无效链接"。
                # asyncio.to_thread 避免阻塞 event loop (flush 是 sync,走后台线程池)
                try:
                    await asyncio.to_thread(flush_langfuse)
                except Exception as _flush_err:
                    logger.debug(f"SSE 结束前 flush Langfuse 失败(已吞): {_flush_err}")
        finally:
            # P0-2: 释放 Redis 锁 (Lua 脚本保证只删自己的)
            try:
                await session_cache.release_session_lock(session_id, lock_owner)
            except Exception as _rel_err:
                logger.debug(f"释放 session 锁失败(已吞): {_rel_err}")

    @staticmethod
    def _should_bypass_to_t2sql(prompt: str) -> bool:
        """
        Chat tab 数据查询直达 T2SQL。

        命中规则:
        1. retail 模板直接命中(match_template)
        2. 常见业务关键词(价格/库存/销量/退款/客单价/评分/到货/推荐/对比/最便宜)
        """
        q = (prompt or "").strip()
        if not q:
            return False
        try:
            from backend.text2sql.domains.retail.templates import extract_slots, match_template
            from backend.text2sql.domains.retail.vocab import match_model
            tpl = match_template(q)
            if tpl is not None:
                # “A 和 B 区别”模板较宽,普通技术对比也会命中；必须看到真实零售实体/型号再 bypass。
                if getattr(tpl, "intent_code", "") == "retail_product_compare":
                    slots = extract_slots(q)
                    model_a = slots.get("model_a") or ""
                    model_b = slots.get("model_b") or ""
                    has_known_model = bool(match_model(model_a) or match_model(model_b))
                    has_retail_entity = any(e in q for e in ("手机", "电脑", "笔记本", "平板", "耳机", "商品", "产品", "型号"))
                    return has_known_model or has_retail_entity
                return True
        except Exception:
            pass
        # 短追问本身依赖上一轮 T2SQL session context,不能要求它带商品/订单实体词。
        if re.match(r"^(?:再来(?:\s*\d+\s*(?:个|款|条)?)?|更(?:便宜|贵)(?:点|的|一些)?)$", q):
            return True
        # 只靠“推荐/区别/比较”等泛词会误伤普通聊天(如“推荐 Python 学习路线”)。
        # bypass 必须同时有业务动作 + 业务实体；纯模板命中仍在上方直接放行。
        retail_actions = (
            "多少钱", "价格", "售价", "库存", "有货", "现货", "销量", "销售", "热销", "畅销",
            "退款", "退货", "客单价", "aov", "评分", "评价", "好评", "到货", "补货",
            "最便宜", "最贵", "上架", "新增客户", "再来", "更便宜", "更贵",
        )
        retail_entities = (
            "商品", "产品", "订单", "客户", "库存", "退款", "型号", "sku", "SKU",
            "手机", "电脑", "笔记本", "家电", "服装", "美妆", "食品", "鞋包",
            "平板", "电视", "空调", "冰箱", "洗衣机", "相机", "耳机",
        )
        if any(a in q for a in retail_actions) and any(e in q for e in retail_entities):
            return True

        # 兜底支持“极光 Lite 2762 多少钱”这类合成商品名:有价格/库存等强动作,
        # 且问题不像泛聊天(长度较短、无问候/学习/方案等泛语境)时才直达 T2SQL。
        strong_actions = ("多少钱", "价格", "售价", "库存", "有货", "现货", "评分", "到货", "补货")
        generic_context = ("学习", "路线", "方案", "代码", "怎么", "如何", "为什么", "介绍", "解释")
        return (
            any(a in q for a in strong_actions)
            and not any(g in q for g in generic_context)
            and len(q) <= 40
        )

    async def _stream_t2sql_answer(
        self, session_id: str, prompt: str, user_id: Optional[str] = None
    ) -> AsyncGenerator[str, None]:
        """把 T2SQL QueryOrchestrator 结果转换成 Chat SSE。

        Trace 设计 (与 LLM 路径对齐 round/stage 结构):
          1) intent_classify    — 归一化 + 模板/意图识别
          2) slot_extract       — 实体/槽位抽取
          3) plan               — 渠道选择 (template / model / need_clarification)
          4) sql_generate       — SQL 渲染/生成
          5) sql_validate       — sqlglot 语法 + 11 规则校验
          6) execute            — 只读执行 + EXPLAIN 成本
          7) render             — 行预览 + 口径标注 + 人话回复
          8) reasoning_end      — 本轮结束 + 状态汇总

        由于 QueryOrchestrator.process() 是一次性串行调用,所有 trace 在
        process() 返回后批量 yield。SSE 客户端按顺序消费,与 LLM 路径帧
        顺序一致,前端可共用渲染器。
        """
        effective_user_id = user_id or "chat_user"
        pending_messages: List[Dict[str, Any]] = [{"role": "user", "content": prompt}]
        yield f"data: {json.dumps({'status': '正在查询业务数据库...'}, ensure_ascii=False)}\n\n"

        def _push_trace(stage: str, content: Any) -> Dict[str, Any]:
            """构造单条 trace 帧,同时入 pending_messages buffer。"""
            content_str = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str)
            frame = {
                "round": 1,
                "stage": stage,
                "status": "success",
                "title": "第 1 轮推理",
                "content": content_str,
            }
            pending_messages.append({
                "role": "trace",
                "tool_call_id": f"t2sql-{stage}",
                "name": stage,
                "content": content_str,
            })
            return frame

        try:
            from backend.text2sql.orchestrator import query_orchestrator
            result = await query_orchestrator.process(
                question=prompt,
                request_id=f"chat-t2sql-{session_id[:8]}-{uuid.uuid4().hex[:12]}",
                user_id=effective_user_id,
                session_id=session_id,
                domain="retail",
            )
            latency = result.latency_detail or {}

            # channel 在多个 stage 都要用,提前计算
            channel = result.channel or "?"

            # Template 通道不走 context_builder,matched_entities/selected_tables 都为空。
            # 从生成的 SQL 反解表名,并从 channel 子串反推口径,补回 slot_extract/execute/render 帧。
            def _extract_tables_from_sql(sql_text: str) -> List[str]:
                if not sql_text:
                    return []
                try:
                    import sqlglot
                    parsed = sqlglot.parse_one(sql_text, dialect="postgres")
                    names = []
                    for t in parsed.find_all(sqlglot.exp.Table):
                        n = t.name
                        if n and n not in names:
                            names.append(n)
                    return names
                except Exception:
                    return []

            sql_tables = _extract_tables_from_sql(result.generated_sql)
            # 口径:优先用 selected_metrics,空时按 channel 反推(retail_template → 实时业务口径)
            scope_label = result.selected_metrics or []
            if not scope_label and channel == "retail_template":
                scope_label = ["实时业务口径(零售模板通道)"]

            # ============== Stage 1: intent_classify ==============
            trace_frame = _push_trace("intent_classify", {
                "归一化后问题": result.normalized_question or prompt,
                "渠道": result.channel or "?",
                "状态": result.state,
                "耗时_ms": latency.get("graph_ms", 0),
            })
            yield f"data: {json.dumps({'trace': trace_frame}, ensure_ascii=False)}\n\n"

            # ============== Stage 2: slot_extract ==============
            trace_frame = _push_trace("slot_extract", {
                "实体": result.matched_entities or [],
                "目标表": result.selected_tables or sql_tables,
                "目标列数": len(result.selected_columns or []),
                "目标指标(口径)": scope_label,
            })
            yield f"data: {json.dumps({'trace': trace_frame}, ensure_ascii=False)}\n\n"

            # ============== Stage 3: plan ==============
            plan_label = {
                "retail_template": "模板渲染(快速通道)",
                "model": "LLM 生成(3B 4-bit MLX)",
                "need_clarification": "反问澄清",
            }.get(channel, channel)
            trace_frame = _push_trace("plan", {
                "渠道": channel,
                "决策": plan_label,
                "修复次数": result.repair_attempt,
            })
            yield f"data: {json.dumps({'trace': trace_frame}, ensure_ascii=False)}\n\n"

            # ============== Stage 4: sql_generate ==============
            trace_frame = _push_trace("sql_generate", {
                "SQL": result.generated_sql,
                "耗时_ms": latency.get("generate_ms", 0),
            })
            yield f"data: {json.dumps({'trace': trace_frame}, ensure_ascii=False)}\n\n"

            # ============== Stage 5: sql_validate ==============
            v = result.verdict
            trace_frame = _push_trace("sql_validate", {
                "校验器": "sqlglot + 11 规则",
                "verdict": getattr(v, "verdict", "?"),
                "置信度": getattr(v, "confidence", 1.0),
                "理由": getattr(v, "rationale", ""),
                "耗时_ms": latency.get("validate_ms", 0),
            })
            yield f"data: {json.dumps({'trace': trace_frame}, ensure_ascii=False)}\n\n"

            # ============== Stage 6: execute ==============
            ror = result.read_only_result
            ror_dict = ror.model_dump() if hasattr(ror, "model_dump") else (ror or {})
            trace_frame = _push_trace("execute", {
                "执行器": "ReadOnlyExecutor(SET TRANSACTION READ ONLY)",
                "row_count": ror_dict.get("row_count", 0),
                "耗时_ms": ror_dict.get("execution_time_ms", 0) or latency.get("execute_ms", 0),
                "截断": ror_dict.get("truncated", False),
                "命中表": result.selected_tables or sql_tables,
            })
            yield f"data: {json.dumps({'trace': trace_frame}, ensure_ascii=False)}\n\n"

            # ============== Stage 7: render (row preview + 口径说明) ==============
            preview_rows = (ror_dict.get("rows") or [])[:3]
            preview_cols = ror_dict.get("columns") or []
            rendered = result.rendered
            rendered_dict = rendered.model_dump() if hasattr(rendered, "model_dump") else (rendered or {})
            trace_frame = _push_trace("render", {
                "口径": scope_label,
                "数据源表": result.selected_tables or sql_tables,
                "样例行(前 3 条)": {"列": preview_cols, "行": preview_rows},
                "置信度": rendered_dict.get("confidence", 1.0),
                "sql_status": rendered_dict.get("sql_status", "executed"),
                "耗时_ms": latency.get("render_ms", 0),
            })
            yield f"data: {json.dumps({'trace': trace_frame}, ensure_ascii=False)}\n\n"

            # ============== Stage 8: reasoning_end ==============
            trace_frame = _push_trace("reasoning_end", {
                "本轮状态": result.state,
                "渠道": result.channel,
                "总耗时_ms": latency.get("total_ms", 0),
                "说明": "本轮结束(T2SQL 旁路为单轮推理)",
            })
            yield f"data: {json.dumps({'trace': trace_frame}, ensure_ascii=False)}\n\n"

            # ============== 最终 content + metrics ==============
            text = rendered_dict.get("text", "") if isinstance(rendered_dict, dict) else ""
            if not text:
                md = ror_dict.get("markdown_table", "")
                if md:
                    text = f"查询完成,结果如下:\n\n{md}"
                elif result.error_message:
                    text = f"查询失败:{result.error_message}"
                else:
                    text = "没有查到匹配的数据。"
            yield f"data: {json.dumps({'content': text}, ensure_ascii=False)}\n\n"
            pending_messages.append({"role": "assistant", "content": text})
            yield f"data: {json.dumps({'metrics': {'channel': result.channel, 'state': result.state, 'latency': result.latency_detail}}, ensure_ascii=False)}\n\n"
        except Exception as e:
            logger.exception(f"chat t2sql bypass 失败 [{session_id[:8]}]: {e}")
            err_text = f"Text-to-SQL 查询失败:{str(e)[:200]}"
            pending_messages.append({"role": "assistant", "content": err_text})
            yield f"data: {json.dumps({'error': err_text}, ensure_ascii=False)}\n\n"
        finally:
            try:
                await self.memory.add_messages_bulk(
                    user_id=effective_user_id,
                    session_id=session_id,
                    msgs=pending_messages,
                )
            except Exception as _bulk_err:
                logger.exception(f"chat t2sql bypass 消息落库失败: {_bulk_err}")
            yield "data: [DONE]\n\n"

    async def _do_handle_chat_stream(
        self,
        session_id: str,
        prompt: str,
        lf_trace=None,
        **kwargs,
    ) -> AsyncGenerator[str, None]:
        # P0-1: 批量写入缓冲区。整个 ReAct loop 内的所有 add_message /
        # add_message_with_tool_result / add_trace_event 都先 append 到这里,
        # 在函数末尾统一一次 add_messages_bulk。
        # 之前每轮约 6-10 次串行 PG INSERT, 5 轮 + 1 用户 = ~50 次往返,
        # 改造后压成 1 次往返。
        _pending_messages: List[Dict[str, Any]] = []

        # 0. 获取用户信息并创建 # 1. 基础配置
        init_span = langfuse_span(
            lf_trace, "agent.turn.initialize",
            as_type="chain",
            metadata={"session.id": session_id[:8]},
        )
        try:
            # 优先用 chat_router 透传的 user_id;新 session 时 memory 里查不到,
            # 此时不能 None 灌进 assembler.load(None) — 会 TypeError 报"NoneType is not iterable"。
            user_id = kwargs.get("user_id") or await self.memory.get_session_user_id(session_id)
            if not user_id:
                # 兜底:用 session_id 当匿名标识(防止 user_memory.load(None) 崩)
                user_id = f"anon:{session_id[:8]}"
            model = kwargs.get("model", settings.DEFAULT_MODEL)
            kwargs["model"] = model
            budget = create_budget_for_model(model)
            # 走专用字段 user_id（不是写 metadata),Users 视图才能看到
            if user_id:
                update_current_trace(user_id=str(user_id)[:200])
        finally:
            init_span.end()

        # 1. 记录用户消息 -> 入 buffer (P0-1)
        mem_span = langfuse_span("agent.memory.add_user_message", as_type="chain")
        try:
            _pending_messages.append({"role": "user", "content": prompt})
        finally:
            mem_span.end()

        # 首条消息后自动生成会话标题
        # P2-BBB8: 标题生成不再阻塞首 token。
        # 之前是 await 一次 LLM.complete(60s 超时),用户首回合最坏要等 60s 才能看到第一个字。
        # 改成 asyncio.create_task 后台跑,失败仅打 warning,不影响流式主循环。
        try:
            msg_count = await self.memory.get_message_count(session_id)
            if msg_count <= 1:
                async def _gen_title_bg():
                    try:
                        await self.memory.try_generate_session_title(session_id, prompt)
                    except Exception as e:
                        logger.warning(f"后台标题生成失败 [{session_id[:8]}]: {e}")
                asyncio.create_task(_gen_title_bg())
        except Exception as e:
            logger.warning(f"调度后台标题生成失败 [{session_id[:8]}]: {e}")

        # 2. 技能路由：每个用户回合都执行一次，并在本次 ReAct 轮次内复用
        routed_skill_block = ""
        try:
            skill_span = langfuse_span("agent.skill.route", as_type="chain")
            try:
                routed_skill_block, routed_details = skill_manager.build_routed_skill_block(
                    user_input=prompt,
                    total_token_cap=settings.SKILL_ROUTED_MAX_TOKENS_TOTAL,
                )
                skill_span.set_metadata(skill_route_hit_count=len(routed_details or []))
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
                # v3.0 关键修复: 把上一轮产生的 assistant(tool_call) + tool_result
                # 直接追加到 messages 中,确保 LLM 能看到本轮工具调用结果
                # (assemble_for_tool_continuation 从 DB 读取的历史可能缺少本轮数据)
                if _last_turn_messages:
                    messages.extend(_last_turn_messages)
                    logger.info(
                        f"会话 {session_id[:8]} 第 {current_turn} 轮追加上一轮消息 "
                        f"{len(_last_turn_messages)} 条"
                    )

            # 每轮开始前清空上一轮的追加消息缓存
            _last_turn_messages: List[Dict[str, Any]] = []
            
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
            # P0-1: trace 事件入 buffer,函数末尾一次性批量写
            _pending_messages.append({
                "role": "trace",
                "tool_call_id": str(current_turn),
                "name": "reasoning_start",
                "content": json.dumps({
                    "round": current_turn,
                    "stage": "reasoning_start",
                    "title": f"第 {current_turn} 轮推理",
                    "content": "开始推理",
                    "status": "running",
                }, ensure_ascii=False),
            })

            assistant_text_accumulator = ""
            reasoning_text_accumulator = ""
            current_tool_calls = []
            first_token_time = None

            try:
                # 记录 LLM 开始时间
                model_name = kwargs.get("model", settings.DEFAULT_MODEL)
                # 传完整 messages 列表,Langfuse UI 才能看到 prompt 内容
                llm_gen = langfuse_generation(
                    "agent.llm.call",
                    model=model_name,
                    input=messages,  # 完整 messages,不再是 {prompt_chars, messages_count}
                    metadata={
                        "agent.turn": current_turn,
                        "llm.request.start_unix_ms": int(time.time() * 1000),
                    },
                )
                try:
                    llm_start = time.perf_counter()

                    llm_finish_reason = ""
                    llm_usage = None
                    llm_reasoning_tokens = 0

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
                                # 思维链 token 计数(按字符粗估)
                                llm_reasoning_tokens += max(1, len(content) // 2)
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
                            # 智谱有时在 meta 中带 reasoning_tokens
                            rt_meta = (llm_usage or {}).get("reasoning_tokens") or 0
                            if rt_meta:
                                llm_reasoning_tokens = int(rt_meta)
                        elif chunk["type"] == "error":
                            err_msg = str(chunk.get("content") or "")
                            # 错误时走专用字段 level=ERROR + status_message,UI 错误过滤才生效
                            llm_gen.set_level(level="ERROR", status_message=err_msg[:500])
                            llm_gen.set_metadata(llm_status="error", error=err_msg[:200])
                            # 即使出错,如果有部分 usage,仍写 usage + cost 便于事后核算
                            try:
                                _pt = int((llm_usage or {}).get("prompt_tokens", 0) or 0)
                                _ct = int((llm_usage or {}).get("completion_tokens", 0) or 0)
                                _rt = int(llm_reasoning_tokens or 0)
                                if _pt or _ct or _rt:
                                    llm_gen.set_usage(
                                        prompt_tokens=_pt,
                                        completion_tokens=_ct,
                                        reasoning_tokens=_rt,
                                    )
                                record_llm_call(
                                    model=model_name,
                                    prompt_tokens=_pt,
                                    completion_tokens=_ct,
                                    reasoning_tokens=_rt,
                                    first_token_s=0.0,
                                    total_s=0.0,
                                    status="error",
                                )
                            except Exception as _rec_err:
                                logger.debug(f"error 路径 record_llm_call 失败(已吞): {_rec_err}")
                            llm_gen.end(output=f"ERROR: {err_msg}")
                            yield f"data: {json.dumps({'error': err_msg}, ensure_ascii=False)}\n\n"
                            return

                    llm_duration = time.perf_counter() - llm_start
                    first_token_latency = (first_token_time - llm_start) if first_token_time else 0
                    meta_end = {
                        "llm.duration.ms": int(llm_duration * 1000),
                        "llm.first_token.ms": int(first_token_latency * 1000),
                        "llm.tool_calls.count": len(current_tool_calls),
                        "llm.status": "success",
                        "llm.reasoning_tokens_est": llm_reasoning_tokens,
                    }
                    if llm_finish_reason:
                        meta_end["llm.response.finish_reason"] = llm_finish_reason
                    pt = int((llm_usage or {}).get("prompt_tokens", 0) or 0)
                    ct = int((llm_usage or {}).get("completion_tokens", 0) or 0)
                    # 写入 cost + usage 详情到当前 active generation (llm_gen 是栈顶)
                    try:
                        record_llm_call(
                            model=model_name,
                            prompt_tokens=pt,
                            completion_tokens=ct,
                            reasoning_tokens=llm_reasoning_tokens,
                            first_token_s=first_token_latency,
                            total_s=llm_duration,
                            status="success",
                        )
                    except Exception as _rec_err:
                        logger.debug(f"record_llm_call 失败(已吞): {_rec_err}")
                    llm_gen.end(
                        output=assistant_text_accumulator or reasoning_text_accumulator or "",
                        metadata=meta_end,
                    )
                    if pt or ct or llm_reasoning_tokens:
                        llm_gen.set_usage(
                            prompt_tokens=pt,
                            completion_tokens=ct,
                            reasoning_tokens=llm_reasoning_tokens,
                        )
                except Exception as e:
                    err_msg = str(e)
                    llm_gen.set_level(level="ERROR", status_message=err_msg[:500])
                    llm_gen.set_metadata(llm_status="error", error=err_msg[:200])
                    # 异常路径也补上 record_llm_call,便于事后核算已经产生的 token
                    try:
                        _pt = int((llm_usage or {}).get("prompt_tokens", 0) or 0)
                        _ct = int((llm_usage or {}).get("completion_tokens", 0) or 0)
                        _rt = int(llm_reasoning_tokens or 0)
                        if _pt or _ct or _rt:
                            llm_gen.set_usage(
                                prompt_tokens=_pt,
                                completion_tokens=_ct,
                                reasoning_tokens=_rt,
                            )
                        record_llm_call(
                            model=model_name,
                            prompt_tokens=_pt,
                            completion_tokens=_ct,
                            reasoning_tokens=_rt,
                            first_token_s=0.0,
                            total_s=0.0,
                            status="error",
                        )
                    except Exception as _rec_err:
                        logger.debug(f"外层异常路径 record_llm_call 失败(已吞): {_rec_err}")
                    llm_gen.end()
                    raise

                # 5. 处理工具调用
                tools_duration = 0
                if current_tool_calls:
                    # P0-1: 助手意图入 buffer
                    _pending_messages.append({
                        "role": "assistant",
                        "content": assistant_text_accumulator or None,
                        "tool_calls": current_tool_calls,
                    })

                    # 并发执行独立工具 (Optimization)
                    async def run_tool(tc):
                        fname = tc["function"]["name"]
                        fargs_str = tc["function"]["arguments"]
                        try:
                            args = json.loads(fargs_str) if fargs_str else {}
                        except Exception:
                            args = {}

                        # P1: 统一走 ToolRegistryV2(自动 retry/breaker/record)
                        observation = await registry_v2.invoke(
                            tool_name=fname,
                            args=args,
                            session_id=session_id,
                            user_id=user_id,
                            trace_id=get_current_trace_id(),
                        )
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
                    # P0-1: tool_call trace 入 buffer
                    _pending_messages.append({
                        "role": "trace",
                        "tool_call_id": str(current_turn),
                        "name": "tool_call",
                        "content": json.dumps({
                            "round": current_turn,
                            "stage": "tool_call",
                            "title": f"第 {current_turn} 轮推理",
                            "content": f"执行工具: {tool_names_str}",
                            "status": "running",
                        }, ensure_ascii=False),
                    })

                    for tc in current_tool_calls:
                        yield f"data: {json.dumps({'trace': {'type': 'tool_call', 'title': tc['function']['name'], 'content': tc['function']['arguments']}}, ensure_ascii=False)}\n\n"

                    tools_span = langfuse_span(
                        lf_trace,
                        "agent.tools.batch",
                        as_type="chain",  # 并发调度视为一个 chain
                        metadata={
                            "agent.turn": current_turn,
                            "tools.count": len(current_tool_calls),
                        },
                    )
                    try:
                        tools_start = time.perf_counter()
                        # 使用 gather 提升速度
                        results = await asyncio.gather(*(run_tool(tc) for tc in current_tool_calls))
                        tools_duration = time.perf_counter() - tools_start
                        tools_span.set_metadata(tools_batch_ms=int(tools_duration * 1000))
                    finally:
                        tools_span.end()

                    # 统一记录观测结果，并实时回传给前端
                    for tc_id, fname, observation in results:
                        # v3.1: 解析 [TRACE] 子步骤标记(A2A 工具如 data_analysis)
                        # 嵌入式 trace: 工具在返回文本中嵌入 [TRACE]json[/TRACE],
                        # orchestrator 解析后 yield 为 SSE trace 事件
                        trace_markers = re.findall(r'\[TRACE\](.*?)\[/TRACE\]', observation, re.DOTALL)
                        cleaned_observation = re.sub(r'\[TRACE\](.*?)\[/TRACE\]', '', observation, flags=re.DOTALL).strip()

                        # yield 子步骤 trace 事件
                        for trace_json_str in trace_markers:
                            try:
                                trace_data = json.loads(trace_json_str)
                                yield f"data: {json.dumps({'trace': trace_data}, ensure_ascii=False)}\n\n"
                            except Exception:
                                pass  # 无效标记,跳过

                        # 使用 cleaned_observation (不含trace标记) 作为最终观测结果
                        observation = cleaned_observation if cleaned_observation else observation

                        # P0-1: tool 结果入 buffer
                        _pending_messages.append({
                            "role": "tool",
                            "tool_call_id": tc_id,
                            "name": fname,
                            "content": observation,
                        })
                        yield f"data: {json.dumps({'tool_result': {'tool_call_id': tc_id, 'name': fname, 'content': observation, 'round': current_turn, 'stage': 'tool_result', 'status': 'success'}}, ensure_ascii=False)}\n\n"
                        trace_tool_result = {
                            "round": current_turn,
                            "stage": "tool_result",
                            "status": "success",
                            "title": f"第 {current_turn} 轮推理",
                            "content": f"{fname}: {observation}"
                        }
                        yield f"data: {json.dumps({'trace': trace_tool_result}, ensure_ascii=False)}\n\n"
                        # P0-1: tool_result trace 入 buffer
                        _pending_messages.append({
                            "role": "trace",
                            "tool_call_id": str(current_turn),
                            "name": "tool_result",
                            "content": json.dumps({
                                "round": current_turn,
                                "stage": "tool_result",
                                "title": f"第 {current_turn} 轮推理",
                                "content": f"{fname}: {observation}",
                                "status": "success",
                            }, ensure_ascii=False),
                        })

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
                    # P0-1: time_cost trace 入 buffer
                    _pending_messages.append({
                        "role": "trace",
                        "tool_call_id": str(current_turn),
                        "name": "time_cost",
                        "content": json.dumps({
                            "round": current_turn,
                            "stage": "time_cost",
                            "title": f"第 {current_turn} 轮推理",
                            "content": json.dumps(metrics, ensure_ascii=False),
                            "status": "success",
                        }, ensure_ascii=False),
                    })
                    trace_end = {
                        "round": current_turn,
                        "stage": "reasoning_end",
                        "status": "success",
                        "title": f"第 {current_turn} 轮推理",
                        "content": "本轮结束，进入下一轮"
                    }
                    yield f"data: {json.dumps({'trace': trace_end}, ensure_ascii=False)}\n\n"
                    # P0-1: reasoning_end trace 入 buffer
                    _pending_messages.append({
                        "role": "trace",
                        "tool_call_id": str(current_turn),
                        "name": "reasoning_end",
                        "content": json.dumps({
                            "round": current_turn,
                            "stage": "reasoning_end",
                            "title": f"第 {current_turn} 轮推理",
                            "content": "本轮结束，进入下一轮",
                            "status": "success",
                        }, ensure_ascii=False),
                    })

                    # v3.0 关键修复: 把本轮的 assistant(tool_call意图) + tool_result
                    # 保存到 _last_turn_messages,下一轮组装上下文时直接追加,
                    # 确保 LLM 能看到工具调用结果而不依赖中间 flush
                    _last_turn_messages = []
                    # assistant 消息(含 tool_calls 意图)
                    _last_turn_messages.append({
                        "role": "assistant",
                        "content": assistant_text_accumulator or None,
                        "tool_calls": current_tool_calls,
                    })
                    # tool_result 消息
                    for tc_id, fname, observation in results:
                        _last_turn_messages.append({
                            "role": "tool",
                            "tool_call_id": tc_id,
                            "content": observation,
                        })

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
                        # 把最终回答写入顶层 trace 的 output,让 Langfuse UI 显示回答
                        if lf_trace and hasattr(lf_trace, 'update'):
                            try:
                                lf_trace.update(output={"answer": final_text[:2000]})
                            except Exception:
                                pass
                        # P0-1: 最终 assistant 入 buffer
                        _pending_messages.append({
                            "role": "assistant",
                            "content": final_text,
                        })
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
                    # P0-1: reasoning_end trace 入 buffer
                    _pending_messages.append({
                        "role": "trace",
                        "tool_call_id": str(current_turn),
                        "name": "reasoning_end",
                        "content": json.dumps({
                            "round": current_turn,
                            "stage": "reasoning_end",
                            "title": f"第 {current_turn} 轮推理",
                            "content": "本轮结束",
                            "status": "success",
                        }, ensure_ascii=False),
                    })
                    break

            except Exception as e:
                logger.exception(f"推理循环异常: {e}")
                yield f"data: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"
                break

        if not final_response_emitted:
            yield f"data: {json.dumps({'error': '多轮推理未产出最终回答，请缩小问题范围或检查工具返回'}, ensure_ascii=False)}\n\n"

        # P0-1: 一次性批量 flush 所有 pending 消息
        # 把整个 ReAct loop 内收集的 ~25 条消息压成 1 次往返
        if _pending_messages:
            try:
                _flushed_ids = await self.memory.add_messages_bulk(
                    user_id=user_id or "guest_user",
                    session_id=session_id,
                    msgs=_pending_messages,
                )
                logger.debug(
                    f"会话 {session_id[:8]} P0-1 batch flush: "
                    f"{len(_pending_messages)} msgs -> {len(_flushed_ids)} ids"
                )
            except Exception as _bulk_err:
                # 批量失败时不阻塞 SSE 收尾,记录到 trace 便于排障
                logger.exception(f"P0-1 batch flush 失败: {_bulk_err}")

        # P3: 一次性把本轮所有 ToolExecEvent 推 Kafka
        # 放在 [DONE] 之前,确保 SSE 收尾与事件投递都完成才退出
        # 注意:registry_v2 已在模块顶部 (line 49) 导入,不要在本函数内 re-import,
        # 否则 Python 会把 registry_v2 当作本函数局部变量,导致上方 run_tool 闭包
        # 报 "free variable referenced before assignment in enclosing scope"。
        try:
            from backend.services.trace_aggregator import trace_aggregator
            tool_events = registry_v2.drain_events()
            if tool_events:
                await trace_aggregator.publish_tool_events(tool_events)
        except Exception as _e:
            # P3 失败不阻塞 SSE 收尾,降级为 debug 日志
            logger.debug(f"P3 publish_tool_events 失败(已吞): {_e}")

        # SSE 流结束标志
        yield "data: [DONE]\n\n"

        # 6. 异步归档：将会话摘要写入历史记忆 (ES)
        # P0-5: 先创建 archive_span(在 with langfuse_trace 块退出之前),
        # 然后通过 safe_create_task 启动后台 task,这样 worker 进程跑 archive
        # 时 trace 父子关系不会断(避免子 span 变成孤儿)。
        archive_span = langfuse_span(
            lf_trace,
            "agent.archive_async",
            as_type="chain",
            metadata={
                "session.id": session_id[:8],
                "user.id": str(user_id)[:32],
            },
        )
        # P0-11: 强引用 task,add_done_callback 中 discard
        # P0-9: 用 safe wrapper 防止 background task 异常静默丢失
        self.safe_create_task(
            self._archive_to_history(
                session_id, user_id, lf_trace=lf_trace, archive_span=archive_span
            ),
            name=f"archive[{session_id[:8]}]",
            track_in_archive=True,
        )

    async def _archive_to_history(
        self,
        session_id: str,
        user_id: str,
        lf_trace=None,
        archive_span=None,
    ):
        """
        会话结束后，异步将压缩摘要归档到历史记忆库。

        B-7 改造: 优先推 Kafka (memory.archive)，由独立 worker 消费；
        Kafka 未启用或发送失败时回落到直调 retriever，保持向下兼容。

        P0-5: archive_span 由调用方提前在 langfuse_trace 上下文内创建并传入,
        避免子 span 变成孤儿。
        """
        if not self.retriever:
            if archive_span is not None:
                try:
                    archive_span.end()
                except Exception:
                    pass
            return

        try:
            if archive_span is None:
                # 兜底: 极端情况下调用方没传 span,在内部创建
                archive_span = langfuse_span(
                    lf_trace,
                    "agent.archive.session",
                    as_type="chain",
                    metadata={
                        "session.id": session_id[:8],
                        "user.id": str(user_id)[:32],
                    },
                )
            try:
                from backend.services.memory.database import db

                # 获取该会话的压缩摘要
                load_span = langfuse_span("agent.archive.load_summary", as_type="retriever")
                try:
                    row = await db.fetch_one(
                        "SELECT summary_text, topic FROM session_summaries WHERE session_id = :session_id",
                        {"session_id": session_id}
                    )
                finally:
                    load_span.end()

                if not (row and row.get("summary_text")):
                    archive_span.set_metadata(archive_skipped=True)
                    logger.debug(f"会话 {session_id[:8]} 无压缩摘要，跳过归档")
                    return

                # 优先走 Kafka
                from backend.services.kafka_producer import kafka_producer
                kafka_span = langfuse_span("agent.archive.kafka_publish", as_type="chain")
                try:
                    published = await kafka_producer.publish_archive(
                        user_id=user_id,
                        session_id=session_id,
                        summary_text=row["summary_text"],
                        topic=row.get("topic", ""),
                    )
                    kafka_span.set_metadata(archive_kafka_published=bool(published))
                finally:
                    kafka_span.end()

                if published:
                    archive_span.set_metadata(archive_path="kafka")
                    logger.info(f"会话 {session_id[:8]} 归档消息已推 Kafka")
                    return

                # Fallback: Kafka 不可用时直调
                es_span = langfuse_span("agent.archive.es_fallback", as_type="retriever")
                try:
                    chunks_indexed = await self.retriever.index_session_memory(
                        user_id=user_id,
                        session_id=session_id,
                        summary_text=row["summary_text"],
                        topic=row.get("topic", ""),
                    )
                    es_span.set_metadata(archive_es_chunks=int(chunks_indexed))
                finally:
                    es_span.end()

                archive_span.set_metadata(archive_path="es_fallback")
                if chunks_indexed > 0:
                    logger.info(
                        f"会话 {session_id[:8]} 已归档到历史记忆 (fallback 直调, {chunks_indexed} chunks)"
                    )
            finally:
                archive_span.end()

        except Exception as e:
            err_msg = str(e)
            # 修复: 之前用 `if 'archive_span' in dir():` 是闭包 bug,
            # dir() 永远返回模块作用域所有 name,这个判断恒为 True。
            # 真正意图是"如果调用方传了 archive_span 就标 ERROR"。
            if archive_span is not None:
                try:
                    archive_span.set_level(level="ERROR", status_message=err_msg[:500])
                except Exception:
                    pass
            logger.exception(f"历史记忆归档失败 [{session_id[:8]}]: {err_msg}")
