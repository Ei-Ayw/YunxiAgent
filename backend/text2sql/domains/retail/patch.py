"""
P13 retail 域 patch: 注入点,把 retail 域对象挂到 QueryContext。

设计:
  - is_retail_domain(domain): 单一可信域判定(review #8 反馈)
  - apply_retail_overrides(ctx): 把 retail 的 vocab/semantics/templates/presets
    引用挂到 ctx 实例上,供下游(IntentRouter / EntityExpander /
    PromptBuilder / ResponseRenderer)按需读取

Py3.9 兼容:全 Optional[X]
"""
from __future__ import annotations

from typing import Any, Optional

from backend.text2sql.retrieval.context import QueryContext


# ============== 域判定 ==============

# 合法域白名单(后续加 retail 之外新域时改这里)
# review #8:把所有 domain == "retail" 硬编码都改走 is_retail_domain,_VALID_DOMAINS
# 真正生效(orchestrator / carry-over / template 路由均使用 is_retail_domain)。
_VALID_DOMAINS = {"general", "retail"}


def is_retail_domain(domain: Optional[str]) -> bool:
    """domain == "retail" 才走 retail 注入。None / "general" / 其它 → False。"""
    if not domain:
        return False
    if str(domain).lower() not in _VALID_DOMAINS:
        return False
    return str(domain).lower() == "retail"


# ============== 域对象注入 ==============

def _lazy_import_retail_objects() -> Dict[str, Any]:
    """惰性 import retail 子包对象 — 避免循环依赖 + 启动慢。"""
    from backend.text2sql.domains.retail import (
        config as retail_config_mod,
    )
    from backend.text2sql.domains.retail import (
        vocab as retail_vocab_mod,
    )
    from backend.text2sql.domains.retail import (
        semantics as retail_semantics_mod,
    )
    from backend.text2sql.domains.retail import (
        templates as retail_templates_mod,
    )
    from backend.text2sql.domains.retail import (
        presets as retail_presets_mod,
    )
    return {
        "retail_config": retail_config_mod.retail_config,
        "retail_vocab": retail_vocab_mod,
        "retail_semantics": retail_semantics_mod,
        "retail_templates": retail_templates_mod,
        "retail_presets": retail_presets_mod,
    }


def apply_retail_overrides(ctx: QueryContext) -> QueryContext:
    """
    把 retail 域对象挂到 ctx 上(in-place 改 ctx 实例,然后返回)。
    挂的属性:
      - retail_config : RetailConfig 单例
      - retail_vocab  : vocab 模块(含 lookup_brand / match_model 等)
      - retail_semantics: semantics 模块(含 resolve_time_range / MetricDef 等)
      - retail_templates: templates 模块(含 retail_templates / match_template 等)
      - retail_presets: presets 模块(含 routing_text / format_top_k_answer 等)
    注入失败 → 静默降级(只打 log),不阻断主流程。
    """
    try:
        objs = _lazy_import_retail_objects()
    except Exception:
        # import 失败不致命 — ctx 仍可被下游用,只是缺 retail 增强
        return ctx

    # QueryContext 是 pydantic BaseModel,默认不允许任意 attr;用 object.__setattr__ 绕过
    for key, val in objs.items():
        try:
            object.__setattr__(ctx, key, val)
        except Exception:
            # 兜底:不致命
            pass
    return ctx
