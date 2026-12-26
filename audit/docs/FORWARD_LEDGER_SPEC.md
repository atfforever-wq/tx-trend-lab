# FORWARD_LEDGER_SPEC｜不可回寫的前瞻交易台帳

## 實作
- 模組：`src/ttl/forward_ledger.py`（新增）
- 檔案：`ledger/forward_chain.jsonl`（只能追加，每行一筆 JSON）
- 寫入點：`scripts/overnight.py` 的 `lock()` → `chain_decision()`、`score()` → `chain_result()`（稽核分支）。寫入失敗只印出訊息，不影響原本的 `overnight.jsonl`。
- 不需常駐：GitHub Actions 照原排程執行；也可在電腦上手動執行。

## 紀錄類型與欄位

| type | 何時寫 | 主要欄位 |
|---|---|---|
| decision | 每個鎖定日（空手也寫） | id＝`D-日期`、trade_date、decided_at（鎖定時間）、status（locked／late）、data_cutoff（資料截止日）、model_version、params_hash（overnight.py 程式雜湊）、data_version（最近 250 日行情雜湊）、signals（ON1 均線、ON2 分數與項目、缺漏、美股日期、sox_stale、HMM 原版與濾波版、機率、模型參數雜湊）、decision（on1／on2／on2d）、planned（模擬進出場價格規則、基本成本點數） |
| result | 計分時 | id＝`R-日期`、result_of、entry、exit、gross_pts、ret_net_basic、counted |
| correction | 需要更正時 | id、corrects（原 id）、fields（要更正的欄位）。原紀錄保留，`effective()` 視圖套用更正 |

每筆都有 seq（連續序號）、prev_hash（前一筆的雜湊；第一筆為 64 個 0）、hash（本筆去掉 hash 欄位後的標準化 JSON 做 SHA-256）。

## 保證機制

| 要求 | 做法 | 測試 |
|---|---|---|
| 原始決策不得事後修改 | 修改任一字元，hash 就不符，`verify()` 失敗 | 測試 10 |
| 刪除或插入可被發現 | prev_hash 鏈與 seq 連續性 | 測試 10 |
| 重複 id 拒絕 | `append()` 檢查 | 測試 10 |
| 鏈已損壞時拒絕再寫入 | `append()` 先執行 `verify()` | 測試 10 |
| 更正只能追加 | correction 類型；`effective()` 套用 | 測試 10b |
| 快照與鎖定一致 | 整合測試比對 decision 與 overnight.jsonl | 測試 11/15 |
| 程式重啟後可查 | 純檔案，存回 repo | — |
| 匯出 CSV | `python -m ttl.forward_ledger export` | — |

## 手動操作（電腦上，資訊新手版）
1. 安裝 Python 3.11 以上與 git，並在命令提示字元執行 `git clone https://github.com/atfforever-wq/tx-trend-lab`。
2. 進入資料夾：`cd tx-trend-lab`，再執行 `pip install -r requirements.txt`。
3. 驗證台帳：`python -m ttl.forward_ledger verify`（要先設定 `set PYTHONPATH=src`）。看到「通過：OK」即表示沒有被改過。
4. 匯出：`python -m ttl.forward_ledger export ledger\forward_chain.jsonl 台帳.csv`，用 Excel 開啟。
5. 統計：`python -m ttl.forward_ledger stats`，會顯示 ON2-D 計分筆數與序貫判定（有證據支持正優勢／尚無足夠證據／有證據顯示不具正優勢）。

## 限制
- 雜湊鏈防止「事後偷改」，但無法防止有人重寫整條鏈。要防止重寫，需要外部錨點，例如每天把最新 hash 寫進 GitHub commit 訊息或推播，讓 git 歷史成為錨點。目前 Actions 每次 commit 都會留下歷史，已有基本錨點。
- 「實際可成交價格」目前仍用收盤價與開盤價模擬；沒有券商成交回報。
