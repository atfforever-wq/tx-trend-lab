"""台指期日線資料：取得、換月價差調整（back-adjust）、快取。

連續近月：每日取成交量最大的單一月份合約。
換月日：新舊合約當日都有收盤價，價差 = 新收盤 − 舊收盤；
        換月日之前的歷史全部加上累計價差，消除換月跳空（技術指標與回測才正確）。
保留未調整收盤 raw_close 供對照實際報價。
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "tx_day.csv"


def pick_day_session(sessions: list[str]) -> str:
    for s in sessions:
        if "position" in s.lower() or "regular" in s.lower() or "day" in s.lower():
            return s
    raise ValueError(f"找不到日盤代碼，實際盤別值：{sessions}")


def build_adjusted(raw: pd.DataFrame, session: str | None = None) -> pd.DataFrame:
    """raw：FinMind TaiwanFuturesDaily 原始資料（含所有月份）。回傳日盤換月調整後連續序列。"""
    d = raw[~raw["contract_date"].astype(str).str.contains("/")].copy()
    d = d[d["volume"] > 0]
    sess = session or pick_day_session(sorted(d["trading_session"].dropna().unique()))
    d = d[d["trading_session"] == sess]
    d = d.rename(columns={"max": "high", "min": "low"})
    d["contract_date"] = d["contract_date"].astype(str).str.strip()

    front = (d.sort_values(["date", "volume"], ascending=[True, False])
               .groupby("date", as_index=False).first()
               .sort_values("date").reset_index(drop=True))

    # 換月價差
    closes = d.set_index(["date", "contract_date"])["close"]
    adj = [0.0] * len(front)
    gap_total = 0.0
    for i in range(len(front) - 1, 0, -1):
        adj[i] = gap_total
        prev_c, cur_c = front.loc[i - 1, "contract_date"], front.loc[i, "contract_date"]
        if prev_c != cur_c:
            day = front.loc[i, "date"]
            try:
                gap = float(closes.loc[(day, cur_c)]) - float(closes.loc[(day, prev_c)])
            except KeyError:  # 換月日舊合約已無成交：改用前一日新舊合約價差
                pday = front.loc[i - 1, "date"]
                try:
                    gap = float(closes.loc[(pday, cur_c)]) - float(closes.loc[(pday, prev_c)])
                except KeyError:
                    gap = 0.0
            gap_total += gap
    adj[0] = gap_total
    front["adj"] = adj
    out = front[["date", "contract_date", "open", "high", "low", "close", "volume"]].copy()
    out["raw_close"] = out["close"]
    for c in ("open", "high", "low", "close"):
        out[c] = out[c] + front["adj"]
    out["roll"] = front["contract_date"].ne(front["contract_date"].shift()).astype(int)
    out.loc[0, "roll"] = 0
    return out.reset_index(drop=True)


def load(refresh: bool = True, start: str = "2005-01-01") -> pd.DataFrame:
    if refresh:
        from datetime import date

        from ttl.sources import finmind
        raw = finmind.fetch_futures_daily("TX", start, date.today().isoformat())
        if raw.empty:
            raise RuntimeError("FinMind 台指期日線回傳空資料，保留原有快取")
        df = build_adjusted(raw)
        if CACHE.exists():       # 殘缺的下載不可覆蓋完整快取
            old = pd.read_csv(CACHE, usecols=["date"])["date"]
            if len(df) < len(old) - 3 or str(df["date"].iloc[-1]) < str(old.iloc[-1]):
                raise RuntimeError(f"FinMind 台指期日線不完整（{len(df)} 列、最新 {df['date'].iloc[-1]}；快取 {len(old)} 列、最新 {old.iloc[-1]}），保留原有快取")
        CACHE.parent.mkdir(exist_ok=True)
        df.to_csv(CACHE, index=False)
        return df
    return pd.read_csv(CACHE, dtype={"contract_date": str})
