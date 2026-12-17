"""方向與區間判斷（J1 隔日方向、J2 隔日高低區間、J4 5 日方向）的歷史重播與計分。"""
from __future__ import annotations

import pandas as pd

from ttl.validate import stats


def direction_call(row) -> int:
    """v1 方向規則：收盤與 5 日線同在 20 日線之上 → 漲(1)；同在之下 → 跌(-1)；其餘不判斷(0)。"""
    if pd.isna(row["ma20"]):
        return 0
    if row["close"] > row["ma20"] and row["ma5"] > row["ma20"]:
        return 1
    if row["close"] < row["ma20"] and row["ma5"] < row["ma20"]:
        return -1
    return 0


def add_forecasts(d: pd.DataFrame) -> pd.DataFrame:
    d = d.copy()
    d["call"] = d.apply(direction_call, axis=1)
    d["ret1"] = d["close"].shift(-1) - d["close"]        # 隔日變動（事後）
    d["ret5"] = d["close"].shift(-5) - d["close"]        # 5 日後變動（事後）
    d["today_dir"] = (d["close"] - d["close"].shift()).apply(lambda x: 1 if x > 0 else (-1 if x < 0 else 0))
    d["next_high"] = d["high"].shift(-1)
    d["next_low"] = d["low"].shift(-1)
    return d


def score_direction(d: pd.DataFrame, horizon: str) -> dict:
    col = "ret1" if horizon == "1d" else "ret5"
    x = d[(d["call"] != 0) & d[col].notna() & (d[col] != 0)]
    if x.empty:
        return {"n": 0}
    actual = (x[col] > 0).astype(int) * 2 - 1
    hits = int((x["call"] == actual).sum())
    base_up = float((actual == 1).mean())                         # 永遠猜漲
    base_mom = float((x["today_dir"] == actual).mean())           # 跟今天同方向
    baseline = max(base_up, base_mom)
    r = stats.hit_rate_test(hits, len(x), baseline)
    r.update({"baseline_always_up": round(base_up, 3), "baseline_momentum": round(base_mom, 3),
              "coverage_of_days": round(len(x) / max(1, d[col].notna().sum()), 3),
              "hit_rate": round(r["hit_rate"], 3), "p_value": round(r["p_value"], 4)})
    return r


def calibrate_k(d: pd.DataFrame, width_col: str, target: float = 0.8) -> float:
    x = d.dropna(subset=[width_col, "next_high", "next_low"])
    lo, hi = 0.1, 6.0
    for _ in range(40):
        k = (lo + hi) / 2
        cov = ((x["next_low"] >= x["close"] - k * x[width_col]) &
               (x["next_high"] <= x["close"] + k * x[width_col])).mean()
        lo, hi = (k, hi) if cov < target else (lo, k)
    return round((lo + hi) / 2, 3)


def score_range(d: pd.DataFrame, width_col: str, k: float) -> dict:
    x = d.dropna(subset=[width_col, "next_high", "next_low"])
    return stats.interval_coverage(x["next_low"].tolist(), x["next_high"].tolist(),
                                   (x["close"] - k * x[width_col]).tolist(),
                                   (x["close"] + k * x[width_col]).tolist())
