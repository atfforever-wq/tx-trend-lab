"""ON-STRATEGY-AUDIT-01：獨立重建 ON1／ON2／ON2-D 的時點正確（point-in-time）歷史訊號與過夜損益。

原則
- 訊號只用「鎖定時（台北 07:30，交易日 t）」已存在的資料：台指期收盤至 t-1、法人籌碼至 t-1、美股收盤至美國日期 < t。
- 持有：t 日盤收盤（13:45）進場，下一個台指期交易日 t+1 開盤（08:45）出場。
- 損益：以換月調整序列的 open[t+1]-close[t] 計點數（與 scripts/overnight.py score() 相同口徑），
  另外標記「出場日換月」的晚上，供敏感度分析。
- 不修改任何原始門檻。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = ROOT / "audit" / "out"
OUT.mkdir(parents=True, exist_ok=True)

MULT = 10  # 微台每點 10 元


# ---------------------------------------------------------------- 資料
def load_tx() -> pd.DataFrame:
    d = pd.read_csv(DATA / "tx_day.csv", dtype={"contract_date": str})
    d["raw_open"] = d["open"] - (d["close"] - d["raw_close"])
    d["date"] = pd.to_datetime(d["date"])
    return d.reset_index(drop=True)


def load_night() -> pd.DataFrame:
    n = pd.read_csv(DATA / "tx_night.csv", dtype={"contract_date": str})
    n["date"] = pd.to_datetime(n["date"])  # 標籤＝所屬交易日（D-1 15:00～D 05:00），已於稽核中驗證
    return n


def load_us(name: str) -> pd.DataFrame:
    u = pd.read_csv(DATA / f"{name}.csv")
    u["date"] = pd.to_datetime(u["date"])
    u = u[u["close"] > 0].sort_values("date").reset_index(drop=True)
    u["chg1_pct"] = 100 * (u["close"] / u["close"].shift() - 1)
    return u


def chips_chg5() -> pd.DataFrame:
    c = pd.read_csv(DATA / "chips_fut_inst.csv")
    c = c[c["futures_id"] == "TX"]
    c["date"] = pd.to_datetime(c["date"])
    c["net"] = c["long_open_interest_balance_volume"] - c["short_open_interest_balance_volume"]
    p = c.pivot_table(index="date", columns="institutional_investors", values="net").sort_index()
    out = pd.DataFrame(index=p.index)
    out["fi_chg5"] = p["外資"] - p["外資"].shift(5)
    out["it_chg5"] = p["投信"] - p["投信"].shift(5)
    return out


# ---------------------------------------------------------------- 樣本
def overnight_frame() -> pd.DataFrame:
    tx = load_tx()
    f = pd.DataFrame({"date": tx["date"], "contract": tx["contract_date"], "raw_close": tx["raw_close"],
                      "close_adj": tx["close"]})
    f["next_date"] = tx["date"].shift(-1)
    f["next_contract"] = tx["contract_date"].shift(-1)
    f["pts"] = tx["open"].shift(-1) - tx["close"]          # 換月調整口徑
    f["ret"] = f["pts"] / tx["raw_close"]                   # 占合約價值
    f["hold_days"] = (f["next_date"] - f["date"]).dt.days
    f["exit_roll"] = f["next_contract"] != f["contract"]
    # 趨勢（ON1）：用 t-1 收盤（鎖定在 t 日早上）
    c = tx["close"]
    ma20, ma60, ma200 = c.rolling(20).mean(), c.rolling(60).mean(), c.rolling(200).mean()
    up = (c > ma200) & (ma20 > ma60)
    f["ma20_gt_close_prev"] = (c > ma20).shift(1)
    f["ma20_gt_60_prev"] = (ma20 > ma60).shift(1)
    f["above200_prev"] = (c > ma200).shift(1)
    f["on1"] = up.shift(1).fillna(False).astype(bool)
    # 已知日報酬（到 t-1）供波動與 HMM
    r = (tx["close"].diff() / tx["raw_close"].shift())
    f["r_prev"] = r.shift(1)
    tr = pd.concat([tx["high"] - tx["low"], (tx["high"] - tx["close"].shift()).abs(),
                    (tx["low"] - tx["close"].shift()).abs()], axis=1).max(axis=1)
    f["atr14_pct_prev"] = (tr.rolling(14).mean() / tx["raw_close"]).shift(1)
    f["rv20_prev"] = r.rolling(20).std().shift(1)
    f = f.dropna(subset=["pts"]).reset_index(drop=True)
    # 籌碼（至 t-1）
    ch = chips_chg5()
    f = pd.merge_asof(f.sort_values("date"), ch.reset_index().rename(columns={"date": "chip_date"}),
                      left_on="date", right_on="chip_date", allow_exact_matches=False)
    # 美股（美國日期 < t）
    for nm, col in (("vix", "vix"), ("sox", "sox")):
        u = load_us(nm)[["date", "close", "chg1_pct"]].rename(columns={"date": f"{col}_date", "close": f"{col}_close",
                                                                        "chg1_pct": f"{col}_chg1"})
        f = pd.merge_asof(f.sort_values("date"), u, left_on="date", right_on=f"{col}_date", allow_exact_matches=False)
    # 美股資料是否「新鮮」：前一個美股交易日是否已在上一個台股交易日用過（美國假日時會重複使用）
    f["sox_reused"] = f["sox_date"].eq(f["sox_date"].shift())
    return f


def on2_score(row, use_stale_us=True) -> float:
    if pd.isna(row["fi_chg5"]) or pd.isna(row["it_chg5"]):
        return np.nan
    sc = 0
    if row["fi_chg5"] > 5000: sc += 1
    if row["it_chg5"] > 3000: sc += 1
    vix, sox = row["vix_close"], row["sox_chg1"]
    if not use_stale_us and row["sox_reused"]:
        sox = np.nan
    if pd.notna(vix) and vix > 25: sc += 1
    if pd.notna(sox) and sox < -2: sc += 1
    if pd.notna(sox) and sox > 2: sc -= 1
    return sc


# ---------------------------------------------------------------- HMM
def _fit(r: np.ndarray, seed: int = 0):
    from hmmlearn.hmm import GaussianHMM
    hm = GaussianHMM(n_components=2, covariance_type="full", n_iter=200, random_state=seed).fit(r.reshape(-1, 1))
    return hm


def _aligned(hm):
    """語意對齊：回傳 (高波動狀態索引, 各狀態日波動%)。"""
    v = hm.covars_.ravel()
    return int(np.argmax(v)), np.sqrt(v) * 100


def forward_filter(hm, r: np.ndarray) -> np.ndarray:
    """P(S_t | X_1..X_t)：正向演算法（只用到當時資料）。"""
    from scipy.stats import norm
    mu, sd = hm.means_.ravel(), np.sqrt(hm.covars_.ravel())
    A, pi = hm.transmat_, hm.startprob_
    out = np.zeros((len(r), 2))
    a = pi * norm.pdf(r[0], mu, sd)
    a /= a.sum(); out[0] = a
    for i in range(1, len(r)):
        a = (a @ A) * norm.pdf(r[i], mu, sd)
        a /= a.sum(); out[i] = a
    return out


def hmm_paths(f: pd.DataFrame, start="2010-01-01") -> pd.DataFrame:
    """為每個交易日 t 產生「鎖定時」可得的高波動判斷（資料至 t-1）。
    方法：
      naive_full：全樣本一次配適＋Viterbi 全序列解碼（前視偏誤示範，不可用於交易）
      exp_filter：擴展窗口，每月初重配，正向濾波機率
      roll_filter：滾動 1,000 日窗口，每月重配，正向濾波
      fixed_filter：只用 2010～2017 配適一次，之後正向濾波
    """
    tx = load_tx()
    r = (tx["close"].diff() / tx["raw_close"].shift())
    s = pd.DataFrame({"date": tx["date"], "r": r}).dropna()
    s = s[s["date"] >= start].reset_index(drop=True)
    R = s["r"].values
    res = pd.DataFrame({"date": s["date"]})
    # naive
    hm = _fit(R); hi, _ = _aligned(hm)
    res["naive_full"] = (hm.predict(R.reshape(-1, 1)) == hi)
    res["naive_smooth_p"] = hm.predict_proba(R.reshape(-1, 1))[:, hi]
    # fixed
    tr = s["date"] < "2018-01-01"
    hm = _fit(R[tr.values]); hi, _ = _aligned(hm)
    res["fixed_p"] = forward_filter(hm, R)[:, hi]
    # expanding / rolling monthly refit
    months = s["date"].dt.to_period("M")
    exp_p, roll_p, exp_meta = np.full(len(R), np.nan), np.full(len(R), np.nan), []
    for m in months.unique():
        idx = np.where(months == m)[0]
        i0 = idx[0]
        if i0 < 500:
            continue
        for kind, lo, arr in (("exp", 0, exp_p), ("roll", max(0, i0 - 1000), roll_p)):
            hm = _fit(R[lo:i0]); hi, vols = _aligned(hm)
            # 只用到當月最後一天的資料做濾波（濾波本身逐日只用過去資料）
            p = forward_filter(hm, R[lo:idx[-1] + 1])[:, hi]
            arr[idx] = p[i0 - lo:]
            if kind == "exp":
                exp_meta.append({"month": str(m), "train_end": str(s["date"].iloc[i0 - 1].date()),
                                 "hi_state": hi, "vol_lo": round(float(vols.min()), 3),
                                 "vol_hi": round(float(vols.max()), 3)})
    res["exp_p"], res["roll_p"] = exp_p, roll_p
    pd.DataFrame(exp_meta).to_csv(OUT / "hmm_exp_monthly_params.csv", index=False)
    # 狀態屬於「當日收盤後」；鎖定 t 日時只能用到 t-1 → 對齊到下一列
    lagged = res.copy()
    lagged["date"] = res["date"].shift(-1)
    lagged = lagged.dropna(subset=["date"])
    return lagged


def live_replay(dates: list[str], seed=0) -> pd.DataFrame:
    """歷史重播：對每個日期 t，只載入 t-1 以前的資料，完全照 scripts/overnight.py hmm_high_vol() 的寫法配適＋Viterbi，
    並同時計算正向濾波機率，比較兩者。"""
    tx = load_tx()
    rows = []
    for t in dates:
        sub = tx[tx["date"] < t].reset_index(drop=True)
        r = (sub["close"].diff() / sub["raw_close"].shift()).dropna()
        r = r[sub["date"].iloc[r.index] >= "2010-01-01"].values
        out = {"date": t, "n": len(r), "seed": seed}
        hm = _fit(r, seed); hi, vols = _aligned(hm)
        out["viterbi_last_high"] = bool(hm.predict(r.reshape(-1, 1))[-1] == hi)
        out["filter_p_high"] = float(forward_filter(hm, r)[-1, hi])
        out["vol_hi_pct"], out["vol_lo_pct"] = float(vols.max()), float(vols.min())
        rows.append(out)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 成本
def cost_pts(price: pd.Series, scenario: str) -> pd.Series:
    """來回成本（點）。期交稅 十萬分之二／邊（期貨交易稅條例第 2 條，股價類期貨）。
    手續費與滑價為假設值（無實際成交資料，見 AUDIT_EXECUTION_COST.md）。"""
    tax = 2 * 0.00002 * price  # 點：價格×稅率；每點 10 元與合約乘數相消
    comm = {"ideal": 0, "basic": 30, "conservative": 50, "stress": 60}[scenario] / MULT  # 元→點，來回
    slip = {"ideal": 0, "basic": 2, "conservative": 4, "stress": 10}[scenario]
    if scenario == "ideal":
        return pd.Series(0.0, index=price.index)
    return tax + comm + slip


def build() -> pd.DataFrame:
    f = overnight_frame()
    f["on2_score"] = f.apply(on2_score, axis=1)
    f["on2_score_fresh"] = f.apply(lambda r: on2_score(r, use_stale_us=False), axis=1)
    f["on2"] = ((f["on2_score"] >= 1) | (f["on1"] & (f["on2_score"] >= 0))).astype("boolean")
    f.loc[f["on2_score"].isna(), "on2"] = pd.NA
    h = hmm_paths(f)
    f = f.merge(h, on="date", how="left")
    for k in ("exp_p", "roll_p", "fixed_p"):
        f[f"hv_{k}"] = f[k] > 0.5
    f["on2d_naive"] = f["on2"].astype("boolean") & ~f["naive_full"].astype("boolean")
    for k in ("exp_p", "roll_p", "fixed_p"):
        f[f"on2d_{k}"] = f["on2"].astype("boolean") & ~f[f"hv_{k}"].astype("boolean")
    for sc in ("ideal", "basic", "conservative", "stress"):
        f[f"net_{sc}"] = (f["pts"] - cost_pts(f["raw_close"], sc)) / f["raw_close"]
    f["net_repo8"] = (f["pts"] - 8) / f["raw_close"]
    f["period"] = pd.cut(f["date"], [pd.Timestamp("2010-01-01"), pd.Timestamp("2020-01-01"),
                                     pd.Timestamp("2024-01-01"), pd.Timestamp("2100-01-01")],
                         labels=["dev", "val", "hold"], right=False)
    return f


def data_version() -> dict:
    v = {}
    for p in sorted(DATA.glob("*.csv")):
        v[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    return v


if __name__ == "__main__":
    f = build()
    f.to_pickle(OUT / "frame.pkl")
    json.dump(data_version(), open(OUT / "data_version.json", "w"), indent=1)
    print(f.shape, f["date"].min(), f["date"].max())
