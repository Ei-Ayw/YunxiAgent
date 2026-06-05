"""
模块: zhipu_provider

功能描述: 智谱大模型（GLM 系列）的 LLM 提供商实现。
无状态化重构：推荐直接在 chat_stream 中通过 kwargs 传递 tools。
C1 扩展：每次调用上报 Prometheus 指标（tokens / 花费 / 首 Token 延迟）。

v2.1 P0-3: 分阶段超时 + 重试退避参数化
- httpx.Timeout(connect=5, read=30, write=10, pool=5)
- max_retries 从硬编码 3 改为 settings.ZHIPU_LLM_MAX_RETRIES (默认 2)
- retry_delay 改为 settings.ZHIPU_LLM_RETRY_BACKOFF (默认 1.5)
"""
import asyncio
import json
import random
import time
from typing import AsyncGenerator, Dict, List, Any, Optional

try:
    import httpx  # P0-3: 用 httpx.Timeout 替代单一 int 超时
except ImportError:  # 退化:httpx 不可用时仍可走原有 int timeout
    httpx = None  # type: ignore

from zhipuai import ZhipuAI
from zhipuai.core import APIReachLimitError, APIStatusError
from backend.core.config import settings
from backend.core.interfaces.base_llm import BaseLLMProvider
from backend.core.langfuse import (
    estimate_tokens,
    langfuse_span,
    langfuse_generation,
    is_enabled as _lf_enabled,
)
from backend.core.logger import logger


