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
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import requests  # noqa: E402

from ttl import market_calendar as cal, runlog  # noqa: E402

TPE = timezone(timedelta(hours=8))
LOG = ROOT / "ledger" / "alerts.jsonl"
PAGE = "https://atfforever-wq.github.io/tx-trend-lab/"

# 門檻（第一版，依經驗設定；會依前瞻紀錄調整並記錄版本）
TX_LEVELS = (1.5, 3.0)        # 台指期相對昨收 ±%
FAST_30M = 1.0                # 30 分鐘內變動 ±%
US_FUT_LEVELS = (1.5, 3.0)    # 美股期貨（那斯達克、標普）
SOX_LEVEL = 3.0
VIX_JUMP = 15.0
TWD_LEVEL = 0.5
MAX_AGE_TX = 20               # 台指期報價超過 20 分鐘視為過期
MAX_AGE_YF = 45               # Yahoo 盤中資料超過 45 分鐘視為過期（本身約延遲 10～15 分鐘）
HEARTBEAT_MIN = 30            # 沒有事件時，至少每 30 分鐘留一筆執行紀錄
PROBLEMS: list[str] = []


def now():
    return datetime.now(TPE)


def seen_keys() -> set:
    if not LOG.exists():
        return set()
    since = (now() - timedelta(days=3)).strftime("%Y-%m-%d")
    return {json.loads(x)["key"] for x in LOG.read_text(encoding="utf-8").splitlines()
            if x.strip() and json.loads(x)["time"][:10] >= since}


def notify_log() -> Path:
    return LOG.parent / "runs" / f"notify_{now():%Y%m}.jsonl"


def send(rec: dict) -> dict:
    """送到 ntfy 並記錄結果。server_ok 只代表 ntfy 伺服器收下；手機有沒有收到無法得知。"""
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    out = {"time": now().isoformat(timespec="seconds"), "key": rec["key"], "server_ok": False, "http": None, "id": None,
           "error": None, "phone": "無法確認"}
    if not topic:
        out["error"] = "沒有設定 NTFY_TOPIC"
    for k in range(3 if topic else 0):
        try:
            r = requests.post(f"https://ntfy.sh/{topic}", data=rec["msg"].encode("utf-8"), timeout=20,
                              headers={"Title": rec["title"].encode("utf-8"), "Priority": "5" if rec["level"] >= 2 else "4",
                                       "Tags": "rotating_light" if rec["level"] >= 2 else "warning", "Click": PAGE})
            out["http"] = r.status_code
            r.raise_for_status()
            out.update(server_ok=True, error=None)
            try:
                out["id"] = r.json().get("id")
            except Exception:  # noqa: BLE001
                pass
            break
        except Exception as e:  # noqa: BLE001
            out["error"] = f"{type(e).__name__}"          # 不記錄網址，避免主題名稱外洩
            if k < 2:
                time.sleep(3 * (k + 1))
    p = notify_log()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(out, ensure_ascii=False) + "\n")
    print("通知", rec["title"], "→", "伺服器已收下" if out["server_ok"] else f"失敗 {out['error']}")
    return out


def push(title: str, msg: str, level: int, key: str) -> bool:
    if key in seen_keys():
        return False
    rec = {"time": now().isoformat(timespec="minutes"), "key": key, "level": level, "title": title, "msg": msg, "track": True}
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    SENT.append(send(rec))
    return True


SENT: list[dict] = []


