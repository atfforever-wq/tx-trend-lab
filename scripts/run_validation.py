"""歷史驗證主程式：判斷（J1/J2/J4）＋交易規則（S1/S2）逐日重播與分段計分，並輸出最新一日的判斷與掛單。

執行：python scripts/run_validation.py            （重新下載 FinMind 資料）
      python scripts/run_validation.py --cache    （用 data/tx_day.csv）
環境變數：COST_PTS（來回成本點數，預設 6）、OPEN_HOLDOUT=1（開啟保留段，需 Neo 同意）
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ttl import backtest, data, forecasts, indicators, strategies  # noqa: E402

TPE = timezone(timedelta(hours=8))
SEGMENTS = {"開發段": ("2010-01-01", "2019-12-31"),
            "驗證段": ("2020-01-01", "2023-12-31"),
            "保留段": ("2024-01-01", "2099-12-31")}
COST_PTS = float(os.environ.get("COST_PTS", "6"))
OPEN_HOLDOUT = os.environ.get("OPEN_HOLDOUT") == "1"


def load_sox(use_cache: bool):
    import pandas as pd
    path = ROOT / "data" / "sox.csv"
    if use_cache and path.exists():
        return pd.read_csv(path)
    from ttl.sources import yahoo
    df = yahoo.fetch_daily("^SOX", "max")
    path.parent.mkdir(exist_ok=True)
    df.to_csv(path, index=False)
    return df


def seg(df, name, col="date"):
    a, b = SEGMENTS[name]
    return df[(df[col] >= a) & (df[col] <= b)]


def main(use_cache: bool = False):
    raw = data.load(refresh=not use_cache)
    d = forecasts.add_forecasts(indicators.add_indicators(raw))
    sox = load_sox(use_cache)
    d = forecasts.add_sox(d, sox)
    names = ["開發段", "驗證段"] + (["保留段"] if OPEN_HOLDOUT else [])
    out = {"generated": datetime.now(TPE).isoformat(timespec="minutes"),
           "data": {"rows": len(d), "first": d["date"].iloc[0], "last": d["date"].iloc[-1],
                    "rolls": int(d["roll"].sum())},
           "cost_pts_round_trip": COST_PTS, "holdout_open": OPEN_HOLDOUT,
           "judgments": {}, "strategies": {}}

    # 判斷：J1、J4
    for key, hz in (("J1隔日方向", "1d"), ("J4五日方向", "5d")):
        out["judgments"][key] = {n: forecasts.score_direction(seg(d, n), hz) for n in names}
    # 判斷 v1.2：費半領先（beta、k 只在開發段估計）
    dev0 = seg(d, "開發段")
    beta = forecasts.fit_sox_beta(dev0)
    k_sox = forecasts.calibrate_k_sox(dev0, beta)
    out["judgments"]["J1v12費半隔日方向"] = {
        n: forecasts.score_direction_with(seg(d, n), forecasts.sox_call(seg(d, n)), "1d") for n in names}
    out["judgments"]["J2v12費半區間"] = {
        "beta": round(beta, 4), "k": k_sox,
        **{n: forecasts.score_range_sox(seg(d, n), beta, k_sox) for n in names}}
    # 判斷：J2（k 只在開發段校準）
    dev = seg(d, "開發段")
    k_atr, k_base = forecasts.calibrate_k(dev, "atr14"), forecasts.calibrate_k(dev, "range20")
    out["judgments"]["J2隔日區間"] = {
        "k_atr14": k_atr, "k_baseline_range20": k_base,
        **{n: {"model": forecasts.score_range(seg(d, n), "atr14", k_atr),
               "baseline": forecasts.score_range(seg(d, n), "range20", k_base)} for n in names}}

    # 交易規則
    all_trades = []
    for s in strategies.STRATEGIES:
        tr = backtest.simulate(d, s)
        all_trades.append(tr)
        res = {}
        for n in names:
            t = seg(tr, n, "entry_date") if len(tr) else tr
            summ = backtest.summarize(t, COST_PTS)
            res[n] = {**summ, "gross_only": backtest.summarize(t, 0).get("expectancy_net_pts"),
                      "verdict": backtest.passes(summ)}
        out["strategies"][s] = res

    # 最新一日：判斷與隔日掛單
    last = d.iloc[-1]
    status = {s: ("驗證段通過" if out["strategies"][s]["驗證段"]["verdict"]["pass"] else "未通過驗證")
              for s in strategies.STRATEGIES}
    orders = []
    for s, rule in strategies.STRATEGIES.items():
        o = rule(last)
        if o:
            od = o.to_dict()
            # 換算回實際合約報價（扣除換月調整）
            shift = float(last["close"] - last["raw_close"])
            for f in ("entry", "stop", "target"):
                od[f] = round(od[f] - shift)
            od["validation"] = status[s]
            orders.append(od)
    shift = float(last["close"] - last["raw_close"])
    out["latest"] = {
        "date": last["date"], "contract": last["contract_date"], "close": float(last["raw_close"]),
        "trend": last["trend"],
        "J1隔日方向": {1: "偏漲", -1: "偏跌", 0: "不判斷"}[int(last["call"])],
        "J2隔日區間_80%": [round(last["close"] - k_atr * last["atr14"] - shift),
                          round(last["close"] + k_atr * last["atr14"] - shift)],
        "orders": orders,
        "J1v12費半隔日方向": latest_sox_call(d, sox, out),
    }

    rep = ROOT / "reports"
    rep.mkdir(exist_ok=True)
    stamp = datetime.now(TPE).strftime("%Y%m%d_%H%M")
    (rep / f"validation_{stamp}.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (rep / "latest.json").write_text(
        json.dumps(out["latest"], ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    import pandas as pd
    pd.concat(all_trades).to_csv(rep / f"trades_{stamp}.csv", index=False, encoding="utf-8-sig")
    md = to_md(out, names)
    (rep / f"validation_{stamp}.md").write_text(md, encoding="utf-8")
    print(md)
    return out


def latest_sox_call(d, sox, out):
    """收盤後到隔天開盤前：若已有台股最後交易日當天（含）之後的美股收盤，給出下一交易日方向。"""
    last_tx = d["date"].iloc[-1]
    s = sox[["date", "close"]].copy()
    s["sret"] = s["close"].pct_change()
    later = s[s["date"] >= last_tx]
    passed = out["judgments"]["J1v12費半隔日方向"]["驗證段"].get("pass")
    if later.empty:
        return {"call": "等待今晚費半收盤（約台北時間 05:00）", "validation": "驗證段通過" if passed else "未通過驗證"}
    r = float(later["sret"].iloc[-1])
    return {"sox_date": later["date"].iloc[-1], "sox_return_pct": round(r * 100, 2),
            "call": "偏漲" if r > 0 else ("偏跌" if r < 0 else "不判斷"),
            "validation": "驗證段通過" if passed else "未通過驗證"}


def to_md(o, names):
    L = [f"# 歷史驗證報告　{o['generated']}", "",
         f"資料：{o['data']['first']} ～ {o['data']['last']}，{o['data']['rows']} 個交易日，換月 {o['data']['rolls']} 次。"
         f"來回成本假設 {o['cost_pts_round_trip']} 點。保留段：{'已開啟' if o['holdout_open'] else '鎖定中'}。", "",
         "## 一、方向判斷", "", "| 項目 | 段別 | 樣本 | 命中率 | 基準 | p 值 | 結果 |", "|---|---|---|---|---|---|---|"]
    for k in ("J1隔日方向", "J1v12費半隔日方向", "J4五日方向"):
        for n in names:
            r = o["judgments"][k][n]
            if r.get("n"):
                L.append(f"| {k} | {n} | {r['n']} | {r['hit_rate']:.1%} | {r['baseline']:.1%} | {r['p_value']} | {'✅' if r['pass'] else '❌'} |")
    j2 = o["judgments"]["J2隔日區間"]
    L += ["", "## 二、隔日區間（宣稱涵蓋 80%）", "", "| 段別 | 模型涵蓋率 | 模型平均寬度 | 基準涵蓋率 | 基準平均寬度 |", "|---|---|---|---|---|"]
    for n in names:
        m, b = j2[n]["model"], j2[n]["baseline"]
        L.append(f"| {n} | {m['coverage']:.1%} | {m['avg_width']:.0f} | {b['coverage']:.1%} | {b['avg_width']:.0f} |")
    j3 = o["judgments"]["J2v12費半區間"]
    L += ["", f"v1.2 費半調整中心（beta={j3['beta']}，k={j3['k']}）：" + "；".join(
        f"{n} 涵蓋率 {j3[n]['coverage']:.1%}、平均寬度 {j3[n]['avg_width']:.0f}" for n in names)]
    L += ["", "## 三、交易規則（1 口微台，扣成本）", "",
          "| 規則 | 段別 | 筆數 | 勝率 | 獲利因子 | 每筆淨期望(點) | p 值 | 淨利(元) | 最大回撤(點) | 獲利年度 | 結果 |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for s, res in o["strategies"].items():
        for n in names:
            r = res[n]
            if r.get("trades"):
                L.append(f"| {s} | {n} | {r['trades']} | {r['win_rate']:.0%} | {r['profit_factor']} | {r['expectancy_net_pts']} | "
                         f"{r['p_value']} | {r['total_net_ntd_1tmf']:,.0f} | {r['max_drawdown_pts']:.0f} | {r['years_positive']} | "
                         f"{'✅' if r['verdict']['pass'] else '❌'} |")
    lt = o["latest"]
    L += ["", f"## 四、最新判斷（{lt['date']} 收盤，{lt['contract']}，收 {lt['close']:.0f}）", "",
          f"- 趨勢狀態：{lt['trend']}", f"- 隔日方向：{lt['J1隔日方向']}",
          f"- 隔日 80% 區間：{lt['J2隔日區間_80%'][0]} ～ {lt['J2隔日區間_80%'][1]}",
          f"- 費半領先判斷（v1.2）：{lt['J1v12費半隔日方向'].get('call')}"
          + (f"（費半 {lt['J1v12費半隔日方向']['sox_date']} {lt['J1v12費半隔日方向']['sox_return_pct']}%）" if 'sox_date' in lt['J1v12費半隔日方向'] else "")
          + f"，{lt['J1v12費半隔日方向']['validation']}", ""]
    if lt["orders"]:
        L += ["| 規則 | 方向 | 觸價進場 | 停損 | 目標 | 最長持有 | 驗證狀態 |", "|---|---|---|---|---|---|---|"]
        for od in lt["orders"]:
            L.append(f"| {od['strategy']} | {'多' if od['side'] == 1 else '空'} | {od['entry']} | {od['stop']} | {od['target']} | {od['max_hold']} 日 | {od['validation']} |")
    else:
        L.append("- 隔日無掛單條件成立。")
    return "\n".join(L)


if __name__ == "__main__":
    main(use_cache="--cache" in sys.argv)
