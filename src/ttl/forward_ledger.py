"""不可回寫的前瞻決策台帳（雜湊鏈）。ON-STRATEGY-AUDIT-01 新增。

- 每個交易日一筆「決策快照」（空手也寫），只能追加。
- 每筆含 prev_hash 與 hash＝SHA-256(去掉 hash 欄位的標準化 JSON)；任何事後修改都會讓 verify() 失敗。
- 更正：只能追加 type="correction" 的紀錄，以 corrects 指向原紀錄 id，不改原紀錄。
- 結果（計分）：追加 type="result" 紀錄，以 result_of 指向決策 id。
- 不需常駐：由 GitHub Actions 或使用者手動執行 CLI。

CLI：
  python -m ttl.forward_ledger verify  [path]
  python -m ttl.forward_ledger export  [path] [out.csv]
  python -m ttl.forward_ledger stats   [path]
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[2] / "ledger" / "forward_chain.jsonl"
GENESIS = "0" * 64
REQUIRED_DECISION = ("id", "trade_date", "decided_at", "data_cutoff", "model_version", "params_hash",
                     "data_version", "signals", "decision")


def canon(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def rec_hash(rec: dict) -> str:
    body = {k: v for k, v in rec.items() if k != "hash"}
    return hashlib.sha256(canon(body).encode("utf-8")).hexdigest()


def read(path: Path | None = None) -> list[dict]:
    path = path or DEFAULT
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def append(rec: dict, path: Path | None = None) -> dict:
    """追加一筆；自動補 prev_hash、seq、hash。拒絕重複 id 與不完整的決策紀錄。"""
    path = path or DEFAULT
    rows = read(path)
    ok, msg = verify(path)
    if not ok:
        raise RuntimeError(f"台帳驗證失敗，拒絕寫入：{msg}")
    rec = dict(rec)
    rec.setdefault("type", "decision")
    if rec["type"] == "decision":
        miss = [k for k in REQUIRED_DECISION if k not in rec]
        if miss:
            raise ValueError(f"決策紀錄缺欄位：{miss}")
    if any(r.get("id") == rec.get("id") for r in rows):
        raise ValueError(f"id 已存在，不可覆寫：{rec.get('id')}（更正請用 type=correction）")
    if rec["type"] == "correction" and not any(r.get("id") == rec.get("corrects") for r in rows):
        raise ValueError("更正紀錄必須以 corrects 指向既有 id")
    if rec["type"] == "result" and not any(r.get("id") == rec.get("result_of") for r in rows):
        raise ValueError("結果紀錄必須以 result_of 指向既有決策 id")
    rec["seq"] = len(rows)
    rec["prev_hash"] = rows[-1]["hash"] if rows else GENESIS
    rec.pop("hash", None)
    rec["hash"] = rec_hash(rec)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(canon(rec) + "\n")
    return rec


def verify(path: Path | None = None) -> tuple[bool, str]:
    prev = GENESIS
    for i, r in enumerate(read(path)):
        if r.get("seq") != i:
            return False, f"第 {i} 筆 seq 不連續"
        if r.get("prev_hash") != prev:
            return False, f"第 {i} 筆 prev_hash 不符（鏈被改動或刪除）"
        if rec_hash(r) != r.get("hash"):
            return False, f"第 {i} 筆內容雜湊不符（紀錄被修改）"
        prev = r["hash"]
    return True, "OK"


def effective(path: Path | None = None) -> dict[str, dict]:
    """套用更正後的有效視圖（原紀錄保留，更正只覆蓋指定欄位）。"""
    out: dict[str, dict] = {}
    for r in read(path):
        if r.get("type") == "decision":
            out[r["id"]] = dict(r)
        elif r.get("type") == "correction" and r["corrects"] in out:
            out[r["corrects"]].update(r.get("fields", {}))
            out[r["corrects"]].setdefault("corrections", []).append(r["id"])
        elif r.get("type") == "result" and r["result_of"] in out:
            out[r["result_of"]]["result"] = r.get("result")
    return out


def export_csv(path: Path, out: Path) -> int:
    rows = list(effective(path).values())
    cols = ["trade_date", "id", "decided_at", "data_cutoff", "model_version", "params_hash", "data_version",
            "decision", "signals", "result", "corrections", "hash"]
    with out.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(r[k], ensure_ascii=False) if isinstance(r.get(k), (dict, list)) else r.get(k))
                        for k in cols})
    return len(rows)


# ---------------------------------------------------------------- 序貫檢定（事前設定，可隨時查看）
def confidence_sequence(x: list[float], sigma: float, alpha: float = 0.05, rho: float | None = None) -> tuple[float, float]:
    """常態混合（Robbins）時間一致信賴序列：對任何停止時點同時有效（anytime-valid），
    可以每天看，不會因反覆檢查而膨脹偽陽性。假設每晚報酬近似 sub-Gaussian（sigma 為保守的每晚標準差）。
    rho 預設依 60 晚最佳化。回傳平均值的（下界, 上界）。"""
    n = len(x)
    if n == 0:
        return (-math.inf, math.inf)
    rho = rho or 60.0
    m = sum(x) / n
    rad = sigma * math.sqrt(((n + rho) / (n * n)) * math.log((n + rho) / (rho * alpha * alpha)))
    return (m - rad, m + rad)


def verdict(x: list[float], sigma: float, alpha: float = 0.05) -> str:
    lo, hi = confidence_sequence(x, sigma, alpha)
    if lo > 0:
        return "有證據支持正優勢"
    if hi < 0:
        return "有證據顯示不具正優勢"
    return "尚無足夠證據"


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "verify"
    path = Path(argv[2]) if len(argv) > 2 else DEFAULT
    if cmd == "verify":
        ok, msg = verify(path)
        print(("通過" if ok else "失敗") + "：" + msg)
        return 0 if ok else 1
    if cmd == "export":
        out = Path(argv[3]) if len(argv) > 3 else path.with_suffix(".csv")
        print(f"匯出 {export_csv(path, out)} 筆 → {out}")
        return 0
    if cmd == "stats":
        eff = effective(path)
        x = [r["result"]["ret_net_basic"] for r in eff.values()
             if r.get("result") and r["decision"].get("on2d") == "做多" and r["result"].get("counted")]
        print(f"ON2-D 計分交易 {len(x)} 筆；判定：{verdict(x, sigma=0.012)}；CS={confidence_sequence(x, 0.012)}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
