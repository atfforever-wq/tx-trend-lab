"""HMM 歷史重播與穩定性測試。"""
import sys, json, warnings, logging
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np, pandas as pd
import harness as H
logging.getLogger("hmmlearn").setLevel(logging.ERROR)
f = pd.read_pickle(H.OUT / "frame.pkl")
dates = f.loc[f["date"] >= "2020-01-01", "date"]
pick = dates.groupby(dates.dt.to_period("2M")).first().dt.strftime("%Y-%m-%d").tolist()  # 約 42 個日期
rep = H.live_replay(pick)
m = rep.merge(f[["date", "exp_p", "roll_p", "naive_full"]].assign(date=f["date"].dt.strftime("%Y-%m-%d")), on="date")
m["filter_high"] = m["filter_p_high"] > 0.5
out = {"n_dates": len(m),
       "viterbi_vs_filter_agree": float((m["viterbi_last_high"] == m["filter_high"]).mean()),
       "live_vs_exp_monthly_agree": float((m["viterbi_last_high"] == (m["exp_p"] > 0.5)).mean()),
       "live_vs_naive_full_agree": float((m["viterbi_last_high"] == m["naive_full"]).mean()),
       "ambiguous_filter_p_0.3_0.7": int(((m["filter_p_high"] > 0.3) & (m["filter_p_high"] < 0.7)).sum())}
m.to_csv(H.OUT / "hmm_replay.csv", index=False)
# 隨機種子穩定性
seeds = []
for d in pick[::7]:
    r = pd.concat([H.live_replay([d], seed=s) for s in range(5)])
    seeds.append({"date": d, "high_by_seed": r["viterbi_last_high"].tolist(),
                  "vol_hi_range": [round(r["vol_hi_pct"].min(), 3), round(r["vol_hi_pct"].max(), 3)]})
out["seed_stability"] = seeds
p = pd.read_csv(H.OUT / "hmm_exp_monthly_params.csv")
out["raw_label_flips_monthly"] = int((p["hi_state"].diff().fillna(0) != 0).sum())
out["n_monthly_fits"] = len(p)
json.dump(out, open(H.OUT / "hmm_replay.json", "w"), indent=1)
print(json.dumps(out, indent=1))
