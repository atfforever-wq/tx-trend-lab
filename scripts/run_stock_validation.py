"""台股當沖 S0 驗證：開發段、驗證段（保留段 2026 起，需 Neo 同意才開）。

  python scripts/run_stock_validation.py [--open-holdout]
輸出 reports/stocks_validation_<時間>.md 與 reports/stocks_latest.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402

from ttl import stocks as S  # noqa: E402

SEGMENTS = [("開發段", "20231001", "20241231"), ("驗證段", "20250101", "20251231"),
            ("保留段", "20260101", "20991231")]
SEEDS = [1, 2, 3, 4, 5]


def fmt(s: dict) -> str:
    if not s.get("n"):
        return "無交易"
    return (f"{s['n']} 筆｜每筆 {s['mean_pct']:+.3f}%｜勝率 {s['win']:.1%}｜獲利因子 {s['pf']:.2f}｜"
            f"p {s['p']:.3f}｜累計 {s['total_pct']:+.1f}%｜最大回撤 {s['maxdd_pct']:.1f}%｜"
            f"獲利月 {s['pos_months']:.0%}（{s['n_months']} 個月）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--open-holdout", action="store_true")
    a = ap.parse_args()
    panel = S.load_panel(ROOT)
    feat = S.features(panel)
    temp = S.market_temperature(panel["twii"], panel["breadth"])
    plist = S.punish_set(panel["punish"])
    now = datetime.now(timezone(timedelta(hours=8)))
    lines = [f"# 台股當沖 {S.PARAMS['version']} 驗證報告（{now:%Y-%m-%d %H:%M}）", "",
             f"- 資料：{feat['date'].min()}～{feat['date'].max()}，{feat['code'].nunique()} 檔，"
             f"{feat['date'].nunique()} 個交易日；處置股紀錄 {len(plist)} 筆",
             f"- 市場溫度分布：{temp['regime'].value_counts().to_dict()}",
             f"- 參數：{json.dumps(S.PARAMS, ensure_ascii=False)}", ""]
    out = {"version": S.PARAMS["version"], "time": now.isoformat(), "segments": {}}
    for name, st, en in SEGMENTS:
        if name == "保留段" and not a.open_holdout:
            lines.append(f"## {name}：未開啟（需 Neo 同意）")
            continue
        lines.append(f"## {name}（{st}～{en}）")
        seg = {}
        for label, cost in (("標準成本 0.25%", S.PARAMS["cost"]), ("壓力成本 0.35%", S.PARAMS["cost_stress"])):
            bt = S.backtest(feat, temp, plist, st, en, cost)
            s = S.summarize(bt.trades)
            rnd = [S.summarize(S.backtest(feat, temp, plist, st, en, cost, random_seed=k).trades) for k in SEEDS]
            base = {"mean_pct": float(np.mean([r["mean_pct"] for r in rnd if r.get("n")])) if any(r.get("n") for r in rnd) else 0.0}
            ok = S.passes(s, base)
            lines += [f"### {label}", f"- 原版 S0：{fmt(s)}",
                      f"- 隨機對照（同池同數量，5 次平均）：每筆 {base['mean_pct']:+.3f}%",
                      f"- 多／空：{s.get('by_side')}；出場分布：{s.get('by_result')}",
                      f"- 判定：{'✅ 通過' if ok else '❌ 未通過'}", ""]
            seg[label] = {"s0": s, "random_mean_pct": base["mean_pct"], "pass": ok}
            if label.startswith("標準"):
                g = bt.trades.groupby("regime")["ret"].agg(["count", "mean"]) if not bt.trades.empty else None
                if g is not None:
                    lines.append("- 依市場溫度：" + "；".join(f"{i} {int(r['count'])} 筆 {100*r['mean']:+.3f}%" for i, r in g.iterrows()))
                    lines.append("")
        out["segments"][name] = seg
    rp = ROOT / "reports"
    rp.mkdir(exist_ok=True)
    (rp / f"stocks_validation_{now:%Y%m%d_%H%M}.md").write_text("\n".join(lines), encoding="utf-8")
    (rp / "stocks_latest.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
