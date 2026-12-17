"""下載籌碼研究資料（FinMind，免費資料集），存到 data/：
  chips_fut_inst.csv  台指期三大法人（2018-06 起）：每日各法人多空未平倉口數
  chips_opt_inst.csv  台指選擇權三大法人（2018-06 起）
  txo_pcr.csv         台指選擇權日盤 賣權／買權 未平倉量比（2010 起，逐年下載後彙總）
任何一項失敗只記錄，不中斷。
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data"
API = "https://api.finmindtrade.com/api/v4/data"


def get(dataset: str, data_id: str, start: str, end: str) -> pd.DataFrame:
    headers = {}
    tok = os.environ.get("FINMIND_TOKEN", "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    r = requests.get(API, params={"dataset": dataset, "data_id": data_id, "start_date": start,
                                  "end_date": end}, headers=headers, timeout=180)
    r.raise_for_status()
    body = r.json()
    if body.get("status") not in (200, None):
        raise RuntimeError(f"{dataset}: {body.get('status')} {body.get('msg')}")
    return pd.DataFrame(body.get("data", []))


def main():
    OUT.mkdir(exist_ok=True)
    today = date.today().isoformat()
    log = {}
    for name, ds, did in (("chips_fut_inst", "TaiwanFuturesInstitutionalInvestors", "TX"),
                          ("chips_opt_inst", "TaiwanOptionInstitutionalInvestors", "TXO")):
        try:
            df = get(ds, did, "2018-06-01", today)
            df.to_csv(OUT / f"{name}.csv", index=False)
            log[name] = {"rows": len(df), "cols": list(df.columns)[:20],
                         "first": df["date"].min() if len(df) else None, "last": df["date"].max() if len(df) else None}
        except Exception as e:
            log[name] = {"error": f"{type(e).__name__}: {e}"}
    try:
        parts = []
        months = pd.period_range("2010-01", date.today().strftime("%Y-%m"), freq="M")
        for m in months:
            start, end = m.start_time.strftime("%Y-%m-%d"), m.end_time.strftime("%Y-%m-%d")
            for attempt in range(3):
                try:
                    df = get("TaiwanOptionDaily", "TXO", start, end)
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    time.sleep(10)
            if df.empty:
                continue
            if "trading_session" in df.columns:
                df = df[df["trading_session"].astype(str).str.contains("position")]
            g = df.groupby(["date", "call_put"])["open_interest"].sum().unstack()
            parts.append(g)
            time.sleep(0.5)
        pcr = pd.concat(parts)
        pcr.columns = [str(c).lower() for c in pcr.columns]
        pcr = pcr.reset_index()
        put_col = next(c for c in pcr.columns if c in ("put", "賣權"))
        call_col = next(c for c in pcr.columns if c in ("call", "買權"))
        pcr["pcr_oi"] = pcr[put_col] / pcr[call_col]
        pcr.to_csv(OUT / "txo_pcr.csv", index=False)
        log["txo_pcr"] = {"rows": len(pcr), "first": pcr["date"].min(), "last": pcr["date"].max(),
                          "cols": list(pcr.columns)}
    except Exception as e:
        log["txo_pcr"] = {"error": f"{type(e).__name__}: {e}"}
    (OUT / "chips_log.json").write_text(json.dumps(log, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(log, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
