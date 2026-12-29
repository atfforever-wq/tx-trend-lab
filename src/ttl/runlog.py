"""每次排程執行的紀錄：預定、實際開始、完成、資料最新時間、狀態、錯誤原因、是否影響操作判斷。

存在 ledger/runs/<工作>_<年月>.jsonl，每個工作各寫各的檔，避免同時推送時互相衝突。
GitHub 不提供「排隊前」的時間，預定時間由觸發的 cron 推算；每 10 分鐘一次的排程可能低估延遲。
"""
from __future__ import annotations

import json
import os
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "ledger" / "runs"
TPE = timezone(timedelta(hours=8))
LATE_MIN = 30        # 晚於預定 30 分鐘以上標記延遲


def _field(expr: str, lo: int, hi: int) -> set[int]:
    out = set()
    for part in expr.split(","):
        rng, _, step = part.partition("/")
        a, b = (lo, hi) if rng == "*" else (int(rng.split("-")[0]), int(rng.split("-")[-1]))
        if step and rng != "*" and "-" not in rng:
            b = hi
        out |= set(range(a, b + 1, int(step or 1)))
    return out


def last_due(cron: str, now: datetime) -> datetime | None:
    """cron（UTC）在 now 以前最近一次的預定時間。"""
    mi, h, dom, mon, dow = cron.split()
    M, H, D, O, W = _field(mi, 0, 59), _field(h, 0, 23), _field(dom, 1, 31), _field(mon, 1, 12), {x % 7 for x in _field(dow, 0, 7)}
    t = now.astimezone(timezone.utc).replace(second=0, microsecond=0)
    for _ in range(60 * 24 * 35):
        if t.minute in M and t.hour in H and t.day in D and t.month in O and t.isoweekday() % 7 in W:
            return t
        t -= timedelta(minutes=1)
    return None


def trigger() -> tuple[str, str | None]:
    """(觸發方式, cron)。讀 GitHub 提供的事件檔；本機執行時為 local。"""
    ev, p = os.environ.get("GITHUB_EVENT_NAME", "local"), os.environ.get("GITHUB_EVENT_PATH", "")
    try:
        return ev, json.loads(Path(p).read_text(encoding="utf-8")).get("schedule")
    except Exception:  # noqa: BLE001
        return ev, None


class Run:
    def __init__(self, job: str, mode: str = "", now=None, folder: Path | None = None, save_ok: bool = True):
        self._now = now or (lambda: datetime.now(TPE))
        self.folder, self.save_ok = folder or RUNS, save_ok
        s = self._now()
        ev, cron = trigger()
        due = last_due(cron, s) if cron else None
        delay = round((s - due).total_seconds() / 60) if due else None
        self.rec = {"job": job, "mode": mode, "event": ev, "cron": cron,
                    "scheduled_at": due.astimezone(TPE).isoformat(timespec="minutes") if due else None,
                    "started_at": s.isoformat(timespec="seconds"), "finished_at": None, "delay_min": delay,
                    "delayed": bool(delay is not None and delay > LATE_MIN), "status": "成功", "error": None,
                    "data_latest": {}, "data_updated": None, "affects_signal": False, "notes": [],
                    "run_id": os.environ.get("GITHUB_RUN_ID")}

    def note(self, msg: str):
        self.rec["notes"].append(str(msg)[:200])

    def problem(self, msg: str, affects: bool = False):
        """有問題但沒有中斷。"""
        self.rec["status"] = "部分異常"
        self.rec["error"] = "；".join(filter(None, [self.rec["error"], str(msg)[:300]]))
        self.rec["affects_signal"] |= affects

    def save(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        p = self.folder / f"{self.rec['job']}_{self.rec['started_at'][:7].replace('-', '')}.jsonl"
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(self.rec, ensure_ascii=False) + "\n")

    def __enter__(self):
        return self

    def __exit__(self, et, ev, tb):
        self.rec["finished_at"] = self._now().isoformat(timespec="seconds")
        if et and not (et is SystemExit and not ev.code):
            self.rec.update(status="失敗", error=f"{et.__name__}: {ev}"[:300], affects_signal=self.rec["job"] in ("overnight", "direction"))
            traceback.print_exception(et, ev, tb)
        if self.rec["status"] == "失敗":
            self.save_ok = True
        if self.save_ok:
            self.save()
        return False       # 失敗照樣拋出，GitHub 會顯示紅色叉叉


def read(job: str, folder: Path | None = None) -> list[dict]:
    out = []
    for p in sorted((folder or RUNS).glob(f"{job}_*.jsonl"))[-2:]:
        for x in p.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(x))
            except json.JSONDecodeError:
                continue
    return out
