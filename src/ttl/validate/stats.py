"""驗證統計：命中率顯著性、區間涵蓋率、機率預測分數。

全部只用標準函式庫，結果可用手算或 Excel BINOM.DIST 交叉驗證。
"""
from __future__ import annotations

from math import exp, lgamma, log
from typing import Iterable, Sequence


def binom_sf(k: int, n: int, p: float = 0.5) -> float:
    """P(X >= k)，X ~ Binomial(n, p)。單尾 p 值。"""
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    if p <= 0.0:
        return 0.0
    if p >= 1.0:
        return 1.0
    lp, lq = log(p), log(1 - p)
    terms = [lgamma(n + 1) - lgamma(i + 1) - lgamma(n - i + 1) + i * lp + (n - i) * lq
             for i in range(k, n + 1)]
    m = max(terms)
    return min(1.0, exp(m) * sum(exp(t - m) for t in terms))


def required_hits(n: int, p0: float = 0.5, alpha: float = 0.05) -> int:
    """樣本數 n 下，要讓單尾 p 值 < alpha 至少需要命中幾次。"""
    for k in range(n + 1):
        if binom_sf(k, n, p0) < alpha:
            return k
    return n + 1


def hit_rate_test(hits: int, n: int, baseline: float, alpha: float = 0.05) -> dict:
    """命中率是否顯著高於基準命中率。"""
    rate = hits / n if n else float("nan")
    p_value = binom_sf(hits, n, baseline) if n else float("nan")
    return {
        "n": n,
        "hits": hits,
        "hit_rate": rate,
        "baseline": baseline,
        "p_value": p_value,
        "required_hits": required_hits(n, baseline, alpha) if n else None,
        "pass": bool(n) and rate > baseline and p_value < alpha,
    }


def interval_coverage(lows: Sequence[float], highs: Sequence[float],
                      pred_low: Sequence[float], pred_high: Sequence[float]) -> dict:
    """實際高低點都落在預測區間內的比例，以及區間平均寬度。"""
    n = len(lows)
    inside = sum(1 for lo, hi, pl, ph in zip(lows, highs, pred_low, pred_high)
                 if lo >= pl and hi <= ph)
    width = sum(ph - pl for pl, ph in zip(pred_low, pred_high)) / n if n else float("nan")
    return {"n": n, "coverage": inside / n if n else float("nan"), "avg_width": width}


def brier(probs: Iterable[float], outcomes: Iterable[int]) -> float:
    """機率預測分數：越小越好；0.25 等於永遠猜 50%。"""
    pairs = list(zip(probs, outcomes))
    return sum((p - o) ** 2 for p, o in pairs) / len(pairs) if pairs else float("nan")
