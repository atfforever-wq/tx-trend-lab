"""台股當沖引擎離線測試：撮合保守原則、市場溫度、選股流程。"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ttl import stocks as S  # noqa: E402

L = {"side": "long", "trigger": 100.0, "chase": 101.5, "stop": 97.5, "tp1": 102.5, "tp2": 105.0, "atr_pct": 0.03}


def test_no_trigger_and_gap_skip():
    assert S.simulate_trade(L, {"open": 99, "high": 99.9, "low": 98, "close": 99}, 0) is None
    assert S.simulate_trade(L, {"open": 102, "high": 106, "low": 101, "close": 105}, 0) is None  # 超過追價上限


def test_stop_first_when_both_hit():
    r = S.simulate_trade(L, {"open": 99, "high": 106, "low": 97, "close": 104}, 0)
    assert r["result"] == "停損" and abs(r["ret"] - (-0.025)) < 1e-9


def test_targets_and_close():
    r = S.simulate_trade(L, {"open": 99, "high": 105.5, "low": 99, "close": 104}, 0.0025)
    assert r["result"] == "停利二" and abs(r["gross"] - 0.0375) < 1e-9 and abs(r["ret"] - 0.035) < 1e-9
    r = S.simulate_trade(L, {"open": 100.5, "high": 103, "low": 100, "close": 101}, 0)
    # 以開盤 100.5 成交；停利一 102.5 出一半，另一半收盤 101
    assert r["entry"] == 100.5 and abs(r["gross"] - (0.5 * 2 + 0.5 * 0.5) / 100.5) < 1e-9


def test_short_mirror_and_weight():
    s = {"side": "short", "trigger": 100.0, "chase": 98.5, "stop": 102.5, "tp1": 97.5, "tp2": 95.0, "atr_pct": 0.06}
    r = S.simulate_trade(s, {"open": 101, "high": 101.5, "low": 94, "close": 96}, 0)
    assert r["result"] == "停利二" and r["gross"] > 0 and r["weight"] == 0.5


def test_temperature_and_punish():
    tw = pd.DataFrame({"date": [f"2024{m:02d}{d:02d}" for m in range(1, 5) for d in range(1, 21)],
                       "close": np.linspace(100, 200, 80)})
    br = pd.DataFrame({"date": tw["date"], "up": 800, "down": 200})
    t = S.market_temperature(tw, br)
    assert t["temp"].iloc[-1] == 30 + 30 + 32 and t["regime"].iloc[-1] == "偏多"
    pl = S.punish_set(pd.DataFrame({"code": ["2330"], "period": ["115/12/01～115/12/12"]}))
    assert S.in_punish("2330", "20261205", pl) and not S.in_punish("2330", "20261213", pl)


def test_pipeline_runs():
    rng = np.random.RandomState(0)
    dates = pd.bdate_range("2023-07-03", periods=140).strftime("%Y%m%d")
    rows = []
    for c in [f"{1101 + i}" for i in range(30)]:
        p = 50 + np.cumsum(rng.randn(len(dates)))
        for d, x in zip(dates, p):
            hi, lo = x + abs(rng.randn()), x - abs(rng.randn())
            rows.append({"date": d, "code": c, "name": c, "volume": 1e6 * (1 + rng.rand()), "value": 1e8,
                         "open": x, "high": hi, "low": lo, "close": x + rng.randn() * 0.3})
    mi = pd.DataFrame(rows)
    mi["close"] = mi[["close", "low"]].max(axis=1).clip(upper=mi["high"])
    panel = {"mi": mi, "t86": pd.DataFrame(), "dt": pd.DataFrame(), "mg": pd.DataFrame()}
    f = S.features(panel)
    tw = pd.DataFrame({"date": dates, "close": np.linspace(100, 120, len(dates))})
    br = pd.DataFrame({"date": dates, "up": 500, "down": 500})
    temp = S.market_temperature(tw, br)
    bt = S.backtest(f, temp, [], "20231001", "20991231", 0.0025)
    s = S.summarize(bt.trades)
    assert "n" in s and not bt.days.empty
