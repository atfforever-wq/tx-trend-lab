"""稽核統計：各策略分段績效、隨機基準、區塊 bootstrap、DSR、樣本數、資金風險、R1～R3、HMM 重播。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as H  # noqa: E402

OUT = H.OUT
RNG = np.random.default_rng(20261226)
COST = "basic"


def per_night(f: pd.DataFrame, mask: pd.Series, col=f"net_{COST}") -> pd.Series:
    """全部晚上序列：持有＝淨報酬，空手＝0。"""
    return pd.Series(np.where(mask.fillna(False).astype(bool), f[col], 0.0), index=f.index)


def max_dd(x: np.ndarray) -> float:
    eq = np.cumsum(x)
    return float((eq - np.maximum.accumulate(eq)).min())


def sb_index(n, reps, block):
    """穩態 bootstrap（Politis-Romano）索引矩陣 reps×n。"""
    idx = np.empty((reps, n), dtype=np.int64)
    idx[:, 0] = RNG.integers(n, size=reps)
    for j in range(1, n):
        restart = RNG.random(reps) < 1 / block
        idx[:, j] = np.where(restart, RNG.integers(n, size=reps), (idx[:, j - 1] + 1) % n)
    return idx


def stationary_boot_mean(x: np.ndarray, reps=3000, block=10) -> tuple[float, float]:
    n = len(x)
    if n < 20:
        return (np.nan, np.nan)
    idx = sb_index(n, reps, block)
    means = x[idx].mean(1)
    return float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))


def summarize(f, mask, name, col=f"net_{COST}", boot=True):
    rows = []
    for per in ["dev", "val", "hold"]:
        sel = (f["period"] == per)
        m = mask[sel].fillna(False).astype(bool)
        if mask[sel].notna().sum() == 0:
            continue
        sub = f[sel]
        tr = sub.loc[m.values, col].values
        alln = per_night(sub, m, col).values
        d = {"strategy": name, "period": per, "nights": int(sel.sum()), "trades": int(len(tr))}
        if len(tr) >= 2:
            t, p = stats.ttest_1samp(tr, 0, alternative="greater")
            se = tr.std(ddof=1) / np.sqrt(len(tr))
            d.update({"mean_pct": 100 * tr.mean(), "sd_pct": 100 * tr.std(ddof=1), "t": float(t), "p_one": float(p),
                      "ci95_lo_pct": 100 * (tr.mean() - 1.96 * se), "ci95_hi_pct": 100 * (tr.mean() + 1.96 * se),
                      "win_pct": 100 * (tr > 0).mean(),
                      "sharpe_ann": float(alln.mean() / alln.std(ddof=1) * np.sqrt(250)) if alln.std() > 0 else np.nan,
                      "maxdd_pct": 100 * max_dd(alln),
                      "worst_pct": 100 * tr.min(), "q05_pct": 100 * np.quantile(tr, 0.05),
                      "q01_pct": 100 * np.quantile(tr, 0.01), "skew": float(stats.skew(tr)),
                      "kurt_ex": float(stats.kurtosis(tr))})
            if boot:
                lo, hi = stationary_boot_mean(alln)
                d["boot_allnight_mean_ci_bp"] = [round(1e4 * lo, 2), round(1e4 * hi, 2)]
        rows.append(d)
    return rows


def random_baseline(f, mask, n_sims=10000, col=f"net_{COST}"):
    """隨機基準：同期間、同交易數，依（星期×波動三分位）分層抽樣；母體＝同期間可交易晚（有該策略訊號定義的晚）。"""
    out = []
    g = f.copy()
    g["wd"] = g["date"].dt.weekday
    g["vt"] = pd.qcut(g["rv20_prev"].rank(method="first"), 3, labels=False)
    for per in ["dev", "val", "hold"]:
        sel = (g["period"] == per) & mask.notna()
        sub = g[sel]
        m = mask[sel].fillna(False).astype(bool).values
        if m.sum() < 5:
            continue
        actual = sub.loc[m, col].mean()
        strata = sub.groupby(["wd", "vt"]).indices
        need = sub[m].groupby(["wd", "vt"]).size()
        sims = np.zeros(n_sims)
        tot = 0
        for key, k in need.items():
            pool = sub[col].values[strata[key]]
            k = min(k, len(pool))
            draws = np.array([RNG.choice(pool, k, replace=False).sum() for _ in range(n_sims)])
            sims += draws; tot += k
        sims /= tot
        out.append({"period": per, "trades": int(m.sum()), "actual_mean_pct": 100 * actual,
                    "random_mean_pct": 100 * sims.mean(), "beat_share": float((actual > sims).mean())})
    return out


def dsr(sr: float, T: int, skew: float, kurt: float, N: int, var_sr: float | None = None) -> float:
    """Deflated Sharpe Ratio（Bailey & López de Prado 2014）。sr 為每期（非年化）。
    var_sr：試驗間 SR 變異；缺試驗紀錄時以 1/T 近似（=虛無假設下 SR 估計變異），結果僅供參考。"""
    g = 0.5772156649
    v = var_sr if var_sr is not None else 1.0 / T
    sr0 = np.sqrt(v) * ((1 - g) * stats.norm.ppf(1 - 1 / N) + g * stats.norm.ppf(1 - 1 / (N * np.e)))
    num = (sr - sr0) * np.sqrt(T - 1)
    den = np.sqrt(1 - skew * sr + (kurt + 2) / 4 * sr ** 2)  # kurt 為一般峰度（非超額）
    return float(stats.norm.cdf(num / den))


def sample_size(sd=0.012, mu=0.0005, alpha=0.05, power=0.8):
    z = stats.norm.ppf(1 - alpha) + stats.norm.ppf(power)
    return (z * sd / mu) ** 2


def acf(x, lags=5):
    x = x - x.mean()
    return [float(np.corrcoef(x[:-k], x[k:])[0, 1]) for k in range(1, lags + 1)]


def main():
    f = pd.read_pickle(OUT / "frame.pkl")
    R = {}
    h3 = f["hold_days"] <= 3
    on2 = f["on2"]
    strategies = {
        "ALL_every_night": pd.Series(True, index=f.index),
        "ON1": f["on1"],
        "ON2": on2,
        "ON2-D_naive(full-sample Viterbi, look-ahead)": f["on2d_naive"],
        "ON2-D_exp_filter(PIT)": f["on2d_exp_p"],
        "ON2-D_roll_filter(PIT)": f["on2d_roll_p"],
        "ON2-D_fixed_filter(PIT)": f["on2d_fixed_p"],
        "ON2-D_exp_filter+H3veto": f["on2d_exp_p"] & h3,
    }
    rows = []
    for k, m in strategies.items():
        rows += summarize(f, m.astype("boolean"), k)
    perf = pd.DataFrame(rows)
    perf.to_csv(OUT / "perf_basic.csv", index=False)
    R["perf_basic"] = rows

    # 成本敏感度（全期間，交易晚平均，bp）
    cs = []
    for k in ["ON1", "ON2", "ON2-D_exp_filter(PIT)"]:
        m = strategies[k].fillna(False).astype(bool)
        for sc in ["ideal", "repo8", "basic", "conservative", "stress"]:
            col = f"net_{sc}"
            for per in ["dev", "val", "hold"]:
                s = f.loc[m & (f["period"] == per), col]
                if len(s):
                    cs.append({"strategy": k, "cost": sc, "period": per, "trades": len(s),
                               "mean_bp": round(1e4 * s.mean(), 2), "t": round(float(stats.ttest_1samp(s, 0).statistic), 2)})
    R["cost_sensitivity"] = cs
    pd.DataFrame(cs).to_csv(OUT / "cost_sensitivity.csv", index=False)

    # 換月敏感度
    rs = []
    for k in ["ON1", "ON2", "ON2-D_exp_filter(PIT)"]:
        m = strategies[k].fillna(False).astype(bool)
        a, b = f.loc[m, f"net_{COST}"], f.loc[m & ~f["exit_roll"], f"net_{COST}"]
        rs.append({"strategy": k, "trades": len(a), "roll_exit_trades": int((m & f["exit_roll"]).sum()),
                   "mean_bp_all": round(1e4 * a.mean(), 2), "mean_bp_ex_roll": round(1e4 * b.mean(), 2)})
    R["roll_sensitivity"] = rs

    # 持有天數
    hd = []
    for k in ["ALL_every_night", "ON2-D_exp_filter(PIT)"]:
        m = strategies[k].fillna(False).astype(bool)
        for lab, sel in (("<=3", f["hold_days"] <= 3), (">3", f["hold_days"] > 3)):
            s = f.loc[m & sel, f"net_{COST}"]
            hd.append({"strategy": k, "hold": lab, "n": len(s), "mean_bp": round(1e4 * s.mean(), 2),
                       "sd_bp": round(1e4 * s.std(), 1), "worst_pct": round(100 * s.min(), 2) if len(s) else None,
                       "q01_pct": round(100 * s.quantile(0.01), 2) if len(s) > 50 else None})
    R["hold_days"] = hd

    # 隨機基準
    rb = {}
    for k in ["ON1", "ON2", "ON2-D_exp_filter(PIT)", "ON2-D_exp_filter+H3veto"]:
        rb[k] = random_baseline(f, strategies[k].astype("boolean"))
    R["random_baseline"] = rb

    # DSR（ON2-D_exp 全 ON2 時期；每晚序列）
    m = strategies["ON2-D_exp_filter(PIT)"].astype("boolean")
    sel = m.notna()
    x = per_night(f[sel], m[sel]).values
    sr = x.mean() / x.std(ddof=1)
    k = stats.kurtosis(x, fisher=False); s = stats.skew(x)
    R["dsr"] = {"T": int(len(x)), "sr_per_night": float(sr), "sr_ann": float(sr * np.sqrt(250)), "skew": float(s),
                "kurt": float(k), "psr_N1": dsr(sr, len(x), s, k, 1 + 1e-9) if False else float(stats.norm.cdf(sr * np.sqrt(len(x) - 1) / np.sqrt(1 - s * sr + (k - 1) / 4 * sr ** 2))),
                **{f"dsr_N{n}": dsr(sr, len(x), s, k, n) for n in (10, 30, 40, 100)}}

    # 樣本數
    allx = f[f"net_{COST}"].values
    R["sample_size"] = {"iid_n_sd1.2_mu0.05": sample_size(),
                        **{f"n_mu{mu}bp": sample_size(mu=mu / 1e4) for mu in (2, 5, 10, 20)},
                        "empirical_sd_all_nights_pct": float(100 * allx.std()),
                        "empirical_sd_2024plus_pct": float(100 * f.loc[f["period"] == "hold", f"net_{COST}"].std()),
                        "acf_ret_1to5": acf(allx), "acf_absret_1to5": acf(np.abs(allx)),
                        "on2d_trade_share_2018plus": float(strategies["ON2-D_exp_filter(PIT)"].dropna().astype(bool).mean())}
    # 有效樣本數（以 |報酬| 自相關近似「波動叢聚」不影響均值檢定；均值檢定用報酬本身的 ACF）
    rho = R["sample_size"]["acf_ret_1to5"]
    R["sample_size"]["neff_factor"] = float(1 / (1 + 2 * sum((1 - (i + 1) / 6) * r for i, r in enumerate(rho))))

    # R3：趨勢濾網增量
    r3 = {"none": pd.Series(True, index=f.index), "close>MA20": f["ma20_gt_close_prev"],
          "MA20>MA60": f["ma20_gt_60_prev"], "close>MA200": f["above200_prev"],
          "ON1(close>MA200&MA20>MA60)": f["on1"], "ON2": on2, "ON2-D_exp": f["on2d_exp_p"]}
    rr = []
    for k, m in r3.items():
        for row in summarize(f, m.astype("boolean"), k, boot=False):
            rr.append({kk: row.get(kk) for kk in ("strategy", "period", "trades", "mean_pct", "t", "sharpe_ann", "maxdd_pct", "q01_pct")})
    R["R3"] = rr

    # R1：波動率
    atr_t = f["atr14_pct_prev"].rank(pct=True)
    r1 = {"ON2": on2, "ON2+HMM(exp)": f["on2d_exp_p"], "ON2+ATR<67pct": on2 & (atr_t < 0.67),
          "ON2+ATR<33pct": on2 & (atr_t < 0.33)}
    r1rows = []
    for k, m in r1.items():
        for row in summarize(f, m.astype("boolean"), k, boot=False):
            r1rows.append({kk: row.get(kk) for kk in ("strategy", "period", "trades", "mean_pct", "t", "sharpe_ann", "maxdd_pct", "q01_pct")})
    # 波動目標曝險：w = min(1, 中位數 rv / rv)
    w = (f["rv20_prev"].median() / f["rv20_prev"]).clip(upper=1)
    for per in ["dev", "val", "hold"]:
        sel = (f["period"] == per) & on2.notna()
        mm = on2[sel].fillna(False).astype(bool)
        x = np.where(mm, f.loc[sel, f"net_{COST}"] * w[sel], 0)
        r1rows.append({"strategy": "ON2×vol-target", "period": per, "trades": int(mm.sum()),
                       "mean_pct": 100 * x[mm.values].mean() if mm.sum() else None,
                       "sharpe_ann": float(x.mean() / x.std() * np.sqrt(250)) if x.std() > 0 else None,
                       "maxdd_pct": 100 * max_dd(x), "q01_pct": 100 * np.quantile(x[mm.values], 0.01) if mm.sum() > 50 else None})
    R["R1"] = r1rows

    # R2：隔夜拆解
    n = H.load_night()[["date", "raw_close", "contract_date"]].rename(columns={"date": "next_date", "raw_close": "night_close", "contract_date": "ncd"})
    g = f.merge(n, on="next_date", how="inner")
    g = g[(g["ncd"] == g["contract"]) & (g["next_contract"] == g["contract"])]
    tx = H.load_tx()[["date", "raw_open"]].rename(columns={"date": "next_date", "raw_open": "next_raw_open"})
    g = g.merge(tx, on="next_date")
    g["leg1"] = (g["night_close"] - g["raw_close"]) / g["raw_close"]
    g["leg2"] = (g["next_raw_open"] - g["night_close"]) / g["raw_close"]
    g["tot"] = g["leg1"] + g["leg2"]
    r2 = []
    for per in ["dev", "val", "hold"]:
        s = g[g["period"] == per]
        r2.append({"period": per, "n": len(s), "leg1_mean_bp": 1e4 * s["leg1"].mean(), "leg2_mean_bp": 1e4 * s["leg2"].mean(),
                   "tot_mean_bp": 1e4 * s["tot"].mean(), "leg1_sd_bp": 1e4 * s["leg1"].std(), "leg2_sd_bp": 1e4 * s["leg2"].std(),
                   "corr_prevSOX_tot": float(s[["sox_chg1", "tot"]].corr().iloc[0, 1]),
                   "corr_VIX_tot": float(s[["vix_close", "tot"]].corr().iloc[0, 1])})
    R["R2"] = r2

    # 白氏現實檢驗（White RC）：R3 家族 + ON 系列，ON2 時期（2018-06 起）共同樣本
    fam = {k: v for k, v in {**r3, "ON2-D_roll": f["on2d_roll_p"], "ON2-D_fixed": f["on2d_fixed_p"]}.items()}
    sel = on2.notna()
    X = np.column_stack([per_night(f[sel], fam[k].astype("boolean")[sel]).values for k in fam])
    bench = np.zeros(len(X))  # 基準＝空手（0）
    d = X - bench[:, None]
    stat = np.sqrt(len(d)) * d.mean(0).max()
    Tn = len(d); reps = 2000
    dm = d - d.mean(0)
    idx = sb_index(Tn, reps, 10)
    bmax = np.array([np.sqrt(Tn) * dm[ix].mean(0).max() for ix in idx])
    R["white_rc"] = {"family": list(fam), "n_nights": int(Tn), "best": list(fam)[int(d.mean(0).argmax())],
                     "p_value": float((bmax >= stat).mean())}

    # 資金風險
    px = float(f["raw_close"].iloc[-1]); notional = px * MULT_N
    cap = []
    for dd in (2, 3, 4.86, 5, 7, 10, 15, 20):
        loss = notional * dd / 100
        cap.append({"index_drop_pct": dd, "loss_ntd_1lot": round(loss), "acct_pct_50k": round(100 * loss / 50000, 1),
                    **{f"capital_needed_at_{r}pct": round(loss / (r / 100)) for r in (0.5, 1, 2, 5)}})
    R["capital"] = {"price": px, "notional_1lot": notional, "table": cap}
    # 連續虧損：歷史上 ON2-D_exp 最長連虧與最差 5 晚累計
    m = strategies["ON2-D_exp_filter(PIT)"].fillna(False).astype(bool)
    tr = f.loc[m, f"net_{COST}"].values
    streak = mx = 0
    for v in tr:
        streak = streak + 1 if v < 0 else 0; mx = max(mx, streak)
    R["capital"]["on2d_max_losing_streak"] = mx
    R["capital"]["on2d_worst_5trade_cum_pct"] = float(100 * pd.Series(tr).rolling(5).sum().min())

    json.dump(R, open(OUT / "results.json", "w"), ensure_ascii=False, indent=1, default=float)
    print(json.dumps({k: R[k] for k in ("dsr", "sample_size", "white_rc")}, ensure_ascii=False, indent=1, default=float))


MULT_N = 10
if __name__ == "__main__":
    main()
