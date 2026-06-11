"""
P9: TemplateRenderer — TemplateSignature + ExtractedSlots → SQL + params。

关键点:
  - :name 占位符:替换为安全 SQL 值(数字直接拼,字符串走参数化)
  - {optional_block}:整块可选 — slot 填了才保留
  - 字符串值严禁拼字面值,统一走 :slot + 参数化
  - 数字(int)直接拼到 SQL 里(白名单)

安全规则:
  - 数字:int / float → 直接拼(已转 str + 校验)
  - 字符串:走 params,SQL 中保留 :slot
  - 枚举(sort_order / aggregation):白名单 + 直接拼
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from backend.core.logger import logger
from backend.text2sql.intent.slots import ExtractedSlots
from backend.text2sql.intent.templates import TemplateSignature


# 白名单:可拼字面值的字段(数字类)
_INT_FIELDS = {
    "product_id",
    "warehouse_id",
    "brand_id",
    "category_id",
    "user_id",
    "top_k",
    "threshold",
}

# 白名单:枚举类
_ENUM_FIELDS = {
    "sort_order": {"asc", "desc"},
    "aggregation": {"sum", "count", "avg", "min", "max"},
}

# 字符串字段:走 :slot 参数化
_STR_FIELDS = {
    "time_range_start",
    "time_range_end",
    "product_name",
    "warehouse_name",
    "brand_name",
    "category_name",
    "metric_code",
}

# 时间槽位的特殊处理 — 模板里常用 :time_start / :time_end 命名
_TIME_MAPPING = {
    "time_start": "time_range_start",
    "time_end": "time_range_end",
}


# 占位符:模板里的 :name
_PLACEHOLDER_RE = re.compile(r":([a-zA-Z_][a-zA-Z0-9_]*)")
# 可选块:{name ...} — 简化用
_OPTIONAL_BLOCK_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


class TemplateRenderer:
    """
    模板渲染器。

    一次性产出 (sql, params):
      - sql:可执行的 SQL(已替换 :name 或保留 :name 给上层)
      - params:参数化键值对(给 asyncpg text(sql, params) 用)
    """

    def __init__(self) -> None:
        pass

    def render(
        self, template: TemplateSignature, slots: ExtractedSlots
    ) -> Tuple[str, Dict[str, Any]]:
        """
        主入口。

        Returns:
            (sql, params) — params 是 asyncpg 风格的 dict

        Raises:
            ValueError:缺必需槽位
        """
        # 0. 校验 required_slots
        for r in template.required_slots:
            mapped = _TIME_MAPPING.get(r, r)
            if not slots.is_filled(mapped) and not slots.is_filled(r):
                raise ValueError(
                    f"模板 {template.intent_code} 缺必需槽位: {r}"
                )

        sql = template.template_sql
        params: Dict[str, Any] = {}

        # 1. 替换 {optional_block}(整块可选)
        sql = self._apply_optional_blocks(sql, slots)

        # 2. 应用 default_filters(填进 params — 模板里 :name 会自己找到)
        merged_params: Dict[str, Any] = dict(template.default_filters or {})

        # 3. 替换 :name 占位符
        sql, slot_params = self._apply_placeholders(sql, slots, merged_params)
        params.update(slot_params)
        params.update(merged_params)

        return sql, params

    # ==================================================================
    # 内部
    # ==================================================================

    @staticmethod
    def _apply_optional_blocks(sql: str, slots: ExtractedSlots) -> str:
        """
        处理 {warehouse_filter} 这种块:
          - 块名为 {xxx_filter} 时,映射到 slots.xxx_id(xxx 必须出现在 optional_slots)
          - 简化规则:块名 = warehouse_filter → 槽位 = warehouse_id
        """
        def _replace(m: re.Match) -> str:
            block_name = m.group(1)
            # 已知映射规则
            slot_name = None
            if block_name.endswith("_filter"):
                slot_name = block_name[: -len("_filter")]
                if slot_name.endswith("_id"):
                    # warehouse_id_filter → warehouse_id
                    pass
                else:
                    # warehouse_filter → warehouse_id
                    slot_name = slot_name + "_id"
            if slot_name and slots.is_filled(slot_name):
                return f"AND {slot_name.replace('_id', '')}.id = :{slot_name}"
            return ""

        return _OPTIONAL_BLOCK_RE.sub(_replace, sql)

    @staticmethod
    def _apply_placeholders(
        sql: str,
        slots: ExtractedSlots,
        default_params: Dict[str, Any],
    ) -> Tuple[str, Dict[str, Any]]:
        """
        替换 :name — 数字直接拼,字符串走 params。
        """
        params: Dict[str, Any] = {}

        def _sub(m: re.Match) -> str:
            name = m.group(1)

            # 1) default_params 优先
            if name in default_params:
                v = default_params[name]
                if isinstance(v, (int, float)):
                    return str(v)
                # 字符串 default — 也走 params
                params[name] = v
                return f":{name}"

            # 2) 时间槽位特殊处理
            actual = _TIME_MAPPING.get(name, name)

            # 3) 数字字段 — 直接拼
            if name in _INT_FIELDS or actual in _INT_FIELDS:
                v = getattr(slots, name, None) or getattr(slots, actual, None)
                if v is None:
                    # 缺 — 留 :name 让 P10 报错
                    return f":{name}"
                return str(int(v))

            # 4) 枚举 — 白名单 + 直接拼
            if name in _ENUM_FIELDS or actual in _ENUM_FIELDS:
                v = getattr(slots, name, None) or getattr(slots, actual, None)
                if v is None:
                    return f":{name}"
                if str(v).lower() not in _ENUM_FIELDS.get(name, _ENUM_FIELDS.get(actual, set())):
                    return f":{name}"
                return str(v).lower()

            # 5) 字符串 — 走 params
            v = getattr(slots, name, None) or getattr(slots, actual, None)
            if v is None:
                # 模板有占位符但 slots 没值 — 保留 :name(后续 P10 校验会拦截)
                return f":{name}"
            params[name] = v
            return f":{name}"

        new_sql = _PLACEHOLDER_RE.sub(_sub, sql)
        return new_sql, params


# 函数式 API
def render_template(
    template: TemplateSignature, slots: ExtractedSlots
) -> Tuple[str, Dict[str, Any]]:
    return TemplateRenderer().render(template, slots)
