"""
P7: 可复现随机源工厂

设计原则:
  - 不维护全局 rng 状态(避免污染)
  - 每个生成器接收自己的 Generator
  - 可复现:相同 SEED + 相同序列调用 → 相同结果

辅助:
  - weighted_choice(rng, choices):按权重抽一个 index
  - weighted_choice_batch(rng, choices, n):按权重向量抽 n 个
  - zipf_sample(rng, n_items, a):Zipf 长尾分布
"""
from __future__ import annotations

from typing import List, Tuple, TypeVar, Sequence, Any

import numpy as np

T = TypeVar("T")


def make_rng(seed: int, stream_id: int = 0) -> np.random.Generator:
    """
    创建一个独立的 numpy Generator(不与全局状态绑定)。
    stream_id 用于在同一个 seed 下隔离多个生成器,确保 product / customer / order
    各自从独立子流取数(避免互相干扰导致分布偏移)。
    """
    # 用 seed + stream_id 派生,Stream 0~N 各取各的
    derived_seed = (int(seed) * 1_000_003 + int(stream_id)) & 0x7FFFFFFF
    return np.random.default_rng(derived_seed)


def weighted_choice(
    rng: np.random.Generator,
    choices: Sequence[T],
    weights: Sequence[float],
) -> T:
    """按权重抽一个元素"""
    arr = np.asarray(weights, dtype=np.float64)
    total = arr.sum()
    if total <= 0:
        # 全部 0 权重,均匀
        return choices[int(rng.integers(0, len(choices)))]
    probs = arr / total
    idx = int(rng.choice(len(choices), p=probs))
    return choices[idx]


def weighted_choice_batch(
    rng: np.random.Generator,
    choices: Sequence[T],
    weights: Sequence[float],
    n: int,
) -> List[T]:
    """按权重抽 n 个(放回)"""
    arr = np.asarray(weights, dtype=np.float64)
    total = arr.sum()
    if total <= 0:
        idx_arr = rng.integers(0, len(choices), size=n)
    else:
        probs = arr / total
        idx_arr = rng.choice(len(choices), size=n, p=probs)
    return [choices[int(i)] for i in idx_arr]


def zipf_sample(
    rng: np.random.Generator,
    n_items: int,
    a: float = 1.10,
    n: int = 1,
) -> np.ndarray:
    """
    Zipf 长尾分布采样,1-indexed,返回 1..n_items。
    weights ∝ 1/k^a
    """
    if n_items <= 0:
        return np.zeros(max(n, 0), dtype=np.int64)
    k = np.arange(1, n_items + 1, dtype=np.float64)
    w = 1.0 / np.power(k, a)
    p = w / w.sum()
    return rng.choice(n_items, size=n, p=p) + 1   # 1-indexed


def zipf_weights(n_items: int, a: float = 1.10) -> np.ndarray:
    """返回 Zipf 权重数组(1..n_items → w_i ∝ 1/i^a)"""
    if n_items <= 0:
        return np.zeros(0, dtype=np.float64)
    k = np.arange(1, n_items + 1, dtype=np.float64)
    w = 1.0 / np.power(k, a)
    return w


def truncate(value: float, lo: float, hi: float) -> float:
    """截断到 [lo, hi]"""
    return max(lo, min(hi, value))


def chinese_digits_to_int(text: str) -> int:
    """中文数字 → 阿拉伯数字(只支持 0-9999 简单情况)"""
    mapping = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
               "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if not text:
        return 0
    try:
        return int(text)
    except ValueError:
        pass
    total = 0
    cur = 0
    for ch in text:
        if ch in mapping:
            cur = mapping[ch]
        elif ch == "十":
            total += max(cur, 1) * 10
            cur = 0
        elif ch == "百":
            total += max(cur, 1) * 100
            cur = 0
        elif ch == "千":
            total += max(cur, 1) * 1000
            cur = 0
    total += cur
    return total
