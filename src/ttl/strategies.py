"""交易判斷規則：收盤後產生「隔日掛單」，含進場、停損、目標價、最長持有天數。

設計原則（避免過度擬合）：
- 只用兩個有長期文獻支持的規則族：趨勢中回檔、區間突破。
- 參數採用業界常用的整數值，先固定，不在驗證段與保留段上最佳化。
- 停損依「市場結構＋波動度（ATR）」決定，目標價依固定報酬風險比 2:1。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import pandas as pd


@dataclass
class Order:
    strategy: str
    side: int            # 1 多、-1 空
    entry: float         # 觸價進場價（停損單：多單價格到達或以上成交）
    stop: float
    target: float
    max_hold: int        # 最長持有交易日
    trail: str | None    # 移動出場欄位（收盤跌破／突破即出場），None 表示不用
    signal_date: str
    reason: str

    def to_dict(self):
        return asdict(self)


def s1_pullback(row: pd.Series) -> Order | None:
    """S1 趨勢回檔：多頭中回測 20 日線後收回 → 隔日突破當日高點進場。"""
    atr = row["atr14"]
    if pd.isna(atr) or pd.isna(row["ma60"]):
        return None
    if row["trend"] == "多頭" and row["low"] <= row["ma20"] < row["close"]:
        entry = row["high"] + 1
        stop = row["low"] - 0.5 * atr
        return Order("S1趨勢回檔", 1, entry, stop, entry + 2 * (entry - stop), 10, None,
                     row["date"], "多頭回測20日線後收回")
    if row["trend"] == "空頭" and row["high"] >= row["ma20"] > row["close"]:
        entry = row["low"] - 1
        stop = row["high"] + 0.5 * atr
        return Order("S1趨勢回檔", -1, entry, stop, entry - 2 * (stop - entry), 10, None,
                     row["date"], "空頭反彈20日線後跌回")
    return None


def s2_breakout(row: pd.Series) -> Order | None:
    """S2 區間突破：突破 20 日高（低）點進場，2 ATR 停損、4 ATR 目標，收盤跌破 10 日低點移動出場。"""
    atr = row["atr14"]
    if pd.isna(atr) or pd.isna(row["hh20"]) or pd.isna(row["ma60"]):
        return None
    if row["trend"] != "空頭" and row["close"] > row["ma20"]:
        entry = row["hh20"] + 1
        return Order("S2區間突破", 1, entry, entry - 2 * atr, entry + 4 * atr, 30, "ll10",
                     row["date"], "非空頭，掛20日高點突破")
    if row["trend"] != "多頭" and row["close"] < row["ma20"]:
        entry = row["ll20"] - 1
        return Order("S2區間突破", -1, entry, entry + 2 * atr, entry - 4 * atr, 30, "hh10",
                     row["date"], "非多頭，掛20日低點跌破")
    return None


STRATEGIES = {"S1趨勢回檔": s1_pullback, "S2區間突破": s2_breakout}