def notify_state() -> tuple[list[dict], dict]:
    """(6 小時內還沒送成功、嘗試少於 5 次的提醒, 最近一次結果)。"""
    if not LOG.exists():
        return [], {}
    log = []
    for p in sorted((LOG.parent / "runs").glob("notify_*.jsonl"))[-2:]:
        log += [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    ok, tries = {x["key"] for x in log if x["server_ok"]}, {}
    for x in log:
        tries[x["key"]] = tries.get(x["key"], 0) + 1
    since = now() - timedelta(hours=6)
    todo = [r for r in (json.loads(x) for x in LOG.read_text(encoding="utf-8").splitlines() if x.strip())
            if r.get("track") and r["key"] not in ok and tries.get(r["key"], 0) < 5 and datetime.fromisoformat(r["time"]) >= since]
    return todo, (log[-1] if log else {})


def retry_failed():
    for r in notify_state()[0]:
        SENT.append(send({**r, "title": "（補送）" + r["title"], "msg": r["msg"] + f"\n事件時間 {r['time'][5:16].replace('T', ' ')}"}))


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
    if not (prev > 0 and last > 0):      # NaN 或 0：資料不可用
        return None
    first30 = i["Close"].iloc[-7] if len(i) >= 7 else i["Close"].iloc[0]
    return {"last": round(last, 2), "prev": round(prev, 2), "pct": round(100 * (last / prev - 1), 2),
            "pct30": round(100 * (last / float(first30) - 1), 2), "time": str(i.index[-1]),
            "session": i.index[-1].strftime("%Y-%m-%d"),
            "age_min": round((now() - i.index[-1].to_pydatetime()).total_seconds() / 60) if i.index[-1].tzinfo else 0}


# ---------- 檢查 ----------

def quote_age(ctime, t) -> float | None:
    """期交所報價時間（HHMMSS）距現在幾分鐘；跨午夜也正確。"""
    s = "".join(ch for ch in str(ctime or "") if ch.isdigit()).zfill(6)
    if len(s) != 6 or int(s[:2]) > 23 or int(s[2:4]) > 59:
        return None
    sec = (t.hour * 3600 + t.minute * 60 + t.second) - (int(s[:2]) * 3600 + int(s[2:4]) * 60 + int(s[4:]))
    sec %= 86400
    return 0 if sec > 86400 - 300 else sec / 60       # 對方時鐘快 5 分鐘內視為剛更新


def quote_problem(q, t) -> str | None:
    if not q:
        return "沒有報價"
    if not q.get("ref") or q["ref"] <= 0 or q["last"] <= 0:
        return "參考價或成交價不合理"
    if q["pct"] is not None and abs(q["pct"]) > 10.5:
        return f"漲跌 {q['pct']}% 超出漲跌停"
    age = quote_age(q.get("time"), t)
    if age is None:
        return "沒有報價時間"
    if age > MAX_AGE_TX:
        return f"報價已是 {age:.0f} 分鐘前"
    return None


def fresh(c, name):
    """盤中資料過期就不拿來發提醒（休市或收盤後屬正常，不列為異常）。"""
    if c is None:                       # 抓不到或前收不可用：要標示，不可當作「沒有事件」
        if name != "美元兌台幣":
            PROBLEMS.append(f"{name}沒有可用行情")
        return None
    if c.get("age_min", 0) > MAX_AGE_YF:
        print(name, "資料已是", c["age_min"], "分鐘前，不發提醒")
        return None
    return c


def check():
    t = now()
    day = t.strftime("%Y-%m-%d")
    session = cal.tw_session(t)          # 已排除台股休市日
    if session:
        try:
            q = taifex_tx(night=(session == "夜盤"))
            bad = quote_problem(q, t)
            if bad:
                PROBLEMS.append(f"台指期{session}報價：{bad}")
            elif q["pct"] is not None:
                for i, lv in enumerate(TX_LEVELS, 1):
                    if abs(q["pct"]) >= lv:
                        d = "大漲" if q["pct"] > 0 else "大跌"
                        push(f"台指期{session}{d} {q['pct']:+.2f}%",
                             f"{q['name']} {q['last']:.0f}（參考價 {q['ref']:.0f}，{q['pct']:+.2f}%）{q['time']}\n"
                             f"ON1 規則不因盤中波動改變；請留意是否有重大消息。", i, f"tx-{session}-{d}-{lv}-{day}")
        except Exception as e:
            print("期交所行情失敗", e)
            PROBLEMS.append(f"台指期行情下載失敗：{type(e).__name__}")
    if session == "日盤":
        try:
            c = fresh(yf_change("^TWII"), "加權指數")
            if c and abs(c["pct30"]) >= FAST_30M:
                d = "急漲" if c["pct30"] > 0 else "急跌"
                push(f"加權指數 30 分鐘{d} {c['pct30']:+.2f}%",
                     f"加權指數 {c['last']}，資料時間 {c['time'][:16]}", 1, f"twii-fast-{d}-{day}-{t.hour}")
        except Exception as e:
            print("加權指數失敗", e)
            PROBLEMS.append(f"加權指數下載失敗：{type(e).__name__}")
    # 美股與國際（台北晚上～清晨最重要，全天都檢查）
    for sym, name in (("NQ=F", "那斯達克期貨"), ("ES=F", "標普期貨")):
        try:
            c = fresh(yf_change(sym), name)
            if c:
                for i, lv in enumerate(US_FUT_LEVELS, 1):
                    if abs(c["pct"]) >= lv:
                        d = "大漲" if c["pct"] > 0 else "大跌"
                        push(f"{name}{d} {c['pct']:+.2f}%", f"{name} {c['last']}（前收 {c['prev']}）{c['time']}\n"
                             f"可能影響今晚夜盤與明天台股開盤。", i, f"{sym}-{d}-{lv}-{day}")
        except Exception as e:
            print(sym, "失敗", e)
            PROBLEMS.append(f"{name}下載失敗：{type(e).__name__}")
    for sym, name, lv in (("^SOX", "費城半導體", SOX_LEVEL), ("TWD=X", "美元兌台幣", TWD_LEVEL)):
        try:
            c = fresh(yf_change(sym), name)
            if c and abs(c["pct"]) >= lv:
                d = "大漲" if c["pct"] > 0 else "大跌"
                push(f"{name}{d} {c['pct']:+.2f}%", f"{name} {c['last']}（前收 {c['prev']}）{c['time']}", 1, f"{sym}-{d}-{c['session']}")
        except Exception as e:
            print(sym, "失敗", e)
            PROBLEMS.append(f"{name}下載失敗：{type(e).__name__}")
    try:
        c = fresh(yf_change("^VIX"), "VIX")
        if c and c["pct"] >= VIX_JUMP:
            push(f"恐慌指數 VIX 跳升 {c['pct']:+.1f}%", f"VIX {c['last']}（前收 {c['prev']}）", 2, f"vix-{c['session']}")
    except Exception as e:
        print("VIX 失敗", e)
        PROBLEMS.append(f"VIX 下載失敗：{type(e).__name__}")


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


def health_check(mode: str) -> dict:
    """排程與資料健康狀態：寫 docs/health.json；會影響操作的問題才推播，同一問題一天一次。"""
    import health
    h = health.evaluate(now(), PROBLEMS)
    for x in h["items"]:
        if x["affects"] and x["state"] in ("缺漏", "失敗", "異常"):
            push(f"系統提醒：{x['name']}{x['state']}", f"{x['detail']}\n下一步：{x['next']}", 2, f"health-{x['id']}-{now():%Y-%m-%d}")
    todo, last = notify_state()
    h["notify"] = {"pending": len(todo), "last": last}
    if todo:
        h["items"].append(health.item("notify", "通知發送", "失敗", f"{len(todo)} 則提醒尚未送出，下次會補送", "檢查 ntfy 設定", True))
    health.write(h)
    return h


def main(mode: str):
    import health
    last = runlog.read("alerts")
    quiet = bool(last) and (now() - datetime.fromisoformat(last[-1]["started_at"])).total_seconds() < HEARTBEAT_MIN * 60
    with runlog.Run("alerts", mode, now=now, save_ok=False) as R:
        gap = round((now() - datetime.fromisoformat(last[-1]["started_at"])).total_seconds() / 60) if last else None
        retry_failed()
        {"check": check, "daily": daily}[mode]()
        for p in PROBLEMS:
            R.problem(p)
        h = health_check(mode)
        R.rec["notify"] = {"sent": len(SENT), "server_ok": sum(x["server_ok"] for x in SENT), "phone": "無法確認"}
        R.rec["gap_min"] = gap
        R.save_ok = not quiet or bool(SENT)
        if health.state_changed(h):
            R.save_ok = True          # 狀態有變化時一定留紀錄
        if any(not x["server_ok"] for x in SENT):
            R.problem("有通知沒有送出")
    # 沒有需要保存的內容時還原 health.json，避免每 10 分鐘都產生一次提交
    if not R.save_ok:
        health.restore()


if __name__ == "__main__":
    a = sys.argv[1] if len(sys.argv) > 1 else "check"
    {"probe": probe, "test": test}[a]() if a in ("probe", "test") else main(a)
