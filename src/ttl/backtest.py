"""日線回測引擎（保守撮合）。

撮合規則：
1. 第 t 日收盤產生掛單，只在第 t+1 日有效；未觸價即取消。
2. 跳空：開盤已越過進場價，以開盤價成交；開盤已越過停損或目標，以開盤價出場。
3. 同一根 K 棒同時碰到停損與目標：一律當作先停損（保守）。
4. 進場當日若最低（空單為最高）碰到停損：當作停損出場（保守）。
5. 移動出場、持有到期：以當日收盤價出場。
6. 每個策略同時最多一筆部位。
金額以 1 口微台（每點 10 元）計；成本以來回點數假設，報告同時列毛利與淨利。
"""
from __future__ import annotations

import math

import pandas as pd

from ttl.strategies import STRATEGIES

POINT_VALUE_TMF = 10


def simulate(df: pd.DataFrame, strategy: str) -> pd.DataFrame:
    rule = STRATEGIES[strategy]
    rows = df.to_dict("records")
    trades, pos, pending = [], None, None

    for i, bar in enumerate(rows):
        # 1) 掛單撮合
        if pending is not None and pos is None:
            o = pending
            filled_at = None
            if o.side == 1:
                if bar["open"] >= o.entry:
                    filled_at = bar["open"]
                elif bar["high"] >= o.entry:
                    filled_at = o.entry
            else:
                if bar["open"] <= o.entry:
                    filled_at = bar["open"]
                elif bar["low"] <= o.entry:
                    filled_at = o.entry
            if filled_at is not None:
                pos = {"order": o, "entry_date": bar["date"], "entry": filled_at, "i0": i}
        pending = None

        # 2) 持倉出場檢查
        if pos is not None:
            o, side = pos["order"], pos["order"].side
            exit_px, why = None, None
            first_day = pos["i0"] == i
            if not first_day:  # 跳空出場
                if (side == 1 and bar["open"] <= o.stop) or (side == -1 and bar["open"] >= o.stop):
                    exit_px, why = bar["open"], "跳空停損"
                elif (side == 1 and bar["open"] >= o.target) or (side == -1 and bar["open"] <= o.target):
                    exit_px, why = bar["open"], "跳空達標"
            if exit_px is None:
                hit_stop = bar["low"] <= o.stop if side == 1 else bar["high"] >= o.stop
                hit_tgt = bar["high"] >= o.target if side == 1 else bar["low"] <= o.target
                if hit_stop:
                    exit_px, why = o.stop, "停損"
                elif hit_tgt:
                    exit_px, why = o.target, "達標"
            if exit_px is None and o.trail and i > 0:
                level = rows[i - 1][o.trail]
                if level == level and ((side == 1 and bar["close"] < level) or
                                       (side == -1 and bar["close"] > level)):
                    exit_px, why = bar["close"], "移動出場"
            if exit_px is None and i - pos["i0"] + 1 >= o.max_hold:
                exit_px, why = bar["close"], "持有到期"
            if exit_px is not None:
                trades.append({
                    "strategy": strategy, "side": side, "signal_date": o.signal_date,
                    "entry_date": pos["entry_date"], "entry": pos["entry"],
                    "stop": o.stop, "target": o.target,
                    "exit_date": bar["date"], "exit": exit_px, "exit_reason": why,
                    "days": i - pos["i0"] + 1,
                    "gross_pts": (exit_px - pos["entry"]) * side,
                    "risk_pts": abs(pos["entry"] - o.stop),
                })
                pos = None

        # 3) 收盤產生隔日掛單
        if pos is None:
            pending = rule(pd.Series(bar))
    return pd.DataFrame(trades)


def summarize(trades: pd.DataFrame, cost_pts: float) -> dict:
    n = len(trades)
    if n == 0:
        return {"trades": 0}
    net = trades["gross_pts"] - cost_pts
    wins, losses = net[net > 0], net[net <= 0]
    pf = wins.sum() / -losses.sum() if losses.sum() < 0 else float("inf")
    mean, sd = net.mean(), net.std(ddof=1) if n > 1 else 0.0
    t = mean / (sd / math.sqrt(n)) if sd > 0 else float("nan")
    p = 0.5 * math.erfc(t / math.sqrt(2)) if t == t else float("nan")  # 單尾常態近似
    equity = net.cumsum()
    mdd = float((equity.cummax().clip(lower=0) - equity).max())
    by_year = net.groupby(trades["exit_date"].str[:4]).sum()
    return {
        "trades": n,
        "win_rate": round(len(wins) / n, 3),
        "avg_win_pts": round(wins.mean(), 1) if len(wins) else 0.0,
        "avg_loss_pts": round(losses.mean(), 1) if len(losses) else 0.0,
        "profit_factor": round(pf, 2),
        "expectancy_gross_pts": round(trades["gross_pts"].mean(), 1),
        "expectancy_net_pts": round(mean, 1),
        "t_stat": round(t, 2) if t == t else None,
        "p_value": round(p, 4) if p == p else None,
        "total_net_pts": round(net.sum(), 0),
        "total_net_ntd_1tmf": round(net.sum() * POINT_VALUE_TMF, 0),
        "max_drawdown_pts": round(mdd, 0),
        "years_positive": f"{int((by_year > 0).sum())}/{len(by_year)}",
        "by_year_net_pts": {k: round(v, 0) for k, v in by_year.items()},
        "avg_days": round(trades["days"].mean(), 1),
    }


def passes(s: dict, min_trades: int = 30) -> dict:
    """SPEC v1.1 交易規則通過條件。"""
    if s.get("trades", 0) == 0:
        return {"pass": False, "why": "無交易"}
    pos, tot = map(int, s["years_positive"].split("/"))
    checks = {
        f"交易數≥{min_trades}": s["trades"] >= min_trades,
        "扣成本期望值>0且p<0.05": s["expectancy_net_pts"] > 0 and (s["p_value"] or 1) < 0.05,
        "獲利因子≥1.2": s["profit_factor"] >= 1.2,
        "獲利年度≥60%": pos / tot >= 0.6,
        "最大回撤≤總淨利50%": s["total_net_pts"] > 0 and s["max_drawdown_pts"] <= 0.5 * s["total_net_pts"],
    }
    checks = {k: bool(v) for k, v in checks.items()}
    return {"pass": all(checks.values()), "checks": checks}
