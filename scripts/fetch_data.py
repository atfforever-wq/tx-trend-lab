"""下載並快取研究用資料到 data/（由 GitHub Actions 執行）。

輸出：
  data/tx_day.csv    台指期日盤，連續近月、換月調整
  data/tx_night.csv  台指期夜盤（2017 起），連續近月、換月調整
  data/sox.csv       費城半導體 ^SOX 日線
  data/twii.csv      加權指數 ^TWII 日線
  data/tsm.csv、ewt.csv、nasdaq.csv、spx.csv、vix.csv  台積電ADR、台灣ETF、那斯達克、標普500、VIX
  data/fetch_log.json 各檔列數與起訖日
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ttl import data  # noqa: E402
from ttl.sources import finmind, yahoo  # noqa: E402

OUT = ROOT / "data"


def main():
    OUT.mkdir(exist_ok=True)
    log = {}
    raw = finmind.fetch_futures_daily("TX", "2005-01-01", date.today().isoformat())
    for name, sess in (("tx_day", "position"), ("tx_night", "after_market")):
        df = data.build_adjusted(raw, session=sess)
        df.to_csv(OUT / f"{name}.csv", index=False)
        log[name] = {"rows": len(df), "first": df["date"].iloc[0], "last": df["date"].iloc[-1]}
    for name, sym in (("sox", "^SOX"), ("twii", "^TWII"), ("tsm", "TSM"), ("ewt", "EWT"),
                      ("nasdaq", "^IXIC"), ("spx", "^GSPC"), ("vix", "^VIX")):
        try:
            df = yahoo.fetch_daily(sym, "max")
            df.to_csv(OUT / f"{name}.csv", index=False)
            log[name] = {"rows": len(df), "first": df["date"].iloc[0], "last": df["date"].iloc[-1]}
        except Exception as e:  # 單一標的失敗不中斷
            log[name] = {"error": f"{type(e).__name__}: {e}"}
    (OUT / "fetch_log.json").write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(log, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
