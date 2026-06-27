"""
模块: langfuse

功能描述: Langfuse LLM 可观测性集成（Cloud SaaS 客户端，v3 API）。

启用条件: LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_HOST 三个环境变量
全部设置时启用；任一缺失则进入 no-op 模式（所有 API 静默返回，零开销）。

v3 关键差异（vs v2 / OTel）:
- 没有了 client.trace() 方法。trace 由首次 start_as_current_observation 隐式创建
- session_id / user_id 必须通过 client.update_current_trace() 在创建后单独设置
- contextvars 自动维护父子关系，不需要传 parent 对象
- with 块退出时自动 end，无需手动调用
- observation type 含 11 种：event/span/generation/agent/tool/chain/retriever/evaluator/embedding/guardrail
- cost_details / usage_details 拆分；token 走 usage_details,cost 走 cost_details(USD)
- PII mask 在 client 层做(input/output/metadata 全部流过 mask 函数)
- release(部署版本) per-client;version(单 op 迭代) per-observation

API:
- observe(name=...):       装饰器（import 时基于 env 决定真假，限非 async generator）
- langfuse_trace(name=...): 顶级 trace 上下文（async generator 友好,默认 as_type=agent）
- langfuse_span(name=..., as_type=...):  子 span 上下文（as_type 可选 span/chain/retriever/tool）
- langfuse_generation(...): LLM generation 上下文
- update_current_trace(**kwargs): 更新当前 trace 的 session_id / user_id / metadata
- record_llm_call(...):    上报 cost_details(USD) + usage_details(reasoning/cache_aware)
- PRICE_TABLE / estimate_tokens  兜底表,主路径应该让 Langfuse 从注册的 model 定义自动 infer
"""
import atexit
import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Optional, Dict, Any, List

# P3-BBBB3: 内置版本号,_resolve_release() fallback 用
__version__ = "0.1.0"

from backend.core.config import settings
from backend.core.logger import logger


# ---------------------------------------------------------------------------
# 价格表（已通过 scripts/register_langfuse_models.sh 注册到 Langfuse Cloud,
# 这里仍是 record_llm_call 计算 cost_details 的 source of truth——
# 因为 Langfuse 文档明确"ingested cost 优先于 inferred cost",
# 我们自己算一次比让 Langfuse 按注册价重算更稳定。
# 若未来想完全交给 Langfuse 推断,可把 record_llm_call 里的 cost_details 删掉,
# 保留 usage_details 即可,Langfuse 会从 model definition 算 cost。
# 元 / 1M tokens（与 Langfuse 注册价同步: USD/token = 元/1M / 7.2 / 1,000,000)
# ---------------------------------------------------------------------------
PRICE_TABLE: Dict[str, tuple] = {
    "MiniMax-M3": (0.0, 0.0),       # 2026-06-06: MiniMax 内部不返 cost,占位免费避免虚高
    "glm-4-flash": (0.0, 0.0),       # 免费档(避免默认走 _default 虚高 cost)
    "glm-4.7-flash": (0.0, 0.0),
    "glm-4.7": (2.0, 8.0),
    "glm-4-plus": (5.0, 5.0),
    "glm-4-long": (1.0, 1.0),
    "glm-4-air": (0.5, 0.5),
    "embedding-3": (0.5, 0.0),
    "_default": (1.0, 2.0),
}


def _unit_price(model: str) -> tuple:
    return PRICE_TABLE.get(model, PRICE_TABLE["_default"])


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, len(text) // 2)


# ---------------------------------------------------------------------------
# PII 脱敏函数（client-level mask）
# 屏蔽: 中国身份证 / 手机号 / 邮箱 / 银行卡（带 Luhn 校验）/ IPv4（仅内网段）
# ---------------------------------------------------------------------------

# IPv4 段约束（0-255）
_IPV4_OCTET = r"(?:25[0-5]|2[0-4]\d|1\d{2}|[1-9]?\d)"

# 银行卡候选: 13-19 位连续数字（带空格/短横）
_CARD_CANDIDATE = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")

