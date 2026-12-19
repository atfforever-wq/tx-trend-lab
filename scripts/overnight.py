"""ON1 過夜順勢（台指期／微台）＋市場體質觀測。

規則（SPEC 第 12 節，2026-12-18 凍結）：
  前一交易日收盤：台指期 > 200 日線，且 20 日線 > 60 日線 → 當天 13:40～13:45 買 1 口微台，隔天 08:45 開盤賣出。
  不符合 → 空手。不做空。
  python scripts/overnight.py lock    台北 12:50：鎖定今晚部位，追加 ledger/overnight.jsonl
  python scripts/overnight.py score   台北 17:20：計分（進場＝當天日盤收盤，出場＝下一交易日開盤），追加 ledger/overnight_scores.jsonl
兩種模式都會更新 docs/monitor.json 與 docs/trend.html。
"""
from __future__ import annotations

import html
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import pandas as pd  # noqa: E402

from ttl import data  # noqa: E402

TPE = timezone(timedelta(hours=8))
LOCKS = ROOT / "ledger" / "overnight.jsonl"
SCORES = ROOT / "ledger" / "overnight_scores.jsonl"
PAGE = ROOT / "docs" / "trend.html"
MON = ROOT / "docs" / "monitor.json"
COST_PTS = 8          # 微台來回約 8 點（手續費＋稅＋滑價），以實際期貨商費率為準
MULT = 10             # 微台每點 10 元
VERSION = "ON1"


def now():
    return datetime.now(TPE)


