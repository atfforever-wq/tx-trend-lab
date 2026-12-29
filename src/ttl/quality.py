"""統一資料品質檢查。每個檢查回傳問題清單；最後由 verdict() 決定能不能產生操作訊號。

等級：
  block  影響 ON2-D 判斷 → 禁止產生有效操作訊號
  warn   只影響參考資訊，或無法核對第二來源 → 照常，但要標示
  info   說明
原則：檢查只決定「資料能不能用」，不修改任何策略門檻，也不用第二來源的數字代替原資料。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

from ttl import market_calendar as cal

# 單日變動超過這個幅度視為異常，需第二來源證實（台指期漲跌停 10%）
MAX_MOVE = {"台指期": 10.5, "費半": 20.0, "VIX": 100.0, "那斯達克": 13.0, "台積電ADR": 20.0, "美債10年": 20.0, "美元兌台幣": 5.0}
CRITICAL = {"台指期", "外資", "投信", "費半", "VIX"}      # ON2-D 用到的資料
SECOND_TOL = {"費半": 1.0, "VIX": 0.5}                    # 費半比漲跌幅（百分點）、VIX 比收盤值


def issue(src: str, code: str, level: str, msg: str, days: list[str] | None = None) -> dict:
    r = {"src": src, "code": code, "level": level, "msg": msg}
    return {**r, "days": days} if days else r


def _late_days(last: str, expected: str) -> list[str]:
    return cal.tw_days_between(last, expected) + [expected]


def _lv(src: str) -> str:
    return "block" if src in CRITICAL else "warn"


def drop_unfinished(df: pd.DataFrame, now: datetime) -> tuple[pd.DataFrame, str | None]:
    """去掉還沒收盤的美股當日列，避免把盤中價當收盤價。"""
    if df is None or df.empty:
        return df, None
    last = cal.last_closed_us(now)
    keep = df[df["date"] <= last]
    cut = df["date"].iloc[-1] if len(keep) < len(df) else None
    return keep.reset_index(drop=True), cut


def check_series(src: str, df: pd.DataFrame, expected: str, market: str, today: str | None = None) -> list[dict]:
    """日線序列檢查：空值、排序、重複、未來日期、過期、缺日、不合理價格、異常跳動。market：tw／us／fx。"""
    lv, out = _lv(src), []
    if df is None or not len(df):
        return [issue(src, "empty", lv, "沒有資料")]
    miss = [c for c in ("date", "close") if c not in df]
    if miss:
        return [issue(src, "schema", lv, f"缺少欄位 {miss}")]
    price = "raw_close" if "raw_close" in df else "close"
    d = df["date"].astype(str)
    if not d.is_monotonic_increasing:
        out.append(issue(src, "order", lv, "日期沒有依序排列"))
    if d.duplicated().any():
        out.append(issue(src, "duplicate", lv, f"日期重複：{'、'.join(sorted(set(d[d.duplicated()]))[-3:])}"))
    last = d.iloc[-1]
    if today and last > today:
        out.append(issue(src, "future", lv, f"出現未來日期 {last}"))
    if last < expected:
        out.append(issue(src, "stale", lv, f"資料過期：最新 {last}，應有 {expected}", _late_days(last, expected) if market == "tw" else None))
    tail = df.tail(11)
    if tail[price].tail(2).isna().any():
        out.append(issue(src, "nan", lv, "最近兩天的收盤價有空值"))
    elif tail[price].isna().any():
        out.append(issue(src, "nan", "warn", "最近 10 天的收盤價有空值"))
    if (tail[price].dropna() <= 0).any():
        out.append(issue(src, "price", lv, "出現 0 或負的價格"))
    if market in ("tw", "us"):
        between = cal.tw_days_between if market == "tw" else cal.us_days_between
        td = [x for x in tail["date"].astype(str) if market == "us" or cal.covered(x)]
        for a, b in zip(td, td[1:]):
            gap = between(a, b) if a < b else []
            if gap:
                at_end = b == last
                out.append(issue(src, "gap", lv if at_end else "warn",
                                 f"缺少 {'、'.join(gap)} 的資料" + ("，最近一日漲跌幅會跨兩天" if at_end else ""), gap if market == "tw" else None))
    if {"high", "low"} <= set(df.columns) and src == "台指期":
        bad = tail[(tail["high"] < tail["low"]) | (tail["close"] > tail["high"]) | (tail["close"] < tail["low"])]
        if len(bad):
            out.append(issue(src, "ohlc", lv, f"高低收互相矛盾：{bad['date'].iloc[-1]}"))
    if len(df) >= 2 and not df["close"].iloc[-2:].isna().any():
        base = float(df[price].iloc[-2])
        mv = 100 * (float(df["close"].iloc[-1]) - float(df["close"].iloc[-2])) / base if base else float("inf")
        if abs(mv) > MAX_MOVE.get(src, 25):
            out.append(issue(src, "jump", lv, f"單日變動 {mv:+.1f}% 超出合理範圍"))
        if src == "台指期" and "open" in df:
            g = 100 * (float(df["open"].iloc[-1]) - float(df["close"].iloc[-2])) / base if base else float("inf")
            if abs(g) > MAX_MOVE[src]:
                out.append(issue(src, "jump", lv, f"開盤跳空 {g:+.1f}% 超出漲跌停"))
    return out


def check_change(src: str, reported, df: pd.DataFrame) -> list[dict]:
    """用原始收盤價重算一日漲跌幅，核對實際送進規則的數字。"""
    if reported is None or reported != reported:
        return [issue(src, "change", _lv(src), "沒有可用的一日漲跌幅")]
    real = 100 * (float(df["close"].iloc[-1]) / float(df["close"].iloc[-2]) - 1)
    if abs(real - reported) > 0.011:
        return [issue(src, "change", _lv(src), f"漲跌幅不符：使用 {reported}%，重算 {real:.2f}%")]
    return []


def check_chips(f: pd.DataFrame, expected: str) -> list[dict]:
    """法人期貨未平倉：5 日變化要用到連續 6 個交易日，少一天就會算錯。"""
    out = []
    if f is None or f.empty:
        return [issue(w, "empty", "block", "沒有法人期貨資料") for w in ("外資", "投信")]
    for who in ("外資", "投信", "自營商"):
        x = f[f["institutional_investors"] == who].sort_values("date")
        lv = _lv(who)
        if x.empty:
            out.append(issue(who, "empty", lv, "沒有資料")); continue
        if x["date"].duplicated().any():
            out.append(issue(who, "duplicate", lv, "同一天有重複資料"))
        last = str(x["date"].iloc[-1])
        if last < expected:
            out.append(issue(who, "stale", lv, f"資料過期：最新 {last}，應有 {expected}", _late_days(last, expected)))
        t = [str(v) for v in x["date"].drop_duplicates().tail(6)]
        if len(t) < 6:
            out.append(issue(who, "gap", lv, "不足 6 個交易日，無法計算 5 日變化"))
        gap = [g for a, b in zip(t, t[1:]) if cal.covered(a) for g in cal.tw_days_between(a, b)]
        if gap:
            out.append(issue(who, "gap", lv, f"缺少 {'、'.join(gap)}，5 日變化會算錯", gap))
        cols = ["long_open_interest_balance_volume", "short_open_interest_balance_volume"]
        if x[cols].tail(6).isna().any().any():
            out.append(issue(who, "nan", lv, "未平倉口數有空值"))
    return out


def second_result(src: str, primary, second, when: str | None, by: str) -> tuple[list[dict], dict]:
    """第二來源比對。second 為 None 表示這次無法核對（只警告，不阻擋）。"""
    if second is None or primary is None or primary != primary or second != second:
        return [issue(src, "second", "warn", f"第二來源（{by}）這次無法核對")], {"state": "未核對", "by": by}
    diff = abs(float(primary) - float(second))
    rec = {"state": "一致", "by": by, "primary": round(float(primary), 2), "second": round(float(second), 2), "date": when}
    if diff > SECOND_TOL.get(src, 1.0):
        rec["state"] = "不一致"
        return [issue(src, "second", _lv(src), f"兩個來源不一致：{primary:.2f}／{second:.2f}（{by}）")], rec
    return [], rec


def check_tx_ticks(tx: pd.DataFrame, folder: Path) -> tuple[list[dict], dict]:
    """台指期日線與期交所逐筆成交（1 分 K）互相核對收盤與開盤。"""
    last = tx.iloc[-1]
    by = "期交所逐筆成交"
    p = folder / f"Daily_{str(last['date']).replace('-', '_')}.csv"
    if not p.exists():
        return [issue("台指期", "second", "warn", f"第二來源（{by}）尚未下載 {last['date']}")], {"state": "未核對", "by": by}
    b = pd.read_csv(p, parse_dates=["minute"])
    b = b[b["expiry"].astype(str).str.strip() == str(last["contract_date"]).strip()]
    hm = b["minute"].dt.hour * 60 + b["minute"].dt.minute
    b = b[(hm >= 525) & (hm <= 825)]
    if b.empty:
        return [issue("台指期", "second", "warn", f"第二來源（{by}）沒有同一合約的日盤")], {"state": "未核對", "by": by}
    shift = float(last["close"] - last["raw_close"])
    c2, o1, o2 = float(b["close"].iloc[-1]), float(last["open"]) - shift, float(b["open"].iloc[0])
    rec = {"state": "一致", "by": by, "primary": float(last["raw_close"]), "second": c2, "date": str(last["date"])}
    out = []
    if abs(float(last["raw_close"]) - c2) > 1:
        rec["state"] = "不一致"
        out.append(issue("台指期", "second", "block", f"收盤價不一致：{last['raw_close']:.0f}／{c2:.0f}（{by}）"))
    if abs(o1 - o2) > 1:
        out.append(issue("台指期", "second_open", "warn", f"開盤價不一致：{o1:.0f}／{o2:.0f}（{by}），會影響模擬出場價"))
    return out, rec


def verdict(issues: list[dict], now: datetime, latest: dict, second: dict, twse_days: list[str] | None = None) -> dict:
    """彙總。兩種情況會把 block 降為 warn：
    1. 證交所（獨立來源）也沒有那些日子的資料 → 很可能是臨時休市（颱風），不是缺漏。
    2. 價格異常跳動，但第二來源證實一致 → 是真的行情。"""
    exp = cal.expected_tw_date(now)
    res = []
    td = set(twse_days or [])
    for i in issues:
        i = dict(i)
        if td and i.get("days") and all(min(td) < d and d not in td for d in i["days"]):
            i.update(level="warn", msg=i["msg"] + "；證交所也沒有資料，可能是臨時休市")
        if i["code"] == "jump" and (second.get(i["src"]) or {}).get("state") == "一致":
            i.update(level="warn", msg=i["msg"] + "；第二來源證實")
        res.append(i)
    if not cal.covered(now.astimezone(cal.TPE).date().isoformat()):
        res.append(issue("交易日曆", "calendar", "warn", f"休市表只到 {cal.COVER[1]}，需要更新"))
    blocks = [i for i in res if i["level"] == "block"]
    warns = [i for i in res if i["level"] == "warn"]
    return {"ok": not blocks, "level": "異常" if blocks else ("注意" if warns else "正常"),
            "checked_at": now.isoformat(timespec="seconds"), "issues": res, "latest": latest, "second": second,
            "expected": {"台股": exp, "美股": cal.expected_us_date(now)}}


def reasons(q: dict | None, level: str = "block") -> list[str]:
    if not q:
        return ["資料品質檢查沒有執行"]
    return [f"{i['src']}：{i['msg']}" for i in q["issues"] if i["level"] == level]
