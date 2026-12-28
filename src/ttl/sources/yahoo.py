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


# ---------- 缺列檢查（2026-12-28：12/24 早上 ^SOX 少了 12/22 那一列，漲跌幅被算成兩天合計 −2.91%，正確為 +1.75%） ----------

def us_holidays(start, end) -> set[str]:
    """紐約證交所固定休市日（不含臨時休市；臨時休市會被當成缺列，結果是「缺資料」而不是錯的數字）。"""
    from pandas.tseries.holiday import (AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay, USMartinLutherKingJr,
                                        USMemorialDay, USPresidentsDay, USThanksgivingDay, nearest_workday, sunday_to_monday)

    class NYSE(AbstractHolidayCalendar):
        rules = [Holiday("NewYear", month=1, day=1, observance=sunday_to_monday), USMartinLutherKingJr, USPresidentsDay,
                 GoodFriday, USMemorialDay,
                 Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
                 Holiday("July4", month=7, day=4, observance=nearest_workday), USLaborDay, USThanksgivingDay,
                 Holiday("Christmas", month=12, day=25, observance=nearest_workday)]
    return set(NYSE().holidays(pd.Timestamp(start), pd.Timestamp(end)).strftime("%Y-%m-%d"))


def missing_sessions(d0: str, d1: str) -> list[str]:
    """d0 與 d1 之間（不含兩端）應有而沒有的美股交易日。"""
    days = pd.bdate_range(pd.Timestamp(d0) + pd.Timedelta(days=1), pd.Timestamp(d1) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    if not len(days):
        return []
    hol = us_holidays(d0, d1)
    return [x for x in days if x not in hol]


def last_step_ok(df: pd.DataFrame) -> bool:
    """最後兩列是相鄰的美股交易日，且兩個收盤價都有值，最後一日漲跌幅才可採用。"""
    if len(df) < 2 or df["close"].iloc[-2:].isna().any():
        return False
    return not missing_sessions(df["date"].iloc[-2], df["date"].iloc[-1])


def fetch_checked(symbol: str, period: str = "3mo") -> pd.DataFrame:
    """抓日線；最後一步有缺列就換期間重抓，仍缺則回傳原資料（由呼叫端以 last_step_ok 判斷）。"""
    df = first = fetch_daily(symbol, period)
    for p in ("6mo", "2y", "1mo"):
        if last_step_ok(df):
            return df
        df = fetch_daily(symbol, p)
    return df if last_step_ok(df) else first
