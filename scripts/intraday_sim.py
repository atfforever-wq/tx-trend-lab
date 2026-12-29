"""LB1「老巴式」盤中規則（影子紀錄，2026-12-19 凍結），每天收盤後用期交所 1 分 K 模擬計分。

規則（機械化版本）：
- 當天方向＝日盤開盤價相對前一日盤收盤（跳空不逆勢）。
- 09:15 後，價格回到當日 VWAP ±10 點並收回 VWAP 順勢一側 → 進場 1 口微台。
- 停損 60 點；浮盈 60 點移保本；浮盈 80 點後改移動停利（距最佳價 40 點）。
- 同一 50 點區間不重進；一天最多 3 筆；13:40 前全部平倉；每筆扣 8 點成本。
輸出 ledger/laoba_v2.jsonl（每天一筆）。
"""
from __future__ import annotations

import json
from pathlib import Path

import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
SRC = ROOT / "data" / "tx_1min_v2"
OUT = ROOT / "ledger" / "laoba_v2.jsonl"   # 規則不變，只改用修正後的 1 分 K；舊台帳 laoba.jsonl 保留
COST, STOP, BE, TGT, TRAIL, MULT = 8, 60, 60, 80, 40, 10


def sim_day(day: pd.DataFrame, ref: float) -> dict:
    o = float(day["open"].iloc[0])
    trend = 1 if o > ref else -1
    tp = (day["high"] + day["low"] + day["close"]) / 3
    vwap = (tp * day["volume"]).cumsum() / day["volume"].cumsum()
    pos, trades, used, e, stop, best, t_in = 0, [], set(), 0.0, 0.0, 0.0, ""
    for i in range(30, len(day) - 5):
        b, v = day.iloc[i], float(vwap.iloc[i])
        if pos == 0:
            if len(trades) >= 3:
                continue
            zone = round(v / 50)
            if zone in used:
                continue
            if trend == 1 and b["low"] <= v + 10 and b["close"] > v:
                pos, e, stop, best, t_in = 1, float(b["close"]), float(b["close"]) - STOP, float(b["close"]), str(b["minute"])[11:16]
                used.add(zone)
            elif trend == -1 and b["high"] >= v - 10 and b["close"] < v:
                pos, e, stop, best, t_in = -1, float(b["close"]), float(b["close"]) + STOP, float(b["close"]), str(b["minute"])[11:16]
                used.add(zone)
            continue
        if pos == 1:
            if b["low"] <= stop:
                trades.append({"in": t_in, "out": str(b["minute"])[11:16], "side": "多", "entry": e, "exit": stop, "pts": stop - e - COST}); pos = 0; continue
            best = max(best, float(b["high"]))
            if best - e >= BE: stop = max(stop, e)
            if best - e >= TGT: stop = max(stop, best - TRAIL)
        else:
            if b["high"] >= stop:
                trades.append({"in": t_in, "out": str(b["minute"])[11:16], "side": "空", "entry": e, "exit": stop, "pts": e - stop - COST}); pos = 0; continue
            best = min(best, float(b["low"]))
            if e - best >= BE: stop = min(stop, e)
            if e - best >= TGT: stop = min(stop, best + TRAIL)
    if pos:
        x = float(day["close"].iloc[-6])
        trades.append({"in": t_in, "out": str(day["minute"].iloc[-6])[11:16], "side": "多" if pos == 1 else "空",
                       "entry": e, "exit": x, "pts": pos * (x - e) - COST})
    pts = sum(t["pts"] for t in trades)
    return {"trend": "偏多" if trend == 1 else "偏空", "gap": round(o - ref), "trades": trades, "pts": round(pts), "ntd": round(pts * MULT)}


def main():
    done = {json.loads(x)["date"] for x in OUT.read_text(encoding="utf-8").splitlines() if x.strip()} if OUT.exists() else set()
    prev_close = None
    for f in sorted(SRC.glob("Daily_*.csv")):
        date = f.stem.replace("Daily_", "").replace("_", "-")
        d = pd.read_csv(f, parse_dates=["minute"])
        main_exp = d.groupby("expiry")["volume"].sum().idxmax()
        d = d[d["expiry"] == main_exp]
        hm = d["minute"].dt.hour * 60 + d["minute"].dt.minute
        day = d[(hm >= 8 * 60 + 45) & (hm <= 13 * 60 + 45)].reset_index(drop=True)
        if day.empty:
            continue
        if prev_close is not None and date not in done and len(day) > 60:
            rec = {"date": date, "version": "LB1", **sim_day(day, prev_close)}
            OUT.parent.mkdir(exist_ok=True)
            with OUT.open("a", encoding="utf-8") as fo:
                fo.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print(date, rec["trend"], len(rec["trades"]), "筆", rec["ntd"], "元")
        prev_close = float(day["close"].iloc[-1])


if __name__ == "__main__":
    from ttl import runlog
    with runlog.Run("lb1", "score") as R:
        if not list(SRC.glob("Daily_*.csv")):
            R.note("1 分 K 尚未產生，這次沒有模擬")
        main()
