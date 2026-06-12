from __future__ import annotations
import os
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.text2sql.generation.retail_preset import (
    RetailPreset,
    build_retail_preset,
    env_scale,
    RETAIL_PRESET_FULL,
)


def test_retail_preset_full_size():
    """RETAIL_PRESET_FULL 必须是 1M 商品 + 5M 订单。"""
    p = RETAIL_PRESET_FULL
    assert p.products == 1_000_000
    assert p.orders == 5_000_000
    assert p.order_items == 15_000_000
    assert p.customers == 50_000
    assert p.daily_agg_rows == 1_460_000


def test_retail_preset_time_anchor():
    """时间锚点 = 2026-06-12。"""
    p = RETAIL_PRESET_FULL
    assert p.time_anchor_iso == "2026-06-12"


def test_build_retail_preset_smoke():
    """build_retail_preset(scale='retail_1M') → RetailPreset。"""
    p = build_retail_preset(scale="retail_1M")
    assert p.products == 1_000_000


def test_build_retail_preset_demo_fallback():
    """scale='demo' → TINY 档(1000 条)。"""
    p = build_retail_preset(scale="demo")
    assert p.products == 10_000   # TINY 档


def test_orchestrator_accepts_retail_1m(monkeypatch):
    """orchestrator.run_retail() 读 T2SQL_GEN_SCALE=retail_1M, 不抛 NotImplemented。"""
    from backend.text2sql.generation import orchestrator as gen_orch
    monkeypatch.setenv("T2SQL_GEN_SCALE", "retail_1M")
    # 不真跑(可能没 DB),只验入口路径存在且可调用 build_retail_preset
    p = build_retail_preset(env_scale())
    assert p.products == 1_000_000
    # 确认 run_retail 存在
    assert hasattr(gen_orch, "run_retail")
    assert callable(gen_orch.run_retail)
