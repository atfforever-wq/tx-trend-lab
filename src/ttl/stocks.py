"""台股當沖選股：市場溫度、選股池、評分、進出場價位、保守日線回測。

時間規則：第 t 日開盤前的名單只用第 t-1 日（含）以前資料；第 t 日的 OHLC 只用來計分。
規則來源：Neo 2026-12-17 提供的當沖選股提示（第一則），由小N 轉成固定參數（原版 S0），
參數在看到任何回測結果前寫死於 PARAMS，修改須升版號。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

PARAMS = {
    "version": "S0",
    "universe_top": 150,          # 近 60 日平均成交金額前 150 名
    "min_price": 10.0,
    "temp_bear": 35, "temp_bull": 65,
    "middle_max": 3,               # 溫度中性時多空合計最多 3 檔
    "top_n": 6,                    # 多、空各最多 6 檔
    "min_score": 60,               # 評分達 60 才入選
    "trig_atr": 0.0,               # 觸發價 = 前日高點（空：前日低點）+ trig_atr*ATR
    "chase_atr": 0.3,              # 追價上限 = 觸發價 + 0.3 ATR；開盤超過即放棄
    "stop_atr": 0.5,               # 停損 = 觸發價 − 0.5 ATR
    "tp1_atr": 0.5, "tp2_atr": 1.0,  # 停利一（出一半）、停利二
    "atr_reduce_pct": 0.05,        # ATR/股價 ≥ 5% 時部位減半
    "cost": 0.0025, "cost_stress": 0.0035,
}


# ---------- 載入 ----------

def _read_months(folder: Path, prefix: str) -> pd.DataFrame:
    files = sorted(folder.glob(f"{prefix}_*.csv.gz"))
    if not files:
        return pd.DataFrame()
    df = pd.concat([pd.read_csv(f, dtype={"code": str, "date": str}) for f in files], ignore_index=True)
    return df.drop_duplicates(["date", "code"], keep="last")


def load_panel(root: Path) -> dict:
    s = root / "data" / "stocks"
    mi = _read_months(s, "mi")
    t86 = _read_months(s, "t86")
    dt = _read_months(s, "dt")
    mg = _read_months(s, "mg")
    br = pd.read_csv(s / "breadth.csv", dtype={"date": str}).drop_duplicates("date", keep="last") \
        if (s / "breadth.csv").exists() else pd.DataFrame()
    pu = pd.read_csv(s / "punish.csv", dtype={"code": str}) if (s / "punish.csv").exists() else pd.DataFrame()
    tw = pd.read_csv(root / "data" / "twii.csv")
    tw["date"] = tw["date"].str.replace("-", "")
    return {"mi": mi, "t86": t86, "dt": dt, "mg": mg, "breadth": br, "punish": pu, "twii": tw}


# ---------- 處置股期間 ----------

def _roc(s: str) -> str | None:
    m = re.match(r"\s*(\d{2,3})/(\d{1,2})/(\d{1,2})", s)
    if not m:
        return None
    y, mo, d = int(m.group(1)) + 1911, int(m.group(2)), int(m.group(3))
    return f"{y:04d}{mo:02d}{d:02d}"


def punish_set(pu: pd.DataFrame) -> list[tuple[str, str, str]]:
    out = []
    for _, r in pu.iterrows():
        parts = re.split(r"[～~\-－至]", str(r.get("period", "")))
        if len(parts) >= 2:
            a, b = _roc(parts[0]), _roc(parts[-1])
            if a and b:
                out.append((str(r["code"]).strip(), a, b))
    return out


def in_punish(code: str, ymd: str, plist) -> bool:
    return any(c == code and a <= ymd <= b for c, a, b in plist)


# ---------- 市場溫度 ----------

def market_temperature(twii: pd.DataFrame, breadth: pd.DataFrame) -> pd.DataFrame:
    """T = 30×[收盤>月線] + 30×[收盤>季線] + 40×上漲家數/(上漲+下跌)。0～100。"""
    t = twii[["date", "close"]].copy().sort_values("date")
    t["ma20"] = t["close"].rolling(20).mean()
    t["ma60"] = t["close"].rolling(60).mean()
    t = t.merge(breadth[["date", "up", "down"]], on="date", how="inner")
    ratio = t["up"] / (t["up"] + t["down"]).replace(0, np.nan)
    t["temp"] = 30 * (t["close"] > t["ma20"]) + 30 * (t["close"] > t["ma60"]) + 40 * ratio.fillna(0.5)
    t["regime"] = np.where(t["temp"] < PARAMS["temp_bear"], "偏空",
                           np.where(t["temp"] > PARAMS["temp_bull"], "偏多", "中性"))
    return t[["date", "temp", "regime"]]


# ---------- 個股特徵 ----------

def features(panel: dict) -> pd.DataFrame:
    mi = panel["mi"].sort_values(["code", "date"]).copy()
    g = mi.groupby("code", group_keys=False)
    pc = g["close"].shift()
    tr = pd.concat([mi["high"] - mi["low"], (mi["high"] - pc).abs(), (mi["low"] - pc).abs()], axis=1).max(axis=1)
    mi["atr14"] = tr.groupby(mi["code"]).transform(lambda s: s.rolling(14).mean())
    for n in (5, 20):
        mi[f"ma{n}"] = g["close"].transform(lambda s, n=n: s.rolling(n).mean())
    mi["hh20"] = g["high"].transform(lambda s: s.rolling(20).max())
    mi["ll20"] = g["low"].transform(lambda s: s.rolling(20).min())
    mi["vol5"] = g["volume"].transform(lambda s: s.shift().rolling(5).mean())
    mi["val60"] = g["value"].transform(lambda s: s.rolling(60, min_periods=40).mean())
    d = mi["close"].diff().where(mi["code"].eq(mi["code"].shift()))
    up = d.clip(lower=0).groupby(mi["code"]).transform(lambda s: s.rolling(14).mean())
    dn = (-d.clip(upper=0)).groupby(mi["code"]).transform(lambda s: s.rolling(14).mean())
    mi["rsi14"] = 100 - 100 / (1 + up / dn.replace(0, np.nan))
    rng = (mi["high"] - mi["low"]).replace(0, np.nan)
    mi["close_pos"] = ((mi["close"] - mi["low"]) / rng).fillna(0.5)
    mi["vol_ratio"] = mi["volume"] / mi["vol5"]
    for k in ("t86", "dt", "mg"):
        if not panel[k].empty:
            mi = mi.merge(panel[k], on=["date", "code"], how="left")
    if "fi" in mi:
        mi["inst_ratio"] = (mi["fi"].fillna(0) + mi["it"].fillna(0)) / mi["volume"].replace(0, np.nan)
    else:
        mi["inst_ratio"] = np.nan
    mi["dt_ratio"] = mi["dt_volume"] / mi["volume"].replace(0, np.nan) if "dt_volume" in mi else np.nan
    mi["margin_use"] = mi["margin_bal"] / mi["margin_limit"].replace(0, np.nan) if "margin_limit" in mi else np.nan
    mi["dt_ok"] = mi["dt_volume"].notna() if "dt_volume" in mi else True
    return mi


def score_long(f: pd.DataFrame) -> pd.Series:
    s = (15 * (f["close"] > f["ma5"]) + 15 * (f["close"] > f["ma20"])
         + 15 * (f["close"] >= 0.97 * f["hh20"])
         + 20 * (f["inst_ratio"].fillna(0) >= 0.05)
         + 15 * (f["vol_ratio"].fillna(0) >= 1.5)
         + 20 * (f["close_pos"] >= 0.8))
    return s - penalty(f, "long")


def score_short(f: pd.DataFrame) -> pd.Series:
    s = (15 * (f["close"] < f["ma5"]) + 15 * (f["close"] < f["ma20"])
         + 15 * (f["close"] <= 1.03 * f["ll20"])
         + 20 * (f["inst_ratio"].fillna(0) <= -0.05)
         + 15 * (f["vol_ratio"].fillna(0) >= 1.5)
         + 20 * (f["close_pos"] <= 0.2))
    return s - penalty(f, "short")


def penalty(f: pd.DataFrame, side: str) -> pd.Series:
    p = 10 * (f["dt_ratio"].fillna(0) > 0.5) + 10 * (f["margin_use"].fillna(0) > 0.5)
    if side == "long":
        p = p + 10 * (f["rsi14"].fillna(50) > 80)
    else:
        p = p + 10 * (f["rsi14"].fillna(50) < 20)
    return p


def warnings_text(r) -> str:
    w = []
    if r.get("rsi14", 50) > 80:
        w.append("RSI 過熱")
    if r.get("rsi14", 50) < 20:
        w.append("RSI 超賣")
    if (r.get("dt_ratio") or 0) > 0.5:
        w.append("當沖占比高")
    if (r.get("margin_use") or 0) > 0.5:
        w.append("融資使用率高")
    if (r.get("atr14", 0) / r["close"]) >= PARAMS["atr_reduce_pct"]:
        w.append("波動大，部位減半")
    return "、".join(w)


def reasons_text(r, side: str) -> str:
    out = []
    if side == "long":
        if r["close"] > r["ma5"] and r["close"] > r["ma20"]:
            out.append("站上 5、20 日線")
        if r["close"] >= 0.97 * r["hh20"]:
            out.append("接近 20 日高點")
        if (r.get("inst_ratio") or 0) >= 0.05:
            out.append("外資＋投信買超占量 ≥ 5%")
        if (r.get("close_pos") or 0) >= 0.8:
            out.append("收在高檔")
    else:
        if r["close"] < r["ma5"] and r["close"] < r["ma20"]:
            out.append("跌破 5、20 日線")
        if r["close"] <= 1.03 * r["ll20"]:
            out.append("接近 20 日低點")
        if (r.get("inst_ratio") or 0) <= -0.05:
            out.append("外資＋投信賣超占量 ≥ 5%")
        if (r.get("close_pos") or 0) <= 0.2:
            out.append("收在低檔")
    if (r.get("vol_ratio") or 0) >= 1.5:
        out.append("量比 ≥ 1.5")
    return "、".join(out)


# ---------- 選股 ----------

def eligible(day: pd.DataFrame, ymd_next: str, plist) -> pd.DataFrame:
    d = day[(day["close"] >= PARAMS["min_price"]) & day["atr14"].notna() & day["val60"].notna()]
    d = d[d["dt_ok"]]
    d = d.nlargest(PARAMS["universe_top"], "val60")
    if plist:
        d = d[[not in_punish(c, ymd_next, plist) for c in d["code"]]]
    return d


def levels(r, side: str) -> dict:
    a = r["atr14"]
    if side == "long":
        trig = r["high"] + PARAMS["trig_atr"] * a
        return {"trigger": trig, "chase": trig + PARAMS["chase_atr"] * a, "stop": trig - PARAMS["stop_atr"] * a,
                "tp1": trig + PARAMS["tp1_atr"] * a, "tp2": trig + PARAMS["tp2_atr"] * a}
    trig = r["low"] - PARAMS["trig_atr"] * a
    return {"trigger": trig, "chase": trig - PARAMS["chase_atr"] * a, "stop": trig + PARAMS["stop_atr"] * a,
            "tp1": trig - PARAMS["tp1_atr"] * a, "tp2": trig - PARAMS["tp2_atr"] * a}


def pick(day: pd.DataFrame, regime: str, ymd_next: str, plist, rng=None) -> list[dict]:
    """回傳第 t+1 日的候選單。rng 不為 None 時改為隨機挑選（對照組，同數量）。"""
    el = eligible(day, ymd_next, plist).copy()
    el["sL"], el["sS"] = score_long(el), score_short(el)
    want = []
    if regime in ("偏多", "中性"):
        want.append("long")
    if regime in ("偏空", "中性"):
        want.append("short")
    out = []
    for side in want:
        col = "sL" if side == "long" else "sS"
        cand = el[el[col] >= PARAMS["min_score"]].sort_values(col, ascending=False).head(PARAMS["top_n"])
        if rng is not None:
            k = len(cand)
            cand = el.sample(n=k, random_state=rng) if k else cand
        for _, r in cand.iterrows():
            o = {"code": r["code"], "name": r.get("name", ""), "side": side, "score": float(r[col]),
                 "atr_pct": float(r["atr14"] / r["close"]), "reasons": reasons_text(r, side),
                 "warnings": warnings_text(r)}
            o.update(levels(r, side))
            out.append(o)
    if regime == "中性":
        out = sorted(out, key=lambda x: -x["score"])[: PARAMS["middle_max"]]
    return out


# ---------- 保守日線撮合 ----------

def simulate_trade(o: dict, bar: dict, cost: float) -> dict | None:
    """日線保守撮合。回傳 None 表示沒觸價（不成交）。報酬為占進場價的比例，已扣成本。

    1. 多單：最高價 ≥ 觸發價才成交；開盤 > 追價上限 → 放棄；開盤在觸發與上限之間 → 以開盤價成交。
    2. 同一根 K 棒同時可能碰到停損與停利 → 一律當作先停損（最保守）。
    3. 停利一出一半，剩下一半停利二或收盤出場（以收盤代替 13:20 平倉）。
    空單反之。
    """
    O, H, L, C = bar["open"], bar["high"], bar["low"], bar["close"]
    long = o["side"] == "long"
    sgn = 1 if long else -1
    trig, chase, stop, tp1, tp2 = o["trigger"], o["chase"], o["stop"], o["tp1"], o["tp2"]
    if long:
        if H < trig or O > chase:
            return None
        entry = max(O, trig)
        hit_stop = L <= stop
        hit1, hit2 = H >= tp1, H >= tp2
    else:
        if L > trig or O < chase:
            return None
        entry = min(O, trig)
        hit_stop = H >= stop
        hit1, hit2 = L <= tp1, L <= tp2
    if (long and entry <= stop) or ((not long) and entry >= stop):
        px1 = px2 = entry
        res = "停損"
    elif hit_stop:
        px1 = px2 = stop
        res = "停損"
    else:
        px1 = tp1 if hit1 else C
        px2 = tp2 if hit2 else C
        res = "停利二" if hit2 else ("停利一" if hit1 else "收盤出場")
    gross = sgn * (0.5 * (px1 - entry) + 0.5 * (px2 - entry)) / entry
    w = 0.5 if o["atr_pct"] >= PARAMS["atr_reduce_pct"] else 1.0
    return {"entry": entry, "ret": gross - cost, "gross": gross, "result": res, "weight": w}


@dataclass
class BTResult:
    trades: pd.DataFrame
    days: pd.DataFrame = field(default_factory=pd.DataFrame)


def backtest(feat: pd.DataFrame, temp: pd.DataFrame, plist, start: str, end: str,
             cost: float, random_seed: int | None = None) -> BTResult:
    rng = np.random.RandomState(random_seed) if random_seed is not None else None
    dates = sorted(feat["date"].unique())
    tmap = dict(zip(temp["date"], temp["regime"]))
    by = {d: x for d, x in feat.groupby("date")}
    rows, drows = [], []
    for i in range(len(dates) - 1):
        d0, d1 = dates[i], dates[i + 1]
        if not (start <= d1 <= end) or d0 not in tmap:
            continue
        orders = pick(by[d0], tmap[d0], d1, plist, rng=rng)
        nxt = by[d1].set_index("code")
        n_fill = 0
        for o in orders:
            if o["code"] not in nxt.index:
                continue
            b = nxt.loc[o["code"]]
            r = simulate_trade(o, {k: b[k] for k in ("open", "high", "low", "close")}, cost)
            if r is None:
                continue
            n_fill += 1
            rows.append({"date": d1, "code": o["code"], "side": o["side"], "score": o["score"],
                         "regime": tmap[d0], **r})
        drows.append({"date": d1, "regime": tmap[d0], "orders": len(orders), "fills": n_fill})
    return BTResult(pd.DataFrame(rows), pd.DataFrame(drows))


def summarize(tr: pd.DataFrame) -> dict:
    if tr.empty:
        return {"n": 0}
    r = tr["ret"]
    n = len(r)
    t = r.mean() / (r.std(ddof=1) / np.sqrt(n)) if n > 1 and r.std() > 0 else 0.0
    wins, losses = r[r > 0].sum(), -r[r < 0].sum()
    daily = (tr["ret"] * tr["weight"]).groupby(tr["date"]).sum()
    eq = daily.cumsum()
    dd = (eq - eq.cummax()).min()
    months = daily.groupby(daily.index.str[:6]).sum()
    from math import erf, sqrt
    p = 0.5 * (1 - erf(t / sqrt(2)))
    return {"n": n, "mean_pct": 100 * r.mean(), "win": float((r > 0).mean()), "pf": float(wins / losses) if losses else np.inf,
            "t": float(t), "p": float(p), "total_pct": 100 * float(daily.sum()), "maxdd_pct": 100 * float(dd),
            "pos_months": float((months > 0).mean()), "n_months": int(len(months)),
            "by_side": {s: {"n": int(len(x)), "mean_pct": 100 * float(x["ret"].mean())} for s, x in tr.groupby("side")},
            "by_result": tr["result"].value_counts().to_dict()}


def passes(s: dict, base: dict) -> bool:
    """通過條件（預先固定）：筆數 ≥ 100、扣成本每筆平均 > 0 且 p < 0.05、獲利因子 ≥ 1.2、
    獲利月份 ≥ 60%、且每筆平均高於隨機對照組。"""
    if s.get("n", 0) < 100:
        return False
    return bool(s["mean_pct"] > 0 and s["p"] < 0.05 and s["pf"] >= 1.2 and s["pos_months"] >= 0.6
                and s["mean_pct"] > base.get("mean_pct", -1e9))
