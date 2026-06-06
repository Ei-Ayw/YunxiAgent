"""
模块: zhipu_provider (2026-06-06 切换: chat 走 MiniMax-M3)

功能描述: 大模型 LLM Provider。
- 类名 ZhipuLLMProvider 保留(避免改 4 个调用方)
- embedding 仍走智谱 (embedding_service.py 自己用 ZhipuAI SDK)
- chat/complete 改用 requests 调 MiniMax /v1/responses (OpenAI Responses 协议)
- 流式 SSE 解析为内部事件流: text / reasoning / tool_call / meta / metrics

注意: MiniMax 工具调用 (Function Calling) 支持待验证,本轮实现默认无 tool。
      有 tool 时记录 warning 并剥离,后续再加。
"""
import asyncio
import json
import random
import time
from typing import AsyncGenerator, Dict, List, Any, Optional

import requests
from requests.exceptions import ReadTimeout, ConnectionError as ReqConnError, HTTPError

from backend.core.config import settings
from backend.core.interfaces.base_llm import BaseLLMProvider
from backend.core.langfuse import (
    estimate_tokens,
    langfuse_span,
    langfuse_generation,
    is_enabled as _lf_enabled,
)
from backend.core.logger import logger

# 网络层异常 (requests 原生,不再依赖 zhipuai SDK 异常类型)
_NETWORK_RETRY_EXC = (ReadTimeout, ReqConnError, ConnectionResetError)


