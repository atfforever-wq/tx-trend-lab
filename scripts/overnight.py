"""ON1 過夜順勢（台指期／微台）＋市場體質觀測。

規則（SPEC 第 12 節，2026-12-18 凍結）：
  前一交易日收盤：台指期 > 200 日線，且 20 日線 > 60 日線 → 當天 13:40～13:45 買 1 口微台，隔天 08:45 開盤賣出。
  不符合 → 空手。不做空。
  python scripts/overnight.py lock    台北 12:50：鎖定今晚部位，追加 ledger/overnight.jsonl
  python scripts/overnight.py score   台北 17:20：計分（進場＝當天日盤收盤，出場＝下一交易日開盤），追加 ledger/overnight_scores.jsonl
兩種模式都會更新 docs/monitor.json（首頁開啟時會讀取）。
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

from ttl import data, market_calendar as cal, quality as Q, runlog  # noqa: E402

TPE = timezone(timedelta(hours=8))
LOCKS = ROOT / "ledger" / "overnight.jsonl"
SCORES = ROOT / "ledger" / "overnight_scores.jsonl"
MON = ROOT / "docs" / "monitor.json"
TICKS = ROOT / "data" / "tx_1min_v2"   # 期交所逐筆成交轉的 1 分 K，用來核對日線
WAIT_UNTIL = 12 * 60  # 資料異常時，12:00 前先不鎖定、等下一次排程重試；之後鎖定為「禁止操作」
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


GLOBAL = (("^SOX", "費半"), ("^IXIC", "那斯達克"), ("^VIX", "VIX"), ("TWD=X", "美元兌台幣"), ("^TNX", "美債10年"), ("TSM", "台積電ADR"))


def monitor(tx: pd.DataFrame) -> dict:
    """市場資料與品質檢查。單一來源失敗只影響該項，不拖累其他項目；結果寫入 m["quality"]。"""
    t = now()
    today, exp_tw, exp_us = t.strftime("%Y-%m-%d"), cal.expected_tw_date(t), cal.expected_us_date(t)
    m = {"time": t.isoformat(timespec="minutes"), "trend": trend_state(tx)}
    latest, second, twse_days = {"台指期": str(tx["date"].iloc[-1])}, {}, []
    iss = Q.check_series("台指期", tx, exp_tw, "tw", today)
    a, second["台指期"] = Q.check_tx_ticks(tx, TICKS)
    iss += a
    try:
        from fetch_chips import get
        start = (t - timedelta(days=40)).strftime("%Y-%m-%d")
        f = get("TaiwanFuturesInstitutionalInvestors", "TX", start, today)
        out = {}
        iss += Q.check_chips(f, exp_tw)
        for who in ("外資", "投信", "自營商"):
            x = f[f["institutional_investors"] == who].sort_values("date")
            net = x["long_open_interest_balance_volume"] - x["short_open_interest_balance_volume"]
            if len(net):
                out[who] = {"date": x["date"].iloc[-1], "net_oi": int(net.iloc[-1]),
                            "chg5": int(net.iloc[-1] - net.iloc[-6]) if len(net) > 5 else None}
                latest[who] = str(out[who]["date"])
        m["futures_oi"] = out
    except Exception as e:
        m["futures_oi_error"] = str(e)[:200]
        iss += [Q.issue(w, "fetch", "block", f"下載失敗：{type(e).__name__}") for w in ("外資", "投信")]
    try:
        from ttl.sources import twse
        rows = []
        for back in range(0, 18):
            d = (t - timedelta(days=back)).strftime("%Y%m%d")
            js = twse.get_json("fund/BFI82U", {"dayDate": d, "type": "day"})
            if js.get("data"):
                tot = {r[0]: float(str(r[3]).replace(",", "")) for r in js["data"]}
                rows.append({"date": d, **{k: round(v / 1e8, 1) for k, v in tot.items()}})
            if len(rows) >= 8:          # 多抓幾天，用來判斷缺漏日是不是臨時休市
                break
        m["cash_flows_億"] = rows[:5]
        twse_days = [f"{r['date'][:4]}-{r['date'][4:6]}-{r['date'][6:]}" for r in rows]
        if rows:
            latest["現貨買賣超"] = twse_days[0]
        if not rows or twse_days[0] < exp_tw:
            iss.append(Q.issue("現貨買賣超", "stale", "warn", f"最新 {twse_days[0] if rows else '無'}，應有 {exp_tw}"))
    except Exception as e:
        m["cash_flows_error"] = str(e)[:200]
        iss.append(Q.issue("現貨買賣超", "fetch", "warn", f"下載失敗：{type(e).__name__}"))
    from ttl.sources import second as S2, yahoo
    g = {}
    for sym, name in GLOBAL:
        us = sym != "TWD=X"
        try:
            s = yahoo.fetch_checked(sym, "3mo") if us else yahoo.fetch_daily(sym, "3mo").dropna(subset=["close"]).reset_index(drop=True)
            if us:
                s, cut = Q.drop_unfinished(s, t)
                if cut:
                    iss.append(Q.issue(name, "unfinished", "info", f"{cut} 尚未收盤，不採用"))
            cl = s["close"]
            ok = yahoo.last_step_ok(s) if us else len(s) > 1   # 前一交易日缺列時不輸出 1 日漲跌，避免跨兩天
            g[name] = {"date": s["date"].iloc[-1], "close": round(float(cl.iloc[-1]), 2),
                       "chg1_pct": round(100 * float(cl.iloc[-1] / cl.iloc[-2] - 1), 2) if ok else None,
                       "chg20_pct": round(100 * float(cl.iloc[-1] / cl.iloc[-21] - 1), 2) if len(cl) > 21 else None}
            latest[name] = str(g[name]["date"])
            iss += Q.check_series(name, s, exp_us if us else (t - timedelta(days=5)).strftime("%Y-%m-%d"), "us" if us else "fx", today)
            if name == "費半":
                iss += Q.check_change(name, g[name]["chg1_pct"], s)
                v, by = S2.sox_change(g[name]["date"])
                a, second[name] = Q.second_result(name, g[name]["chg1_pct"], v, g[name]["date"], by)
                iss += a
            if name == "VIX":
                a, second[name] = Q.second_result(name, g[name]["close"], S2.vix_close(g[name]["date"]), g[name]["date"], "Cboe 官方")
                iss += a
        except Exception as e:
            iss.append(Q.issue(name, "fetch", Q._lv(name), f"下載失敗：{type(e).__name__}"))
    m["global"] = g
    m["quality"] = Q.verdict(iss, t, latest, second, twse_days)
    import webpage
    m = webpage.clean(m)          # NaN 改成 None，網頁才能解析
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
    missing = [k for k, v in (("外資", fi5), ("投信", it5), ("VIX", vix), ("費半", sox)) if v is None or v != v]   # v != v：NaN 也算缺資料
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
        if len(r) < 500:  # 稽核新增：樣本不足時不輸出狀態（原程式 2 筆資料也會給出判斷）
            return {"error": f"樣本不足（{len(r)} 筆 < 500）"}
        hm = GaussianHMM(n_components=2, covariance_type="full", n_iter=200, random_state=0).fit(r)
        hi = int(np.argmax(hm.covars_.ravel()))
        st = hm.predict(r)
        vol = float(np.sqrt(hm.covars_.ravel()[st[-1]]) * 100)
        return {"high_vol": bool(st[-1] == hi), "state_daily_vol_pct": round(vol, 2)}
    except Exception as e:
        return {"error": str(e)[:120]}


def hmm_filtered(tx) -> dict | None:
    """稽核新增（ON-STRATEGY-AUDIT-01）：與 hmm_high_vol 同資料、同配適，但以正向演算法計算
    P(S_t | X_1..X_t)（不使用 Viterbi 全序列解碼），並記錄可追溯的模型資訊。只記錄，不改變 ON2-D 判斷。"""
    try:
        import hashlib
        import numpy as np
        from hmmlearn.hmm import GaussianHMM
        from scipy.stats import norm
        r = (tx["close"].diff() / tx["raw_close"].shift()).dropna()
        dates = tx["date"].iloc[r.index]
        r = r[dates >= "2010-01-01"]
        x = r.values
        if len(x) < 500:
            return {"error": f"樣本不足（{len(x)} 筆 < 500）"}
        hm = GaussianHMM(n_components=2, covariance_type="full", n_iter=200, random_state=0).fit(x.reshape(-1, 1))
        v = hm.covars_.ravel(); hi = int(np.argmax(v)); mu, sd = hm.means_.ravel(), np.sqrt(v)
        a = hm.startprob_ * norm.pdf(x[0], mu, sd); a /= a.sum()
        for xi in x[1:]:
            a = (a @ hm.transmat_) * norm.pdf(xi, mu, sd); a /= a.sum()
        params = {"means": mu.round(6).tolist(), "vols": sd.round(6).tolist(), "trans": hm.transmat_.round(6).tolist()}
        return {"p_high": round(float(a[hi]), 4), "high_vol_filtered": bool(a[hi] > 0.5),
                "train_start": str(tx["date"].iloc[r.index[0]]), "data_cutoff": str(tx["date"].iloc[-1]),
                "n_obs": int(len(x)), "random_state": 0, "converged": bool(hm.monitor_.converged),
                "params_hash": hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:16],
                "model": "GaussianHMM(2,full) forward-filter v1"}
    except Exception as e:
        return {"error": str(e)[:120]}


def us_freshness(m, prev_lock) -> dict:
    """稽核新增：美股資料是否為「新的一個交易日」。美國假日時 yfinance 最後一列仍是前一次已用過的收盤，
    原 factor_score 會重複採用同一個費半漲跌（歷史上 72 個交易日、8 次改變 ON2 決策）。只記錄，不改 ON2。"""
    g = (m or {}).get("global", {})
    cur = {k: (g.get(k) or {}).get("date") for k in ("費半", "VIX")}
    prev = ((prev_lock or {}).get("on2") or {}).get("us_dates") or {}
    return {"us_dates": cur, "sox_stale": bool(cur.get("費半") and cur.get("費半") == prev.get("費半"))}


def lock(tx, m=None):
    st = trend_state(tx)
    today = now().strftime("%Y-%m-%d")
    if not cal.is_tw_trading(today):
        print("今天台股休市，不鎖定")
        return None
    if today <= st["based_on"]:
        print("今天日盤資料已存在或日期異常，略過鎖定")
        return None
    if any(r["trade_date"] == today for r in rj(LOCKS)):
        print("今天已鎖定")
        return None
    t = now()
    q = (m or {}).get("quality")
    valid = bool(q and q["ok"])
    if not valid and t.hour * 60 + t.minute < WAIT_UNTIL:
        print("資料異常，先不鎖定，等下一次重試：", "；".join(Q.reasons(q)))
        return {"waiting": True, "reasons": Q.reasons(q)}
    rec = {"id": f"{VERSION}-{today}", "version": VERSION, "trade_date": today,
           "action": "做多1口微台" if st["up"] else "空手", **st,
           **({"on2": (lambda fs: {**fs, "action": "做多1口微台" if (fs["score"] >= 1 or (st["up"] and fs["score"] >= 0)) else "空手"})(factor_score(m))} if m else {}),
           "hmm": hmm_high_vol(tx),
           "hmm_v2": hmm_filtered(tx),
           "locked_at": t.isoformat(timespec="seconds"),
           "status": "locked" if t.hour * 60 + t.minute < 13 * 60 + 40 else "late"}
    if rec.get("on2"):
        traded = set(tx["date"])
        prev = next((r for r in reversed(rj(LOCKS)) if r["trade_date"] in traded), None)   # 略過台股休市日的自動鎖定，避免誤標舊資料
        rec["on2"].update(us_freshness(m, prev))
    hm = rec.get("hmm") or {}
    rec["on2d_action"] = ("做多1口微台" if (rec.get("on2") or {}).get("action") == "做多1口微台"
                          and hm.get("high_vol") is False else "空手") if rec.get("on2") and "high_vol" in hm else None
    # 資料品質關卡：不改規則結果（原判斷保留在 on2d_raw），但資料不可信時一律禁止操作
    rec["on2d_raw"] = rec["on2d_action"]
    why = Q.reasons(q) + ([] if rec["on2d_raw"] else ["高波動判斷或 ON2 資料缺漏"])
    rec["signal_valid"] = valid and rec["on2d_raw"] is not None
    rec["block_reasons"] = [] if rec["signal_valid"] else why
    rec["quality"] = {"level": q["level"], "warnings": Q.reasons(q, "warn"), "second": q["second"], "latest": q["latest"]} if q else None
    if not rec["signal_valid"]:
        rec["on2d_action"] = "空手"
    aj(LOCKS, rec)
    chain_decision(rec, tx)
    print("鎖定", rec)
    return rec


def score(tx):
    done = {r["id"] for r in rj(SCORES)}
    for f in rj(LOCKS):
        if f["id"] in done:
            continue
        on1 = f["action"] != "空手"
        on2 = (f.get("on2") or {}).get("action", "空手") != "空手"
        hmf = f.get("hmm") or {}
        on2d = on2 and hmf.get("high_vol") is False   # ON2-D：ON2 做多且非高波動（與 12:37 判讀口徑一致）
        bad = f.get("signal_valid") is False           # 資料異常的晚上：鎖定當時就決定不計分，不是看結果後排除
        on2d = on2d and not bad
        counted = f["status"] == "locked" and not bad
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
                    "on2d_pnl_ntd": (round(pts * MULT) if on2d else 0) if ("on2" in f and "high_vol" in hmf) else None,
                    "hold_days": (pd.Timestamp(d1["date"]) - pd.Timestamp(d0["date"])).days,
                    "exit_roll": bool(d0.get("contract_date") != d1.get("contract_date")),
                    "note": ("資料異常，不計分" if bad else "" if on1 else "空手"), "counted": counted})
        chain_result(f, entry, exit_, pts, counted)


def _params_hash() -> str:
    import hashlib
    src = (Path(__file__).read_text(encoding="utf-8"))
    return hashlib.sha256(src.encode("utf-8")).hexdigest()[:16]


def _data_version(tx) -> str:
    import hashlib
    tail = tx.tail(250)[["date", "open", "close", "raw_close"]].to_csv(index=False)
    return hashlib.sha256(tail.encode("utf-8")).hexdigest()[:16]


def chain_decision(rec, tx):
    """稽核新增：寫入不可回寫雜湊鏈（ledger/forward_chain.jsonl）。失敗不影響原鎖定。"""
    try:
        from ttl import forward_ledger as fl
        o2 = rec.get("on2") or {}
        fl.append({"id": f"D-{rec['trade_date']}", "type": "decision", "trade_date": rec["trade_date"],
                   "decided_at": rec["locked_at"], "status": rec["status"], "data_cutoff": rec["based_on"],
                   "model_version": "ON1/ON2/ON2-D v2026-12-18", "params_hash": _params_hash(),
                   "data_version": _data_version(tx),
                   "signals": {"on1_up": rec["up"], "close": rec["close"], "ma20": rec["ma20"], "ma60": rec["ma60"],
                               "ma200": rec["ma200"], "on2_score": o2.get("score"), "on2_items": o2.get("items"),
                               "on2_missing": o2.get("missing"), "us_dates": o2.get("us_dates"),
                               "sox_stale": o2.get("sox_stale"), "signal_valid": rec.get("signal_valid"),
                               "block_reasons": rec.get("block_reasons"), "hmm": rec.get("hmm"), "hmm_v2": rec.get("hmm_v2")},
                   "decision": {"on1": "做多" if rec["action"] != "空手" else "空手",
                                "on2": ("做多" if o2.get("action", "空手") != "空手" else "空手") if o2 else None,
                                "on2d": ("做多" if rec.get("on2d_action") == "做多1口微台" else "空手") if rec.get("on2d_action") else None},
                   "planned": {"entry": "當日 13:45 日盤收盤價（模擬）", "exit": "下一交易日 08:45 開盤價（模擬）",
                               "cost_pts_basic": round(2 * 0.00002 * rec["close"] + 3 + 2, 2)}})
    except Exception as e:  # noqa: BLE001
        print("forward_chain 寫入失敗：", e)


def chain_result(f, entry, exit_, pts_after8, counted):
    try:
        from ttl import forward_ledger as fl
        did = f"D-{f['trade_date']}"
        if not any(r.get("id") == did for r in fl.read()):
            return
        gross = pts_after8 + COST_PTS
        basic = gross - (2 * 0.00002 * entry + 3 + 2)
        fl.append({"id": f"R-{f['trade_date']}", "type": "result", "result_of": did,
                   "result": {"entry": entry, "exit": round(exit_), "gross_pts": round(gross, 1),
                              "ret_net_basic": basic / entry, "counted": bool(counted)}})
    except Exception as e:  # noqa: BLE001
        print("forward_chain 結果寫入失敗：", e)


def page(tx, m):
    """更新網頁用資料（docs/monitor.json 的 site 欄位）；舊網址轉到首頁。"""
    import webpage
    webpage.write_monitor_site(m, MON)
    webpage.write_redirect("trend.html", MON.parent)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "lock"
    with runlog.Run("overnight", mode, now=now) as R:
        tx = data.load(refresh=True)
        m = monitor(tx)
        q = m["quality"]
        R.rec["data_latest"], R.rec["data_updated"] = q["latest"], q["latest"].get("台指期") == q["expected"]["台股"]
        if q["issues"]:
            R.rec["quality"] = {"level": q["level"], "issues": [i for i in q["issues"] if i["level"] != "info"]}
        if not q["ok"]:
            R.problem("；".join(Q.reasons(q)), affects=True)
        score(tx)
        if mode == "lock":
            r = lock(tx, m)
            R.note("資料異常，等下一次重試" if (r or {}).get("waiting") else f"鎖定 {r['on2d_action']}" if r else "沒有新增鎖定")
        page(tx, m)


if __name__ == "__main__":
    main()
