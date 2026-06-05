"""
模块: session_compactor

功能描述: 会话内上下文压缩器（Auto Compact）。
当当前会话的 Token 累积超过预分配的近期会话预算时，
自动将较早的对话轮次用 LLM 压缩成结构化摘要，
仅保留最近 N 轮原文，确保会话窗口始终在预算之内。

设计要点:
- 压缩摘要缓存在 session_summaries 表中，避免重复压缩
- 压缩时提取 topic 标签和时间范围，供历史检索使用
- 工具调用的 observation 只保留结论性信息，丢弃原始 JSON
"""
import json
from typing import List, Dict, Any, Optional, Tuple

from backend.core.logger import logger
from backend.core.token_counter import count_tokens, count_messages, truncate_to_tokens
from backend.core.interfaces.base_llm import BaseLLMProvider
from backend.services.memory.database import db


# 压缩 Prompt 模板
COMPACTION_PROMPT = """请将以下对话历史压缩为结构化摘要。你必须严格保留：
1. 所有人名、公司名、产品名等命名实体
2. 所有数字、日期、金额等关键数据
3. 用户的核心意图和 Agent 的结论
4. 工具调用的结论（只保留结论性信息，丢弃原始 JSON 和中间过程）

输出格式（严格遵守）：
[主题: 用逗号分隔的关键主题词]
[时间范围: 对话涉及的时间段描述]

摘要正文：
（用简洁的段落描述对话的核心内容）

以下是需要压缩的对话历史：
"""