# 内网 IPv4: 10.x / 172.16-31.x / 192.168.x / 127.x
_IPV4_PRIVATE = re.compile(
    rf"\b(?:"
    rf"10\.{_IPV4_OCTET}\.{_IPV4_OCTET}\.{_IPV4_OCTET}"
    rf"|172\.(?:1[6-9]|2\d|3[0-1])\.{_IPV4_OCTET}\.{_IPV4_OCTET}"
    rf"|192\.168\.{_IPV4_OCTET}\.{_IPV4_OCTET}"
    rf"|127\.{_IPV4_OCTET}\.{_IPV4_OCTET}\.{_IPV4_OCTET}"
    rf")\b"
)


def _luhn_valid(num: str) -> bool:
    """Luhn 算法校验银行卡号(标准实现:从右数第 1 位(校验位)×1,奇数位×2 后减 9)。"""
    digits = [int(c) for c in num if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:  # 偶数位(从右数第 2/4/6...位) × 2
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _mask_card_in_text(text: str) -> str:
    """用 Luhn 二次校验银行卡,避免误伤长数字。"""

    def _sub(m):
        candidate = m.group(0)
        digits_only = re.sub(r"[ -]", "", candidate)
        if _luhn_valid(digits_only):
            return "[REDACTED_CARD]"
        return candidate

    return _CARD_CANDIDATE.sub(_sub, text)


def _mask_ip_in_text(text: str) -> str:
    """只屏蔽内网 IPv4,避免误伤版本号(1.2.3.4)。"""
    return _IPV4_PRIVATE.sub("[REDACTED_IP]", text)


def _apply_pii_to_str(text: str) -> str:
    text = _mask_card_in_text(text)
    text = _mask_ip_in_text(text)
    return text


_PII_PATTERNS: List[tuple] = [
    # 中国身份证 (18 位, 末位可能 X/x)
    (re.compile(r"\b[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx]\b"), "[REDACTED_ID_CARD]"),
    # 中国大陆手机号
    (re.compile(r"\b1[3-9]\d{9}\b"), "[REDACTED_PHONE]"),
    # 邮箱
    (re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"), "[REDACTED_EMAIL]"),
]


def _mask_pii(data, **kwargs):
    """递归对 str/dict/list/tuple/set/dataclass 做 PII 脱敏,其他类型原样返回。

    P0-1: fail-closed 语义。任何子步骤抛异常,立即返回 ``<PII_MASK_FAILED>``
    (针对 str) 或原 data(针对非 str)绝不原样泄露原始 PII。
    """
    try:
        if isinstance(data, str):
            for pat, repl in _PII_PATTERNS:
                data = pat.sub(repl, data)
            data = _apply_pii_to_str(data)
            # JSON 启发式: 字符串看起来是 JSON object/array 就尝试解析再脱敏
            stripped = data.lstrip()
            if stripped.startswith(("{", "[")):
                try:
                    import json
                    parsed = json.loads(data)
                    masked = _mask_pii(parsed, **kwargs)
                    return json.dumps(masked, ensure_ascii=False, default=str)
                except Exception:
                    pass
            return data
        if isinstance(data, dict):
            return {k: _mask_pii(v, **kwargs) for k, v in data.items()}
        if isinstance(data, list):
            return [_mask_pii(v, **kwargs) for v in data]
        if isinstance(data, tuple):
            return tuple(_mask_pii(v, **kwargs) for v in data)
        if isinstance(data, set):
            return {_mask_pii(v, **kwargs) for v in data}
        if isinstance(data, frozenset):
            return frozenset(_mask_pii(v, **kwargs) for v in data)
        # dataclass 实例: 遍历字段递归
        if hasattr(data, "__dataclass_fields__"):
            try:
                from dataclasses import is_dataclass, asdict
                if is_dataclass(data):
                    return {f.name: _mask_pii(getattr(data, f.name), **kwargs)
                            for f in data.__dataclass_fields__.values()}
            except Exception:
                return data
        return data
    except Exception as _mask_err:
        # P0-1: 永不返回原值。对 str 必须返回掩码占位符以阻断 PII 泄露
        try:
            logger.exception("PII mask 失败,降级返回占位符: %s", _mask_err)
        except Exception:
            pass
        if isinstance(data, str):
            return "<PII_MASK_FAILED>"
        # 非 str 类型:无法准确"占位",返回空容器优于原值
        if isinstance(data, (dict, list, tuple, set, frozenset)):
            return type(data)()
        return None


# ---------------------------------------------------------------------------
# 客户端（延迟到 lifespan 启动时 init）
# ---------------------------------------------------------------------------
_ENABLED = False
_client = None
_release: str = ""


def _resolve_sample_rate() -> float:
    """统一解析 Langfuse 采样率，支持 env 覆盖 settings。"""
    raw = os.getenv("LANGFUSE_SAMPLE_RATE")
    if raw in (None, ""):
        configured = settings.LANGFUSE_SAMPLE_RATE
        return 1.0 if configured is None else float(configured)
    try:
        return float(raw)
    except (TypeError, ValueError):
        logger.warning(f"LANGFUSE_SAMPLE_RATE 非法: {raw!r}，回退到 1.0")
        return 1.0


def _langfuse_configured() -> bool:
    return bool(
        settings.LANGFUSE_PUBLIC_KEY
        and settings.LANGFUSE_SECRET_KEY
        and settings.LANGFUSE_HOST
    )


def _resolve_release() -> str:
    """
    P3-BBBB3: 不再 fork git 子进程。
    旧实现在 event loop 上跑 subprocess.run(2s timeout),容器里没 git 就卡死。
    改用 importlib.metadata 读包版本;若不可用则用内置 __version__。
    """
    env_release = os.getenv("LANGFUSE_RELEASE")
    if env_release:
        return env_release
    if settings.LANGFUSE_RELEASE:
        return settings.LANGFUSE_RELEASE
    # 尝试 importlib.metadata 读包版本
    try:
        from importlib.metadata import version as _pkg_version, PackageNotFoundError
        try:
            return _pkg_version("yunxi-agent")
        except PackageNotFoundError:
            pass
    except Exception:
        pass
    return __version__


def init_langfuse() -> None:
    global _ENABLED, _client, _release
    if not _langfuse_configured():
        logger.info("Langfuse 未配置 (LANGFUSE_* 缺失),进入 no-op 模式")
        _ENABLED = False
        _client = None
        return
    sample_rate = _resolve_sample_rate()
    if sample_rate <= 0.0:
        logger.info("Langfuse 已显式禁用 (LANGFUSE_SAMPLE_RATE<=0),进入 no-op 模式")
        _ENABLED = False
        _client = None
        return
    try:
        from langfuse import Langfuse

        _release = _resolve_release()
        kwargs = dict(
            public_key=settings.LANGFUSE_PUBLIC_KEY,
            secret_key=settings.LANGFUSE_SECRET_KEY,
            host=settings.LANGFUSE_HOST,
        )
        # 环境 / 部署版本
        if settings.LANGFUSE_ENVIRONMENT:
            kwargs["environment"] = settings.LANGFUSE_ENVIRONMENT
        if _release:
            kwargs["release"] = _release
        # 采样率
        if 0.0 < sample_rate < 1.0:
            kwargs["sample_rate"] = sample_rate
        # PII 脱敏
        if getattr(settings, "LANGFUSE_MASK_PII", True):
            kwargs["mask"] = _mask_pii

        _client = Langfuse(**kwargs)
        _ENABLED = True
        # 进程退出兜底:保证 atexit 时最后一波 event 被刷到服务端
        try:
            atexit.register(_client.flush)
        except Exception as e:
            logger.debug(f"atexit.register flush 失败: {e}")
        logger.info(
            f"Langfuse 已启用: host={settings.LANGFUSE_HOST} env={settings.LANGFUSE_ENVIRONMENT} "
            f"release={_release} sample_rate={sample_rate} pii_mask={getattr(settings, 'LANGFUSE_MASK_PII', True)}"
        )
    except Exception as e:
        logger.warning(f"Langfuse 初始化失败: {e},降级 no-op")
        _ENABLED = False
        _client = None


# 异步 flush 用的执行器(避免主线程被 SDK 阻塞)
_flush_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="langfuse-flush")


def _safe_flush(timeout: float = 5.0) -> None:
    """带超时保护的 flush,放到后台线程跑。"""
    if not _ENABLED or _client is None:
        return
    try:
        future = _flush_executor.submit(_client.flush)
        future.result(timeout=timeout)
    except Exception as e:
        logger.warning(f"Langfuse safe_flush 失败: {e}")


def flush_langfuse() -> None:
    if not _ENABLED or _client is None:
        return
    try:
        _safe_flush(timeout=5.0)
    except Exception as e:
        logger.warning(f"Langfuse flush 失败: {e}")


def is_enabled() -> bool:
    return _ENABLED


def get_release() -> str:
    return _release


# ---------------------------------------------------------------------------
# observe 装饰器（import 时基于 env 决定真假）
# ---------------------------------------------------------------------------
_RAW_KEYS_PRESENT = _langfuse_configured() and _resolve_sample_rate() > 0.0


def _noop_observe(name=None, **kwargs):
    def decorator(func):
        return func
    return decorator


try:
    if _RAW_KEYS_PRESENT:
        from langfuse import observe as observe  # noqa: F401
    else:
        observe = _noop_observe
except ImportError:
    observe = _noop_observe


# ---------------------------------------------------------------------------
# Trace / Span / Generation —— 适用于 async generator 场景
# v3 中 trace 是隐式创建的;session_id/user_id 通过 update_current_trace 设置
class _LangfuseSpanProxy:
    """
    包装 @contextmanager 返的 _GeneratorContextManager,让两种用法都正常:

    1. 老用法: `xxx_span = langfuse_span(...); xxx_span.end()`
       - __init__ 立即调 cm.__enter__() 拿到真实 span(或 _NoOpHandle)
       - .end() 触发 cm.__exit__(None, None, None)

    2. 新用法: `with langfuse_span(...) as s: s.end()`
       - __enter__ 返 self,__exit__ 转调 cm.__exit__

    3. 第三种: 忘了调 end 也没事——__del__ 兜底

    解决了 v3 升级 + Langfuse 真实 client 启用后老代码"xxx_span.end()" 报
    AttributeError 因为 xxx_span 是 _GeneratorContextManager 而不是真实 span 的问题。
    """
    __slots__ = ("_cm", "_handle", "_closed", "_exc_info")

    def __init__(self, cm):
        self._cm = cm
        self._handle = None
        self._closed = False
        self._exc_info = ()
        try:
            raw = cm.__enter__()
            # 关键: 用 _wrap_compat 给 v3 真实对象注入 set_level/set_metadata/
            # set_usage/set_output/set_cost 等向后兼容方法,否则调用方 .set_level
            # 在 LangfuseGeneration 上会 AttributeError。
            self._handle = _wrap_compat(raw)
        except Exception as e:
            logger.debug(f"langfuse Proxy __enter__ 失败: {e}")
            self._handle = _NoOpHandle()

    def end(self, output=None, metadata=None, level=None, status_message=None):
        """显式结束: 透传 update + 触发 cm.__exit__"""
        if self._closed:
            return
        self._closed = True
        # 兼容 v3 update 签名
        if self._handle is not None and not isinstance(self._handle, _NoOpHandle):
            try:
                upd_kwargs = {}
                if output is not None:
                    upd_kwargs["output"] = output
                if metadata is not None:
                    upd_kwargs["metadata"] = metadata
                if level is not None:
                    upd_kwargs["level"] = level
                if status_message is not None:
                    upd_kwargs["status_message"] = status_message
                if upd_kwargs:
                    self._handle.update(**upd_kwargs)
            except Exception:
                pass
        try:
            self._cm.__exit__(*self._exc_info)
        except Exception as e:
            logger.debug(f"langfuse Proxy __exit__ 失败 (已吞): {e}")

    # 兼容 with 协议
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None:
            self._exc_info = (exc_type, exc_val, exc_tb)
        self.end()
        return False  # 不吞异常

    def __del__(self):
        # 兜底: 用户忘记 end 也不泄漏
        if not self._closed:
            try:
                self.end()
            except Exception:
                pass

    # 透传所有方法给 _handle(让 .set_metadata / .set_output / .set_usage / 等也工作)
    def __getattr__(self, name):
        # __slots__ 类没有 __dict__,直接用 object.__getattribute__ 取 slot
        if name in ("_cm", "_handle", "_closed", "_exc_info"):
            raise AttributeError(name)
        try:
            handle = object.__getattribute__(self, "_handle")
        except AttributeError:
            raise AttributeError(name)
        if handle is None:
            raise AttributeError(name)
        return getattr(handle, name)


# ---------------------------------------------------------------------------
class _NoOpHandle:
    """Langfuse 禁用或调用失败时的占位对象,所有方法都是 no-op。"""

    def update(self, **kwargs): pass
    def end(self, **kwargs): pass
    def set_metadata(self, **kwargs): pass
    def set_output(self, output): pass
    def set_usage(self, **kwargs): pass
    def set_cost(self, **kwargs): pass
    def set_level(self, level=None, status_message=None): pass
    def score(self, **kwargs): pass

    @property
    def id(self): return None
    @property
    def trace_id(self): return None


def _wrap_compat(obj):
    """
    为真实 v3 LangfuseSpan/Generation 对象添加向后兼容的便捷方法。

    v3 原生只有 .update(**kwargs) / .end(**kwargs);我们额外暴露:
    - set_metadata(**kw)              -> .update(metadata=kw)
    - set_output(output)              -> .update(output=output)
    - set_usage(prompt_tokens, completion_tokens, ...)
                                    -> .update(usage_details={input, output, total, ...})
    - set_level(level, status_message) -> .update(level=..., status_message=...)
    - end(output=None, metadata=None, level=None, status_message=None)
                                    -> .update(...)+ 由 with 块退出时自动 end
    """
    if obj is None or isinstance(obj, _NoOpHandle):
        return obj

    obj.set_metadata = lambda **kw: obj.update(metadata=kw)
    obj.set_output = lambda output: obj.update(output=output)

    def _set_usage(
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        reasoning_tokens: int = 0,
        cache_read_input_tokens: int = 0,
        cost_usd: float = None,
        cost_details: Dict[str, float] = None,
    ):
        # OpenAI-style flat structure:Langfuse 支持 nested details 自动 flatten
        ud = {
            "input": int(prompt_tokens or 0),
            "output": int(completion_tokens or 0),
        }
        if reasoning_tokens:
            ud["output_details"] = {"reasoning_tokens": int(reasoning_tokens)}
        if cache_read_input_tokens:
            ud["input_details"] = {"cache_read_tokens": int(cache_read_input_tokens)}
        ud["total"] = ud["input"] + ud["output"]
        try:
            obj.update(usage_details=ud)
        except TypeError:
            pass

        if cost_details is not None:
            try:
                obj.update(cost_details=cost_details)
            except TypeError:
                pass
        elif cost_usd is not None:
            try:
                obj.update(cost_details={"total": float(cost_usd)})
            except TypeError:
                pass

    obj.set_usage = _set_usage

    def _set_level(level=None, status_message=None):
        kw = {}
        if level is not None:
            kw["level"] = level
        if status_message is not None:
            kw["status_message"] = str(status_message)[:500]
        if kw:
            try:
                obj.update(**kw)
            except Exception:
                pass

    obj.set_level = _set_level

    def _end(output=None, metadata=None, level=None, status_message=None):
        kw = {}
        if output is not None:
            kw["output"] = output
        if metadata is not None:
            kw["metadata"] = metadata
        if level is not None:
            kw["level"] = level
        if status_message is not None:
            kw["status_message"] = str(status_message)[:500]
        if kw:
            try:
                obj.update(**kw)
            except Exception:
                pass
        # v3 默认 end_on_exit=True,由 with 块退出时自动 end

    obj.end = _end
    return obj


@contextmanager
def langfuse_trace(
    name: str,
    input=None,
    output=None,
    session_id: Optional[str] = None,
    user_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    tags: Optional[List[str]] = None,
    as_type: str = "agent",  # 默认 agent 触发 Agent Graphs 视图
    level: str = "DEFAULT",
    trace_seed: Optional[str] = None,
    turn_idx: Optional[int] = None,
):
    """
    顶级 trace 上下文管理器（适用于 async generator）。

    v3 实现: 用 start_as_current_observation(as_type=...) 隐式创建 trace,
    然后用 update_current_trace() 设置 session_id / user_id / tags。
    with 块退出时 root observation 自动 end。

    关键:
    - P0-2: __exit__ 接收 exc_info,异常时把 level=ERROR + status_message 写入 observation,
      否则 Langfuse UI 上整条 trace 看不到错误状态。
    - __exit__ 自身永不抛异常(避免与 SSE cancel / CancelledError 冲突)
    - trace_seed 用于 deterministic trace_id(可从 session_id 推)
    - turn_idx: 同 session 下的回合序号,**同 session 不同 turn 必须用不同 seed**,
      避免并发请求(用户同时发两条消息)的 trace 合并到同一 trace_id。
      推荐用法: seed = f"{session_id}:{turn_idx}"
    """
    if not _ENABLED or _client is None:
        yield _NoOpHandle()
        return

    span_cm = None
    entered = False
    exc_info: tuple = ()
    try:
        kwargs = dict(
            name=name,
            as_type=as_type,
            metadata=metadata or {},
            level=level,
        )
        # input/output: 让顶层 trace 在 Langfuse UI 上显示用户问题和最终回答
        if input is not None:
            kwargs["input"] = input
        if output is not None:
            kwargs["output"] = output
        # deterministic trace_id(让同一 session 的多次请求能稳定关联)
        # 优先用 trace_seed,其次 turn_idx + session_id,最后回落到 session_id
        if trace_seed:
            seed = str(trace_seed)[:200]
        elif turn_idx is not None and session_id is not None:
            seed = f"{session_id}:{turn_idx}"[:200]
        else:
            seed = session_id
        if seed:
            try:
                det_id = _client.create_trace_id(seed=seed)
                kwargs["trace_context"] = {"trace_id": det_id}
            except Exception:
                pass

        span_cm = _client.start_as_current_observation(**kwargs)
        root_span = span_cm.__enter__()
        entered = True
        try:
            trace_kwargs = {}
            if session_id is not None:
                trace_kwargs["session_id"] = str(session_id)[:200]
            if user_id is not None:
                trace_kwargs["user_id"] = str(user_id)[:200]
            if tags is not None:
                trace_kwargs["tags"] = tags
            if trace_kwargs:
                _client.update_current_trace(**trace_kwargs)
        except Exception as e:
            logger.debug(f"update_current_trace 失败: {e}")
        try:
            yield _wrap_compat(root_span)
        except BaseException as _yield_exc:
            # P0-2: 捕获 with 块抛出的异常,把 exc_info 透传给 span.__exit__,
            # 这样 Langfuse SDK 会把 trace 标记为 ERROR 并写入 status_message
            exc_info = (type(_yield_exc), _yield_exc, _yield_exc.__traceback__)
            try:
                _set_observation_error(root_span, _yield_exc)
            except Exception:
                pass
            raise
        finally:
            if entered and span_cm is not None:
                try:
                    # P0-2: 把 exc_info 透传给 SDK 的 __exit__,让 Langfuse 标 ERROR
                    span_cm.__exit__(*exc_info)
                except Exception as e:
                    logger.debug(f"langfuse_trace __exit__ 失败 (已吞): {e}")
    except Exception as e:
        logger.debug(f"langfuse_trace 异常: {e}")
        yield _NoOpHandle()


def _set_observation_error(obs, exc: BaseException) -> None:
    """把异常写到 Langfuse observation 上(优先兼容 .update,fallback 到 .end)。"""
    if obs is None:
        return
    err_text = f"{type(exc).__name__}: {exc}"[:500]
    try:
        # v3 LangfuseSpan/Generation 的 .update() 支持 level + status_message
        if hasattr(obs, "update"):
            try:
                obs.update(level="ERROR", status_message=err_text)
                return
            except TypeError:
                # 兼容旧签名(只接受 metadata 等)
                pass
        if hasattr(obs, "set_level"):
            obs.set_level(level="ERROR", status_message=err_text)
    except Exception:
        pass


def langfuse_span(
    name: str,
    input=None,
    metadata: Optional[Dict[str, Any]] = None,
    as_type: str = "span",  # 可选 span/chain/retriever/tool/evaluator/guardrail/event
    level: str = "DEFAULT",
    status_message: Optional[str] = None,
    _parent_unused=None,
):
    """子 span,直接返回 _LangfuseSpanProxy:
    - 老用法 `s = langfuse_span(...); s.end()` 正常
    - 新用法 `with langfuse_span(...) as s:` 正常
    - P0-2: 异常时把 level=ERROR + status_message 写入 observation
    """
    if not _ENABLED or _client is None:
        # no-op 模式: 直接返 NoOpHandle(已支持 .end() / __enter__ 等)
        return _NoOpHandle()

    span_cm = None
    try:
        span_cm = _client.start_as_current_observation(
            name=name,
            as_type=as_type,
            input=input,
            metadata=metadata or {},
            level=level,
            status_message=str(status_message)[:500] if status_message else None,
        )
        # 真正的 Proxy 包装: __init__ 自动 __enter__, .end() 自动 __exit__
        return _LangfuseSpanProxy(span_cm)
    except Exception as e:
        logger.debug(f"langfuse_span 异常: {e}")
        return _NoOpHandle()


def langfuse_generation(
    name: str,
    model: str,
    input=None,
    metadata: Optional[Dict[str, Any]] = None,
    as_type: str = "generation",
    level: str = "DEFAULT",
    status_message: Optional[str] = None,
    _parent_unused=None,
):
    """LLM generation,直接返回 _LangfuseSpanProxy:
    - 老用法 `g = langfuse_generation(...); g.end()` 正常
    - 新用法 `with langfuse_generation(...) as g:` 正常
    - input 推荐传完整 messages 列表(便于 Langfuse UI 直接看 prompt 内容)
    """
    if not _ENABLED or _client is None:
        return _NoOpHandle()

    try:
        gen_cm = _client.start_as_current_observation(
            name=name,
            as_type=as_type,
            model=model,
            input=input,
            metadata=metadata or {},
            level=level,
            status_message=str(status_message)[:500] if status_message else None,
        )
        return _LangfuseSpanProxy(gen_cm)
    except Exception as e:
        logger.debug(f"langfuse_generation 异常: {e}")
        return _NoOpHandle()


# ---------------------------------------------------------------------------
# update_current_trace: 用于在 root span 创建后追加更新
# ---------------------------------------------------------------------------
def update_current_trace(
    session_id: Optional[str] = None,
    user_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    tags: Optional[List[str]] = None,
    **kwargs,
) -> None:
    """更新当前 trace 的属性。在 langfuse_trace 内部或之后调用。"""
    if not _ENABLED or _client is None:
        return
    try:
        update_kwargs = {}
        if session_id is not None:
            update_kwargs["session_id"] = str(session_id)[:200]
        if user_id is not None:
            update_kwargs["user_id"] = str(user_id)[:200]
        if metadata is not None:
            update_kwargs["metadata"] = metadata
        if tags is not None:
            update_kwargs["tags"] = tags
        update_kwargs.update(kwargs)
        if update_kwargs:
            _client.update_current_trace(**update_kwargs)
    except Exception as e:
        logger.debug(f"update_current_trace 失败: {e}")


def get_current_trace_id() -> Optional[str]:
    """返回当前 active trace 的 trace_id（无时返回 None）。"""
    if not _ENABLED or _client is None:
        return None
    try:
        getter = getattr(_client, "get_current_trace_id", None)
        if getter:
            return getter()
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# LLM call 辅助 —— 上报 cost_details(USD) + usage_details(带 reasoning/cache)
# ---------------------------------------------------------------------------
def record_llm_call(
    model: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    first_token_s: float = 0.0,
    total_s: float = 0.0,
    status: str = "success",
    reasoning_tokens: int = 0,
    cache_read_input_tokens: int = 0,
) -> float:
    """
    计算并返回本次 LLM 调用花费(USD)。
    当 Langfuse 启用且当前有 active generation 时,会把 cost_details + usage_details 写入。
    """
    import inspect

    p_rate_yuan, c_rate_yuan = _unit_price(model)
    # 本地兜底算 cost(元),转 USD
    cost_yuan = (prompt_tokens / 1e6) * p_rate_yuan + (completion_tokens / 1e6) * c_rate_yuan
    rate = float(getattr(settings, "USD_CNY_RATE", 7.2) or 7.2)
    cost_input_usd = round((prompt_tokens / 1e6) * p_rate_yuan / rate, 8)
    cost_output_usd = round((completion_tokens / 1e6) * c_rate_yuan / rate, 8)
    # 用分项加和保证 total = input + output,避免两次四舍五入累加误差
    cost_usd = round(cost_input_usd + cost_output_usd, 8)

    if _ENABLED:
        # cost_details: v3 schema 保持扁平(input/output/total),不再嵌套 output_details/input_details
        cost_details = {"input": cost_input_usd, "output": cost_output_usd, "total": cost_usd}

        usage_details = {
            "input": int(prompt_tokens or 0),
            "output": int(completion_tokens or 0),
            "total": int(prompt_tokens or 0) + int(completion_tokens or 0),
        }
        if reasoning_tokens:
            usage_details["output_details"] = {"reasoning_tokens": int(reasoning_tokens)}
        if cache_read_input_tokens:
            usage_details["input_details"] = {"cache_read_tokens": int(cache_read_input_tokens)}

        metadata = {
            "llm.model": model,
            "llm.first_token_ms": int(first_token_s * 1000),
            "llm.duration_ms": int(total_s * 1000),
            "llm.cost_usd": cost_usd,
            "llm.status": status,
        }
        # reasoning_tokens / cache_read_input_tokens 单独写到 metadata(Langfuse UI 可读)
        if reasoning_tokens:
            metadata["llm.reasoning_tokens"] = int(reasoning_tokens)
        if cache_read_input_tokens:
            metadata["llm.cache_read_tokens"] = int(cache_read_input_tokens)

        # 用 inspect.signature 过滤 fn 支持的 kwargs,避免 TypeError
        candidate_kwargs = {
            "metadata": metadata,
            "usage_details": usage_details,
            "cost_details": cost_details,
        }
        for fn_name in ("update_current_generation", "update_current_observation"):
            fn = getattr(_client, fn_name, None)
            if fn is None:
                continue
            try:
                sig = inspect.signature(fn)
                supported = set(sig.parameters.keys())
                filtered = {k: v for k, v in candidate_kwargs.items() if k in supported}
                fn(**filtered)
                break
            except Exception as e:
                logger.warning(f"record_llm_call via {fn_name} 失败: {e}", exc_info=True)

    return cost_usd


# ---------------------------------------------------------------------------
# Score —— 用户反馈 / 质量评分上报
# ---------------------------------------------------------------------------
_ALLOWED_DATA_TYPES = {"NUMERIC", "CATEGORICAL", "BOOLEAN"}


def score_current_trace(
    name: str,
    value: float,
    data_type: str = "NUMERIC",
    comment: Optional[str] = None,
    session_id: Optional[str] = None,
    trace_id: Optional[str] = None,
) -> None:
    """
    给当前 trace(或指定 session/trace)打 score。
    data_type: NUMERIC / CATEGORICAL / BOOLEAN
    """
    if not _ENABLED or _client is None:
        return
    # 1) data_type 白名单
    data_type = (data_type or "NUMERIC").upper()
    if data_type not in _ALLOWED_DATA_TYPES:
        raise ValueError(
            f"data_type 必须为 {_ALLOWED_DATA_TYPES} 之一,收到: {data_type}"
        )

    try:
        kwargs = dict(name=name, value=value, data_type=data_type)
        if comment is not None:
            # v3 实际限制 1000 字符
            kwargs["comment"] = str(comment)[:1000]
        if trace_id:
            kwargs["trace_id"] = trace_id
        elif session_id:
            kwargs["session_id"] = str(session_id)[:200]
        else:
            # 退到当前 active context(SDK 内置 score_current_trace 不支持 trace_id 参数)
            sc = getattr(_client, "score_current_trace", None)
            if sc:
                try:
                    sc(name=name, value=value, data_type=data_type, comment=kwargs.get("comment"))
                    return
                except TypeError:
                    pass

        # 2) 无 trace_id/session_id 时尝试取 current trace_id
        if "trace_id" not in kwargs and "session_id" not in kwargs:
            current_tid = None
            getter = getattr(_client, "get_current_trace_id", None)
            if getter:
                try:
                    current_tid = getter()
                except Exception:
                    current_tid = None
            if current_tid:
                kwargs["trace_id"] = current_tid
            else:
                logger.warning("score 上报失败: 无 trace_id 关联")
                return

        # 3) create_score / score 双 fallback(SDK 兼容性)
        for fn_name in ("create_score", "score"):
            fn = getattr(_client, fn_name, None)
            if fn is None:
                continue
            try:
                fn(**kwargs)
                return
            except TypeError:
                # 当前 SDK 不支持这个方法签名,试下一个
                continue
        logger.error("score 上报失败: SDK 缺 create_score/score API")
    except Exception as e:
        logger.warning(f"score_current_trace 失败: {e}", exc_info=True)
