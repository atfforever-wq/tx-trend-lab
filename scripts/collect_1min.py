"""每日下載期交所前 30 交易日每筆成交，聚合台指期近月 1 分 K，存成 data/tx_1min_v2/<日期>.csv（已存在則略過）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ttl import runlog  # noqa: E402
from ttl.sources import taifex_tick  # noqa: E402

OUT = ROOT / "data" / "tx_1min_v2"   # v2：修正同秒成交順序；舊資料夾 tx_1min 保留供對照


def main(max_files: int = 30):
    OUT.mkdir(parents=True, exist_ok=True)
    links = taifex_tick.list_zip_links(taifex_tick.fetch_page())
    print("找到", len(links), "個檔")
    saved, failed = 0, []
    for url in links[:max_files]:
        tag = Path(url).stem
        if any(OUT.glob(f"{tag}*.csv")):
            continue
        try:
            ticks = taifex_tick.download_csv(url)
            bars = taifex_tick.to_1min(ticks, "TX")
            if bars.empty:
                print(tag, "無 TX 成交")
                continue
            bars.to_csv(OUT / f"{tag}.csv", index=False)
            saved += 1
            print(tag, "→", len(bars), "根 1 分 K")
        except Exception as e:  # 單檔失敗不中斷
            print(tag, "失敗：", type(e).__name__, e)
            failed.append(tag)
    print("新存", saved, "檔")
    return {"found": len(links), "saved": saved, "failed": failed}


if __name__ == "__main__":
    with runlog.Run("ticks", "score") as R:
        r = main()
        have = sorted(p.stem[6:].replace("_", "-") for p in OUT.glob("Daily_*.csv"))
        R.rec["data_latest"] = {"期交所逐筆": have[-1] if have else None}
        R.note(f"新存 {r['saved']} 檔")
        if not r["found"] or r["failed"]:
            R.problem("期交所下載頁沒有檔案" if not r["found"] else f"{len(r['failed'])} 個檔案失敗：{r['failed'][:3]}")
