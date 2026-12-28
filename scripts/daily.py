"""每日前瞻台帳＋網頁（SPEC 第 6 節）。

  python scripts/daily.py lock    開盤前：鎖定下一交易日判斷，追加到 ledger/forecasts.jsonl
  python scripts/daily.py score   收盤後：替已有結果的判斷計分，追加到 ledger/scores.jsonl
兩種模式最後都重建 docs/index.html。台帳只追加、不修改。
"""
from __future__ import annotations

import html
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from ttl import data, indicators  # noqa: E402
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
    raw_close = float(last["raw_close"])
    move = (n["night_close"] - raw_close) / raw_close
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
    fc = read_jsonl(FORECASTS)
    sc = {r["id"]: r for r in read_jsonl(SCORES)}
    esc = lambda x: html.escape(str(x))  # noqa: E731
    v13 = PARAMS["v13"]["version"]

    def stats(ver):
        rs = [sc[f["id"]] for f in fc if f["version"] == ver and f["id"] in sc and sc[f["id"]]["counted"]]
        js = [r for r in rs if r["hit"] is not None]
        h = sum(1 for r in js if r["hit"])
        strong = [r for r in js if r.get("confidence") in ("強", "很強")]
        hs = sum(1 for r in strong if r["hit"])
        txt = f"{h}/{len(js)}（{h / len(js):.1%}）" if js else "尚無樣本"
        txt2 = f"{hs}/{len(strong)}（{hs / len(strong):.1%}）" if strong else "尚無樣本"
        return txt, txt2, len(js)

    def card(f, title, detail):
        color = "#c0392b" if f["call"] == "偏漲" else ("#1e8449" if f["call"] == "偏跌" else "#555")
        conf = f.get("confidence", "")
        hist = {"v1.3": {"弱": "約 50%", "中": "55%～61%", "強": "68%～75%", "很強": "83%～86%"},
                "v1.2": {"弱": "49%～53%", "中": "55%～60%", "強": "65%～74%", "很強": "75%～79%"}}.get(f["version"], {})
        advice = {"弱": "接近擲硬幣，不建議參考", "中": "參考價值有限", "強": "可參考", "很強": "可信度最高"}.get(conf, "")
        note = f"{advice}（此級歷史命中 {hist.get(conf, '—')}）"
        return (f"<div class='hero' style='border-color:{color}'><div class='lbl'>{esc(title)}</div>"
                f"<div class='call' style='color:{color}'>{esc(f['call'])} <span class='conf'>可信度：{esc(conf)}</span></div>"
                f"<div class='small'>{esc(note)}</div><div>{detail}</div>"
                f"<div class='small'>以 {esc(f['based_on'])} 收盤 {esc(round(f['prior_close']))} 為基準｜鎖定於 {esc(f['locked_at'])}"
                f"｜{'已鎖定' if f['status'] == 'locked' else '開盤後才鎖定，不計分'}</div></div>")

    pend = {f["version"]: f for f in fc if f["id"] not in sc}
    heroes = []
    if v13 in pend:
        f = pend[v13]
        heroes.append(card(f, "主判斷（v1.3 夜盤）：今天收盤 vs 昨天收盤",
                           f"夜盤收盤 <b>{esc(round(f['night_close']))}</b>（{esc(f['night_move_pct'])}%）｜預估開盤約 {esc(f['expected_open'])}"))
    if VERSION in pend:
        f = pend[VERSION]
        heroes.append(card(f, "對照判斷（v1.2 費半）" if heroes else "判斷（v1.2 費半；夜盤資料暫缺）",
                           f"費半 {esc(f['sox_date'])}：{esc(f['sox_ret_pct'])}%｜預估開盤 {esc(f['expected_open'])}｜80% 區間 {esc(f['range80'][0])}～{esc(f['range80'][1])}"))
    if not heroes:
        heroes.append("<div class='hero'><div class='lbl'>下一交易日方向</div><div class='call'>等待中</div>"
                      "<div>每個交易日早上 06:50～07:40 自動產生（夜盤收盤、費半收盤之後）</div></div>")

    s13, s13s, n13 = stats(v13)
    s12, s12s, n12 = stats(VERSION)
    rows = []
    for f in reversed(fc[-40:]):
        r = sc.get(f["id"])
        res = "—" if not r else ("✅" if r["hit"] else ("❌" if r["hit"] is False else "平"))
        sig = f"夜盤 {f['night_move_pct']}%" if f["version"] == v13 else f"費半 {f['sox_ret_pct']}%"
        rows.append(f"<tr><td>{esc(r['target_date'] if r else '待開盤')}</td><td>{esc(f['version'])}</td><td>{esc(sig)}</td>"
                    f"<td>{esc(f['call'])}</td><td>{esc(f.get('confidence', ''))}</td><td>{esc(r['actual'] if r else '')}</td>"
                    f"<td>{esc(r['move_pts'] if r else '')}</td><td>{res}</td></tr>")
    hold = PARAMS["holdout"]
    rs = PARAMS["v13"]["research"]
    page = f"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>台指期 開盤前方向判斷</title>
