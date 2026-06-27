"""
模块: embedding_service

功能描述: 向量化服务封装。
Stage B 优化: 引入 Redis 全局缓存 (B-6)。
"""
import asyncio
import hashlib
import json
import time
from collections import OrderedDict
from typing import List, Optional, Tuple

from zhipuai import ZhipuAI
from zhipuai.core._errors import APIReachLimitError

from backend.core.config import settings
from backend.core.logger import logger
from backend.core.langfuse import (
    langfuse_generation,
    langfuse_span,
    record_llm_call,
    estimate_tokens,
)
from backend.services.cache_service import global_cache


class EmbeddingService:
    """
    向量化服务。
    """

    # L1 本地缓存上限 (LRU)
    L1_CACHE_MAXSIZE = 10000
    # 外部 Embedding 配额耗尽后，本地短暂熔断，避免每轮都等待 429 降级
    QUOTA_COOLDOWN_SEC = 300

    def __init__(self, api_key: str = None, model: str = None):
        self.api_key = api_key or settings.ZHIPU_API_KEY
        self.model = model or settings.EMBEDDING_MODEL
        self.client = ZhipuAI(api_key=self.api_key)

        # 本地 L1 缓存 (OrderedDict 实现 LRU 淘汰)
        self._l1_cache: "OrderedDict[str, List[float]]" = OrderedDict()
        # 防击穿:记录正在进行的任务 {text_hash: Task}
        self._inflight: dict[str, asyncio.Task] = {}
        # P3-BBBB2: per-hash lock + 全局 meta lock,防止 in-flight 检查与 task 创建之间竞态
        self._inflight_gate: dict[str, asyncio.Lock] = {}
        self._gate_meta_lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(10) # 批量模式下可以放宽一点
        self._quota_disabled_until = 0.0

        logger.info(f"向量化服务已启用 L1+L2 混合缓存 (L1 LRU maxsize={self.L1_CACHE_MAXSIZE}) + In-flight 请求合并")

    def _text_hash(self, text: str) -> str:
        # P1-修复: 缓存 key 拼接 model,避免 embedding-2 ↔ embedding-3 切换时
        # 旧维度向量被误命中(embedding-2=1024 维,embedding-3=2048 维)。
        # 格式: f"{model}\x00{text_md5}",NUL 分隔符保证不会跟 text 内容冲突。
        return f"{self.model}\x00{hashlib.md5(text.encode('utf-8')).hexdigest()}"

    # ------- L1 LRU 辅助方法 -------
    def _l1_get(self, key: str) -> Optional[List[float]]:
        if key in self._l1_cache:
            self._l1_cache.move_to_end(key)  # 访问时移到末尾（最近使用）
            return self._l1_cache[key]
        return None

    def _l1_set(self, key: str, value: List[float]) -> None:
        self._l1_cache[key] = value
        self._l1_cache.move_to_end(key)
        if len(self._l1_cache) > self.L1_CACHE_MAXSIZE:
            # 弹出最久未使用
            self._l1_cache.popitem(last=False)

    def _quota_circuit_open(self) -> bool:
        return time.monotonic() < self._quota_disabled_until

    def _trip_quota_circuit(self, reason: str) -> None:
        self._quota_disabled_until = time.monotonic() + self.QUOTA_COOLDOWN_SEC
        logger.warning(
            f"Embedding 配额熔断已开启 {self.QUOTA_COOLDOWN_SEC}s: {reason}"
        )

    async def embed_text_async(self, text: str, retries: int = 3) -> Optional[List[float]]:
        """[异步] 将单段文本转化为向量。支持并发合并与多级缓存。"""
        if not text or not text.strip(): return None
        if self._quota_circuit_open():
            return None

        text_hash = self._text_hash(text)

        # 1. 查 L1 & 检查 In-flight (防止重复请求)
        cached = self._l1_get(text_hash)
        if cached is not None:
            return cached

        # P3-BBBB2: per-hash 锁原子化\"检查 + 创建 task\"两个动作
        # 旧实现两个 await 之间可能插入别的协程,造成同一个 hash 双 task
        async with self._gate_meta_lock:
            gate = self._inflight_gate.get(text_hash)
            if gate is None:
                gate = asyncio.Lock()
                self._inflight_gate[text_hash] = gate
        # 持有 gate 的引用,统一在 with 块退出后清理(避免在持有锁期间 pop 掉,
        # 导致后续协程拿到 None 重建新 Lock 绕过 in-flight 合并)。
        # 提前释放的版本会让 B 拿到新 gate,与 A 并行,失去合并意义。
        # 修复: 先把 task 跑完,再 finally 里 pop 出来。
        async with gate:
            # 双重检查:锁内再看一次
            existing = self._inflight.get(text_hash)
            if existing is not None and not existing.done():
                logger.debug(f"命中 In-flight 任务合并: {text_hash}")
                return await existing
            task = asyncio.create_task(self._embed_text_impl(text, text_hash, retries))
            self._inflight[text_hash] = task
        # 退出 gate 块后再 await task,让下一个协程可以立即看到 inflight 完成
        try:
            return await task
        finally:
            # 任何情况都清理 in-flight(成功/异常/取消)
            if self._inflight.get(text_hash) is task:
                self._inflight.pop(text_hash, None)
            # 清理 gate(下一个调用会重建,避免内存泄漏)
            async with self._gate_meta_lock:
                self._inflight_gate.pop(text_hash, None)

    async def _embed_text_impl(self, text: str, text_hash: str, retries: int) -> Optional[List[float]]:
        # 2. 查 L2 Redis (透传 hash)
        l2_val = await global_cache.get_embedding(text, text_hash=text_hash)
        if l2_val:
            self._l1_set(text_hash, l2_val)
            return l2_val

        # 3. 真正调用 API
        return await self._call_api_with_retry(text, text_hash, retries)

    async def embed_batch_async(self, texts: List[str]) -> List[Optional[List[float]]]:
        """[异步] 批量向量化实现：去重 + 混合缓存 + 智谱 Batch API"""
        if not texts: return []
        if self._quota_circuit_open():
            return [None] * len(texts)

        # 1. 预处理：计算 Hash 并去重
        text_hashes = [self._text_hash(t) for t in texts]
        unique_map = {h: t for h, t in zip(text_hashes, texts)}

        results_map: dict[str, List[float]] = {}  # {hash: vector}
        to_fetch_l2: List[Tuple[str, str]] = []  # [(hash, text)]

        # 2. 第一轮：查 L1 & In-flight
        for h, t in unique_map.items():
            cached = self._l1_get(h)
            if cached is not None:
                results_map[h] = cached
            elif h in self._inflight:
                results_map[h] = await self._inflight[h]
            else:
                to_fetch_l2.append((h, t))

        # 3. 第二轮：批量查 L2 (Redis) —— 用 pipeline 顺序 GET (P0-4)
        # 原实现走 mget 在 Cluster 模式会触发 CROSSSLOT 错误 (key 无 hash tag)。
        # 改用 pipeline 顺序 GET,单连接单次 round-trip,无 CROSSSLOT 风险。
        if to_fetch_l2:
            try:
                client = await global_cache.get_client()
                if client is None:
                    # Redis 不可用,直接走单条 get (会再次失败降级)
                    raise RuntimeError("redis client unavailable")
                # key 格式与 cache_service._get_key_by_hash("emb", h) 保持一致
                keys = [f"cache:emb:{h}" for h, _ in to_fetch_l2]
                async with client.pipeline(transaction=False) as pipe:
                    for k in keys:
                        await pipe.get(k)
                    vals = await pipe.execute()
                still_missing: List[Tuple[str, str]] = []
                for (h, _t), raw in zip(to_fetch_l2, vals):
                    if raw:
                        try:
                            vec = json.loads(raw)
                        except Exception:
                            vec = None
                        if vec is not None:
                            self._l1_set(h, vec)
                            results_map[h] = vec
                            continue
                    still_missing.append((h, _t))
                to_fetch_l2 = still_missing

                # pipeline 失败时回落到单条 get
                if to_fetch_l2:
                    for h, t in to_fetch_l2:
                        val = await global_cache.get_embedding(t, text_hash=h)
                        if val:
                            self._l1_set(h, val)
                            results_map[h] = val
            except Exception as e:
                # 兜底：pipeline 整体失败时回到单条 get
                logger.warning(f"Embedding L2 pipeline GET 失败,回落到单条 get: {e}")
                for h, t in to_fetch_l2:
                    val = await global_cache.get_embedding(t, text_hash=h)
                    if val:
                        self._l1_set(h, val)
                        results_map[h] = val

        # 4. 第三轮：剩下的真正调用 API (Batch 模式)
        final_miss_hashes = [h for h in unique_map if h not in results_map]
        if final_miss_hashes:
            miss_texts = [unique_map[h] for h in final_miss_hashes]
            logger.info(f"API 批量调用: 正在请求 {len(miss_texts)} 段文本的向量")

            async with self._semaphore:
                # 批量嵌入也包一个 embedding 观测
                # P-2: 改用 Proxy 风格 .end() 而非 __enter__/__exit__ (langfuse_generation
                # 已返 SpanProxy, no-op 路径返 _NoOpHandle 也没有 __enter__)
                emb_batch = langfuse_generation(
                    "embedding.batch",
                    model=self.model,
                    input={"text_count": len(miss_texts), "total_chars": sum(len(t) for t in miss_texts)},
                    metadata={"embedding.batch_size": len(miss_texts)},
                    as_type="embedding",
                )
                try:
                    def _call_batch():
                        return self.client.embeddings.create(model=self.model, input=miss_texts)
                    try:
                        start_ts = time.perf_counter()
                        resp = await asyncio.to_thread(_call_batch)
                        total_s = time.perf_counter() - start_ts
                    except APIReachLimitError as e:
                        self._trip_quota_circuit(str(e))
                        emb_batch.set_level(level="WARNING", status_message=f"reach limit: {e}")
                        logger.warning(f"Embedding 批量调用降级: {e}")
                        resp = None

                    if resp and resp.data:
                        usage = getattr(resp, "usage", None)
                        total_pt = int(getattr(usage, "prompt_tokens", 0) or 0) if usage else sum(estimate_tokens(t) for t in miss_texts)
                        emb_batch.set_metadata(embedding_batch_returned=len(resp.data), embedding_duration_ms=int(total_s * 1000))
                        emb_batch.set_usage(prompt_tokens=total_pt, completion_tokens=0)
                        emb_batch.end(output={"returned": len(resp.data), "duration_ms": int(total_s * 1000)})
                        try:
                            record_llm_call(
                                model=self.model,
                                prompt_tokens=total_pt,
                                completion_tokens=0,
                                first_token_s=0.0,
                                total_s=total_s,
                                status="success",
                            )
                        except Exception:
                            pass
                        for h, data_item in zip(final_miss_hashes, resp.data):
                            vec = data_item.embedding
                            results_map[h] = vec
                            self._l1_set(h, vec)
                            await global_cache.set_embedding(unique_map[h], vec, text_hash=h)
                    else:
                        emb_batch.end()
                finally:
                    try:
                        emb_batch.end()  # 兜底: 路径异常时再 end 一次 (Proxy 会去重)
                    except Exception:
                        pass

        # 5. 按原始顺序组装结果
        return [results_map.get(h) for h in text_hashes]

    async def _call_api_with_retry(self, text: str, text_hash: str, retries: int) -> Optional[List[float]]:
        async with self._semaphore:
            for i in range(retries):
                try:
                    # 包一个 embedding 类型的 generation 观测
                    # P-2: 改用 Proxy 风格 .end() 而非 __enter__/__exit__
                    emb_span = langfuse_generation(
                        "embedding.call",
                        model=self.model,
                        input={"text_chars": len(text)},
                        metadata={"embedding.text_hash": text_hash, "embedding.attempt": i + 1},
                        as_type="embedding",
                    )
                    try:
                        def _call(): return self.client.embeddings.create(model=self.model, input=text)
                        start_ts = time.perf_counter()
                        response = await asyncio.to_thread(_call)
                        total_s = time.perf_counter() - start_ts
                    except APIReachLimitError as e:
                        self._trip_quota_circuit(str(e))
                        emb_span.set_level(level="WARNING", status_message=f"reach limit: {e}")
                        emb_span.end()
                        logger.warning(f"Embedding 调用降级: {e}")
                        return None
                    except Exception as e:
                        if i == retries - 1:
                            emb_span.set_level(level="ERROR", status_message=str(e)[:500])
                            emb_span.end()
                            raise
                        emb_span.set_level(level="WARNING", status_message=str(e)[:500])
                        emb_span.end()
                        await asyncio.sleep(2 ** i)
                        continue

                    if response and response.data:
                        vec = response.data[0].embedding
                        usage = getattr(response, "usage", None)
                        pt = int(getattr(usage, "prompt_tokens", 0) or estimate_tokens(text)) if usage else estimate_tokens(text)
                        emb_span.set_metadata(embedding_dim=len(vec), embedding_duration_ms=int(total_s * 1000))
                        emb_span.set_usage(prompt_tokens=pt, completion_tokens=0)
                        emb_span.end(output={"dim": len(vec), "duration_ms": int(total_s * 1000)})
                        # 上报 cost（embedding 通常 output=0,cost 在 input)
                        try:
                            record_llm_call(
                                model=self.model,
                                prompt_tokens=pt,
                                completion_tokens=0,
                                first_token_s=0.0,
                                total_s=total_s,
                                status="success",
                            )
                        except Exception:
                            pass
                        self._l1_set(text_hash, vec)
                        await global_cache.set_embedding(text, vec, text_hash=text_hash)
                        return vec
                    emb_span.end()
                except APIReachLimitError as e:
                    self._trip_quota_circuit(str(e))
                    logger.warning(f"Embedding 调用降级: {e}")
                    return None
                except Exception as e:
                    if i == retries - 1:
                        raise
                    await asyncio.sleep(2 ** i)
        return None
