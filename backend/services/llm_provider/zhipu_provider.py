"""
模块: zhipu_provider

功能描述: 智谱大模型（GLM 系列）的 LLM 提供商实现。
无状态化重构：推荐直接在 chat_stream 中通过 kwargs 传递 tools。
C1 扩展：每次调用上报 Prometheus 指标（tokens / 花费 / 首 Token 延迟）。
"""
import asyncio
import json
import time
from typing import AsyncGenerator, Dict, List, Any, Optional

from zhipuai import ZhipuAI
from backend.core.interfaces.base_llm import BaseLLMProvider
from backend.core.logger import logger
from backend.core.llm_metrics import (
    record_llm_call,
    estimate_tokens,
    LLM_REQUESTS,
)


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
        # 设置默认超时，防止 API 无响应导致挂起
        self.client = ZhipuAI(api_key=api_key, timeout=30)
        self.default_model = default_model
        self._legacy_tools: List[Dict[str, Any]] = []
        logger.info(f"智谱 LLM 提供商初始化完成，默认模型: {default_model}")

    def bind_tools(self, tools: List[Dict[str, Any]]) -> None:
        """
        [不推荐] 绑定工具。仅为兼容旧版。
        """
        self._legacy_tools = tools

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

        tools = kwargs.get("tools") or self._legacy_tools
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

        max_retries = 3
        retry_delay = 1.0

        for attempt in range(max_retries):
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
                        usage_from_api = {
                            "prompt_tokens": getattr(chunk_usage, "prompt_tokens", 0) or 0,
                            "completion_tokens": getattr(chunk_usage, "completion_tokens", 0) or 0,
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

                yield {
                    "type": "meta",
                    "finish_reason": finish_reason,
                    "usage": usage_from_api or {},
                }

                # 成功后上报并退出重试循环
                self._report_metrics(model, messages, completion_text, usage_from_api, start_ts, first_token_ts)
                return

            except Exception as e:
                err_msg = str(e)
                # 如果是 429 且还有重试次数，则等待
                if "429" in err_msg and attempt < max_retries - 1:
                    logger.warning(f"[LLM] 触发限流 (429)，{retry_delay}s 后进行第 {attempt+2} 次重试...")
                    await asyncio.sleep(retry_delay)
                    retry_delay *= 2 # 指数退避
                    continue
                
                # 其他错误或重试耗尽
                LLM_REQUESTS.labels(model=model, status="error").inc()
                if "1214" in err_msg:
                    try:
                        preview = json.dumps(safe_messages[-6:], ensure_ascii=False)[:2000]
                        roles = [m.get("role") for m in safe_messages]
                        logger.error(f"[LLM] 1214 触发，roles={roles}")
                        logger.error(f"[LLM] 1214 触发，messages_tail={preview}")
                    except Exception:
                        pass
                logger.error(f"智谱 API 调用异常: {err_msg}")
                yield {"type": "error", "content": err_msg}
                return

    def _report_metrics(self, model, messages, completion_text, usage_from_api, start_ts, first_token_ts):
        """辅助方法：上报性能指标"""
        total_s = time.perf_counter() - start_ts
        first_token_s = (first_token_ts - start_ts) if first_token_ts else 0.0
        if usage_from_api:
            pt = usage_from_api["prompt_tokens"]
            ct = usage_from_api["completion_tokens"]
        else:
            pt = estimate_tokens(json.dumps(messages, ensure_ascii=False))
            ct = estimate_tokens(completion_text)
        cost = record_llm_call(
            model=model,
            prompt_tokens=pt,
            completion_tokens=ct,
            first_token_s=first_token_s,
            total_s=total_s,
            status="success",
        )
        logger.info(
            f"[LLM] model={model} pt={pt} ct={ct} "
            f"first_token={int(first_token_s*1000)}ms total={int(total_s*1000)}ms "
            f"cost={cost:.6f}元"
        )