class ZhipuLLMProvider(BaseLLMProvider):
    """
    LLM Provider (chat 走 MiniMax /v1/responses)。
    类名保留以兼容现有调用方; 内部不再调智谱。
    """

    @staticmethod
    def _sanitize_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        将 OpenAI Chat 风格 messages 转换为 MiniMax Responses 协议的 input[] 格式。

        - role in {user, assistant, tool} → 保留
        - role == system → 合并到 instructions (调用方传)
        - role == assistant 含 tool_calls → 本轮未实现 MiniMax tool,剥离并 warn
        - role == tool → 转 user 消息附带 tool_call_id 信息(MiniMax 不识别 tool role)
        """
        cleaned: List[Dict[str, Any]] = []
        saw_assistant_with_tool_calls = False

        for m in messages or []:
            if not isinstance(m, dict):
                continue
            role = m.get("role")
            if role not in {"system", "user", "assistant", "tool"}:
                continue

            content = m.get("content")
            content_str = content if isinstance(content, str) else ("" if content is None else str(content))

            if role == "system":
                # system 不进 input[],调用方会把这些并到 instructions
                continue

            if role == "tool":
                # MiniMax Responses 不识别 tool role,降级为 user
                tcid = m.get("tool_call_id", "")
                nm = m.get("name", "")
                prefix = f"[tool_result for {nm}#{tcid}] " if nm or tcid else "[tool_result] "
                cleaned.append({
                    "role": "user",
                    "content": prefix + (content_str or ""),
                })
                continue

            if role == "user":
                if content_str.strip():
                    cleaned.append({"role": "user", "content": content_str})
                continue

            if role == "assistant":
                if m.get("tool_calls"):
                    saw_assistant_with_tool_calls = True
                    # 工具调用:本轮未实现,只保留 content
                    if content_str.strip():
                        cleaned.append({"role": "assistant", "content": content_str})
                    continue
                cleaned.append({"role": "assistant", "content": content_str})
                continue

        if saw_assistant_with_tool_calls:
            logger.warning(
                "[LLM] 输入含 assistant.tool_calls,但 MiniMax Function Calling 暂未实现,"
                "tool_calls 已被剥离,只保留 text content。ReAct 工具调用链路会受影响。"
            )

        # 兜底:不能让 input 为空
        if not cleaned:
            cleaned.append({"role": "user", "content": "请继续。"})

        return cleaned

    @staticmethod
    def _build_instructions(messages: List[Dict[str, Any]]) -> Optional[str]:
        """合并所有 system 消息到 instructions(用 \\n\\n 连接)。"""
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

    def __init__(self, api_key: str = None, default_model: str = None):
        """
        初始化 MiniMax-backed LLM Provider。
        api_key 默认从 settings.MiniMax_API_KEY 读。
        """
        self.api_key = api_key or settings.MiniMax_API_KEY
        if not self.api_key:
            logger.warning(
                "[LLM] MiniMax_API_KEY 为空,Provider 不可用。"
                "请在 .env 设 MiniMax_API_KEY=sk-..."
            )
        self.base_url = settings.MiniMax_BASE_URL.rstrip("/")
        self.responses_path = settings.MiniMax_RESPONSES_PATH
        self.default_model = default_model or settings.DEFAULT_MODEL

        # 流式读超时给 120s:OpenAI Responses 模型推理慢,30s 不够
        self._read_timeout = int(getattr(settings, "ZHIPU_READ_TIMEOUT_SEC", 120))
        self._connect_timeout = int(getattr(settings, "ZHIPU_CONNECT_TIMEOUT_SEC", 5))
        self.max_retries = int(getattr(settings, "ZHIPU_LLM_MAX_RETRIES", 2))
        self.retry_backoff = float(getattr(settings, "ZHIPU_LLM_RETRY_BACKOFF", 1.5))

        logger.info(
            f"[LLM] MiniMax Provider 初始化完成, base={self.base_url}{self.responses_path}, "
            f"model={self.default_model}, timeout=connect {self._connect_timeout}s/read {self._read_timeout}s, "
            f"max_retries={self.max_retries}"
        )

    def _headers(self) -> Dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

    def _post(self, payload: Dict[str, Any], stream: bool, timeout_read: int):
        """同步 POST,stream=True 时返回 requests.Response(自己 iter_lines)。"""
        url = f"{self.base_url}{self.responses_path}"
        return requests.post(
            url,
            json=payload,
            headers=self._headers(),
            stream=stream,
            timeout=(self._connect_timeout, timeout_read),
        )

    # -------------------------- bind_tools 保留 NotImplemented --------------------------
    def bind_tools(self, tools: List[Dict[str, Any]]) -> None:
        """MiniMax Function Calling 暂未实现,保留兼容。"""
        raise NotImplementedError(
            "MiniMax Provider 暂未实现 bind_tools;ReAct 工具调用链路会在 sanitize_messages 阶段剥离 tool_calls"
        )

    # -------------------------- 非流式 complete --------------------------
    async def complete(self, messages: List[Dict[str, str]], **kwargs) -> Dict[str, Any]:
        """
        非流式对话:实际仍走流式 + 拼完整 text (MiniMax 非流式 60s 超时易卡)。
        仅供 session_compactor / memory_manager 生成标题等短文本场景。
        """
        model = kwargs.get("model", self.default_model)
        temperature = kwargs.get("temperature", 0.2)
        max_tokens = kwargs.get("max_tokens", 128)

        safe_messages = self._sanitize_messages(messages)
        instructions = self._build_instructions(messages)
        logger.info(f"[LLM.complete] sanitize: input={len(messages or [])} output={len(safe_messages)}")

        payload = {
            "model": model,
            "input": safe_messages,
            "stream": True,  # 关键: 走流式,避免非流式 60s 超时
            "temperature": temperature,
            "max_output_tokens": max_tokens,
        }
        if instructions:
            payload["instructions"] = instructions

        def _collect():
            text_chunks: List[str] = []
            try:
                r = self._post(payload, stream=True, timeout_read=self._read_timeout)
                if r.status_code != 200:
                    body = r.text[:300]
                    raise RuntimeError(f"MiniMax HTTP {r.status_code}: {body}")
                for line in r.iter_lines():
                    if not line:
                        continue
                    line = line.decode() if isinstance(line, bytes) else line
                    if not line.startswith("data:"):
                        continue
                    try:
                        data = json.loads(line[5:].strip())
                    except Exception:
                        continue
                    if data.get("type") == "response.output_text.delta":
                        text_chunks.append(data.get("delta", ""))
                    if data.get("type") == "response.output_text.done":
                        # done 里是完整 text, 直接用它更准
                        final = data.get("text")
                        if isinstance(final, str):
                            return final
                return "".join(text_chunks)
            except _NETWORK_RETRY_EXC as e:
                raise RuntimeError(f"MiniMax 网络异常: {e}") from e

        text = await asyncio.to_thread(_collect)
        return {"content": (text or "").strip()}

    # -------------------------- 流式 chat_stream --------------------------
    async def chat_stream(
        self, messages: List[Dict[str, str]], **kwargs
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        异步流式对话。
        输入: OpenAI Chat 风格 messages
        输出: 内部事件流 (text / reasoning / tool_call / meta / metrics / error)
        """
        model = kwargs.get("model", self.default_model)
        temperature = kwargs.get("temperature", 0.7)
        max_tokens = kwargs.get("max_tokens", 4096)

        tools = kwargs.get("tools")
        if tools:
            logger.warning(
                "[LLM.chat_stream] 收到 tools 参数,但 MiniMax Function Calling 暂未实现,"
                "tools 会被忽略。Agent 编排器应已剥离 tool_calls 上下文,这里只是兜底。"
            )

        safe_messages = self._sanitize_messages(messages)
        instructions = self._build_instructions(messages)
        logger.info(f"[LLM.chat_stream] sanitize: input={len(messages or [])} output={len(safe_messages)}")

        payload = {
            "model": model,
            "input": safe_messages,
            "stream": True,
            "temperature": temperature,
            "max_output_tokens": max_tokens,
        }
        if instructions:
            payload["instructions"] = instructions

        # C1 成本追踪
        start_ts = time.perf_counter()
        first_token_ts: Optional[float] = None
        completion_text = ""
        reasoning_text = ""
        usage_from_api: Optional[Dict[str, int]] = None
        finish_reason = ""

        max_retries = self.max_retries
        retry_delay = self.retry_backoff

        retry_cm = langfuse_span(
            "llm.retry",
            as_type="chain",
            metadata={"llm.model": model, "llm.max_retries": max_retries, "llm.provider": "MiniMax"},
        )
        retry_span = retry_cm.__enter__()
        try:
            for attempt in range(max_retries):
                attempt_span_cm = langfuse_span(
                    f"llm.attempt.{attempt+1}",
                    as_type="chain",
                    metadata={"llm.attempt": attempt + 1},
                )
                attempt_span = attempt_span_cm.__enter__()
                try:
                    logger.info(f"[LLM] MiniMax 发起请求 (尝试 {attempt+1}/{max_retries}): model={model}")

                    def _get_response():
                        return self._post(payload, stream=True, timeout_read=self._read_timeout)

                    response = await asyncio.to_thread(_get_response)
                    if response.status_code != 200:
                        # 非 200 不重试(4xx 是用户输入,5xx 才重试)
                        body = response.text[:500]
                        err_msg = f"MiniMax HTTP {response.status_code}: {body}"
                        if 500 <= response.status_code < 600 and attempt < max_retries - 1:
                            raise RuntimeError(err_msg)  # 进入重试路径
                        attempt_span.set_level(level="ERROR", status_message=err_msg[:500])
                        attempt_span.set_metadata(llm_attempt_status="error", llm_error_code=str(response.status_code))
                        logger.error(f"[LLM] {err_msg}", exc_info=True)
                        yield {"type": "error", "content": err_msg}
                        return

                    chunk_count = 0
                    for line in response.iter_lines():
                        chunk_count += 1
                        if chunk_count % 50 == 1:
                            logger.info(f"[LLM] MiniMax 已接收 {chunk_count} 行...")

                        if not line:
                            continue
                        line = line.decode() if isinstance(line, bytes) else line
                        if not line.startswith("data:"):
                            # 可能是 "event: ..." 头,跳过(我们靠 data: 里的 type 字段判事件)
                            continue

                        raw = line[5:].strip()
                        if not raw:
                            continue
                        try:
                            evt = json.loads(raw)
                        except Exception:
                            continue

                        etype = evt.get("type", "")

                        # 思维链
                        if etype == "response.reasoning_text.delta":
                            delta = evt.get("delta", "")
                            if delta:
                                if first_token_ts is None:
                                    first_token_ts = time.perf_counter()
                                reasoning_text += delta
                                yield {"type": "text", "content": delta, "reasoning": True}

                        # 正式回复
                        elif etype == "response.output_text.delta":
                            delta = evt.get("delta", "")
                            if delta:
                                if first_token_ts is None:
                                    first_token_ts = time.perf_counter()
                                completion_text += delta
                                yield {"type": "text", "content": delta}

                        # 单次 output 结束 (final text, 可用做 fallback)
                        elif etype == "response.output_text.done":
                            final_text = evt.get("text")
                            if isinstance(final_text, str) and final_text and not completion_text:
                                # 某些情况下没收到 delta,只有 done,补一次
                                completion_text = final_text
                                yield {"type": "text", "content": final_text}

                        # 完整响应结束
                        elif etype == "response.completed":
                            resp = evt.get("response") or {}
                            status = resp.get("status", "")
                            if status == "completed":
                                finish_reason = "stop"
                            elif status == "incomplete":
                                finish_reason = "length"
                            else:
                                finish_reason = status or "stop"
                            u = resp.get("usage")
                            if isinstance(u, dict):
                                usage_from_api = {
                                    "prompt_tokens": int(u.get("prompt_tokens", 0) or 0),
                                    "completion_tokens": int(u.get("completion_tokens", 0) or 0),
                                }
                                rt = u.get("reasoning_tokens") or u.get("output_tokens_details", {}).get("reasoning_tokens")
                                if rt:
                                    usage_from_api["reasoning_tokens"] = int(rt)

                    # 一次完整流结束,emit meta + metrics
                    total_s = time.perf_counter() - start_ts
                    first_token_s = (first_token_ts - start_ts) if first_token_ts else 0.0
                    if usage_from_api:
                        pt = usage_from_api["prompt_tokens"]
                        ct = usage_from_api["completion_tokens"]
                        rt = usage_from_api.get("reasoning_tokens", 0)
                    else:
                        pt = estimate_tokens(json.dumps(messages, ensure_ascii=False))
                        ct = estimate_tokens(completion_text)
                        rt = estimate_tokens(reasoning_text)

                    yield {
                        "type": "meta",
                        "finish_reason": finish_reason,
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
                    err_msg = f"MiniMax 网络异常: {e}"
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
                        jitter = random.uniform(0, wait * 0.5)
                        sleep_s = wait + jitter
                        logger.warning(
                            f"[LLM] 触发网络错误,wait={wait:.2f}s+jitter={jitter:.2f}s -> "
                            f"{sleep_s:.2f}s 后进行第 {attempt+2} 次重试..."
                        )
                        await asyncio.sleep(sleep_s)
                        retry_delay *= 2
                        continue
                    logger.error(f"[LLM] MiniMax 调用失败,重试用尽: {err_msg}", exc_info=True)
                    yield {"type": "error", "content": err_msg}
                    return
                except Exception as e:
                    err_msg = f"MiniMax 调用异常: {e}"
                    attempt_span.set_level(level="ERROR", status_message=err_msg[:500])
                    attempt_span.set_metadata(llm_attempt_status="error", llm_error_code="unknown")
                    logger.error(f"[LLM] {err_msg}", exc_info=True)
                    yield {"type": "error", "content": err_msg}
                    return
                finally:
                    try:
                        attempt_span_cm.__exit__(None, None, None)
                    except Exception:
                        pass
        finally:
            try:
                retry_cm.__exit__(None, None, None)
            except Exception:
                pass
