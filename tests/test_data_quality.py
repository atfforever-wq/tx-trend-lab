"""2026-12-28 資料品質修正的回歸測試（離線）。"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src")); sys.path.insert(0, str(ROOT / "scripts"))
from ttl.sources import taifex_tick, yahoo  # noqa: E402
import overnight as ov  # noqa: E402

FULL = pd.DataFrame({"date": ["2026-12-21", "2026-12-22", "2026-12-23"], "close": [10125.62, 9662.63, 9831.26]})


def test_gap_detected():
    gap = FULL.drop(index=1).reset_index(drop=True)
    assert round(100 * (gap.close.iloc[-1] / gap.close.iloc[-2] - 1), 2) == -2.91   # 重現 12/24 的錯誤值
    assert not yahoo.last_step_ok(gap)
    assert yahoo.last_step_ok(FULL)


def test_holidays_not_gap():
    assert yahoo.missing_sessions("2026-12-24", "2026-12-28") == []
    assert yahoo.missing_sessions("2026-12-31", "2027-01-04") == []
    assert yahoo.missing_sessions("2026-11-25", "2026-11-27") == []


def test_refetch(monkeypatch):
    calls = []

    def fake(sym, period):
        calls.append(period)
        return FULL if period == "6mo" else FULL.drop(index=1).reset_index(drop=True)
    monkeypatch.setattr(yahoo, "fetch_daily", fake)
    assert len(yahoo.fetch_checked("^SOX")) == 3 and calls == ["3mo", "6mo"]


def test_missing_sox_flagged():
    base = {"futures_oi": {"外資": {"chg5": 968}, "投信": {"chg5": 1539}}}
    for bad in (None, float("nan")):
        r = ov.factor_score({**base, "global": {"VIX": {"close": 15.68}, "費半": {"chg1_pct": bad}}})
        assert r["score"] == 0 and r["missing"] == ["費半"]
    assert ov.factor_score({**base, "global": {"VIX": {"close": 15.68}, "費半": {"chg1_pct": 1.75}}})["score"] == 0


def test_same_second_order_kept():
    """仿真一天的成交量：同一秒多筆成交要保留檔案順序（原程式的 quicksort 會打亂）。"""
    rng = np.random.default_rng(0)
    sec = np.r_[np.sort(rng.integers(0, 17999, 120000)), np.repeat(31500, 400), np.sort(rng.integers(31501, 49500, 120000))]
    tm = pd.to_datetime("2026-12-24") + pd.to_timedelta(sec, unit="s")
    t = pd.DataFrame({"date": "20261224", "product": "TX", "expiry": "202701", "time": tm.strftime("%H%M%S"),
                      "price": np.arange(len(sec), dtype=float), "qty": 2})
    b = taifex_tick.to_1min(t)
    assert b.set_index("minute").open.loc["2026-12-24 08:45:00"] == 120000
    assert (b.open == b.low).all() and (b.close == b.high).all()


def test_daily_skips_when_gap(monkeypatch):
    import daily
    monkeypatch.setattr(yahoo, "fetch_daily", lambda *a: FULL.drop(index=1).reset_index(drop=True))
    monkeypatch.setattr(daily.data, "load", lambda refresh=True: None)
    monkeypatch.setattr(daily.indicators, "add_indicators", lambda x: x)
    assert daily.load_market()[1]["sret"].isna().all()


def test_alert_skips_stale_prev(monkeypatch):
    import types
    import alerts

    def tk(days):
        class T:
            def __init__(self, s): pass

            def history(self, period, interval):
                if interval == "1d":
                    return pd.DataFrame({"Close": [10125.62, 9743.47]}, index=pd.to_datetime(days))
                return pd.DataFrame({"Close": [9743.47] * 8}, index=pd.date_range("2026-12-23 14:25", periods=8, freq="5min"))
        return types.SimpleNamespace(Ticker=T)
    monkeypatch.setitem(sys.modules, "yfinance", tk(["2026-12-21", "2026-12-23"]))
    assert alerts.yf_change("^SOX") is None
    monkeypatch.setitem(sys.modules, "yfinance", tk(["2026-12-22", "2026-12-23"]))
    assert alerts.yf_change("^SOX") is not None


def test_holiday_lock_not_counted_as_used(monkeypatch, tmp_path):
    import json
    p = tmp_path / "l.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in [
        {"trade_date": "2026-12-31", "on2": {"us_dates": {"費半": "2026-12-30"}}},
        {"trade_date": "2027-01-01", "on2": {"us_dates": {"費半": "2026-12-31"}}}]), encoding="utf-8")
    monkeypatch.setattr(ov, "LOCKS", p)
    monkeypatch.setattr(ov, "chain_decision", lambda *a: None)
    monkeypatch.setattr(ov, "hmm_high_vol", lambda tx: {"high_vol": True, "state_daily_vol_pct": 2.4})
    monkeypatch.setattr(ov, "hmm_filtered", lambda tx: {})
    from datetime import datetime
    monkeypatch.setattr(ov, "now", lambda: datetime(2027, 1, 4, 7, 30, tzinfo=ov.TPE))
    d = pd.bdate_range(end="2026-12-31", periods=250).strftime("%Y-%m-%d")
    tx = pd.DataFrame({"date": d, "close": 100.0, "raw_close": 100.0})
    m = {"futures_oi": {}, "global": {"費半": {"date": "2026-12-31", "chg1_pct": -3.0}, "VIX": {"date": "2026-12-31", "close": 15}},
         "quality": {"ok": True, "level": "正常", "issues": [], "second": {}, "latest": {}}}
    assert ov.lock(tx, m)["on2"]["sox_stale"] is False