class ZhipuLLMProvider(BaseLLMProvider):
    """
    智谱大模型的具体实现类。
    """

    @staticmethod
    def _sanitize_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """将消息规范化为智谱可接受结构，修复 1214 的常见触发形态。"""
        cleaned: List[Dict[str, Any]] = []
        pending_tool_call_ids: set[str] = set()
        system_parts: List[str] = []

        for m in messages or []:
            if not isinstance(m, dict):
                continue

            role = m.get("role")
            if role not in {"system", "user", "assistant", "tool"}:
                continue

            content = m.get("content")
            content_str = content if isinstance(content, str) else ("" if content is None else str(content))

            if role == "system":
                if content_str.strip():
                    system_parts.append(content_str)
                continue

            if role == "user":
                if content_str.strip():
                    cleaned.append({"role": "user", "content": content_str})
                continue

            if role == "assistant":
                one: Dict[str, Any] = {"role": "assistant", "content": content_str}
                raw_calls = m.get("tool_calls")
                valid_calls: List[Dict[str, Any]] = []

                if isinstance(raw_calls, str):
                    try:
                        raw_calls = json.loads(raw_calls)
                    except Exception:
                        raw_calls = []

                if isinstance(raw_calls, list):
                    for tc in raw_calls:
                        if not isinstance(tc, dict):
                            continue
                        fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                        name = fn.get("name")
                        args = fn.get("arguments")
                        call_id = tc.get("id")
                        if not isinstance(name, str) or not name.strip():
                            continue
                        if not isinstance(call_id, str) or not call_id.strip():
                            continue

                        if isinstance(args, (dict, list)):
                            args_str = json.dumps(args, ensure_ascii=False)
                        elif args is None:
                            args_str = "{}"
                        elif isinstance(args, str):
                            args_str = args.strip() or "{}"
                        else:
                            args_str = str(args)

                        try:
                            json.loads(args_str)
                        except Exception:
                            args_str = "{}"

                        valid_calls.append({
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": args_str,
                            },
                        })
                        pending_tool_call_ids.add(call_id)

                if valid_calls:
                    one["tool_calls"] = valid_calls

                if one.get("content", "").strip() or one.get("tool_calls"):
                    cleaned.append(one)
                continue

            if role == "tool":
                tcid = m.get("tool_call_id")
                if not isinstance(tcid, str) or not tcid.strip():
                    continue
                if tcid not in pending_tool_call_ids:
                    continue

                one = {
                    "role": "tool",
                    "tool_call_id": tcid,
                    "content": content_str or "",
                }
                nm = m.get("name")
                if isinstance(nm, str) and nm.strip():
                    one["name"] = nm
                cleaned.append(one)

        # 合并多个 system 为单条，放最前面
        if system_parts:
            merged_system = "\n\n".join([p for p in system_parts if p.strip()])
            if merged_system.strip():
                cleaned.insert(0, {"role": "system", "content": merged_system})

        # 兜底：若仅剩 system，补一条 user，避免 1214
        non_system = [m for m in cleaned if m.get("role") != "system"]
        if not non_system:
            cleaned.append({"role": "user", "content": "请继续。"})

        # 兜底：最后一条不能是 system（部分网关会拒绝）
        if cleaned and cleaned[-1].get("role") == "system":
            cleaned.append({"role": "user", "content": "请继续。"})

        return cleaned

    def __init__(self, api_key: str, default_model: str = "glm-4-flash"):
        """
        初始化智谱 LLM 提供商。
        """
        # P0-3: 分阶段超时(connect / read / write / pool)而非单一 int
        # 原 60s 单值超时,流式场景下 read=60s 太长,改 read=30s
        _connect = int(getattr(settings, "ZHIPU_CONNECT_TIMEOUT_SEC", 5))
        _read = int(getattr(settings, "ZHIPU_READ_TIMEOUT_SEC", 30))
        if httpx is not None:
            # httpx.Timeout 单对象,智谱 SDK 内部走 httpx 透传
            self._timeout = httpx.Timeout(connect=_connect, read=_read, write=10, pool=5)
            self._timeout_sec = _read  # 日志显示用
        else:
            # 兜底:httpx 不可用时退回单一 int (向后兼容)
            self._timeout_sec = int(getattr(settings, "ZHIPU_LLM_TIMEOUT_SEC", 60))
            self._timeout = self._timeout_sec
        self.client = ZhipuAI(api_key=api_key, timeout=self._timeout)
        self.default_model = default_model
        # P1-BB4: 删除共享可变 _legacy_tools,改由调用方通过 kwargs 传 tools
        # 旧实现: 并发请求 A 调 bind_tools([]) 时,正在跑的请求 B 会瞬间失去 tools
        logger.info(
            f"智谱 LLM 提供商初始化完成, 默认模型: {default_model}, "
            f"超时: connect={_connect}s read={_read}s"
        )

    def bind_tools(self, tools: List[Dict[str, Any]]) -> None:
        """
        P1-BB4: bind_tools 已被 NotImplementedError 替代。
        旧实现共享 self._legacy_tools, 并发场景会出现"工具突然消失"的诡异 bug。
        请改用 astream(tools=...) / acomplete(tools=...) 通过 kwargs 传。
        """
        raise NotImplementedError(
            "P1-BB4: bind_tools() 已删除,请改用 astream(tools=...) 或 acomplete(tools=...) 通过 kwargs 传"
        )

    async def complete(self, messages: List[Dict[str, str]], **kwargs) -> Dict[str, Any]:
        """非流式调用，返回完整 assistant 文本。"""
        model = kwargs.get("model", self.default_model)
        temperature = kwargs.get("temperature", 0.2)
        max_tokens = kwargs.get("max_tokens", 128)

        safe_messages = self._sanitize_messages(messages)
        logger.info(f"[LLM] sanitize messages: input={len(messages or [])} output={len(safe_messages)}")

        def _call():
            return self.client.chat.completions.create(
                model=model,
                messages=safe_messages,
                stream=False,
                temperature=temperature,
                max_tokens=max_tokens,
            )

        resp = await asyncio.to_thread(_call)
        text = ""
        if getattr(resp, "choices", None):
            text = (resp.choices[0].message.content or "").strip()
        return {"content": text}

    async def chat_stream(
        self, messages: List[Dict[str, str]], **kwargs
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        异步流式对话接口 (无状态化支持)。
        """
        model = kwargs.get("model", self.default_model)
        temperature = kwargs.get("temperature", 0.7)
        max_tokens = kwargs.get("max_tokens", 4096)

        tools = kwargs.get("tools")
        tool_choice = kwargs.get("tool_choice", "auto") if tools else None

        safe_messages = self._sanitize_messages(messages)
        logger.info(f"[LLM] sanitize messages: input={len(messages or [])} output={len(safe_messages)}")

        params = {
            "model": model,
            "messages": safe_messages,
            "stream": True,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        if tools:
            params["tools"] = tools
            params["tool_choice"] = tool_choice

        # C1 成本追踪
        start_ts = time.perf_counter()
        first_token_ts: Optional[float] = None
        completion_text = ""
        usage_from_api: Optional[Dict[str, int]] = None

        max_retries = int(getattr(settings, "ZHIPU_LLM_MAX_RETRIES", 2))  # P0-3: 从 3 降为 2
        retry_delay = float(getattr(settings, "ZHIPU_LLM_RETRY_BACKOFF", 1.5))  # P0-3: 退避基数 1.5s

        # 整个重试循环包成一个 chain span（继承 orchestrator 的 trace contextvars）
        retry_cm = langfuse_span(
            "llm.retry",
            as_type="chain",
            metadata={"llm.model": model, "llm.max_retries": max_retries},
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
                    logger.info(f"[LLM] 发起请求 (尝试 {attempt+1}/{max_retries}): model={model}")

                    def _get_response():
                        return self.client.chat.completions.create(**params)

                    logger.info(f"[LLM] 等待 API 建立连接...")
                    response = await asyncio.to_thread(_get_response)
                    logger.info(f"[LLM] API 连接已建立，开始接收流...")

                    tool_calls_buffer = {}
                    chunk_count = 0

                    finish_reason = ""

                    for chunk in response:
                        chunk_count += 1
                        if chunk_count % 10 == 1:
                            logger.info(f"[LLM] 已接收 {chunk_count} 个 chunks...")

                        # 智谱 SDK 在最后一个 chunk 带 usage
                        chunk_usage = getattr(chunk, "usage", None)
                        if chunk_usage:
                            pt = getattr(chunk_usage, "prompt_tokens", 0) or 0
                            ct = getattr(chunk_usage, "completion_tokens", 0) or 0
                            rt = getattr(chunk_usage, "reasoning_tokens", 0) or 0
                            usage_from_api = {
                                "prompt_tokens": pt,
                                "completion_tokens": ct,
                                "reasoning_tokens": rt,
                            }

                        if not chunk.choices:
                            continue

                        choice0 = chunk.choices[0]
                        if getattr(choice0, "finish_reason", None):
                            finish_reason = str(choice0.finish_reason)

                        delta = choice0.delta

                        # 处理思维链
                        reasoning = getattr(delta, "reasoning_content", None)
                        if reasoning:
                            if first_token_ts is None:
                                first_token_ts = time.perf_counter()
                            yield {"type": "text", "content": reasoning, "reasoning": True}

                        # 处理内容
                        if delta.content:
                            if first_token_ts is None:
                                first_token_ts = time.perf_counter()
                            completion_text += delta.content
                            yield {"type": "text", "content": delta.content}

                        if hasattr(delta, "tool_calls") and delta.tool_calls:
                            if first_token_ts is None:
                                first_token_ts = time.perf_counter()
                            for tc in delta.tool_calls:
                                idx = tc.index
                                if idx not in tool_calls_buffer:
                                    tool_calls_buffer[idx] = {
                                        "id": tc.id,
                                        "name": tc.function.name,
                                        "arguments": ""
                                    }
                                if tc.function.arguments:
                                    tool_calls_buffer[idx]["arguments"] += tc.function.arguments

                    if tool_calls_buffer:
                        final_tool_calls = []
                        for idx in sorted(tool_calls_buffer.keys()):
                            final_tool_calls.append({
                                "id": tool_calls_buffer[idx]["id"],
                                "type": "function",
                                "function": {
                                    "name": tool_calls_buffer[idx]["name"],
                                    "arguments": tool_calls_buffer[idx]["arguments"]
                                }
                            })
                        yield {"type": "tool_call", "tool_calls": final_tool_calls}

                    # 计算首 token / 总耗时
                    total_s = time.perf_counter() - start_ts
                    first_token_s = (first_token_ts - start_ts) if first_token_ts else 0.0
                    if usage_from_api:
                        pt = usage_from_api["prompt_tokens"]
                        ct = usage_from_api["completion_tokens"]
                        rt = usage_from_api.get("reasoning_tokens", 0)
                    else:
                        pt = estimate_tokens(json.dumps(messages, ensure_ascii=False))
                        ct = estimate_tokens(completion_text)
                        rt = 0

                    yield {
                        "type": "meta",
                        "finish_reason": finish_reason,
                        "usage": usage_from_api or {},
                    }

                    # TODO(Agent 3): 在 agent_orchestrator.py:283-298 范围内消费下面这个 metrics 事件，
                    # 并调用 record_llm_call() 上报 Prometheus。zhipu_provider 不再直接调 record_llm_call。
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

                    # 成功后退出重试循环
                    attempt_span.set_metadata(llm_attempt_status="success", llm_chunks=chunk_count)
                    return

                except Exception as e:
                    err_msg = str(e)
                    # 分类异常（限流 / 5xx 重试；其他不重试）
                    is_rate_limit = isinstance(e, APIReachLimitError)
                    is_server_err = isinstance(e, APIStatusError) and 500 <= getattr(e, "status_code", 0) < 600

                    # 提取状态码（429 / 1214 等）
                    if is_rate_limit:
                        status_code = "429"
                    elif is_server_err:
                        status_code = str(getattr(e, "status_code", "") or "5xx")
                    else:
                        status_code = ""
                        for code in ("429", "500", "502", "503", "504", "1214"):
                            if code in err_msg:
                                status_code = code
                                break

                    can_retry = (is_rate_limit or is_server_err) and attempt < max_retries - 1
                    attempt_span.set_level(
                        level="WARNING" if can_retry else "ERROR",
                        status_message=err_msg[:500],
                    )
                    attempt_span.set_metadata(
                        llm_attempt_status="error",
                        llm_error_code=status_code or "unknown",
                        llm_error=err_msg[:200],
                        llm_next_delay_s=retry_delay if can_retry else None,
                    )

                    # 退避：jitter + 智谱 Retry-After
                    if can_retry:
                        retry_after = getattr(e, "retry_after", None)
                        wait = retry_after if retry_after is not None else retry_delay
                        jitter = random.uniform(0, wait * 0.5)
                        sleep_s = wait + jitter
                        logger.warning(
                            f"[LLM] 触发可重试错误 ({status_code}),"
                            f"wait={wait:.2f}s+jitter={jitter:.2f}s -> {sleep_s:.2f}s 后进行第 {attempt+2} 次重试..."
                        )
                        await asyncio.sleep(sleep_s)
                        retry_delay *= 2  # 指数退避
                        continue

                    # 其他错误或重试耗尽
                    if "1214" in err_msg:
                        try:
                            # 1214 排查日志:截断 800 字符避免刷屏
                            preview = json.dumps(safe_messages[-6:], ensure_ascii=False)[:800]
                            roles = [m.get("role") for m in safe_messages]
                            logger.error(f"[LLM] 1214 触发,roles={roles}")
                            logger.error(f"[LLM] 1214 触发,messages_tail={preview}")
                        except Exception:
                            pass
                    logger.error(f"智谱 API 调用异常: {err_msg}", exc_info=True)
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

