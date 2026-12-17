"""離線測試：換月調整、撮合規則、整條流程（合成資料）。"""
import sys
from pathlib import Path

import numpy as np
import pytest
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ttl import backtest, data, forecasts, indicators  # noqa: E402
from ttl.strategies import Order  # noqa: E402


def raw_row(date, cd, o, h, l, c, v, sess="position"):
    return {"date": date, "futures_id": "TX", "contract_date": cd, "open": o, "max": h, "min": l,
            "close": c, "spread": 0, "spread_per": 0, "volume": v, "settlement_price": c,
            "open_interest": 0, "trading_session": sess}


def test_back_adjust_removes_roll_gap():
    raw = pd.DataFrame([
        raw_row("2026-01-01", "202601", 100, 101, 99, 100, 500),
        raw_row("2026-01-02", "202601", 100, 101, 99, 100, 500),
        raw_row("2026-01-02", "202602", 110, 111, 109, 110, 100),
        raw_row("2026-01-03", "202602", 110, 112, 109, 111, 900),
        raw_row("2026-01-03", "202601", 100, 101, 99, 101, 50),
        raw_row("2026-01-03", "202601", 100, 101, 99, 101, 50, sess="after_market"),
    ])
    out = data.build_adjusted(raw)
    # 換月日 01-03：價差 111-101=10，之前歷史 +10
    assert out["close"].tolist() == [110, 110, 111]
    assert out["raw_close"].tolist() == [100, 100, 111]
    assert out["roll"].tolist() == [0, 0, 1]


def bars(seq):
    return pd.DataFrame([{"date": f"2026-01-{i + 1:02d}", "open": o, "high": h, "low": l, "close": c,
                          "ll10": np.nan, "hh10": np.nan} for i, (o, h, l, c) in enumerate(seq)])


def run_with_order(df, order):
    calls = {"n": 0}

    def rule(row):
        calls["n"] += 1
        return order if calls["n"] == 1 else None
    backtest.STRATEGIES["_t"] = rule
    try:
        return backtest.simulate(df, "_t")
    finally:
        del backtest.STRATEGIES["_t"]


def test_same_bar_stop_and_target_is_stop():
    o = Order("_t", 1, 100, 90, 120, 10, None, "2026-01-01", "")
    df = bars([(95, 96, 94, 95), (99, 101, 98, 100), (100, 125, 85, 100)])
    t = run_with_order(df, o)
    assert t.iloc[0]["exit_reason"] == "停損" and t.iloc[0]["exit"] == 90


def test_gap_through_stop_exits_at_open():
    o = Order("_t", 1, 100, 90, 120, 10, None, "2026-01-01", "")
    df = bars([(95, 96, 94, 95), (99, 101, 98, 100), (80, 82, 78, 81)])
    t = run_with_order(df, o)
    assert t.iloc[0]["exit_reason"] == "跳空停損" and t.iloc[0]["exit"] == 80


def test_gap_entry_fills_at_open_and_target():
    o = Order("_t", -1, 100, 110, 80, 10, None, "2026-01-01", "")
    df = bars([(105, 106, 104, 105), (98, 99, 97, 98), (90, 91, 79, 85)])
    t = run_with_order(df, o)
    assert t.iloc[0]["entry"] == 98 and t.iloc[0]["exit"] == 80
    assert t.iloc[0]["gross_pts"] == 18


def test_unfilled_order_is_cancelled():
    o = Order("_t", 1, 200, 190, 220, 10, None, "2026-01-01", "")
    df = bars([(95, 96, 94, 95), (99, 101, 98, 100), (100, 250, 99, 240)])
    assert run_with_order(df, o).empty


def test_full_pipeline_on_synthetic_series():
    rng = np.random.default_rng(7)
    n = 1500
    close = 10000 + np.cumsum(rng.normal(2, 60, n))
    df = pd.DataFrame({"date": pd.bdate_range("2014-01-01", periods=n).strftime("%Y-%m-%d"),
                       "open": close + rng.normal(0, 20, n)})
    df["close"] = close
    df["high"] = df[["open", "close"]].max(axis=1) + rng.uniform(5, 60, n)
    df["low"] = df[["open", "close"]].min(axis=1) - rng.uniform(5, 60, n)
    d = forecasts.add_forecasts(indicators.add_indicators(df))
    for s in backtest.STRATEGIES:
        tr = backtest.simulate(d, s)
        assert len(tr) > 10
        assert (tr["exit_date"] >= tr["entry_date"]).all()
        summ = backtest.summarize(tr, 6)
        assert summ["trades"] == len(tr)
    r = forecasts.score_direction(d, "1d")
    assert 0 <= r["hit_rate"] <= 1
    k = forecasts.calibrate_k(d, "atr14")
    assert abs(forecasts.score_range(d, "atr14", k)["coverage"] - 0.8) < 0.02


def test_sox_alignment_uses_only_prior_us_session():
    d = pd.DataFrame({"date": ["2026-12-15", "2026-12-16", "2026-12-17"], "close": [1, 2, 3]})
    sox = pd.DataFrame({"date": ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17"],
                        "close": [100.0, 110.0, 99.0, 99.0]})
    x = forecasts.add_sox(d, sox)
    # 台股 12/16 可用的是美股 12/15（+10%），不能用 12/16 當天
    assert x.loc[1, "sret"] == pytest.approx(0.10)
    assert x.loc[2, "sret"] == pytest.approx(-0.10)
    assert x.loc[1, "next_sret"] == pytest.approx(-0.10)
    assert forecasts.sox_call(x).tolist()[:2] == [1, -1]