class SessionCompactor:
    """
    会话内上下文压缩器。

    负责将超出 Token 预算的会话历史压缩为结构化摘要，
    同时保留最近 N 轮原文以维持对话连贯性。
    """

    def __init__(self, llm_provider: BaseLLMProvider):
        """
        :param llm_provider: LLM 提供商实例，用于执行压缩
        """
        self.llm = llm_provider
        logger.info("会话压缩器初始化完成")

    async def get_compacted_messages(
        self,
        session_id: str,
        all_messages: List[Dict[str, Any]],
        max_tokens: int,
    ) -> List[Dict[str, Any]]:
        """
        获取经过压缩处理的会话消息列表。

        核心逻辑:
        1. 如果全量消息在预算内 → 直接返回
        2. 如果超出预算 → 保留最近 N 轮原文 + 将更早的消息压缩为摘要
        
        :param session_id: 会话 ID
        :param all_messages: 完整的会话消息列表
        :param max_tokens: Token 预算上限 (recent_turns 预算)
        :return: 压缩后的消息列表
        """
        if not all_messages:
            return []

        # 过滤非 LLM 标准角色，避免传入非法 role（如 trace）
        all_messages = [m for m in all_messages if m.get("role") in ["system", "user", "assistant", "tool"]]
        if not all_messages:
            return []

        # 计算全量消息的 Token 数
        total_tokens = count_messages(all_messages)
        
        if total_tokens <= max_tokens:
            logger.debug(f"会话 {session_id[:8]} 无需压缩 ({total_tokens}/{max_tokens} tokens)")
            return all_messages

        logger.info(
            f"会话 {session_id[:8]} 需要压缩: {total_tokens} tokens > {max_tokens} 预算"
        )

        # 分配压缩预算：60% 给最近轮次原文，40% 给历史摘要
        recent_budget = int(max_tokens * 0.6)
        summary_budget = max_tokens - recent_budget

        # 从后往前找到可以保留的最近轮次
        recent_messages, older_messages = self._split_messages(
            all_messages, recent_budget
        )

        if not older_messages:
            # 即使只有近期消息也超预算，硬截断最近消息
            return self._hard_truncate_messages(all_messages, max_tokens)

        # 尝试从缓存获取摘要
        cached_summary = await self._get_cached_summary(session_id, len(older_messages))
        
        if cached_summary:
            summary_text = cached_summary
            logger.info(f"使用缓存的会话摘要 ({session_id[:8]})")
        else:
            # 调用 LLM 执行压缩
            summary_text = await self._compress_messages(older_messages, summary_budget)
            if summary_text:
                await self._cache_summary(session_id, summary_text, len(older_messages))

        # 组装结果：摘要 + 最近轮次
        result = []
        if summary_text:
            result.append({
                "role": "system",
                "content": f"[以下是之前对话的压缩摘要]\n{truncate_to_tokens(summary_text, summary_budget)}"
            })
        result.extend(recent_messages)
        
        final_tokens = count_messages(result)
        logger.info(
            f"会话压缩完成: {total_tokens} -> {final_tokens} tokens "
            f"(摘要覆盖 {len(older_messages)} 条旧消息, 保留 {len(recent_messages)} 条近期消息)"
        )
        
        return result

    def _split_messages(
        self, messages: List[Dict], recent_budget: int
    ) -> Tuple[List[Dict], List[Dict]]:
        """
        将消息列表分割为"近期保留"和"需要压缩"两部分。
        从后往前累加 token 数，直到达到 recent_budget。

        :return: (recent_messages, older_messages)
        """
        recent = []
        accumulated_tokens = 0
        
        # 从最后一条消息开始向前遍历
        for msg in reversed(messages):
            msg_tokens = count_messages([msg])
            if accumulated_tokens + msg_tokens > recent_budget:
                break
            recent.insert(0, msg)
            accumulated_tokens += msg_tokens

        # 确保至少保留最后一条消息
        if not recent and messages:
            recent = [messages[-1]]
        
        # 前面的部分需要压缩
        split_index = len(messages) - len(recent)
        older = messages[:split_index]
        
        return recent, older

    def _hard_truncate_messages(
        self, messages: List[Dict], max_tokens: int
    ) -> List[Dict]:
        """
        当无法进行有效压缩时的硬截断策略。
        从最后一条消息开始保留，直到达到 token 预算。
        """
        result = []
        accumulated = 0
        
        for msg in reversed(messages):
            msg_tokens = count_messages([msg])
            if accumulated + msg_tokens > max_tokens:
                break
            result.insert(0, msg)
            accumulated += msg_tokens
        
        if not result and messages:
            # 至少保留最后一条，截断其内容
            last_msg = messages[-1].copy()
            if last_msg.get("content"):
                last_msg["content"] = truncate_to_tokens(
                    last_msg["content"], max_tokens - 10
                )
            result = [last_msg]
        
        return result

    async def _compress_messages(
        self, messages: List[Dict], max_summary_tokens: int
    ) -> Optional[str]:
        """
        调用 LLM 将消息列表压缩为结构化摘要。

        :param messages: 需要压缩的旧消息列表
        :param max_summary_tokens: 摘要的最大 Token 数
        :return: 压缩后的摘要文本
        """
        # 构建待压缩的对话文本
        conversation_text = self._format_messages_for_compression(messages)
        
        # 如果待压缩内容本身就太长，先做预截断
        conversation_text = truncate_to_tokens(conversation_text, 3000)
        
        compress_prompt = COMPACTION_PROMPT + conversation_text
        
        compress_messages = [
            {"role": "system", "content": "你是一个专业的信息压缩助手。请严格按照要求格式输出压缩摘要。"},
            {"role": "user", "content": compress_prompt}
        ]

        try:
            # 临时解绑工具(压缩不需要工具调用)
            original_tools = self.llm.tools if hasattr(self.llm, 'tools') else []
            # P0-10: 用 try/finally 包裹,确保 bind_tools 失败时也恢复 original_tools,
            # 避免污染共享 LLM 实例(影响下一次正常对话)
            try:
                self.llm.bind_tools([])
            except Exception as _bind_err:
                logger.exception(f"bind_tools([]) 失败,继续压缩流程: {_bind_err}")

            summary_parts = []
            try:
                async for chunk in self.llm.chat_stream(
                    messages=compress_messages,
                    max_tokens=max_summary_tokens
                ):
                    if chunk["type"] == "text":
                        summary_parts.append(chunk["content"])
            finally:
                # 恢复工具绑定(无论成功失败都执行)
                try:
                    self.llm.bind_tools(original_tools)
                except Exception as _restore_err:
                    logger.exception(
                        f"bind_tools(original_tools) 恢复失败,LLM 实例工具状态可能异常: {_restore_err}"
                    )

            summary = "".join(summary_parts)
            logger.info(f"LLM 压缩完成: {count_tokens(conversation_text)} -> {count_tokens(summary)} tokens")
            return summary

        except Exception as e:
            logger.error(f"LLM 压缩失败: {str(e)}")
            # 降级策略:简单截断
            return self._fallback_compress(messages, max_summary_tokens)

    def _fallback_compress(
        self, messages: List[Dict], max_tokens: int
    ) -> str:
        """
        LLM 压缩失败时的降级策略。
        只保留每条消息的前 50 字符作为摘要。
        """
        summaries = []
        for msg in messages:
            role = msg.get("role", "unknown")
            content = msg.get("content", "")
            if content:
                short = content[:50] + ("..." if len(content) > 50 else "")
                summaries.append(f"{role}: {short}")
        
        result = "[降级摘要]\n" + "\n".join(summaries)
        return truncate_to_tokens(result, max_tokens)

    @staticmethod
    def _format_messages_for_compression(messages: List[Dict]) -> str:
        """将消息列表格式化为可读的对话文本，供 LLM 压缩使用。"""
        lines = []
        for msg in messages:
            role = msg.get("role", "unknown")
            content = msg.get("content", "")
            tool_calls = msg.get("tool_calls")
            
            if role == "tool":
                # 工具结果：只保留前 200 字符
                tool_id = msg.get("tool_call_id", "")
                short_content = content[:200] + ("..." if len(content) > 200 else "")
                lines.append(f"[工具结果 {tool_id}]: {short_content}")
            elif tool_calls:
                # 助手的工具调用意图
                tc_names = []
                for tc in tool_calls:
                    if isinstance(tc, dict):
                        name = tc.get("function", {}).get("name", "unknown")
                        tc_names.append(name)
                lines.append(f"助手: {content or ''} [调用工具: {', '.join(tc_names)}]")
            else:
                lines.append(f"{role}: {content or ''}")
        
        return "\n".join(lines)

    async def _get_cached_summary(self, session_id: str, message_count: int) -> Optional[str]:
        """
        从 PostgreSQL 缓存获取会话摘要。
        只有当消息数量未增加时才使用缓存（即没有新消息需要压缩）。
        """
        try:
            row = await db.fetch_one(
                "SELECT summary_text, message_count FROM session_summaries WHERE session_id = :session_id",
                {"session_id": session_id}
            )
            if row and row["message_count"] >= message_count:
                return row["summary_text"]
        except Exception as e:
            logger.warning(f"读取摘要缓存失败: {str(e)}")
        return None

    async def _cache_summary(self, session_id: str, summary: str, message_count: int):
        """将压缩摘要写入 SQLite 缓存。"""
        # 从摘要中提取 topic 和时间范围
        topic = ""
        time_range = ""
        for line in summary.split("\n"):
            if line.startswith("[主题:"):
                topic = line.replace("[主题:", "").replace("]", "").strip()
            elif line.startswith("[时间范围:"):
                time_range = line.replace("[时间范围:", "").replace("]", "").strip()

        try:
            await db.execute(
                """INSERT INTO session_summaries 
                   (session_id, summary_text, topic, time_range, message_count, updated_at) 
                   VALUES (:session_id, :summary, :topic, :time_range, :message_count, CURRENT_TIMESTAMP)
                   ON CONFLICT (session_id) DO UPDATE SET 
                   summary_text = EXCLUDED.summary_text,
                   topic = EXCLUDED.topic,
                   time_range = EXCLUDED.time_range,
                   message_count = EXCLUDED.message_count,
                   updated_at = CURRENT_TIMESTAMP""",
                {
                    "session_id": session_id,
                    "summary": summary,
                    "topic": topic,
                    "time_range": time_range,
                    "message_count": message_count
                }
            )
            logger.debug(f"摘要缓存已更新: {session_id[:8]} (topic={topic})")
        except Exception as e:
            logger.warning(f"写入摘要缓存失败: {str(e)}")
