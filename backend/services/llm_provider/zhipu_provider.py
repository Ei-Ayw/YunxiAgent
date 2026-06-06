"""
模块: zhipu_provider (2026-06-06 切到 /anthropic 兼容层)

功能描述: 大模型 LLM Provider。
- 类名 ZhipuLLMProvider 保留(避免改 4 个调用方)
- embedding 仍走智谱 (embedding_service.py 自己用 ZhipuAI SDK)
- chat/complete 改用 anthropic SDK 调 MiniMax /anthropic 兼容层
  (https://api.minimaxi.com/anthropic/v1/messages)
- 该层完全支持 tools / tool_use / tool_result,FC 链路打通
- 流式 SSE 解析为内部事件流: text / reasoning / tool_call / meta / metrics

Anthropic 内容块映射:
    text block        → yield {"type": "text", "content": ...}
    thinking block    → yield {"type": "text", "content": ..., "reasoning": True}
    tool_use block    → 累积 input_json,content_block_stop 时产出
                         yield {"type": "tool_call", "tool_calls": [...]}
                         (格式兼容 agent_orchestrator.py 现有 OpenAI Chat 风格读取)
"""
import asyncio
import json
import time
from typing import AsyncGenerator, Dict, List, Any, Optional

import anthropic
from anthropic import APIError, APIConnectionError, APITimeoutError

from backend.core.config import settings
from backend.core.interfaces.base_llm import BaseLLMProvider
from backend.core.langfuse import (
    estimate_tokens,
    langfuse_span,
    langfuse_generation,
)
from backend.core.logger import logger


# 网络层异常 (anthropic SDK)
_NETWORK_RETRY_EXC = (APIConnectionError, APITimeoutError, ConnectionResetError)


