"""FinMind：台指期（TX）日線，1998 年至今，含日盤與夜盤。

文件：https://finmind.github.io/tutor/TaiwanMarket/Derivative/
欄位：date, futures_id, contract_date, open, max, min, close, spread,
      spread_per, volume, settlement_price, open_interest, trading_session
token 選填（環境變數 FINMIND_TOKEN）；有 token 額度較高。
"""
from __future__ import annotations

import os

import pandas as pd
import requests

API = "https://api.finmindtrade.com/api/v4/data"


def fetch_futures_daily(data_id: str, start: str, end: str, timeout: int = 60) -> pd.DataFrame:
    headers = {}
    token = os.environ.get("FINMIND_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    params = {"dataset": "TaiwanFuturesDaily", "data_id": data_id,
              "start_date": start, "end_date": end}
    r = requests.get(API, params=params, headers=headers, timeout=timeout)
    r.raise_for_status()
    body = r.json()
    if body.get("status") not in (200, None):
        raise RuntimeError(f"FinMind 回應異常：{body.get('status')} {body.get('msg')}")
    return pd.DataFrame(body.get("data", []))


def continuous_front(df: pd.DataFrame) -> pd.DataFrame:
    """逐日、逐盤別取成交量最大的單一月份合約，組成連續近月序列。

    排除價差合約（contract_date 含 "/"）與成交量為 0 的列。
    """
    if df.empty:
        return df
    d = df[~df["contract_date"].astype(str).str.contains("/")].copy()
    d = d[d["volume"] > 0]
    d = d.sort_values(["date", "trading_session", "volume"], ascending=[True, True, False])
    out = d.groupby(["date", "trading_session"], as_index=False).first()
    out = out.rename(columns={"max": "high", "min": "low"})
    return out[["date", "trading_session", "contract_date", "open", "high", "low",
                "close", "volume", "settlement_price", "open_interest"]].reset_index(drop=True)
