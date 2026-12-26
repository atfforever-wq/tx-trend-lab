# AUDIT_INVENTORY｜專案盤點（ON-STRATEGY-AUDIT-01）

- 稽核日期：2026-12-26（台北）
- 來源：GitHub `atfforever-wq/tx-trend-lab`，`main` 最新 commit `1998b97c75e1d620a96d06f5103ac62e4f84dc69`（2026-12-25 16:52 UTC），工作目錄乾淨、無未提交修改
- 稽核分支：`audit/ON-STRATEGY-AUDIT-01`（只在稽核工作區，**未推上 GitHub**：小N沒有 repo 寫入權限）
- 資料版本：`audit/out/data_version.json`（每個 data/*.csv 的 SHA-256 前 16 碼）

| # | 項目 | 實際位置 | 版本 | 狀態 | 發現問題 |
|---|---|---|---|---|---|
| 1 | ON1／ON2／ON2-D 原始程式 | `scripts/overnight.py`：`trend_state()`、`factor_score()`、`hmm_high_vol()`、`lock()` | 註解寫「SPEC 第 12 節 2026-12-18 凍結」 | 存在 | **SPEC.md 沒有第 12 節**（只到第 11 節）；ON2 門檻與 HMM 濾網的研究紀錄未寫入 SPEC（見 MT-1） |
| 2 | HMM 訓練與推論 | `scripts/overnight.py` `hmm_high_vol()` | hmmlearn ≥0.3（稽核環境 0.3.3） | 存在 | Viterbi 取最後一天、每次全樣本重配；即時使用無前視（見 AUDIT_HMM）；樣本不足時仍輸出判斷（已修） |
| 3 | 回測引擎 | `src/ttl/backtest.py`（J 系列／S1、S2 用）；**ON1／ON2／ON2-D 的歷史回測程式不在 repo** | — | ON 系列回測程式缺失 | 12/18～12/23 的 ON 系列研究無法重現原始程式（NOT_TESTABLE），稽核改為獨立重建 `audit/harness.py` |
| 4 | 期貨歷史資料 | `data/tx_day.csv`（2005-01-03～2026-12-24，5,403 日）、`data/tx_night.csv`（2017-05-16 起） | FinMind TaiwanFuturesDaily | 存在 | 夜盤日期標籤＝所屬交易日（D-1 15:00～D 05:00），已實證（夜盤開盤對前一日盤收盤中位差 10 點；對同日 96.5 點） |
| 5 | 連續合約與換月 | `src/ttl/data.py` `build_adjusted()` | 成交量最大合約＋後復權（back-adjust） | 存在 | 損益用調整序列差額，非實際持有合約差額（見 AUDIT_FUTURES_ROLL） |
| 6 | 交易成本 | `scripts/overnight.py` `COST_PTS = 8` | 固定 8 點來回 | 存在 | 未依價格計稅、無情境（見 AUDIT_EXECUTION_COST） |
| 7 | 事件日曆與否決 | 只存在 12:37 排程指令（AI 判讀時查新聞）；repo 無事件資料 | — | **缺失** | 事件否決無法回測（NOT_TESTABLE） |
| 8 | 歷史回測報告 | `reports/validation_20261217_*.md/json`（J1／J2／S1／S2） | 2026-12-17 | 存在 | 不含 ON 系列 |
| 9 | 假設與參數變更紀錄 | `docs/SPEC.md` §8.2（12 個）、§9.2（10 個）、§10（多項）、§10.4 稱「累計 40 個以上」 | v1.4 | 部分 | ON2 門檻（4 個因子、門檻值）與 HMM 研究未列入；實際試驗數 ≥ 40，非 30 |
| 10 | 紙上交易台帳 | `ledger/overnight.jsonl`（4 筆：12/18、12/23、12/24、12/25）、`ledger/overnight_scores.jsonl`（2 筆） | — | 存在 | 12/21、12/22 漏鎖（12/23 修正存回失敗後恢復）；未記 ON2-D 損益（已修）；無雜湊保護（已新增） |
| 11 | 現有測試 | `tests/`（25 項） | — | 全部通過 | 無 ON 系列、HMM、台帳測試（已新增 18 項） |
| 12 | 程式／資料版本 | git commit；資料無版本欄位 | — | 部分 | 鎖定紀錄無程式雜湊、資料雜湊（新台帳已加入） |
