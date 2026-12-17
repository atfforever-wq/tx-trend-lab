# tx-trend-lab：台指期趨勢觀察與模擬驗證平台

目的：驗證平台的趨勢判斷是否真的有效。只提供判斷與驗證紀錄，**不下單、不接帳戶**。

- 驗證規格：[docs/SPEC.md](docs/SPEC.md)
- 資料源實測報告：`reports/`
- **每日判斷網頁**：https://atfforever-wq.github.io/tx-trend-lab/
- 前瞻台帳：`ledger/forecasts.jsonl`（開盤前鎖定）、`ledger/scores.jsonl`（收盤後計分），只追加不修改

## 目前進度

| 階段 | 內容 | 狀態 |
|---|---|---|
| P0 | 驗證規格凍結、資料源實測 | 完成 |
| P1 | 資料庫（日線歷史＋1 分 K 累積） | 日線完成；1 分 K 每日累積中 |
| P2 | 判斷引擎（v1.1 未通過；v1.2 費半領先 J1 通過三段驗證） | 完成 |
| P3 | 歷史模擬（開發／驗證／保留段） | 完成 |
| P4 | 前瞻模擬（每日 06:50 鎖定、17:10 計分） | 運作中 |
| P5 | 觀察介面與成績單（GitHub Pages） | 運作中 |

## 資料源

| 資料 | 來源 | 歷史長度 | 備註 |
|---|---|---|---|
| 台指期日線（日盤＋夜盤） | FinMind `TaiwanFuturesDaily` | 1998 至今 | token 選填 |
| 加權指數、費半日線 | Yahoo Finance（yfinance） | 長期 | 非官方介面 |
| 台指期每筆成交 → 1 分 K | 期交所「前 30 個交易日期貨每筆成交資料」 | 只保留 30 個交易日 | 每日下載自行累積 |

## 資料夾

```
src/ttl/sources/    資料源模組
src/ttl/validate/   驗證統計（二項檢定、涵蓋率、Brier）
scripts/            執行腳本
tests/              離線測試
docs/               規格文件
reports/            實測與驗證報告（自動產生）
.github/workflows/  GitHub 雲端排程
```
