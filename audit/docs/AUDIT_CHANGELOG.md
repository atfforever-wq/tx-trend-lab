# AUDIT_CHANGELOG｜稽核變更紀錄

分支：`audit/ON-STRATEGY-AUDIT-01`，基底 `main@1998b97`。**這些變更都沒有推上 GitHub**，正式排程照舊執行原程式。

| # | 檔案 | 變更 | 是否改變原策略判斷 | 測試 |
|---|---|---|---|---|
| C1 | `scripts/overnight.py` `hmm_high_vol()` | 少於 500 筆報酬時回傳 error（原本 2 筆也會給出判斷） | 否（正式資料約 4,000 筆） | 13 |
| C2 | `scripts/overnight.py` 新增 `hmm_filtered()` | 正向濾波機率＋模型可追溯資訊，存成 `hmm_v2` 欄位 | 否（只記錄） | 02、13 |
| C3 | `scripts/overnight.py` 新增 `us_freshness()` | 記錄美股資料日期與 `sox_stale`（美國假日重複採用前一次費半漲跌） | 否（只記錄；歷史上 72 天、8 次會改變 ON2） | 12b |
| C4 | `scripts/overnight.py` `lock()` | 新增 `on2d_action` 欄位；寫入雜湊鏈 | 否 | 11/15 |
| C5 | `scripts/overnight.py` `score()` | 新增 `on2d_pnl_ntd`、`hold_days`、`exit_roll`；寫入雜湊鏈結果 | 否 | 11/15 |
| C6 | `scripts/overnight.py` `page()` | 頁面風險文字「最差一晚 −6.4%」改為「指數 −10.06%（跨連假），帳戶約 −77%」（Neo 2026-12-23 已要求不再使用 −6.4%） | 否 | — |
| C7 | 新增 `src/ttl/forward_ledger.py` | 雜湊鏈台帳、驗證、更正、匯出 CSV、序貫信賴序列 | 否 | 10、10b、15b |
| C8 | 新增 `audit/`（harness、analysis、hmm_replay、tests、docs、out） | 稽核程式與證據 | 否 | 全部 |

原始 `scripts/overnight.py` 備份在 `audit/out/overnight_original.py`；差異見 `audit/ON-STRATEGY-AUDIT-01.patch`。
