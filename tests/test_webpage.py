import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import webpage as w  # noqa: E402


def put(p, rows):
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")


def test_night_state_counts_only_scored_trading_nights(tmp_path):
    lk = lambda d, a, hv: {"id": d, "trade_date": d, "status": "locked", "on2": {"action": a, "missing": []}, "hmm": {"high_vol": hv}}  # noqa: E731
    put(tmp_path / "overnight.jsonl", [lk("2026-12-23", "做多1口微台", True), lk("2026-12-24", "做多1口微台", False),
                                       lk("2026-12-25", "做多1口微台", False), lk("2026-12-28", "空手", False)])
    put(tmp_path / "overnight_scores.jsonl", [{"id": "2026-12-23", "on2_pnl_ntd": 5360, "counted": True},
                                              {"id": "2026-12-24", "on2_pnl_ntd": -3480, "counted": True},
                                              {"id": "2026-12-25", "counted": False}])
    s = w.night_state({}, tmp_path)
    assert (s["nights"], s["trades"], s["total"]) == (2, 1, -3480)
    assert [r["date"] for r in s["rows"]] == ["2026-12-23", "2026-12-24", "2026-12-28"]
    assert s["rows"][0]["action"] == "空手" and s["rows"][-1]["pnl"] is None


def test_nan_removed_and_monitor_readable(tmp_path):
    w.write_monitor_site({"time": "t", "global": {"x": {"chg1_pct": float("nan")}}}, tmp_path / "m.json", tmp_path)
    t = (tmp_path / "m.json").read_text(encoding="utf-8")
    assert "NaN" not in t and "site" in json.loads(t)


def test_direction_late_not_counted_and_fallback():
    fc = [{"id": "a", "version": "v1.3", "based_on": "2026-12-23", "status": "late", "call": "偏漲", "confidence": "強", "prior_close": 1, "expected_open": 1, "locked_at": "x"},
          {"id": "b", "version": "v1.2", "based_on": "2026-12-24", "status": "locked", "call": "偏跌", "confidence": "中", "prior_close": 1, "expected_open": 1, "locked_at": "x"}]
    d = w.direction_state(fc, [{"id": "a", "hit": True, "counted": False, "target_date": "2026-12-24"}])
    assert d["counted"] == 0 and d["late"] == 1 and d["late_hits"] == 1
    assert d["cur"]["v"] == "v1.2" and d["cur"]["date"] == "2026-12-28"   # 跳過 12/25 休市


def test_page_has_no_retired_content(tmp_path):
    w.write_index([], [], tmp_path / "i.html", tmp_path / "none.json", tmp_path)
    t = (tmp_path / "i.html").read_text(encoding="utf-8")
    assert not re.search(r"建議 ?5 ?萬|LB1|S0|ON1", t)