class ZhipuLLMProvider(BaseLLMProvider):
    """
    LLM Provider (chat 走 MiniMax /anthropic 兼容层,FC 完全支持)。
    类名保留以兼容现有调用方; 内部不再调智谱。
    """

    # ----------------------- 工具格式转换 -----------------------
    @staticmethod
    def _convert_tools_to_anthropic(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        OpenAI Chat 风格 tools [{type:function, function:{name, description, parameters}}]
        → Anthropic 风格 [{name, description, input_schema}]
        """
        converted: List[Dict[str, Any]] = []
        for t in tools or []:
            if not isinstance(t, dict):
                continue
            if t.get("type") == "function" and isinstance(t.get("function"), dict):
                fn = t["function"]
                converted.append({
                    "name": fn.get("name", ""),
                    "description": fn.get("description", ""),
                    "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
                })
            else:
                # 兜底: 已经转过的或非标准格式,原样传
                converted.append(t)
        return converted

    # ----------------------- messages 转换 -----------------------
    @staticmethod
    def _sanitize_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        OpenAI Chat 风格 messages → Anthropic messages (content blocks)。

        OpenAI Chat                  Anthropic
        ---------                    ---------
        role="system"                提取到顶层 system 参数 (本函数剥离)
        role="user" + str            role="user", content=[{"type": "text", "text": str}]
        role="assistant" + str       role="assistant", content=[{"type": "text", "text": str}]
        role="assistant" + tool_calls role="assistant", content=[...text, ...tool_use blocks]
        role="tool" + tool_call_id   role="user", content=[{"type": "tool_result",
                                                              "tool_use_id": ...,
                                                              "content": ...}]
        """
        cleaned: List[Dict[str, Any]] = []

        for m in messages or []:
            if not isinstance(m, dict):
                continue
            role = m.get("role")
            if role not in {"system", "user", "assistant", "tool"}:
                continue

            content = m.get("content")
            content_str = content if isinstance(content, str) else ("" if content is None else str(content))

            if role == "system":
                # 合并到顶层 system 参数
                continue

            if role == "user":
                if content_str.strip():
                    cleaned.append({
                        "role": "user",
                        "content": [{"type": "text", "text": content_str}],
                    })
                continue

            if role == "assistant":
                blocks: List[Dict[str, Any]] = []
                if content_str.strip():
                    blocks.append({"type": "text", "text": content_str})
                # tool_calls → tool_use blocks
                for tc in (m.get("tool_calls") or []):
                    if not isinstance(tc, dict):
                        continue
                    fn = tc.get("function") or {}
                    name = fn.get("name", "")
                    args = fn.get("arguments", "{}")
                    if not isinstance(args, str):
                        args = json.dumps(args, ensure_ascii=False)
                    try:
                        input_obj = json.loads(args) if args.strip() else {}
                    except Exception:
                        # 容错: JSON 解析失败时用空 dict,保留原始字符串到 metadata
                        input_obj = {"_raw": args}
                    blocks.append({
                        "type": "tool_use",
                        "id": tc.get("id", ""),
                        "name": name,
                        "input": input_obj,
                    })
                if blocks:
                    cleaned.append({"role": "assistant", "content": blocks})
                continue

            if role == "tool":
                # OpenAI tool result → Anthropic tool_result block (放 user 消息里)
                tool_use_id = m.get("tool_call_id", "")
                result_content = content_str
                if not result_content.strip():
                    continue
                # 如果已经有上一条 user 消息且也是 tool_result,合并到同一 content 数组
                if cleaned and cleaned[-1].get("role") == "user":
                    last_content = cleaned[-1].get("content")
                    if isinstance(last_content, list) and last_content and \
                            last_content[-1].get("type") == "tool_result" and \
                            last_content[-1].get("tool_use_id") != tool_use_id:
                        last_content.append({
                            "type": "tool_result",
                            "tool_use_id": tool_use_id,
                            "content": result_content,
                        })
                        continue
                cleaned.append({
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": tool_use_id,
                        "content": result_content,
                    }],
                })
                continue

        if not cleaned:
            cleaned.append({"role": "user", "content": [{"type": "text", "text": "请继续。"}]})

        return cleaned

    @staticmethod
    def _build_system(messages: List[Dict[str, Any]]) -> Optional[str]:
        """合并所有 system 消息到顶层 system 字符串。"""
        parts: List[str] = []
        for m in messages or []:
            if not isinstance(m, dict):
                continue
            if m.get("role") != "system":
                continue
            content = m.get("content")
            if isinstance(content, str) and content.strip():
                parts.append(content.strip())
        if not parts:
            return None
        return "\n\n".join(parts)

    # ----------------------- 初始化 -----------------------
    def __init__(self, api_key: str = None, default_model: str = None):
        """
        初始化 MiniMax /anthropic Provider。
        api_key 默认从 settings.MiniMax_API_KEY 读。
        """
        self.api_key = api_key or settings.MiniMax_API_KEY
        if not self.api_key:
            logger.warning(
                "[LLM] MiniMax_API_KEY 为空,Provider 不可用。"
                "请在 .env 设 MiniMax_API_KEY=sk-..."
            )
        self.base_url = settings.MiniMax_BASE_URL.rstrip("/")
        self.messages_path = settings.MiniMax_ANTHROPIC_PATH
        self.default_model = default_model or settings.DEFAULT_MODEL

        # anthropic SDK 客户端
        self._client = anthropic.Anthropic(
            api_key=self.api_key,
            base_url=self.base_url,  # 形如 https://api.minimaxi.com
        )

        # 流式超时 / 重试配置
        self._read_timeout = int(getattr(settings, "ZHIPU_READ_TIMEOUT_SEC", 120))
        self._connect_timeout = int(getattr(settings, "ZHIPU_CONNECT_TIMEOUT_SEC", 5))
        self.max_retries = int(getattr(settings, "ZHIPU_LLM_MAX_RETRIES", 2))
        self.retry_backoff = float(getattr(settings, "ZHIPU_LLM_RETRY_BACKOFF", 1.5))

        logger.info(
            f"[LLM] MiniMax /anthropic Provider 初始化完成, base={self.base_url}{self.messages_path}, "
            f"model={self.default_model}, timeout=read {self._read_timeout}s, "
            f"max_retries={self.max_retries}"
        )

    # ----------------------- bind_tools -----------------------
    def bind_tools(self, tools: List[Dict[str, Any]]) -> None:
        """Anthropic 兼容层已原生支持 FC;bind_tools 仅记录日志,实际工具在 chat_stream 时透传。"""
        logger.info(f"[LLM] bind_tools 收到 {len(tools or [])} 个工具,将在 chat_stream 时透传给 /anthropic 端点。")

    # ----------------------- 非流式 complete -----------------------
    async def complete(self, messages: List[Dict[str, str]], **kwargs) -> Dict[str, Any]:
        """
        非流式对话:实际仍走流式 + 拼完整 text (避免非流式阻塞 60s+)。
        仅供 session_compactor / memory_manager 生成标题等短文本场景。
        """
        model = kwargs.get("model", self.default_model)
        temperature = kwargs.get("temperature", 0.2)
        max_tokens = kwargs.get("max_tokens", 128)
        tools = kwargs.get("tools")

        safe_messages = self._sanitize_messages(messages)
        system_prompt = self._build_system(messages)
        anthropic_tools = self._convert_tools_to_anthropic(tools) if tools else None

        def _collect() -> str:
            kwargs_call: Dict[str, Any] = {
                "model": model,
                "messages": safe_messages,
                "max_tokens": max_tokens,
                "temperature": temperature,
            }
            if system_prompt:
                kwargs_call["system"] = system_prompt
            if anthropic_tools:
                kwargs_call["tools"] = anthropic_tools
            # anthropic SDK 的非流式 message;开 stream 模式更稳
            text_chunks: List[str] = []
            with self._client.messages.stream(**kwargs_call) as stream:
                for text in stream.text_stream:
                    if text:
                        text_chunks.append(text)
            return "".join(text_chunks)

        try:
            text = await asyncio.to_thread(_collect)
        except APIError as e:
            raise RuntimeError(f"MiniMax /anthropic API 错误: {e}") from e
        except _NETWORK_RETRY_EXC as e:
            raise RuntimeError(f"MiniMax /anthropic 网络异常: {e}") from e

        return {"content": (text or "").strip()}

    # ----------------------- 流式 chat_stream -----------------------
    async def chat_stream(
        self, messages: List[Dict[str, str]], **kwargs
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        异步流式对话。
        输入: OpenAI Chat 风格 messages
        输出: 内部事件流 (text / reasoning / tool_call / meta / metrics / error)

        Anthropic SSE 事件类型 (event.type):
        - message_start: 消息开始
        - content_block_start: 内容块开始,block.type ∈ {text, tool_use, thinking}
        - content_block_delta: 增量,delta.type ∈ {text_delta, input_json_delta, thinking_delta, signature_delta}
        - content_block_stop: 内容块结束
        - message_delta: stop_reason + 增量 usage
        - message_stop: 消息结束
        """
        model = kwargs.get("model", self.default_model)
        temperature = kwargs.get("temperature", 0.7)
        max_tokens = kwargs.get("max_tokens", 4096)
        tools = kwargs.get("tools")

        safe_messages = self._sanitize_messages(messages)
        system_prompt = self._build_system(messages)
        anthropic_tools = self._convert_tools_to_anthropic(tools) if tools else None

        logger.info(
            f"[LLM.chat_stream] sanitize: input={len(messages or [])} output={len(safe_messages)}, "
            f"tools={'yes ('+str(len(anthropic_tools))+')' if anthropic_tools else 'no'}"
        )

        # C1 成本追踪
        start_ts = time.perf_counter()
        first_token_ts: Optional[float] = None
        completion_text = ""
        reasoning_text = ""
        usage_from_api: Optional[Dict[str, int]] = None
        finish_reason = ""

        max_retries = self.max_retries
        retry_delay = self.retry_backoff

        retry_span = langfuse_span(
            "llm.retry",
            as_type="chain",
            metadata={"llm.model": model, "llm.max_retries": max_retries, "llm.provider": "MiniMax/anthropic"},
        )
        try:
            for attempt in range(max_retries):
                attempt_span = langfuse_span(
                    f"llm.attempt.{attempt+1}",
                    as_type="chain",
                    metadata={"llm.attempt": attempt + 1},
                )
                # 状态机:跟踪当前 content_block
                current_block_type: Optional[str] = None  # "text" | "tool_use" | "thinking"
                current_tool_use: Optional[Dict[str, Any]] = None  # 累积的 {id, name, input_json}
                current_tool_calls: List[Dict[str, Any]] = []  # 本轮累积
                chunk_count = 0

                try:
                    logger.info(f"[LLM] MiniMax /anthropic 发起请求 (尝试 {attempt+1}/{max_retries}): model={model}")

                    kwargs_call: Dict[str, Any] = {
                        "model": model,
                        "messages": safe_messages,
                        "max_tokens": max_tokens,
                        "temperature": temperature,
                    }
                    if system_prompt:
                        kwargs_call["system"] = system_prompt
                    if anthropic_tools:
                        kwargs_call["tools"] = anthropic_tools

                    def _open_stream():
                        # anthropic SDK 同步流,放到 to_thread 里跑
                        return self._client.messages.stream(**kwargs_call)

                    try:
                        stream_ctx = await asyncio.to_thread(_open_stream)
                    except APIError as e:
                        # 非网络异常(如 4xx)直接报
                        err_msg = f"MiniMax /anthropic API 错误: {e}"
                        if 500 <= getattr(e, "status_code", 0) < 600 and attempt < max_retries - 1:
                            raise RuntimeError(err_msg) from e
                        attempt_span.set_level(level="ERROR", status_message=err_msg[:500])
                        attempt_span.set_metadata(llm_attempt_status="error", llm_error_code=str(getattr(e, "status_code", "?")))
                        logger.error(f"[LLM] {err_msg}", exc_info=True)
                        yield {"type": "error", "content": err_msg}
                        return

                    with stream_ctx as stream:
                        for event in stream:
                            chunk_count += 1
                            etype = getattr(event, "type", "")

                            if etype == "content_block_start":
                                block = getattr(event, "content_block", None)
                                if block is None:
                                    continue
                                btype = getattr(block, "type", "")
                                current_block_type = btype
                                if btype == "tool_use":
                                    current_tool_use = {
                                        "id": getattr(block, "id", ""),
                                        "name": getattr(block, "name", ""),
                                        "input_json": "",
                                    }
                                # text / thinking: 无需预置,delta 里来

                            elif etype == "content_block_delta":
                                delta = getattr(event, "delta", None)
                                if delta is None:
                                    continue
                                dtype = getattr(delta, "type", "")
                                if dtype == "text_delta":
                                    text = getattr(delta, "text", "")
                                    if text:
                                        if first_token_ts is None:
                                            first_token_ts = time.perf_counter()
                                        completion_text += text
                                        yield {"type": "text", "content": text}
                                elif dtype == "thinking_delta":
                                    think = getattr(delta, "thinking", "")
                                    if think:
                                        if first_token_ts is None:
                                            first_token_ts = time.perf_counter()
                                        reasoning_text += think
                                        yield {"type": "text", "content": think, "reasoning": True}
                                elif dtype == "input_json_delta":
                                    pj = getattr(delta, "partial_json", "")
                                    if pj and current_tool_use is not None:
                                        current_tool_use["input_json"] += pj
                                # signature_delta: 忽略 (用于 thinking 验证,非必传)

                            elif etype == "content_block_stop":
                                if current_block_type == "tool_use" and current_tool_use is not None:
                                    # 解析累积的 input_json → OpenAI Chat 风格 tool_call
                                    raw = current_tool_use["input_json"] or "{}"
                                    try:
                                        args_obj = json.loads(raw)
                                    except Exception:
                                        args_obj = {"_raw": raw}
                                    args_str = json.dumps(args_obj, ensure_ascii=False)
                                    current_tool_calls.append({
                                        "id": current_tool_use["id"],
                                        "type": "function",
                                        "function": {
                                            "name": current_tool_use["name"],
                                            "arguments": args_str,
                                        },
                                    })
                                current_block_type = None
                                current_tool_use = None

                            elif etype == "message_delta":
                                delta = getattr(event, "delta", None)
                                if delta is not None:
                                    stop_reason = getattr(delta, "stop_reason", None)
                                    if stop_reason:
                                        # Anthropic: end_turn / tool_use / max_tokens / stop_sequence
                                        finish_reason = stop_reason
                                # 增量 usage
                                u = getattr(event, "usage", None)
                                if u is not None:
                                    out = int(getattr(u, "output_tokens", 0) or 0)
                                    if usage_from_api is None:
                                        usage_from_api = {"prompt_tokens": 0, "completion_tokens": 0}
                                    usage_from_api["completion_tokens"] = out

                            elif etype == "message_stop":
                                # 流结束
                                break

                            # message_start 包含 input_tokens,记录
                            elif etype == "message_start":
                                msg = getattr(event, "message", None)
                                if msg is not None:
                                    u = getattr(msg, "usage", None)
                                    if u is not None:
                                        inp = int(getattr(u, "input_tokens", 0) or 0)
                                        out = int(getattr(u, "output_tokens", 0) or 0)
                                        usage_from_api = {
                                            "prompt_tokens": inp,
                                            "completion_tokens": out,
                                        }

                    # 一次完整流结束,emit tool_call (如果本轮有)
                    if current_tool_calls:
                        yield {
                            "type": "tool_call",
                            "tool_calls": current_tool_calls,
                        }

                    # emit meta + metrics
                    total_s = time.perf_counter() - start_ts
                    first_token_s = (first_token_ts - start_ts) if first_token_ts else 0.0
                    if usage_from_api:
                        pt = usage_from_api.get("prompt_tokens", 0)
                        ct = usage_from_api.get("completion_tokens", 0)
                    else:
                        pt = estimate_tokens(json.dumps(messages, ensure_ascii=False))
                        ct = estimate_tokens(completion_text)
                    rt = estimate_tokens(reasoning_text)

                    yield {
                        "type": "meta",
                        "finish_reason": finish_reason or "stop",
                        "usage": usage_from_api or {},
                    }
                    yield {
                        "type": "metrics",
                        "model": model,
                        "pt": pt,
                        "ct": ct,
                        "reasoning_tokens": rt,
                        "first_token_s": first_token_s,
                        "total_s": total_s,
                        "status": "success",
                    }

                    attempt_span.set_metadata(llm_attempt_status="success", llm_chunks=chunk_count)
                    return

                except _NETWORK_RETRY_EXC as e:
                    err_msg = f"MiniMax /anthropic 网络异常: {e}"
                    can_retry = attempt < max_retries - 1
                    attempt_span.set_level(
                        level="WARNING" if can_retry else "ERROR",
                        status_message=err_msg[:500],
                    )
                    attempt_span.set_metadata(
                        llm_attempt_status="error",
                        llm_error_code="network",
                        llm_error=err_msg[:200],
                        llm_next_delay_s=retry_delay if can_retry else None,
                    )
                    if can_retry:
                        wait = retry_delay
                        import random as _r
                        jitter = _r.uniform(0, wait * 0.5)
                        sleep_s = wait + jitter
                        logger.warning(
                            f"[LLM] 触发网络错误,wait={wait:.2f}s+jitter={jitter:.2f}s -> "
                            f"{sleep_s:.2f}s 后进行第 {attempt+2} 次重试..."
                        )
                        await asyncio.sleep(sleep_s)
                        retry_delay *= 2
                        continue
                    logger.error(f"[LLM] MiniMax /anthropic 调用失败,重试用尽: {err_msg}", exc_info=True)
                    yield {"type": "error", "content": err_msg}
                    return
                except Exception as e:
                    err_msg = f"MiniMax /anthropic 调用异常: {e}"
                    attempt_span.set_level(level="ERROR", status_message=err_msg[:500])
                    attempt_span.set_metadata(llm_attempt_status="error", llm_error_code="unknown")
                    logger.error(f"[LLM] {err_msg}", exc_info=True)
                    yield {"type": "error", "content": err_msg}
                    return
                finally:
                    try:
                        attempt_span.end()
                    except Exception:
                        pass
        finally:
            try:
                retry_span.end()
            except Exception:
                pass
