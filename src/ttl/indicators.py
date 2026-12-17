"""技術指標（只用當日以前資料，不偷看未來）。"""
from __future__ import annotations

import pandas as pd


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    prev_close = d["close"].shift()
    tr = pd.concat([d["high"] - d["low"],
                    (d["high"] - prev_close).abs(),
                    (d["low"] - prev_close).abs()], axis=1).max(axis=1)
    d["atr14"] = tr.rolling(14).mean()
    d["ma5"] = d["close"].rolling(5).mean()
    d["ma20"] = d["close"].rolling(20).mean()
    d["ma60"] = d["close"].rolling(60).mean()
    d["hh20"] = d["high"].rolling(20).max()   # 含當日；隔日突破用
    d["ll20"] = d["low"].rolling(20).min()
    d["hh10"] = d["high"].rolling(10).max()
    d["ll10"] = d["low"].rolling(10).min()
    d["range20"] = (d["high"] - d["low"]).rolling(20).mean()
    # 趨勢狀態：多頭／空頭／盤整
    up = (d["close"] > d["ma60"]) & (d["ma20"] > d["ma60"]) & (d["ma20"] > d["ma20"].shift(5))
    dn = (d["close"] < d["ma60"]) & (d["ma20"] < d["ma60"]) & (d["ma20"] < d["ma20"].shift(5))
    d["trend"] = "盤整"
    d.loc[up, "trend"] = "多頭"
    d.loc[dn, "trend"] = "空頭"
    return d
