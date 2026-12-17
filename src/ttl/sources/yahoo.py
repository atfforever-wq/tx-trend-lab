"""Yahoo Finance：加權指數 ^TWII、費城半導體 ^SOX 日線（透過 yfinance 套件）。"""
from __future__ import annotations

import pandas as pd


def fetch_daily(symbol: str, period: str = "10y") -> pd.DataFrame:
    import yfinance as yf  # 延後載入，測試環境不需要

    df = yf.Ticker(symbol).history(period=period, interval="1d", auto_adjust=False)
    if df.empty:
        return df
    df = df.reset_index()
    out = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].copy()
    out.insert(0, "date", pd.to_datetime(df["Date"]).dt.strftime("%Y-%m-%d"))
    return out.reset_index(drop=True)
