"""下載台股當沖研究資料（證交所），逐交易日、可接續。

  python scripts/fetch_stocks.py --probe              只測最近 1 個交易日，輸出 reports/stocks_probe.md
  python scripts/fetch_stocks.py --start 2023-07-01 --max-days 60
        下載 start 之後尚未完成的交易日，最多 max-days 天；全部完成時印出 ALL_DONE

輸出（data/stocks/）：
  mi_YYYYMM.csv.gz   個股日行情（上市普通股）
  t86_YYYYMM.csv.gz  三大法人買賣超（股）
  dt_YYYYMM.csv.gz   可當沖名單與當沖成交股數
  mg_YYYYMM.csv.gz   融資融券餘額
  breadth.csv        每日上漲／下跌／持平家數
  punish.csv         處置股公告（起迄期間）
  done.txt           已完成的交易日
交易日曆取自 data/tx_day.csv（台指期日盤交易日＝台股交易日）。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from ttl.sources import twse  # noqa: E402

OUT = ROOT / "data" / "stocks"


def trading_days(start: str) -> list[str]:
    tx = pd.read_csv(ROOT / "data" / "tx_day.csv", usecols=["date"])
    return [d for d in tx["date"] if d >= start]


def append_month(prefix: str, df: pd.DataFrame, ymd: str) -> None:
    if df is None or df.empty:
        return
    p = OUT / f"{prefix}_{ymd[:6]}.csv.gz"
    if p.exists():
        old = pd.read_csv(p, dtype={"code": str, "date": str})
        old = old[old["date"] != ymd]
        df = pd.concat([old, df], ignore_index=True)
    df.to_csv(p, index=False, compression="gzip")


def one_day(ymd: str) -> dict:
    mi, breadth = twse.fetch_mi_index(ymd)
    if mi.empty:
        return {"date": ymd, "mi": 0}
    t86 = twse.fetch_t86(ymd)
    dt = twse.fetch_daytrade(ymd)
    mg = twse.fetch_margin(ymd)
    return {"date": ymd, "mi_df": mi, "breadth": breadth, "t86_df": t86, "dt_df": dt, "mg_df": mg,
            "mi": len(mi), "t86": len(t86), "dt": len(dt), "mg": len(mg)}


def probe() -> None:
    days = trading_days("2000-01-01")
    ymd = days[-1].replace("-", "")
    r = one_day(ymd)
    lines = [f"# 台股資料源實測（{ymd}）", ""]
    for k in ("mi", "t86", "dt", "mg"):
        df = r.get(f"{k}_df")
        lines.append(f"- {k}：{r.get(k, 0)} 列；欄位 {list(df.columns) if df is not None else '無'}")
        if df is not None and not df.empty:
            lines.append("```\n" + df.head(3).to_string() + "\n```")
    lines.append(f"- 漲跌家數：{r.get('breadth')}")
    try:
        pu = twse.fetch_punish(ymd[:6] + "01", ymd)
        lines.append(f"- 處置股（本月）：{len(pu)} 筆；例 {pu.head(3).to_dict(orient='records')}")
    except Exception as e:
        lines.append(f"- 處置股：失敗 {type(e).__name__}: {e}")
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "stocks_probe.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--start", default="2023-07-01")
    ap.add_argument("--max-days", type=int, default=60)
    a = ap.parse_args()
    if a.probe:
        probe()
        return
    OUT.mkdir(parents=True, exist_ok=True)
    done_p = OUT / "done.txt"
    done = set(done_p.read_text().split()) if done_p.exists() else set()
    todo = [d.replace("-", "") for d in trading_days(a.start) if d.replace("-", "") not in done]
    print(f"待下載 {len(todo)} 個交易日，本次最多 {a.max_days}")
    bpath = OUT / "breadth.csv"
    for ymd in todo[: a.max_days]:
        try:
            r = one_day(ymd)
        except Exception as e:  # 單日失敗：記錄後跳過，下次再補
            print(ymd, "失敗：", type(e).__name__, e)
            continue
        if r["mi"]:
            for k in ("mi", "t86", "dt", "mg"):
                append_month(k, r[f"{k}_df"], ymd)
            b = pd.DataFrame([r["breadth"]])
            b.to_csv(bpath, mode="a", header=not bpath.exists(), index=False)
        with done_p.open("a") as f:
            f.write(ymd + "\n")
        print(ymd, {k: r.get(k) for k in ("mi", "t86", "dt", "mg")})
    remaining = len(todo) - min(len(todo), a.max_days)
    if remaining == 0:
        try:
            pu = twse.fetch_punish(a.start.replace("-", ""), date.today().strftime("%Y%m%d"))
            pu.to_csv(OUT / "punish.csv", index=False)
            print("處置股", len(pu), "筆")
        except Exception as e:
            print("處置股下載失敗：", e)
        print("ALL_DONE")
    else:
        print("REMAINING", remaining)


if __name__ == "__main__":
    main()
