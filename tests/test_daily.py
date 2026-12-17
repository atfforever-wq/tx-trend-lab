"""離線測試：每日台帳 v1.3 夜盤解析、可信度分級、鎖定與計分（不連網）。"""
import importlib
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))


def load_daily(tmp_path, monkeypatch):
    daily = importlib.import_module("daily")
    monkeypatch.setattr(daily, "FORECASTS", tmp_path / "f.jsonl")
    monkeypatch.setattr(daily, "SCORES", tmp_path / "s.jsonl")
    monkeypatch.setattr(daily, "SITE", tmp_path / "index.html")
    return daily


def test_tier_edges(tmp_path, monkeypatch):
    d = load_daily(tmp_path, monkeypatch)
    e = [0.0011, 0.0023, 0.004]
    assert [d.tier(x, e) for x in (0.0005, -0.0015, 0.003, -0.01)] == ["弱", "中", "強", "很強"]


def test_night_close_from_tick_uses_night_session_front_month(tmp_path, monkeypatch):
    d = load_daily(tmp_path, monkeypatch)
    ticks = pd.DataFrame({
        "date": ["20261217", "20261218", "20261218", "20261218", "20261218"],
        "product": ["TX", "TX", "TX", "TX", "MTX"],
        "expiry": ["202701", "202701", "202701", "202702", "202701"],
        "time": ["150001", "045959", "084500", "045900", "045959"],
        "price": [100.0, 120.0, 999.0, 50.0, 7.0],
        "qty": [10, 10, 50, 1, 5],
    })
    monkeypatch.setattr(d.taifex_tick, "fetch_page", lambda: "Daily_2026_12_18.zip Daily_2026_12_17.zip")
    monkeypatch.setattr(d.taifex_tick, "list_zip_links", lambda html: [
        "https://x/Daily_2026_12_18.zip", "https://x/Daily_2026_12_17.zip"])
    monkeypatch.setattr(d.taifex_tick, "download_csv", lambda url: ticks)
    n = d.night_close_from_tick("2026-12-17")
    assert n["target_date"] == "2026-12-18" and n["expiry"] == "202701"
    assert n["night_close"] == 120.0          # 日盤 08:45 的 999 不算夜盤


def test_lock_v13_and_score(tmp_path, monkeypatch):
    d = load_daily(tmp_path, monkeypatch)
    tx = pd.DataFrame({"date": ["2026-12-16", "2026-12-17"], "contract_date": ["202701", "202701"],
                       "open": [100, 101], "high": [102, 110], "low": [99, 100], "close": [100, 108],
                       "raw_close": [100, 108], "atr14": [5, 5]})
    monkeypatch.setattr(d, "night_close_from_tick", lambda after: {
        "target_date": "2026-12-17", "expiry": "202701", "night_close": 101.0, "last_tick": "x", "ticks": 3})
    monkeypatch.setattr(d, "now_tpe", lambda: pd.Timestamp("2026-12-17 06:55", tz="Asia/Taipei").to_pydatetime())
    rec = d.lock_v13(tx.iloc[:1])
    assert rec["call"] == "偏漲" and rec["confidence"] == "很強" and rec["status"] == "locked"
    assert d.lock_v13(tx.iloc[:1]) is None     # 不重複鎖定
    assert d.score(tx) == 1
    sc = d.read_jsonl(d.SCORES)[0]
    assert sc["hit"] is True and sc["in_range"] is None and sc["version"] == "v1.3"
    d.build_site(tx)
