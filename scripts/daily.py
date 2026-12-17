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
from ttl.sources import yahoo  # noqa: E402

TPE = timezone(timedelta(hours=8))
LEDGER = ROOT / "ledger"
FORECASTS = LEDGER / "forecasts.jsonl"
SCORES = LEDGER / "scores.jsonl"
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
    sox = yahoo.fetch_daily("^SOX", "1y")
    sox["sret"] = sox["close"].pct_change()
    return tx, sox


def is_late(t: datetime) -> bool:
    """平日 08:45～13:45 之間才鎖定，視為太晚（開盤後），不列入計分。"""
    hm = t.hour * 60 + t.minute
    return t.weekday() < 5 and 8 * 60 + 45 <= hm <= 13 * 60 + 45


def lock(tx: pd.DataFrame, sox: pd.DataFrame) -> dict | None:
    last = tx.iloc[-1]
    base_date = last["date"]
    if any(r["based_on"] == base_date for r in read_jsonl(FORECASTS)):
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
            "in_range": bool(lo >= f["range80"][0] and hi <= f["range80"][1]),
            "open_err_pts": round(float(day["open"] - shift) - f["expected_open"]),
            "counted": f["status"] == "locked",
        }
        append_jsonl(SCORES, rec)
        n += 1
        print("計分：", json.dumps(rec, ensure_ascii=False))
    return n


def build_site(tx: pd.DataFrame) -> None:
    fc = read_jsonl(FORECASTS)
    sc = {r["id"]: r for r in read_jsonl(SCORES)}
    counted = [sc[f["id"]] for f in fc if f["id"] in sc and sc[f["id"]]["counted"]]
    judged = [r for r in counted if r["hit"] is not None]
    hits = sum(1 for r in judged if r["hit"])
    in_rng = sum(1 for r in counted if r["in_range"])
    pending = [f for f in fc if f["id"] not in sc]
    latest = fc[-1] if fc else None
    hold = PARAMS["holdout"]

    def esc(x):
        return html.escape(str(x))

    if pending:
        p = pending[-1]
        color = "#c0392b" if p["call"] == "偏漲" else ("#1e8449" if p["call"] == "偏跌" else "#555")
        hero = (f"<div class='hero' style='border-color:{color}'>"
                f"<div class='lbl'>下一交易日方向（以 {esc(p['based_on'])} 收盤為基準）</div>"
                f"<div class='call' style='color:{color}'>{esc(p['call'])}</div>"
                f"<div>費半 {esc(p['sox_date'])}：{esc(p['sox_ret_pct'])}%</div>"
                f"<div>預估開盤 <b>{esc(p['expected_open'])}</b>　80% 區間 {esc(p['range80'][0])}～{esc(p['range80'][1])}</div>"
                f"<div class='small'>鎖定於 {esc(p['locked_at'])}　狀態：{'已鎖定' if p['status'] == 'locked' else '開盤後才鎖定，不計分'}</div></div>")
    else:
        hero = ("<div class='hero'><div class='lbl'>下一交易日方向</div><div class='call'>等待中</div>"
                "<div>今晚費半收盤後（約台北時間 05:00～07:00）自動產生</div></div>")

    rows = []
    for f in reversed(fc[-30:]):
        r = sc.get(f["id"])
        res = "—" if not r else ("✅" if r["hit"] else ("❌" if r["hit"] is False else "平"))
        rows.append(f"<tr><td>{esc(r['target_date'] if r else '待開盤')}</td><td>{esc(f['call'])}</td>"
                    f"<td>{esc(f['sox_ret_pct'])}%</td><td>{esc(r['actual'] if r else '')}</td>"
                    f"<td>{esc(r['move_pts'] if r else '')}</td><td>{res}</td>"
                    f"<td>{esc('是' if r and r['in_range'] else ('否' if r else ''))}</td></tr>")
    last_row = tx.iloc[-1]
    fwd = f"{hits}/{len(judged)}（{hits / len(judged):.1%}）" if judged else "尚無樣本"
    rng = f"{in_rng}/{len(counted)}（{in_rng / len(counted):.1%}）" if counted else "尚無樣本"
    need = max(0, 60 - len(judged))
    page = f"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>台指期 開盤前方向判斷</title>
<style>body{{font-family:-apple-system,"Noto Sans TC","Microsoft JhengHei",sans-serif;max-width:760px;margin:0 auto;padding:16px;color:#222;background:#fafafa}}
.hero{{border:3px solid #888;border-radius:12px;padding:16px;background:#fff;margin-bottom:16px;line-height:1.7}}
.call{{font-size:44px;font-weight:700}} .lbl{{color:#666}} .small{{font-size:13px;color:#777}}
table{{width:100%;border-collapse:collapse;background:#fff;font-size:14px}} th,td{{border-bottom:1px solid #eee;padding:6px;text-align:center}}
.card{{background:#fff;border-radius:10px;padding:12px 16px;margin-bottom:12px}} h2{{font-size:18px}}</style></head><body>
<h1 style="font-size:22px">台指期 開盤前方向判斷（J1 {esc(VERSION)}）</h1>
{hero}
<div class="card"><h2>驗證成績</h2>
<div>歷史：開發段 61.2%｜驗證段 65.3%｜保留段 {esc(hold['hit_rate'])}（{esc(hold['n'])} 天，基準 {esc(hold['baseline'])}）</div>
<div>前瞻（真實鎖定）：方向 {fwd}｜80% 區間涵蓋 {rng}</div>
<div class="small">狀態：{'有效' if len(judged) >= 60 and judged and hits / len(judged) > 0.6 else f'待前瞻確認（還需 {need} 個交易日）'}</div></div>
<div class="card"><h2>最近紀錄</h2><table><tr><th>交易日</th><th>判斷</th><th>費半</th><th>實際</th><th>漲跌點</th><th>對錯</th><th>在區間</th></tr>
{''.join(rows) or '<tr><td colspan=7>尚無紀錄</td></tr>'}</table></div>
<div class="card small">
<p>判斷內容：下一交易日日盤收盤相對前一日收盤的方向，依前一晚費城半導體指數漲跌。資料：FinMind（台指期）、Yahoo Finance（費半），最新台指期資料日 {esc(last_row['date'])}。</p>
<p>限制：此判斷的優勢主要反映在開盤跳空，開盤後進場不保證獲利（見 SPEC 第 8.2 節）。這是個人研究紀錄，不是投資建議。</p>
<p>頁面更新：{esc(now_tpe().strftime('%Y-%m-%d %H:%M'))}（台北時間）</p></div></body></html>"""
    out = ROOT / "docs" / "index.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(page, encoding="utf-8")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "lock"
    tx, sox = load_market()
    if mode == "lock":
        score(tx)  # 先補計分（若昨天的結果已出）
        lock(tx, sox)
    elif mode == "score":
        score(tx)
    build_site(tx)


if __name__ == "__main__":
    main()
