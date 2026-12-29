"""每日前瞻台帳＋網頁（SPEC 第 6 節）。

  python scripts/daily.py lock    開盤前：鎖定下一交易日判斷，追加到 ledger/forecasts.jsonl
  python scripts/daily.py score   收盤後：替已有結果的判斷計分，追加到 ledger/scores.jsonl
兩種模式最後都重建 docs/index.html。台帳只追加、不修改。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import pandas as pd  # noqa: E402

from ttl import data, indicators, market_calendar as cal, runlog  # noqa: E402
from ttl.sources import taifex_tick, yahoo  # noqa: E402

TPE = timezone(timedelta(hours=8))
LEDGER = ROOT / "ledger"
FORECASTS = LEDGER / "forecasts.jsonl"
SCORES = LEDGER / "scores.jsonl"
SITE = ROOT / "docs" / "index.html"
PARAMS = json.loads((ROOT / "config" / "params.json").read_text(encoding="utf-8"))
VERSION = PARAMS["version"]


def now_tpe() -> datetime:
    return datetime.now(TPE)


def read_jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def append_jsonl(p: Path, rec: dict) -> None:
    p.parent.mkdir(exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def load_market():
    tx = indicators.add_indicators(data.load(refresh=True))
    sox = yahoo.fetch_checked("^SOX", "1y")
    sox["sret"] = sox["close"].pct_change()
    if not yahoo.last_step_ok(sox):          # 前一個美股交易日缺列時，漲跌幅會跨兩天，不可採用
        sox["sret"] = float("nan")          # 本次不鎖定，留給下一次排程重試
    return tx, sox


def is_late(t: datetime) -> bool:
    """平日 08:45～13:45 之間才鎖定，視為太晚（開盤後），不列入計分。"""
    hm = t.hour * 60 + t.minute
    return t.weekday() < 5 and 8 * 60 + 45 <= hm <= 13 * 60 + 45


TIER_NAMES = ["弱", "中", "強", "很強"]


def tier(x: float, edges: list[float]) -> str:
    a = abs(x)
    for i, e in enumerate(edges):
        if a < e:
            return TIER_NAMES[i]
    return TIER_NAMES[-1]


def night_close_from_tick(after_date: str) -> dict | None:
    """取下載頁中「交易日 > after_date」的第一個每筆成交檔，回傳台指期近月夜盤最後成交價。"""
    import re
    links = taifex_tick.list_zip_links(taifex_tick.fetch_page())
    cands = []
    for u in links:
        m = re.search(r"Daily_(\d{4})_(\d{2})_(\d{2})", u)
        if m:
            d = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
            if d > after_date:
                cands.append((d, u))
    if not cands:
        return None
    target, url = min(cands)
    ticks = taifex_tick.download_csv(url)
    d = ticks[(ticks["product"] == "TX") & (~ticks["expiry"].str.contains("/"))].copy()
    if d.empty:
        return None
    t = d["time"].str.zfill(6)
    d = d[(t >= "150000") | (t < "060000")]          # 夜盤時段
    if d.empty:
        return None
    front = d.groupby("expiry")["qty"].sum().idxmax()
    d = d[d["expiry"] == front].copy()
    d["ts"] = pd.to_datetime(d["date"] + d["time"].str.zfill(6), format="%Y%m%d%H%M%S", errors="coerce")
    d = d.dropna(subset=["ts"]).sort_values("ts", kind="stable")
    return {"target_date": target, "expiry": str(front).strip(), "night_close": float(d["price"].iloc[-1]),
            "last_tick": str(d["ts"].iloc[-1]), "ticks": int(len(d))}


def lock_v13(tx: pd.DataFrame) -> dict | None:
    v = PARAMS["v13"]["version"]
    last = tx.iloc[-1]
    base_date = last["date"]
    if any(r["based_on"] == base_date and r["version"] == v for r in read_jsonl(FORECASTS)):
        print(f"{v} 已鎖定過，略過")
        return None
    try:
        n = night_close_from_tick(base_date)
    except Exception as e:  # 夜盤資料抓不到就不鎖定 v1.3（v1.2 照常）
        print(f"{v} 夜盤資料失敗：{type(e).__name__}: {e}")
        return None
    if not n:
        print(f"{v} 尚無夜盤資料")
        return None
    if n["expiry"] != str(last["contract_date"]).strip():
        print(f"{v} 夜盤合約 {n['expiry']} 與日盤 {last['contract_date']} 不同（換月），不鎖定")
        return None
    hhmm = n["last_tick"][11:16]
    if len(hhmm) == 5 and not "04:30" <= hhmm <= "05:00":
        print(f"{v} 夜盤檔案不完整（最後成交 {n['last_tick']}），不鎖定")
        return None
    raw_close = float(last["raw_close"])
    move = (n["night_close"] - raw_close) / raw_close
    if abs(move) > 0.105:
        print(f"{v} 夜盤變動 {move:.1%} 超出漲跌停，資料異常，不鎖定")
        return None
    t = now_tpe()
    rec = {
        "id": f"{base_date}_{v}", "version": v, "locked_at": t.isoformat(timespec="seconds"),
        "status": "late" if is_late(t) else "locked", "based_on": base_date,
        "target_date_expected": n["target_date"], "contract": n["expiry"], "prior_close": raw_close,
        "night_close": n["night_close"], "night_move_pct": round(move * 100, 2), "night_last_tick": n["last_tick"],
        "call": "偏漲" if move > 0 else ("偏跌" if move < 0 else "不判斷"),
        "confidence": tier(move, PARAMS["v13"]["night_tiers"]),
        "expected_open": round(n["night_close"]),
    }
    append_jsonl(FORECASTS, rec)
    print("鎖定：", json.dumps(rec, ensure_ascii=False))
    return rec


def lock(tx: pd.DataFrame, sox: pd.DataFrame) -> dict | None:
    last = tx.iloc[-1]
    base_date = last["date"]
    if any(r["based_on"] == base_date and r["version"] == VERSION for r in read_jsonl(FORECASTS)):
        print(f"已鎖定過以 {base_date} 為基準的判斷，略過")
        return None
    later = sox[sox["date"] >= base_date].dropna(subset=["sret"])
    if later.empty:
        print("今晚費半尚未收盤，暫不鎖定")
        return None
    s = later.iloc[-1]
    t = now_tpe()
    shift = float(last["close"] - last["raw_close"])
    raw_close = float(last["raw_close"])
    center = raw_close * (1 + PARAMS["beta"] * float(s["sret"]))
    half = PARAMS["k"] * float(last["atr14"])
    rec = {
        "id": f"{base_date}_{VERSION}",
        "version": VERSION,
        "locked_at": t.isoformat(timespec="seconds"),
        "status": "late" if is_late(t) else "locked",
        "based_on": base_date,
        "contract": str(last["contract_date"]),
        "prior_close": raw_close,
        "adj_shift": shift,
        "sox_date": s["date"],
        "sox_ret_pct": round(float(s["sret"]) * 100, 2),
        "call": "偏漲" if s["sret"] > 0 else ("偏跌" if s["sret"] < 0 else "不判斷"),
        "confidence": tier(float(s["sret"]), PARAMS["sox_tiers"]),
        "expected_open": round(center),
        "range80": [round(center - half), round(center + half)],
    }
    append_jsonl(FORECASTS, rec)
    print("鎖定：", json.dumps(rec, ensure_ascii=False))
    return rec


def score(tx: pd.DataFrame) -> int:
    done = {r["id"] for r in read_jsonl(SCORES)}
    n = 0
    for f in read_jsonl(FORECASTS):
        if f["id"] in done:
            continue
        nxt = tx[tx["date"] > f["based_on"]]
        if nxt.empty:
            continue
        base = tx[tx["date"] == f["based_on"]].iloc[0]
        day = nxt.iloc[0]
        move = float(day["close"] - base["close"])          # 換月調整後的收盤變化
        shift = float(day["close"] - day["raw_close"])
        hi, lo = float(day["high"] - shift), float(day["low"] - shift)
        actual = "偏漲" if move > 0 else ("偏跌" if move < 0 else "平盤")
        rec = {
            "id": f["id"], "scored_at": now_tpe().isoformat(timespec="seconds"),
            "target_date": day["date"], "close": float(day["raw_close"]),
            "open": round(float(day["open"] - shift)), "high": round(hi), "low": round(lo),
            "move_pts": round(move), "actual": actual,
            "hit": None if actual == "平盤" or f["call"] == "不判斷" else (actual == f["call"]),
            "in_range": bool(lo >= f["range80"][0] and hi <= f["range80"][1]) if "range80" in f else None,
            "open_err_pts": round(float(day["open"] - shift) - f["expected_open"]),
            "counted": f["status"] == "locked",
            "version": f["version"], "confidence": f.get("confidence"),
        }
        append_jsonl(SCORES, rec)
        n += 1
        print("計分：", json.dumps(rec, ensure_ascii=False))
    return n


def build_site(tx: pd.DataFrame) -> None:
    import webpage
    webpage.write_index(read_jsonl(FORECASTS), read_jsonl(SCORES), SITE)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "lock"
    with runlog.Run("direction", mode, now=now_tpe) as R:
        tx, sox = load_market()
        t = now_tpe()
        base, exp = str(tx["date"].iloc[-1]), cal.expected_tw_date(t)
        R.rec["data_latest"] = {"台指期": base, "費半": str(sox["date"].iloc[-1])}
        R.rec["data_updated"] = base >= exp
        if sox["sret"].isna().all():
            R.problem("費半最近一日資料缺漏，v1.2 不鎖定")
        n = score(tx)
        R.note(f"計分 {n} 筆")
        if mode == "lock":
            if not cal.is_tw_trading(t.strftime("%Y-%m-%d")):
                R.note("今天台股休市，不鎖定")
            elif base != exp:
                R.problem(f"台指期日線最新 {base}，應為 {exp}，不鎖定方向判斷")
            else:
                a, b = lock(tx, sox), lock_v13(tx)
                R.note("新增鎖定：" + ("、".join(x["version"] for x in (a, b) if x) or "無"))
        build_site(tx)


if __name__ == "__main__":
    main()
