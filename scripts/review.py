"""每月因素體檢（系統的「學習」機制）：重新檢驗 ON2 各因素是否仍有效，輸出 reports/factor_review.md。

規則（避免過度調參）：
- 只檢驗已登記的因素，不臨時新增；新增因素要先寫進 SPEC 並以影子方式前瞻記錄。
- 每個因素看三段：2018-07 起全部、最近 12 個月、最近 3 個月；比較「因素出現時的過夜報酬」與「所有日子」。
- 最近 12 個月方向與長期相反且樣本 ≥ 20 → 標「警示」；連續 3 次月檢警示 → 建議停用（需 Neo 同意）。
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
COST = 8 / 38000


def load():
    d = pd.read_csv(ROOT / "data" / "tx_day.csv", parse_dates=["date"]).set_index("date")
    c, o, rc = d["close"], d["open"], d["raw_close"]
    on = (o.shift(-1) - c) / rc - COST
    ma200, ma20, ma60 = c.rolling(200).mean(), c.rolling(20).mean(), c.rolling(60).mean()
    up = ((c > ma200) & (ma20 > ma60)).shift(1)
    rd = lambda f: pd.read_csv(ROOT / "data" / f"{f}.csv", parse_dates=["date"]).set_index("date")["close"]  # noqa: E731
    sox = rd("sox").pct_change().reindex(d.index, method="ffill").shift(1)
    vix = rd("vix").reindex(d.index, method="ffill").shift(1)
    f = pd.read_csv(ROOT / "data" / "chips_fut_inst.csv", parse_dates=["date"])

    def net(w):
        x = f[f["institutional_investors"] == w].set_index("date")
        return (x["long_open_interest_balance_volume"] - x["short_open_interest_balance_volume"]).reindex(d.index)
    fi, it = net("外資"), net("投信")
    X = pd.DataFrame({"on": on, "up": up, "sox": sox, "vix": vix,
                      "fi5": (fi - fi.shift(5)).shift(1), "it5": (it - it.shift(5)).shift(1)}).dropna()
    return X["2018-07":]


FACTORS = {
    "外資期貨5日回補>5千口（+1）": lambda X: X.fi5 > 5000,
    "投信期貨5日加多>3千口（+1）": lambda X: X.it5 > 3000,
    "VIX>25（+1）": lambda X: X.vix > 25,
    "昨晚費半<−2%（+1）": lambda X: X.sox < -0.02,
    "昨晚費半>+2%（−1）": lambda X: X.sox > 0.02,
    "ON1 多頭趨勢": lambda X: X.up.astype(bool),
}
SIGN = {"昨晚費半>+2%（−1）": -1}


def main():
    X = load()
    end = X.index.max()
    wins = {"全部": X, "近12月": X[X.index > end - pd.DateOffset(months=12)], "近3月": X[X.index > end - pd.DateOffset(months=3)]}
    now = datetime.now(timezone(timedelta(hours=8)))
    lines = [f"# 因素月檢（{now:%Y-%m-%d}，資料至 {end.date()}）", "",
             "每格：因素出現時的過夜平均報酬（已扣成本）／次數；括號內為同期所有日子的平均。", "",
             "| 因素 | 全部 | 近 12 月 | 近 3 月 | 狀態 |", "|---|---|---|---|---|"]
    for name, fn in FACTORS.items():
        cells, edge = [], {}
        for k, w in wins.items():
            m = fn(w)
            r = w.on[m]
            base = w.on.mean()
            edge[k] = (r.mean() - base) if len(r) else np.nan
            cells.append(f"{100 * r.mean():+.3f}%／{len(r)}（{100 * base:+.3f}%）" if len(r) else "—")
        sgn = SIGN.get(name, 1)
        n12 = int(fn(wins["近12月"]).sum())
        warn = n12 >= 20 and np.sign(edge["近12月"]) == -sgn and np.sign(edge["全部"]) == sgn
        lines.append(f"| {name} | {cells[0]} | {cells[1]} | {cells[2]} | {'⚠️ 近期失效' if warn else '正常'} |")
    s = ((X.fi5 > 5000).astype(int) + (X.it5 > 3000).astype(int) + (X.vix > 25).astype(int)
         + (X.sox < -0.02).astype(int) - (X.sox > 0.02).astype(int))
    m2 = (s >= 1) | (X.up.astype(bool) & (s >= 0))
    lines += ["", "## 版本比較（每年平均，占合約價值）", "", "| 版本 | 2018-07～2021 | 2022～2023 | 2024 起 | 近 12 月 |", "|---|---|---|---|---|"]
    for nm, m in (("每天都做", pd.Series(True, index=X.index)), ("ON1", X.up.astype(bool)), ("ON2", m2)):
        r = X.on.where(m, 0)
        cell = lambda a, b: f"{100 * r[a:b].sum() / max(len(r[a:b]) / 245, 0.1):+.1f}%"  # noqa: E731
        last = r[r.index > end - pd.DateOffset(months=12)]
        lines.append(f"| {nm} | {cell('2018-07', '2021')} | {cell('2022', '2023')} | {cell('2024', '2099')} | {100 * last.sum():+.1f}% |")
    lines += ["", "說明：連續 3 次月檢出現「近期失效」的因素，才建議停用；停用或新增都要 Neo 同意並記入 SPEC。"]
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "factor_review.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