def rj(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def aj(p, rec):
    p.parent.mkdir(exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def trend_state(tx: pd.DataFrame) -> dict:
    c = tx["close"]
    ma20, ma60, ma200 = c.rolling(20).mean(), c.rolling(60).mean(), c.rolling(200).mean()
    shift = float(tx["close"].iloc[-1] - tx["raw_close"].iloc[-1])
    last = tx.iloc[-1]
    up = bool(c.iloc[-1] > ma200.iloc[-1] and ma20.iloc[-1] > ma60.iloc[-1])
    peak = float((c.cummax().iloc[-1]) - shift)
    return {"based_on": last["date"], "close": float(last["raw_close"]),
            "ma20": round(float(ma20.iloc[-1] - shift)), "ma60": round(float(ma60.iloc[-1] - shift)),
            "ma200": round(float(ma200.iloc[-1] - shift)), "up": up,
            "from_peak_pct": round(100 * (float(last["raw_close"]) / peak - 1), 1),
            "vs_ma200_pct": round(100 * (float(c.iloc[-1]) / float(ma200.iloc[-1]) - 1), 1)}


def monitor(tx: pd.DataFrame) -> dict:
    """市場體質觀測：只記錄，不改變 ON1 訊號（是否有效要靠前瞻資料檢驗）。任何一項失敗就略過。"""
    m = {"time": now().isoformat(timespec="minutes"), "trend": trend_state(tx)}
    try:
        from fetch_chips import get
        start = (now() - timedelta(days=40)).strftime("%Y-%m-%d")
        f = get("TaiwanFuturesInstitutionalInvestors", "TX", start, now().strftime("%Y-%m-%d"))
        out = {}
        for who in ("外資", "投信", "自營商"):
            x = f[f["institutional_investors"] == who].sort_values("date")
            net = x["long_open_interest_balance_volume"] - x["short_open_interest_balance_volume"]
            if len(net):
                out[who] = {"date": x["date"].iloc[-1], "net_oi": int(net.iloc[-1]),
                            "chg5": int(net.iloc[-1] - net.iloc[-6]) if len(net) > 5 else None}
        m["futures_oi"] = out
    except Exception as e:
        m["futures_oi_error"] = str(e)[:200]
    try:
        from ttl.sources import twse
        rows = []
        for back in range(0, 12):
            d = (now() - timedelta(days=back)).strftime("%Y%m%d")
            js = twse.get_json("fund/BFI82U", {"dayDate": d, "type": "day"})
            if js.get("data"):
                tot = {r[0]: float(str(r[3]).replace(",", "")) for r in js["data"]}
                rows.append({"date": d, **{k: round(v / 1e8, 1) for k, v in tot.items()}})
            if len(rows) >= 5:
                break
        m["cash_flows_億"] = rows
    except Exception as e:
        m["cash_flows_error"] = str(e)[:200]
    try:
        from ttl.sources import yahoo
        g = {}
        for sym, name in (("^SOX", "費半"), ("^IXIC", "那斯達克"), ("^VIX", "VIX"), ("TWD=X", "美元兌台幣"),
                          ("^TNX", "美債10年"), ("TSM", "台積電ADR")):
            s = yahoo.fetch_daily(sym, "3mo")
            cl = s["close"]
            g[name] = {"date": s["date"].iloc[-1], "close": round(float(cl.iloc[-1]), 2),
                       "chg1_pct": round(100 * float(cl.iloc[-1] / cl.iloc[-2] - 1), 2),
                       "chg20_pct": round(100 * float(cl.iloc[-1] / cl.iloc[-21] - 1), 2) if len(cl) > 21 else None}
        m["global"] = g
    except Exception as e:
        m["global_error"] = str(e)[:200]
    MON.parent.mkdir(exist_ok=True)
    MON.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    return m


def factor_score(m: dict) -> dict:
    """ON2 綜合分數（2026-12-18 依 2018-07～2026-12 研究訂定，屬樣本內，需前瞻驗證）：
    +1 外資台指期淨部位 5 日回補 > 5,000 口；+1 投信 5 日加多 > 3,000 口；+1 VIX 收盤 > 25；
    +1 昨晚費半 < −2%；−1 昨晚費半 > +2%。分數 ≥ 1 → 做多；ON1 多頭且分數 ≥ 0 → 做多；其餘空手。"""
    f, g = m.get("futures_oi", {}), m.get("global", {})
    items = []
    fi5 = (f.get("外資") or {}).get("chg5")
    it5 = (f.get("投信") or {}).get("chg5")
    vix = (g.get("VIX") or {}).get("close")
    sox = (g.get("費半") or {}).get("chg1_pct")
    sc = 0
    if fi5 is not None and fi5 > 5000:
        sc += 1; items.append(f"外資期貨5日回補 {fi5:+,} 口 +1")
    if it5 is not None and it5 > 3000:
        sc += 1; items.append(f"投信期貨5日加多 {it5:+,} 口 +1")
    if vix is not None and vix > 25:
        sc += 1; items.append(f"VIX {vix} > 25 +1")
    if sox is not None and sox < -2:
        sc += 1; items.append(f"昨晚費半 {sox}% 大跌 +1")
    if sox is not None and sox > 2:
        sc -= 1; items.append(f"昨晚費半 {sox}% 大漲 −1（歷史上大漲後隔夜反而偏弱）")
    missing = [k for k, v in (("外資", fi5), ("投信", it5), ("VIX", vix), ("費半", sox)) if v is None]
    return {"score": sc, "items": items or ["無加減分項目"], "missing": missing}


def hmm_high_vol(tx) -> dict | None:
    """ON2-D 防守版：兩狀態高斯隱藏馬可夫模型（hmmlearn）判斷目前是否處於高波動狀態。
    以 2010 起台指期日報酬配適，取最後一天的狀態。研究（2020～2026 逐月重配、樣本外）：
    ON2 且低波動才做 → 最大回撤 −8.6%／−9.2%／−10.4%（ON2 為 −22%／−10%／−15%），但報酬也較低。"""
    try:
        import numpy as np
        from hmmlearn.hmm import GaussianHMM
        r = (tx["close"].diff() / tx["raw_close"].shift()).dropna()
        r = r[tx["date"].iloc[r.index] >= "2010-01-01"].values.reshape(-1, 1)
        hm = GaussianHMM(n_components=2, covariance_type="full", n_iter=200, random_state=0).fit(r)
        hi = int(np.argmax(hm.covars_.ravel()))
        st = hm.predict(r)
        vol = float(np.sqrt(hm.covars_.ravel()[st[-1]]) * 100)
        return {"high_vol": bool(st[-1] == hi), "state_daily_vol_pct": round(vol, 2)}
    except Exception as e:
        return {"error": str(e)[:120]}


def lock(tx, m=None):
    st = trend_state(tx)
    today = now().strftime("%Y-%m-%d")
    if today <= st["based_on"]:
        print("今天日盤資料已存在或日期異常，略過鎖定")
        return None
    if any(r["trade_date"] == today for r in rj(LOCKS)):
        print("今天已鎖定")
        return None
    t = now()
    rec = {"id": f"{VERSION}-{today}", "version": VERSION, "trade_date": today,
           "action": "做多1口微台" if st["up"] else "空手", **st,
           **({"on2": (lambda fs: {**fs, "action": "做多1口微台" if (fs["score"] >= 1 or (st["up"] and fs["score"] >= 0)) else "空手"})(factor_score(m))} if m else {}),
           "hmm": hmm_high_vol(tx),
           "locked_at": t.isoformat(timespec="seconds"),
           "status": "locked" if t.hour * 60 + t.minute < 13 * 60 + 40 else "late"}
    aj(LOCKS, rec)
    print("鎖定", rec)
    return rec


def score(tx):
    done = {r["id"] for r in rj(SCORES)}
    for f in rj(LOCKS):
        if f["id"] in done:
            continue
        on1 = f["action"] != "空手"
        on2 = (f.get("on2") or {}).get("action", "空手") != "空手"
        day = tx[tx["date"] == f["trade_date"]]
        nxt = tx[tx["date"] > f["trade_date"]]
        if day.empty and not nxt.empty:
            aj(SCORES, {"id": f["id"], "trade_date": f["trade_date"], "pnl_pts": 0, "pnl_ntd": 0, "note": "休市", "counted": False})
            continue
        if day.empty or nxt.empty:
            continue
        d0, d1 = day.iloc[0], nxt.iloc[0]
        entry = float(d0["raw_close"])
        exit_ = entry + float(d1["open"] - d0["close"])      # 換月調整後的價差，換月日也正確
        pts = exit_ - entry - COST_PTS
        aj(SCORES, {"id": f["id"], "trade_date": f["trade_date"], "exit_date": d1["date"], "entry": entry,
                    "exit": round(exit_), "pnl_pts": round(pts) if on1 else 0, "pnl_ntd": round(pts * MULT) if on1 else 0,
                    "on2_pnl_ntd": (round(pts * MULT) if on2 else 0) if "on2" in f else None,
                    "note": "" if on1 else "空手", "counted": f["status"] == "locked"})


def page(tx, m):
    e = lambda x: html.escape(str(x))  # noqa: E731
    st = m["trend"]
    locks = rj(LOCKS)
    sc = {r["id"]: r for r in rj(SCORES)}
    cur = locks[-1] if locks else None
    trades = [sc[r["id"]] for r in locks if r["id"] in sc and r["action"] != "空手" and sc[r["id"]].get("counted", True)]
    t2 = [sc[r["id"]] for r in locks if r["id"] in sc and (r.get("on2") or {}).get("action", "空手") != "空手" and sc[r["id"]].get("counted", True)]
    tot2 = sum(t.get("on2_pnl_ntd") or 0 for t in t2)
    tot = sum(t["pnl_ntd"] for t in trades)
    wins = sum(1 for t in trades if t["pnl_ntd"] > 0)
    color = "#c0392b" if st["up"] else "#555"
    today_rec = cur if cur and cur["trade_date"] == now().strftime("%Y-%m-%d") else None
    if today_rec and today_rec.get("on2"):
        act = "主判斷 ON2：" + today_rec["on2"]["action"] + "｜ON1：" + today_rec["action"]
    elif today_rec:
        act = "ON1：" + today_rec["action"]
    else:
        act = "下一交易日 12:20 判斷（ON1 趨勢目前：" + ("多頭" if st["up"] else "非多頭") + "）"
    oi = m.get("futures_oi", {})
    oi_rows = "".join(f"<tr><td>{e(k)}</td><td>{e(v['net_oi'])}</td><td>{e(v['chg5'])}</td><td>{e(v['date'])}</td></tr>" for k, v in oi.items())
    cf = m.get("cash_flows_億", [])
    cf_rows = "".join(f"<tr><td>{e(r['date'])}</td>" + "".join(f"<td>{e(v)}</td>" for k, v in r.items() if k != 'date') + "</tr>" for r in cf)
    cf_head = "".join(f"<th>{e(k)}</th>" for k in (cf[0].keys() if cf else []) if k != "date")
    gl = m.get("global", {})
    gl_rows = "".join(f"<tr><td>{e(k)}</td><td>{e(v['close'])}</td><td>{e(v['chg1_pct'])}%</td><td>{e(v['chg20_pct'])}%</td><td>{e(v['date'])}</td></tr>" for k, v in gl.items())
    o2 = (cur or {}).get("on2")
    on2html = (f"<hr><div class='s'>ON2 綜合判斷（籌碼＋國際，影子紀錄，待前瞻驗證）</div><div style='font-size:22px;font-weight:700'>{e(o2['action'])}｜分數 {e(o2.get('score','—'))}</div>"
               f"<div class='s'>{e('；'.join(o2.get('items',[])))}{'｜缺資料：' + e('、'.join(o2['missing'])) if o2.get('missing') else ''}</div>") if o2 else ""
    hm = (cur or {}).get("hmm") or {}
    if o2 and "high_vol" in hm:
        d_act = o2["action"] if not hm["high_vol"] else "空手"
        on2html += f"<div class='s'>ON2-D 防守版（高波動狀態一律空手）：<b>{e(d_act)}</b>｜目前{'高' if hm['high_vol'] else '低'}波動狀態（日波動約 {e(hm['state_daily_vol_pct'])}%）</div>"
    lb = rj(ROOT / "ledger" / "laoba.jsonl")
    lb_live = [r for r in lb if r["date"] >= "2026-12-21"]
    lbrows = "".join(f"<tr><td>{e(r['date'])}</td><td>{e(r['trend'])}</td><td>{len(r['trades'])}</td><td>{r['ntd']:+,}</td></tr>" for r in reversed(lb[-10:]))
    lbhtml = (f"<div class='card'><b>LB1 老巴式盤中（影子模擬，1 口微台，扣 8 點）</b>：前瞻 {len(lb_live)} 天，累計 {sum(r['ntd'] for r in lb_live):+,} 元"
              f"｜含 12/18 前回補共 {len(lb)} 天，累計 {sum(r['ntd'] for r in lb):+,} 元"
              f"<table><tr><th>日期</th><th>方向</th><th>筆數</th><th>損益（元）</th></tr>{lbrows}</table></div>") if lb else ""
    hist = "".join(f"<tr><td>{e(r['trade_date'])}</td><td>{e(r['action'])}</td><td>{e(sc.get(r['id'], {}).get('pnl_ntd', '待計'))}</td></tr>" for r in reversed(locks[-30:]))
    out = f"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>台指 過夜順勢與市場體質</title><style>body{{font-family:-apple-system,"Noto Sans TC","Microsoft JhengHei",sans-serif;max-width:760px;margin:0 auto;padding:16px;background:#fafafa;color:#222}}
.hero{{border:3px solid {color};border-radius:12px;padding:14px;background:#fff;margin-bottom:12px;line-height:1.7}} .big{{font-size:34px;font-weight:700;color:{color}}}
.card{{background:#fff;border-radius:10px;padding:12px 16px;margin-bottom:12px}} table{{width:100%;border-collapse:collapse;font-size:13px}} td,th{{border-bottom:1px solid #eee;padding:5px;text-align:center}} .s{{font-size:13px;color:#777}}</style></head><body>
<h1 style="font-size:21px">台指 過夜順勢（ON1）與市場體質</h1><div class="s"><a href="dashboard.html">→ 完整投資儀表板（圖表、法人部位、策略績效）</a></div>
<div class="hero"><div class="s">今晚部位（12:50 鎖定；13:40～13:45 進場，隔天 08:45 開盤出場）</div><div class="big">{e(act)}</div>
<div>趨勢：{'多頭（收盤 > 200 日線 且 20 日線 > 60 日線）' if st['up'] else '非多頭 → 空手'}｜台指期 {e(st['close'])}｜200 日線 {e(st['ma200'])}（{e(st['vs_ma200_pct'])}%）｜20／60 日線 {e(st['ma20'])}／{e(st['ma60'])}｜距高點 {e(st['from_peak_pct'])}%</div>
<div class="s">依據 {e(st['based_on'])} 收盤</div>
{on2html}</div>
<div class="card"><b>前瞻實績（1 口微台，已扣 {COST_PTS} 點成本）</b>：{len(trades)} 筆，勝 {wins} 筆，累計 {tot:+,} 元｜ON2 影子：{len(t2)} 筆，累計 {tot2:+,} 元
<div class="s">歷史回測（每晚平均，占合約價值）：2010–19 +0.008%｜2020–23 +0.076%｜2024–26 +0.073%；最差一晚 −6.4%。</div></div>
{lbhtml}
<div class="card"><b>期貨三大法人淨未平倉（口）</b><table><tr><th>身分</th><th>淨部位</th><th>5 日變化</th><th>日期</th></tr>{oi_rows or '<tr><td colspan=4>暫無</td></tr>'}</table></div>
<div class="card"><b>現貨三大法人買賣超（億元）</b><table><tr><th>日期</th>{cf_head}</tr>{cf_rows or '<tr><td>暫無</td></tr>'}</table></div>
<div class="card"><b>國際指標</b><table><tr><th>項目</th><th>收盤</th><th>1 日</th><th>20 日</th><th>日期</th></tr>{gl_rows or '<tr><td colspan=5>暫無</td></tr>'}</table></div>
<div class="card"><b>最近 30 天</b><table><tr><th>日期</th><th>部位</th><th>損益（元）</th></tr>{hist or '<tr><td colspan=3>尚無</td></tr>'}</table></div>
<div class="card s">籌碼與國際指標目前只作觀測與紀錄；要經前瞻資料證明有效，才會納入規則。個人研究紀錄，不是投資建議。更新：{e(now().strftime('%Y-%m-%d %H:%M'))}</div>
</body></html>"""
    PAGE.write_text(out, encoding="utf-8")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "lock"
    tx = data.load(refresh=True)
    m = monitor(tx)
    if mode == "lock":
        score(tx)
        lock(tx, m)
    else:
        score(tx)
    page(tx, m)


if __name__ == "__main__":
    main()
