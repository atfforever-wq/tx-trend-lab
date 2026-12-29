"""第二來源：只用來核對，不取代主要資料。任何失敗都回傳 None（標示「未核對」）。

- VIX：Cboe 官方歷史檔（主要來源是 Yahoo）
- 費半：FinMind USStockPrice ^SOX；沒有時改用追蹤同一指數的 ETF（SOXQ，仍由 Yahoo 提供，屬較弱的核對）
"""
from __future__ import annotations

import io
from datetime import date, timedelta

import pandas as pd
import requests

from ttl import market_calendar as cal

CBOE = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"


def vix_close(day: str) -> float | None:
    try:
        r = requests.get(CBOE, timeout=40, headers={"User-Agent": "Mozilla/5.0 (tx-trend-lab research)"})
        r.raise_for_status()
        d = pd.read_csv(io.StringIO(r.text))
        d.columns = [c.strip().upper() for c in d.columns]
        d["DATE"] = pd.to_datetime(d["DATE"], format="%m/%d/%Y").dt.strftime("%Y-%m-%d")
        x = d.loc[d["DATE"] == day, "CLOSE"]
        return float(x.iloc[-1]) if len(x) else None
    except Exception as e:  # noqa: BLE001
        print("Cboe VIX 核對失敗", type(e).__name__, e)
        return None


def _chg(df: pd.DataFrame, day: str) -> float | None:
    df = df[df["date"] <= day].dropna(subset=["close"])
    if len(df) < 2 or df["date"].iloc[-1] != day or cal.us_days_between(df["date"].iloc[-2], day):
        return None
    return 100 * (float(df["close"].iloc[-1]) / float(df["close"].iloc[-2]) - 1)


def sox_change(day: str) -> tuple[float | None, str]:
    try:
        from fetch_chips import get
        a = (date.fromisoformat(day) - timedelta(days=12)).isoformat()
        f = get("USStockPrice", "^SOX", a, day)
        if len(f):
            v = _chg(f.rename(columns={"Close": "close"}).sort_values("date"), day)
            if v is not None:
                return v, "FinMind"
    except Exception as e:  # noqa: BLE001
        print("FinMind 費半核對失敗", type(e).__name__, e)
    try:
        from ttl.sources import yahoo
        return _chg(yahoo.fetch_daily("SOXQ", "1mo"), day), "SOXQ ETF"
    except Exception as e:  # noqa: BLE001
        print("SOXQ 核對失敗", type(e).__name__, e)
        return None, "SOXQ ETF"
