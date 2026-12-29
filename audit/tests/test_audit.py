"""ON-STRATEGY-AUDIT-01 稽核測試（15 類）。執行：python -m pytest -q audit/tests -rA"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "audit"))

import harness as H  # noqa: E402
from ttl import forward_ledger as fl  # noqa: E402

OUT = ROOT / "audit" / "out"


@pytest.fixture(scope="module")
def frame():
    if not (OUT / "frame.pkl").exists():
        pytest.skip("audit/out/frame.pkl 未產生（先執行 python audit/harness.py）")
    return pd.read_pickle(OUT / "frame.pkl")


# 1. 原始策略重現 -------------------------------------------------------------
def test_01_reproduce_live_ledger(frame):
    """目的：稽核重建的 ON1 訊號與 12/23 損益必須和 GitHub 前瞻台帳一致。"""
    locks = {json.loads(x)["trade_date"]: json.loads(x) for x in (ROOT / "ledger/overnight.jsonl").read_text().splitlines()}
    for d in ("2026-12-18", "2026-12-23"):
        row = frame[frame["date"] == d].iloc[0]
        assert bool(row["on1"]) == (locks[d]["action"] != "空手")
    row = frame[frame["date"] == "2026-12-23"].iloc[0]
    assert round((row["pts"] - 8) * 10) == 5360  # overnight_scores.jsonl：on2_pnl_ntd 5360


# 2. HMM 前視偏誤 --------------------------------------------------------------
def test_02_filter_has_no_lookahead():
    """目的：正向濾波在 t 的機率不可因加入 t 之後的資料而改變；Viterbi/平滑則會改變。"""
    rng = np.random.default_rng(1)
    x = np.concatenate([rng.normal(0, .007, 400), rng.normal(0, .02, 100), rng.normal(0, .007, 200)])
    hm = H._fit(x[:500])
    full = H.forward_filter(hm, x)
    part = H.forward_filter(hm, x[:403])
    assert np.allclose(full[:403], part)
    smooth_full = hm.predict_proba(x.reshape(-1, 1))[:403]
    smooth_part = hm.predict_proba(x[:403].reshape(-1, 1))
    assert np.abs(smooth_full - smooth_part).max() > 0.01  # 平滑（forward-backward）結果會被未來資料改寫


# 3. HMM 標籤翻轉 --------------------------------------------------------------
def test_03_label_alignment_semantic():
    """目的：狀態索引順序互換時，高波動狀態仍以變異數判定，不假設 State 0＝低波動。"""
    rng = np.random.default_rng(2)
    x = np.concatenate([rng.normal(0, .02, 300), rng.normal(0, .006, 700)])
    hm = H._fit(x)
    hi, vols = H._aligned(hm)
    assert vols[hi] == vols.max()
    hm.means_ = hm.means_[::-1].copy(); hm.covars_ = hm.covars_[::-1].copy()
    hm.startprob_ = hm.startprob_[::-1].copy(); hm.transmat_ = hm.transmat_[::-1, ::-1].copy()
    hi2, vols2 = H._aligned(hm)
    assert hi2 != hi and vols2[hi2] == vols2.max()


# 4. 歷史重播 ------------------------------------------------------------------
def test_04_historical_replay():
    """目的：≥30 個歷史日期只用當時資料重算，現行程式寫法（Viterbi 最後一天）與即時濾波一致率 ≥95%。"""
    r = json.loads((OUT / "hmm_replay.json").read_text())
    assert r["n_dates"] >= 30
    assert r["viterbi_vs_filter_agree"] >= 0.95


# 5. 換月 ----------------------------------------------------------------------
def test_05_roll_adjustment():
    """目的：換月調整後，換月日不出現價差跳空；raw_close 保留實際報價。"""
    from ttl.data import build_adjusted
    raw = pd.DataFrame({
        "date": ["d1", "d2", "d2", "d3", "d3", "d4"], "futures_id": "TX",
        "contract_date": ["A", "A", "B", "A", "B", "B"], "trading_session": "position",
        "open": [100, 101, 111, 102, 112, 113], "max": 0, "min": 0,
        "close": [100, 101, 111, 102, 112, 114], "volume": [10, 10, 5, 1, 10, 10]})
    out = build_adjusted(raw)
    assert list(out["contract_date"]) == ["A", "A", "B", "B"]
    assert out["close"].diff().iloc[2] == 1.0  # 102→112 原始跳 10，調整後只剩真實變動 1（以 d3 新舊價差 10 調整）
    assert list(out["raw_close"]) == [100, 101, 112, 114]


def test_05b_roll_nights_flagged(frame):
    """目的：出場日換月的晚上要能辨識（供敏感度分析）。"""
    assert frame["exit_roll"].sum() > 100


# 6. 連假 ----------------------------------------------------------------------
def test_06_long_holiday(frame):
    """目的：2025-04-02 進場、04-07 出場（跨清明）持有 5 天，指數約 −10%。"""
    row = frame[frame["date"] == "2025-04-02"].iloc[0]
    assert row["hold_days"] == 5 and str(row["next_date"].date()) == "2025-04-07"
    assert -0.105 < row["ret"] < -0.095


# 7. 事件時間 ------------------------------------------------------------------
def et_to_taipei(local: str) -> str:
    t = datetime.fromisoformat(local).replace(tzinfo=ZoneInfo("America/New_York"))
    return t.astimezone(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%d %H:%M")


def test_07_event_timezone():
    """目的：美東 08:30 公布的數據，冬令＝台北 21:30、夏令＝台北 20:30；14:00 FOMC 冬令＝隔日 03:00。"""
    assert et_to_taipei("2027-01-13 08:30") == "2027-01-13 21:30"
    assert et_to_taipei("2027-07-14 08:30") == "2027-07-14 20:30"
    assert et_to_taipei("2027-01-27 14:00") == "2027-01-28 03:00"


# 8. 交易成本 ------------------------------------------------------------------
def test_08_cost_model():
    """目的：期交稅十萬分之二／邊；基本情境＝稅＋手續費 30 元來回（3 點）＋滑價 2 點。"""
    c = H.cost_pts(pd.Series([38000.0]), "basic").iloc[0]
    assert abs(c - (2 * 0.00002 * 38000 + 3 + 2)) < 1e-9
    assert H.cost_pts(pd.Series([38000.0]), "ideal").iloc[0] == 0
    assert H.cost_pts(pd.Series([38000.0]), "stress").iloc[0] > H.cost_pts(pd.Series([38000.0]), "conservative").iloc[0]


# 9. 隨機基準 ------------------------------------------------------------------
def test_09_random_baseline(frame):
    """目的：隨機基準與實際交易數相同，勝過比例在 0～1 之間。"""
    import analysis as A
    m = frame["on2"].astype("boolean")
    out = A.random_baseline(frame, m, n_sims=200)
    for o in out:
        assert 0 <= o["beat_share"] <= 1 and o["trades"] == int(m[frame["period"] == o["period"]].fillna(False).sum())


# 10. 台帳不可回寫 --------------------------------------------------------------
def _dec(i):
    return {"id": f"D-{i}", "trade_date": i, "decided_at": "t", "data_cutoff": "c", "model_version": "v",
            "params_hash": "p", "data_version": "dv", "signals": {}, "decision": {"on2d": "空手"}}


def test_10_ledger_tamper_detected(tmp_path):
    """目的：修改、刪除或重複寫入都會被拒絕或偵測。"""
    p = tmp_path / "c.jsonl"
    for i in ("2026-01-01", "2026-01-02", "2026-01-03"):
        fl.append(_dec(i), p)
    assert fl.verify(p)[0]
    with pytest.raises(ValueError):
        fl.append(_dec("2026-01-02"), p)
    lines = p.read_text().splitlines()
    lines[1] = lines[1].replace("空手", "做多")
    p.write_text("\n".join(lines) + "\n")
    assert not fl.verify(p)[0]
    with pytest.raises(RuntimeError):
        fl.append(_dec("2026-01-04"), p)
    q = tmp_path / "d.jsonl"
    for i in ("a", "b", "c"):
        fl.append(_dec(i), q)
    ls = q.read_text().splitlines(); del ls[1]; q.write_text("\n".join(ls) + "\n")
    assert not fl.verify(q)[0]


def test_10b_correction_appends_only(tmp_path):
    p = tmp_path / "c.jsonl"
    fl.append(_dec("x"), p)
    fl.append({"id": "C-1", "type": "correction", "corrects": "D-x", "fields": {"decision": {"on2d": "做多"}}}, p)
    eff = fl.effective(p)
    assert eff["D-x"]["decision"]["on2d"] == "做多" and fl.read(p)[0]["decision"]["on2d"] == "空手"
    assert fl.verify(p)[0]


# 11 & 15. 決策快照一致性＋整合測試 ----------------------------------------------
def _synthetic_tx(n=400, seed=3):
    rng = np.random.default_rng(seed)
    c = 10000 * np.exp(np.cumsum(rng.normal(0.0005, 0.01, n)))
    dates = pd.bdate_range("2024-01-01", periods=n).strftime("%Y-%m-%d")
    df = pd.DataFrame({"date": dates, "contract_date": "202601", "open": c * (1 + rng.normal(0, .002, n)),
                       "high": c * 1.01, "low": c * .99, "close": c, "volume": 1000, "raw_close": c, "roll": 0})
    return df.round(0)


def test_11_15_lock_score_chain_integration(tmp_path, monkeypatch):
    """目的：鎖定→寫入雜湊鏈→隔日計分；鏈上決策與鎖定紀錄一致，ON2-D 損益有記錄，鏈驗證通過。"""
    import overnight as O
    monkeypatch.setattr(O, "LOCKS", tmp_path / "locks.jsonl")
    monkeypatch.setattr(O, "SCORES", tmp_path / "scores.jsonl")
    monkeypatch.setattr(fl, "DEFAULT", tmp_path / "chain.jsonl")
    tx = _synthetic_tx()
    day = pd.Timestamp(tx["date"].iloc[-1]) + pd.Timedelta(days=1)
    while day.weekday() >= 5:
        day += pd.Timedelta(days=1)
    TPE = timezone(timedelta(hours=8))
    monkeypatch.setattr(O, "now", lambda: datetime(day.year, day.month, day.day, 7, 30, tzinfo=TPE))
    m = {"futures_oi": {"外資": {"chg5": 6000}, "投信": {"chg5": 0}},
         "global": {"費半": {"date": "x", "chg1_pct": 0.1}, "VIX": {"date": "x", "close": 15}},
         "quality": {"ok": True, "level": "正常", "issues": [], "second": {}, "latest": {}}}
    rec = O.lock(tx, m)
    chain = fl.read()
    assert len(chain) == 1 and chain[0]["decision"]["on2"] == ("做多" if rec["on2"]["action"] != "空手" else "空手")
    assert chain[0]["data_cutoff"] == tx["date"].iloc[-1]
    # 隔日：加上今天與明天的日線後計分
    t2 = tx.copy()
    for k, dd in enumerate((day, day + pd.Timedelta(days=1))):
        r = t2.iloc[-1].copy(); r["date"] = dd.strftime("%Y-%m-%d"); r["close"] = r["raw_close"] = r["close"] + 10 * (k + 1)
        r["open"] = r["close"] - 5
        t2 = pd.concat([t2, r.to_frame().T], ignore_index=True)
    O.score(t2)
    sc = [json.loads(x) for x in (tmp_path / "scores.jsonl").read_text().splitlines()]
    assert sc[0]["on2d_pnl_ntd"] is not None or "high_vol" not in (rec.get("hmm") or {})
    assert fl.verify()[0] and any(r["type"] == "result" for r in fl.read())


# 12. 資料缺漏 ------------------------------------------------------------------
def test_12_missing_data():
    """目的：籌碼缺漏時 ON2 分數為缺漏（不可當 0 分）；factor_score 回報缺漏欄位。"""
    row = pd.Series({"fi_chg5": np.nan, "it_chg5": 10, "vix_close": 30, "sox_chg1": -3, "sox_reused": False})
    assert np.isnan(H.on2_score(row))
    import overnight as O
    fs = O.factor_score({})
    assert set(fs["missing"]) == {"外資", "投信", "VIX", "費半"} and fs["score"] == 0


def test_12b_stale_us_detected():
    """目的：美股資料日期與上一筆鎖定相同（美國假日）時標示 sox_stale。"""
    import overnight as O
    m = {"global": {"費半": {"date": "2026-11-26"}, "VIX": {"date": "2026-11-26"}}}
    prev = {"on2": {"us_dates": {"費半": "2026-11-26"}}}
    assert O.us_freshness(m, prev)["sox_stale"] is True
    assert O.us_freshness(m, {"on2": {"us_dates": {"費半": "2026-11-25"}}})["sox_stale"] is False


# 13. 模型異常 ------------------------------------------------------------------
def test_13_model_failure_is_reported():
    """目的：資料不足無法配適時回傳 error，不可拋例外中斷鎖定。"""
    import overnight as O
    tiny = _synthetic_tx(3)
    assert "error" in O.hmm_filtered(tiny) and "error" in O.hmm_high_vol(tiny)


# 14. 風險計算 ------------------------------------------------------------------
def test_14_risk_math():
    """目的：指數 38,306、微台每點 10 元：跌 10% 損失 38,306 元＝5 萬帳戶 76.6%（約 7.7 倍槓桿）。"""
    notional = 38306 * 10
    assert round(notional * 0.10) == 38306
    assert round(100 * notional * 0.10 / 50000, 1) == 76.6
    assert round(notional / 50000, 2) == 7.66


# 15b. 序貫檢定 -----------------------------------------------------------------
def test_15b_confidence_sequence():
    """目的：信賴序列在虛無假設（平均 0）下，連續每天檢查 2,000 晚，誤判正優勢比例 ≤ 5%。"""
    rng = np.random.default_rng(7)
    false_pos = 0
    for _ in range(300):
        x = rng.normal(0, 0.012, 2000)
        cs = np.cumsum(x)
        hit = False
        for n in range(20, 2001, 20):
            lo, _ = fl.confidence_sequence(list(x[:n]), 0.012)
            if lo > 0:
                hit = True; break
        false_pos += hit
    assert false_pos / 300 <= 0.05
