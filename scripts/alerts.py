"""重大波動與轉折即時提醒（GitHub Actions 每 10 分鐘執行）。

  python scripts/alerts.py check     檢查盤中／夜間波動
  python scripts/alerts.py daily     收盤後檢查趨勢轉折（由 overnight.yml 計分時呼叫）
  python scripts/alerts.py probe     只測資料源，輸出 reports/alerts_probe.md

推播：環境變數 NTFY_TOPIC（GitHub Secret）存在時，送到 https://ntfy.sh/<topic>；否則只寫紀錄。
同一事件同一天只提醒一次（紀錄在 ledger/alerts.jsonl）。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import requests  # noqa: E402

TPE = timezone(timedelta(hours=8))
LOG = ROOT / "ledger" / "alerts.jsonl"
PAGE = "https://atfforever-wq.github.io/tx-trend-lab/trend.html"

# 門檻（第一版，依經驗設定；會依前瞻紀錄調整並記錄版本）
TX_LEVELS = (1.5, 3.0)        # 台指期相對昨收 ±%
FAST_30M = 1.0                # 30 分鐘內變動 ±%
US_FUT_LEVELS = (1.5, 3.0)    # 美股期貨（那斯達克、標普）
SOX_LEVEL = 3.0
VIX_JUMP = 15.0
TWD_LEVEL = 0.5


def now():
    return datetime.now(TPE)


def seen_keys() -> set:
    if not LOG.exists():
        return set()
    today = now().strftime("%Y-%m-%d")
    return {json.loads(x)["key"] for x in LOG.read_text(encoding="utf-8").splitlines()
            if x.strip() and json.loads(x)["time"].startswith(today)}


def push(title: str, msg: str, level: int, key: str) -> bool:
    if key in seen_keys():
        return False
    rec = {"time": now().isoformat(timespec="minutes"), "key": key, "level": level, "title": title, "msg": msg}
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if topic:
        try:
            requests.post(f"https://ntfy.sh/{topic}", data=msg.encode("utf-8"), timeout=20,
                          headers={"Title": title.encode("utf-8"), "Priority": "5" if level >= 2 else "4",
                                   "Tags": "rotating_light" if level >= 2 else "warning", "Click": PAGE})
        except Exception as e:
            print("推播失敗", e)
    print("提醒", rec)
    return True


# ---------- 資料源 ----------

def taifex_tx(night: bool) -> dict | None:
    """期交所行情 API：台指期近月最新價與參考價（昨收／日盤收）。"""
    body = {"MarketType": "1" if night else "0", "SymbolType": "F", "KindID": "1", "CID": "TXF",
            "ExpireMonth": "", "RowSize": "全部", "PageNo": "", "SortColumn": "", "AscDesc": "A"}
    r = requests.post("https://mis.taifex.com.tw/futures/api/getQuoteList", json=body, timeout=20,
                      headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"})
    r.raise_for_status()
    rows = r.json().get("RtData", {}).get("QuoteList", [])
    rows = [x for x in rows if str(x.get("SymbolID", "")).startswith("TXF") and x.get("CLastPrice") not in ("", None, "0")]
    if not rows:
        return None
    x = max(rows, key=lambda q: float(q.get("CTotalVolume") or 0))   # 成交量最大＝近月
    last, ref = float(x["CLastPrice"]), float(x.get("CRefPrice") or 0)
    return {"symbol": x.get("SymbolID"), "name": x.get("DispCName"), "last": last, "ref": ref,
            "pct": round(100 * (last / ref - 1), 2) if ref else None, "time": x.get("CTime")}


def yf_intraday(sym: str, interval="5m", period="2d"):
    import yfinance as yf
    df = yf.Ticker(sym).history(period=period, interval=interval)
    return df


def yf_change(sym: str) -> dict | None:
    import yfinance as yf
    t = yf.Ticker(sym)
    h = t.history(period="5d", interval="1d")
    i = t.history(period="1d", interval="5m")
    if len(h) < 2 or i.empty:
        return None
    if sym in ("^SOX", "^VIX"):   # 前一個美股交易日缺列時，前收是舊的，寧可不提醒
        from ttl.sources import yahoo
        ds = [x.strftime("%Y-%m-%d") for x in h.index]
        same = h.index[-1].date() == i.index[-1].date()
        a, b = (ds[-2], ds[-1]) if same else (ds[-1], i.index[-1].strftime("%Y-%m-%d"))
        if yahoo.missing_sessions(a, b):
            print(sym, "前收缺列，略過", a, b)
            return None
    prev = float(h["Close"].iloc[-2]) if h.index[-1].date() == i.index[-1].date() else float(h["Close"].iloc[-1])
    last = float(i["Close"].iloc[-1])
    first30 = i["Close"].iloc[-7] if len(i) >= 7 else i["Close"].iloc[0]
    return {"last": round(last, 2), "prev": round(prev, 2), "pct": round(100 * (last / prev - 1), 2),
            "pct30": round(100 * (last / float(first30) - 1), 2), "time": str(i.index[-1])}


# ---------- 檢查 ----------

def in_tw_day(t):
    hm = t.hour * 60 + t.minute
    return t.weekday() < 5 and 8 * 60 + 45 <= hm <= 13 * 60 + 50


def in_tw_night(t):
    hm = t.hour * 60 + t.minute
    return (t.weekday() < 5 and hm >= 15 * 60) or (t.weekday() in (1, 2, 3, 4, 5) and hm <= 5 * 60)


def check():
    t = now()
    day = t.strftime("%Y-%m-%d")
    session = "日盤" if in_tw_day(t) else ("夜盤" if in_tw_night(t) else None)
    if session:
        try:
            q = taifex_tx(night=(session == "夜盤"))
            if q and q["pct"] is not None:
                for i, lv in enumerate(TX_LEVELS, 1):
                    if abs(q["pct"]) >= lv:
                        d = "大漲" if q["pct"] > 0 else "大跌"
                        push(f"台指期{session}{d} {q['pct']:+.2f}%",
                             f"{q['name']} {q['last']:.0f}（參考價 {q['ref']:.0f}，{q['pct']:+.2f}%）{q['time']}\n"
                             f"ON1 規則不因盤中波動改變；請留意是否有重大消息。", i, f"tx-{session}-{d}-{lv}-{day}")
        except Exception as e:
            print("期交所行情失敗", e)
    if session == "日盤":
        try:
            c = yf_change("^TWII")
            if c and abs(c["pct30"]) >= FAST_30M:
                d = "急漲" if c["pct30"] > 0 else "急跌"
                push(f"加權指數 30 分鐘{d} {c['pct30']:+.2f}%",
                     f"加權指數 {c['last']}（今日 {c['pct']:+.2f}%）{c['time']}", 1, f"twii-fast-{d}-{day}-{t.hour}")
        except Exception as e:
            print("加權指數失敗", e)
    # 美股與國際（台北晚上～清晨最重要，全天都檢查）
    for sym, name in (("NQ=F", "那斯達克期貨"), ("ES=F", "標普期貨")):
        try:
            c = yf_change(sym)
            if c:
                for i, lv in enumerate(US_FUT_LEVELS, 1):
                    if abs(c["pct"]) >= lv:
                        d = "大漲" if c["pct"] > 0 else "大跌"
                        push(f"{name}{d} {c['pct']:+.2f}%", f"{name} {c['last']}（前收 {c['prev']}）{c['time']}\n"
                             f"可能影響今晚夜盤與明天台股開盤。", i, f"{sym}-{d}-{lv}-{day}")
        except Exception as e:
            print(sym, "失敗", e)
    for sym, name, lv in (("^SOX", "費城半導體", SOX_LEVEL), ("TWD=X", "美元兌台幣", TWD_LEVEL)):
        try:
            c = yf_change(sym)
            if c and abs(c["pct"]) >= lv:
                d = "大漲" if c["pct"] > 0 else "大跌"
                push(f"{name}{d} {c['pct']:+.2f}%", f"{name} {c['last']}（前收 {c['prev']}）{c['time']}", 1, f"{sym}-{d}-{day}")
        except Exception as e:
            print(sym, "失敗", e)
    try:
        c = yf_change("^VIX")
        if c and c["pct"] >= VIX_JUMP:
            push(f"恐慌指數 VIX 跳升 {c['pct']:+.1f}%", f"VIX {c['last']}（前收 {c['prev']}）", 2, f"vix-{day}")
    except Exception as e:
        print("VIX 失敗", e)


def daily():
    """收盤後：趨勢轉折與籌碼劇變。"""
    from ttl import data
    import pandas as pd
    tx = data.load(refresh=False)
    c = tx["close"]
    ma20, ma60, ma200 = c.rolling(20).mean(), c.rolling(60).mean(), c.rolling(200).mean()
    d0, d1 = tx["date"].iloc[-1], tx["date"].iloc[-2]
    up = lambda i: bool(c.iloc[i] > ma200.iloc[i] and ma20.iloc[i] > ma60.iloc[i])  # noqa: E731
    msgs = []
    if (c.iloc[-1] > ma200.iloc[-1]) != (c.iloc[-2] > ma200.iloc[-2]):
        msgs.append(("站上 200 日線" if c.iloc[-1] > ma200.iloc[-1] else "跌破 200 日線", 2))
    if (ma20.iloc[-1] > ma60.iloc[-1]) != (ma20.iloc[-2] > ma60.iloc[-2]):
        msgs.append(("20 日線上穿 60 日線（黃金交叉）" if ma20.iloc[-1] > ma60.iloc[-1] else "20 日線下穿 60 日線（死亡交叉）", 1))
    if up(-1) != up(-2):
        msgs.append(("ON1 轉為「做多」：明天起符合過夜做多條件" if up(-1) else "ON1 轉為「空手」：明天起停止過夜做多", 2))
    try:
        recs = [json.loads(x) for x in (ROOT / "ledger" / "overnight.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        a = [r.get("on2", {}).get("action") for r in recs if r.get("on2")]
        if len(a) >= 2 and a[-1] != a[-2]:
            msgs.append((f"ON2 綜合判斷由「{a[-2]}」轉為「{a[-1]}」", 2))
    except Exception as e:
        print("ON2 轉向檢查失敗", e)
    for text, lv in msgs:
        push(f"趨勢轉折：{text}", f"台指期 {tx['raw_close'].iloc[-1]:.0f}（{d0}）\n詳見網頁。", lv, f"turn-{text}-{d0}")
    try:
        m = json.loads((ROOT / "docs" / "monitor.json").read_text(encoding="utf-8"))
        fo = m.get("futures_oi", {}).get("外資")
        if fo and fo.get("chg5") is not None and abs(fo["chg5"]) >= 15000:
            push(f"外資台指期 5 日{'加空' if fo['chg5'] < 0 else '回補'} {fo['chg5']:+,} 口",
                 f"外資淨部位 {fo['net_oi']:+,} 口（{fo['date']}）", 1, f"foi-{fo['date']}")
    except Exception as e:
        print("籌碼檢查失敗", e)


def probe():
    out = [f"# 提醒資料源實測 {now():%Y-%m-%d %H:%M}"]
    for night in (False, True):
        try:
            out.append(f"- 期交所{'夜盤' if night else '日盤'}：{taifex_tx(night)}")
        except Exception as e:
            out.append(f"- 期交所{'夜盤' if night else '日盤'}：失敗 {type(e).__name__}: {e}")
    for s in ("^TWII", "NQ=F", "ES=F", "^SOX", "^VIX", "TWD=X"):
        try:
            out.append(f"- {s}：{yf_change(s)}")
        except Exception as e:
            out.append(f"- {s}：失敗 {type(e).__name__}: {e}")
    out.append(f"- NTFY_TOPIC 已設定：{bool(os.environ.get('NTFY_TOPIC', '').strip())}")
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "alerts_probe.md").write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out))


def test():
    ok = bool(os.environ.get("NTFY_TOPIC", "").strip())
    push("測試通知：台指提醒已連線", f"如果你在手機看到這則，代表重大波動與轉折提醒已經可以送達。{now():%m/%d %H:%M}", 1, f"test-{now():%Y%m%d%H%M}")
    print("NTFY_TOPIC 已設定" if ok else "NTFY_TOPIC 未設定")


if __name__ == "__main__":
    {"check": check, "daily": daily, "probe": probe, "test": test}[sys.argv[1] if len(sys.argv) > 1 else "check"]()
