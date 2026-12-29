"""排程與資料健康狀態。把四件事分開看：排程有沒有完成、資料有沒有更新、通知伺服器有沒有收下、手機有沒有收到（無法得知）。

只讀台帳與執行紀錄，不抓外部資料；由 alerts.py 每次執行時呼叫，寫入 docs/health.json 給網頁顯示。
狀態：正常、等待（還沒到時間）、延遲、缺漏、失敗、異常。
"""
from __future__ import annotations

import csv
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ttl import market_calendar as cal, runlog  # noqa: E402

OUT = ROOT / "docs" / "health.json"
_before: str | None = None


def rj(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def item(id_, name, state, detail, nxt="不用處理", affects=False) -> dict:
    return {"id": id_, "name": name, "state": state, "detail": detail, "next": nxt, "affects": affects}


def _hm(iso: str) -> str:
    return iso[5:16].replace("T", " ").replace("-", "/")


def evaluate(now: datetime, problems: list[str] | None = None, root: Path = ROOT) -> dict:
    now = now.astimezone(cal.TPE)
    led, today, hm = root / "ledger", now.date().isoformat(), now.hour * 60 + now.minute
    opened, out = cal.is_tw_trading(today), []

    # 1 方向判斷（只供參考，不影響操作）
    fc = [r for r in rj(led / "forecasts.jsonl") if r["based_on"] == cal.prev_tw(today)]
    if not opened:
        out.append(item("direction", "方向判斷", "正常", "今天台股休市，不需要執行"))
    elif fc:
        late = all(r["status"] != "locked" for r in fc)
        out.append(item("direction", "方向判斷", "延遲" if late else "正常", f"{_hm(fc[-1]['locked_at'])} 鎖定" + ("，已過 08:45，不計分" if late else "")))
    else:
        out.append(item("direction", "方向判斷", "等待" if hm < 525 else "缺漏", "應在 08:45 前完成" if hm < 525 else "已過 08:45 仍沒有紀錄，只影響參考資訊"))

    # 2 過夜鎖定（影響操作）
    lk = [r for r in rj(led / "overnight.jsonl") if r["trade_date"] == today]
    wait = [r for r in runlog.read("overnight", led / "runs") if r["started_at"][:10] == today]
    if not opened:
        out.append(item("lock", "過夜規則鎖定", "正常", "今天台股休市，不需要執行"))
    elif lk:
        r = lk[-1]
        if r.get("signal_valid") is False:
            out.append(item("lock", "過夜規則鎖定", "異常", "資料異常，今天禁止操作：" + "；".join(r.get("block_reasons") or []), "今晚維持空手，不用補鎖", True))
        else:
            out.append(item("lock", "過夜規則鎖定", "正常" if r["status"] == "locked" else "延遲", f"{_hm(r['locked_at'])} 鎖定"))
    elif hm < 11 * 60 + 30:
        why = wait[-1]["error"] if wait and wait[-1]["error"] else None
        out.append(item("lock", "過夜規則鎖定", "等待", f"資料異常，等待重試：{why}" if why else "尚未鎖定，13:40 前完成即可"))
    else:
        out.append(item("lock", "過夜規則鎖定", "缺漏", "今天還沒有鎖定" if hm < 820 else "今天沒有在 13:40 前鎖定，不計分",
                        "13:40 前到 GitHub 的 Actions 手動執行 overnight.yml" if hm < 820 else "今晚維持空手", True))

    # 3 計分
    done = {r["id"] for r in rj(led / "overnight_scores.jsonl")}
    base = cal.expected_tw_date(now, 19 * 60)
    pend = [r["trade_date"] for r in rj(led / "overnight.jsonl") if r["id"] not in done and r["trade_date"] < base]
    out.append(item("score", "過夜計分", "延遲" if pend else "正常", f"{'、'.join(d[5:].replace('-', '/') for d in pend)} 還沒計分" if pend else "沒有逾期未計分"))

    # 4 台指期日線、逐筆成交
    p, last = root / "data" / "tx_day.csv", None
    if p.exists():
        with p.open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                last = row["date"]
    out.append(item("tx", "台指期日線", "正常" if last and last >= base else "延遲", f"最新 {last or '無'}，應有 {base}"))
    tk = sorted(x.stem[6:].replace("_", "-") for x in (root / "data" / "tx_1min_v2").glob("Daily_*.csv"))
    out.append(item("ticks", "期交所逐筆成交", "等待" if not tk else "正常" if tk[-1] >= base else "延遲", f"最新 {tk[-1]}，應有 {base}" if tk else "尚未產生（修正版第一次下載）"))

    # 5 各工作最近一次執行
    names = {"direction": "方向判斷排程", "overnight": "過夜規則排程", "ticks": "逐筆成交下載", "lb1": "LB1 模擬"}
    runs = {}
    for job, nm in names.items():
        rs = runlog.read(job, led / "runs")
        if not rs:
            continue
        r = runs[job] = rs[-1]
        d = f"{_hm(r['started_at'])} 執行"
        if r["scheduled_at"] and r["delayed"]:
            d += f"，比預定 {r['scheduled_at'][11:16]} 晚 {r['delay_min']} 分鐘"
        if r["error"]:
            d += f"；{r['error']}"
        st = "失敗" if r["status"] == "失敗" else "延遲" if r["delayed"] else "注意" if r["status"] != "成功" else "正常"
        # 過夜鎖定已完成時，舊的失敗不再影響操作
        out.append(item("run-" + job, nm, st, d, "看 GitHub Actions 的錯誤訊息", st == "失敗" and job == "overnight" and opened and not lk and hm < 820))

    # 6 盤中監控本身
    hb = runlog.read("alerts", led / "runs")
    if hb:
        gap = round((now - datetime.fromisoformat(hb[-1]["started_at"])).total_seconds() / 60)
        out.append(item("alerts", "波動監控", "延遲" if gap > 90 and cal.tw_session(now) else "正常", f"距上一筆紀錄 {gap} 分鐘"))
    if problems:
        out.append(item("quote", "盤中報價", "異常", "；".join(problems)[:200] + "。這段期間不會發出行情提醒", "自行看盤確認行情"))
    if not cal.covered(today) or (cal.COVER[1][:4] == today[:4] and today[5:7] == "12"):
        out.append(item("calendar", "交易日曆", "注意", f"休市表只到 {cal.COVER[1]}，請更新", "請小N更新休市表"))
    return {"updated": now.isoformat(timespec="seconds"), "trading_day": opened, "items": out}


def _sig(h: dict) -> list:
    return [(x["id"], x["state"]) for x in h["items"]]


def state_changed(h: dict) -> bool:
    try:
        return _sig(json.loads(_before)) != _sig(h) if _before else True
    except Exception:  # noqa: BLE001
        return True


def write(h: dict):
    global _before
    _before = OUT.read_text(encoding="utf-8") if OUT.exists() else None
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(h, ensure_ascii=False, indent=1), encoding="utf-8")


def restore():
    if _before is not None:
        OUT.write_text(_before, encoding="utf-8")
