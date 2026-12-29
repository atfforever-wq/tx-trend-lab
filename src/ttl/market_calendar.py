"""交易日曆與「現在應該有哪一天的資料」。只用標準函式庫，GitHub Actions 的判斷步驟可直接執行：

  python3 src/ttl/market_calendar.py today      印出 open 或 closed（台股今天是否開市）
"""
from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TPE = timezone(timedelta(hours=8))
NY = ZoneInfo("America/New_York")

# 平日休市日（證交所 116 年休市表，2026-12-25 查詢）。超出 COVER 範圍要更新。
TW_HOLIDAYS = {"2026-12-25", "2027-01-01", "2027-02-02", "2027-02-03", "2027-02-04", "2027-02-05", "2027-02-08", "2027-02-09",
               "2027-02-10", "2027-03-01", "2027-04-05", "2027-04-06", "2027-04-30", "2027-06-09", "2027-09-15", "2027-09-28",
               "2027-10-11", "2027-10-25", "2027-12-24", "2027-12-31"}
COVER = ("2026-12-01", "2027-12-31")
TW_READY = 17 * 60           # 台股盤後資料（日線、法人）合理到齊時間 17:00
US_READY_MIN = 90            # 美股收盤後 90 分鐘內應有日線


def covered(d: str) -> bool:
    return COVER[0] <= d <= COVER[1]


def is_tw_trading(d: str) -> bool:
    return date.fromisoformat(d).weekday() < 5 and d not in TW_HOLIDAYS


def _step(d: str, n: int, ok) -> str:
    x = date.fromisoformat(d) + timedelta(days=n)
    while not ok(x.isoformat()):
        x += timedelta(days=n)
    return x.isoformat()


def next_tw(d: str) -> str:
    return _step(d, 1, is_tw_trading)


def prev_tw(d: str) -> str:
    return _step(d, -1, is_tw_trading)


def tw_days_between(a: str, b: str) -> list[str]:
    """a 與 b 之間（不含兩端）的台股交易日。"""
    out, x = [], next_tw(a)
    while x < b:
        out.append(x)
        x = next_tw(x)
    return out


def expected_tw_date(now: datetime, ready_min: int = TW_READY) -> str:
    """此刻應該已經有的最新台股盤後資料日期。"""
    n = now.astimezone(TPE)
    d = n.date().isoformat()
    return d if is_tw_trading(d) and n.hour * 60 + n.minute >= ready_min else prev_tw(d)


# ---------- 美股（紐約證交所固定休市日；日光節約時間由 zoneinfo 處理） ----------

def _nth(y, m, wd, n):
    x = date(y, m, 1)
    return x + timedelta(days=(wd - x.weekday()) % 7 + 7 * (n - 1))


def _easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    q = (a + 11 * h + 22 * m) // 451
    mo, da = divmod(h + m - 7 * q + 114, 31)
    return date(y, mo, da + 1)


def us_holidays(y: int) -> set[str]:
    def obs(x):   # 週六提前到週五、週日延到週一
        return x - timedelta(days=1) if x.weekday() == 5 else x + timedelta(days=1) if x.weekday() == 6 else x
    ny = date(y, 1, 1)
    out = {_nth(y, 1, 0, 3), _nth(y, 2, 0, 3), _easter(y) - timedelta(days=2), _nth(y, 9, 0, 1), _nth(y, 11, 3, 4),
           obs(date(y, 6, 19)), obs(date(y, 7, 4)), obs(date(y, 12, 25))}
    last = date(y, 5, 31)
    out.add(last - timedelta(days=last.weekday()))
    if ny.weekday() != 5:      # 元旦在週六時，紐約證交所不提前休市
        out.add(obs(ny))
    return {x.isoformat() for x in out}


def is_us_trading(d: str) -> bool:
    x = date.fromisoformat(d)
    return x.weekday() < 5 and d not in us_holidays(x.year)


def prev_us(d: str) -> str:
    return _step(d, -1, is_us_trading)


def us_days_between(a: str, b: str) -> list[str]:
    out, x = [], _step(a, 1, is_us_trading)
    while x < b:
        out.append(x)
        x = _step(x, 1, is_us_trading)
    return out


def last_closed_us(now: datetime) -> str:
    """最近一個已收盤的美股交易日（不管資料到了沒）。"""
    n = now.astimezone(NY)
    d = n.date().isoformat()
    return d if is_us_trading(d) and n.hour >= 16 else prev_us(d)


def expected_us_date(now: datetime) -> str:
    """此刻應該已經有的最新美股日線日期（收盤後給 90 分鐘緩衝）。"""
    return last_closed_us(now - timedelta(minutes=US_READY_MIN))


def tw_session(now: datetime) -> str | None:
    """日盤／夜盤／None。已排除休市日；夜盤的凌晨時段看前一日是否開市。"""
    n = now.astimezone(TPE)
    hm, d = n.hour * 60 + n.minute, n.date().isoformat()
    if is_tw_trading(d) and 8 * 60 + 45 <= hm <= 13 * 60 + 45:
        return "日盤"
    if is_tw_trading(d) and hm >= 15 * 60:
        return "夜盤"
    if hm <= 5 * 60 and is_tw_trading((n.date() - timedelta(days=1)).isoformat()):
        return "夜盤"
    return None


if __name__ == "__main__":
    print("open" if is_tw_trading(datetime.now(TPE).date().isoformat()) else "closed")
