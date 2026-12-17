"""下載台指選擇權（TXO）日資料，供「選擇權賣方收租」研究。可接續（已存在的月份跳過，當月重抓）。

  python scripts/fetch_options.py --start 2015-01

輸出 data/txo/txo_YYYYMM.csv.gz：只留日盤、履約價在加權指數 ±12% 內的契約。
欄位：date, contract_date, strike_price, call_put, open, max, min, close, volume, settlement_price, open_interest
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pandas as pd  # noqa: E402

from fetch_chips import get  # noqa: E402

OUT = ROOT / "data" / "txo"
KEEP = ["date", "contract_date", "strike_price", "call_put", "open", "max", "min", "close",
        "volume", "settlement_price", "open_interest"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2015-01")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    tw = pd.read_csv(ROOT / "data" / "twii.csv", usecols=["date", "close"]).rename(columns={"close": "twii"})
    this_month = date.today().strftime("%Y%m")
    for m in pd.period_range(a.start, date.today().strftime("%Y-%m"), freq="M"):
        tag = m.strftime("%Y%m")
        p = OUT / f"txo_{tag}.csv.gz"
        if p.exists() and tag != this_month:
            continue
        df = pd.DataFrame()
        for attempt in range(4):
            try:
                df = get("TaiwanOptionDaily", "TXO", m.start_time.strftime("%Y-%m-%d"), m.end_time.strftime("%Y-%m-%d"))
                break
            except Exception as e:
                print(tag, "重試", attempt, e)
                time.sleep(20 * (attempt + 1))
        if df.empty:
            print(tag, "無資料")
            continue
        if "trading_session" in df.columns:
            df = df[df["trading_session"].astype(str).str.contains("position")]
        df = df[[c for c in KEEP if c in df.columns]].merge(tw, on="date", how="left")
        df = df[(df["strike_price"] - df["twii"]).abs() <= 0.12 * df["twii"]].drop(columns="twii")
        df.to_csv(p, index=False, compression="gzip")
        print(tag, len(df), "列")
        time.sleep(1)
    print("ALL_DONE")


if __name__ == "__main__":
    main()
