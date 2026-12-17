"""P0 資料源實測：逐一測試免費資料源，輸出實測報告（reports/probe_YYYYMMDD.md／.json）。

每個資料源獨立測試，一個失敗不影響其他；報告如實記錄成功、失敗與錯誤訊息。
執行：python scripts/probe_sources.py
"""
from __future__ import annotations

import json
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ttl.sources import finmind, taifex_tick, yahoo  # noqa: E402

TPE = timezone(timedelta(hours=8))
NOW = datetime.now(TPE)


def run(name, fn):
    t0 = time.time()
    try:
        detail = fn()
        return {"source": name, "ok": True, "seconds": round(time.time() - t0, 1), **detail}
    except Exception as e:  # 實測報告要記錄所有失敗原因
        return {"source": name, "ok": False, "seconds": round(time.time() - t0, 1),
                "error": f"{type(e).__name__}: {e}",
                "trace": traceback.format_exc(limit=3)}


def probe_finmind():
    start = "1998-07-01"
    end = NOW.strftime("%Y-%m-%d")
    raw = finmind.fetch_futures_daily("TX", start, end)
    cont = finmind.continuous_front(raw)
    sessions = sorted(raw["trading_session"].dropna().unique().tolist()) if not raw.empty else []
    per_session = {}
    for s in sessions:
        c = cont[cont["trading_session"] == s]
        per_session[s] = {"days": len(c), "first": c["date"].min(), "last": c["date"].max()}
    return {
        "raw_rows": len(raw),
        "continuous_rows": len(cont),
        "sessions": sessions,
        "per_session": per_session,
        "last_5": cont.tail(5).to_dict(orient="records"),
    }


def probe_yahoo(symbol):
    def _f():
        df = yahoo.fetch_daily(symbol, "max")
        return {"rows": len(df), "first": df["date"].min(), "last": df["date"].max(),
                "last_3": df.tail(3).to_dict(orient="records")}
    return _f


def probe_tick():
    html = taifex_tick.fetch_page()
    links = taifex_tick.list_zip_links(html)
    out = {"zip_links_found": len(links), "first_3_links": links[:3]}
    if not links:
        out["html_head"] = html[:1500]
        raise RuntimeError("下載頁找不到 zip 連結；已附頁面開頭供修正解析規則")
    ticks = taifex_tick.download_csv(links[0])
    tx = ticks[ticks["product"] == "TX"]
    bars = taifex_tick.to_1min(ticks, "TX")
    out.update({
        "columns": list(ticks.columns),
        "total_ticks": len(ticks),
        "tx_ticks": len(tx),
        "dates_in_file": sorted(ticks["date"].unique().tolist())[:5],
        "time_min": tx["time"].min() if not tx.empty else None,
        "time_max": tx["time"].max() if not tx.empty else None,
        "tx_expiries": sorted(tx["expiry"].unique().tolist())[:8],
        "bars_1min": len(bars),
        "bars_first_ts": str(bars["minute"].min()) if not bars.empty else None,
        "bars_last_ts": str(bars["minute"].max()) if not bars.empty else None,
    })
    return out


def to_md(results):
    lines = [f"# 資料源實測報告　{NOW:%Y-%m-%d %H:%M}（台北時間）", "",
             "| 資料源 | 結果 | 耗時(秒) | 重點 |", "|---|---|---|---|"]
    for r in results:
        if r["ok"]:
            keys = {k: v for k, v in r.items()
                    if k not in ("source", "ok", "seconds", "last_5", "last_3", "trace")}
            brief = "; ".join(f"{k}={v}" for k, v in list(keys.items())[:6])
            lines.append(f"| {r['source']} | ✅ 成功 | {r['seconds']} | {brief} |")
        else:
            lines.append(f"| {r['source']} | ❌ 失敗 | {r['seconds']} | {r['error']} |")
    lines += ["", "完整內容見同名 .json 檔。"]
    return "\n".join(lines)


def main():
    results = [
        run("FinMind 台指期日線（TX）", probe_finmind),
        run("Yahoo 加權指數 ^TWII", probe_yahoo("^TWII")),
        run("Yahoo 費城半導體 ^SOX", probe_yahoo("^SOX")),
        run("期交所 每筆成交（30 日）", probe_tick),
    ]
    out_dir = ROOT / "reports"
    out_dir.mkdir(exist_ok=True)
    stem = out_dir / f"probe_{NOW:%Y%m%d_%H%M}"
    stem.with_suffix(".json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    md = to_md(results)
    stem.with_suffix(".md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