<style>body{{font-family:-apple-system,"Noto Sans TC","Microsoft JhengHei",sans-serif;max-width:760px;margin:0 auto;padding:16px;color:#222;background:#fafafa}}
.hero{{border:3px solid #888;border-radius:12px;padding:14px 16px;background:#fff;margin-bottom:14px;line-height:1.7}}
.call{{font-size:40px;font-weight:700}} .conf{{font-size:18px;color:#444;font-weight:600}} .lbl{{color:#666}} .small{{font-size:13px;color:#777}}
table{{width:100%;border-collapse:collapse;background:#fff;font-size:13px}} th,td{{border-bottom:1px solid #eee;padding:5px;text-align:center}}
.card{{background:#fff;border-radius:10px;padding:12px 16px;margin-bottom:12px}} h2{{font-size:18px}}</style></head><body>
<h1 style="font-size:21px">台指期 開盤前方向判斷</h1>
{''.join(heroes)}
<div class="card"><h2>驗證成績</h2>
<table><tr><th>版本</th><th>依據</th><th>歷史（開發／驗證／保留）</th><th>前瞻全部</th><th>前瞻「強、很強」</th></tr>
<tr><td>v1.3</td><td>夜盤收盤</td><td>{esc(rs['dev'])}／{esc(rs['val'])}／{esc(rs['hold'])}</td><td>{s13}</td><td>{s13s}</td></tr>
<tr><td>v1.2</td><td>費半</td><td>61.2%／65.3%／{esc(hold['hit_rate'])}</td><td>{s12}</td><td>{s12s}</td></tr></table>
<div class="small">可信度分級（歷史）：v1.3 夜盤變動 ≥0.40% 為「很強」，三段命中 83%～86%；&lt;0.11% 為「弱」，約 50%。
v1.2 費半 ≥2% 為「很強」，命中 75%～79%。前瞻滿 60 個交易日才判定是否「有效」（目前 v1.3 {n13}、v1.2 {n12} 天）。</div></div>
<div class="card"><h2>最近紀錄</h2><table><tr><th>交易日</th><th>版本</th><th>訊號</th><th>判斷</th><th>可信度</th><th>實際</th><th>漲跌點</th><th>對錯</th></tr>
{''.join(rows) or '<tr><td colspan=8>尚無紀錄</td></tr>'}</table></div>
<div class="card small">
<p>判斷內容：當天日盤收盤相對前一日收盤的方向。v1.3 依台指期夜盤收盤（期交所每筆成交檔），v1.2 依前一晚費城半導體指數。資料：期交所、FinMind、Yahoo Finance；最新日盤資料 {esc(tx.iloc[-1]['date'])}。</p>
<p>限制：這兩個判斷的優勢都在開盤前就已反映（夜盤、跳空），開盤後才進場不保證獲利（SPEC 第 8.2、10 節）。這是個人研究紀錄，不是投資建議。</p>
<p>頁面更新：{esc(now_tpe().strftime('%Y-%m-%d %H:%M'))}（台北時間）</p></div></body></html>"""
    out = SITE
    out.parent.mkdir(exist_ok=True)
    out.write_text(page, encoding="utf-8")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "lock"
    tx, sox = load_market()
    if mode == "lock":
        score(tx)  # 先補計分（若昨天的結果已出）
        lock(tx, sox)
        lock_v13(tx)
    elif mode == "score":
        score(tx)
    build_site(tx)


if __name__ == "__main__":
    main()
