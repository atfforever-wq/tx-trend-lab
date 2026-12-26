# AUDIT_MASTER_REPORT｜台指期過夜策略獨立稽核（ON-STRATEGY-AUDIT-01）

- 稽核者：小N（Claude）；日期：2026-12-26（台北）
- 範圍：GitHub `atfforever-wq/tx-trend-lab` `main@1998b97`；稽核分支 `audit/ON-STRATEGY-AUDIT-01`（未推上 GitHub）
- 重現方式：`python3 audit/harness.py` → `python3 audit/analysis.py` → `python3 audit/hmm_replay.py` → `python3 -m pytest audit/tests tests -rA`
- **最終狀態：INCONCLUSIVE（證據不足）**。不符合恢復實單條件。

---

## A. 問題清單（依嚴重程度）

| 等級 | 編號 | 狀態 | 位置 | 問題 | 影響 | 處理 | 測試 |
|---|---|---|---|---|---|---|---|
| Critical | R-1 | CONFIRMED | 12:37 排程「恢復實單條件」 | 60 晚、平均 > 0、最差 < 15% 的標準，檢定力只有 13%；無優勢策略有 36% 會通過，有優勢策略只有 47% 會通過 | 可能在沒有證據時恢復實單 | 改用序貫信賴序列＋DSR＋bootstrap＋隨機基準（AUDIT_STATISTICAL_VALIDATION） | 15b |
| Critical | R-2 | CONFIRMED | 資金配置 | 5 萬元持有 1 口：指數跌 2% → 帳戶 −15%；跌 13.4% 以上會超過本金 | 單晚可能重創帳戶 | 資金需求表（AUDIT_CAPITAL_RISK）；紙上交易繼續 | 14 |
| High | MT-1/3/4 | CONFIRMED | `overnight.py` `factor_score()` docstring；SPEC 無第 12 節 | ON2 門檻用 2018-07～2026-12 全部資料訂定，驗證段與保留段已被用過；實際試驗 ≥ 40 個，沒有完整紀錄 | 歷史 t 值嚴重高估；DSR（N＝40）只有 0.63 | 建議補 SPEC 第 12 節；不改門檻 | — |
| High | H-1 | SUSPECTED | 原 HMM 研究（程式不在 repo） | 研究宣稱的回撤（−8.6%～−10.4%）用時點正確方法無法重現（−12.0%～−18.8%）；全樣本 Viterbi 寫法會把 2024 年後的回撤從 −15.0% 美化成 −8.2% | ON2-D 的尾端保護被高估 | 以 PIT 結果為準；新增濾波版紀錄 | 02、04 |
| High | E-1 | NOT_TESTABLE | 無事件資料 | 總經事件否決沒有歷史紀錄，無法驗證 | 否決規則屬未驗證偏好 | 建議新增 `data/events.csv` 逐日累積 | 07 |
| Medium | L-1 | CONFIRMED → 已修 | `overnight.py` `score()` | 台帳沒有記錄 ON2-D 損益，恢復實單條件無法直接追蹤 | 判讀只能間接推算 | 新增 `on2d_pnl_ntd`（C5）；12:37 排程已改為每日計算 | 11/15 |
| Medium | L-2 | CONFIRMED → 已修 | `ledger/*.jsonl` | 台帳只是一般追加檔，可被改寫而無從察覺；被否決的晚上沒有反事實紀錄 | 前瞻證據可信度不足 | 雜湊鏈台帳（C7） | 10、10b |
| Medium | D-1 | CONFIRMED → 已記錄 | `overnight.py` `monitor()`＋`factor_score()` | 美國假日時 yfinance 最後一列是已用過的費半收盤，會重複計分；歷史上 72 天、8 次改變 ON2 決策 | ON2 少數晚上的訊號不正確 | 新增 `sox_stale` 記錄（C3）；是否改規則由 Neo 決定 | 12b |
| Medium | C-1 | CONFIRMED | `COST_PTS = 8` | 成本固定點數、沒有情境；壓力成本下驗證段全部轉負 | 優勢對成本敏感 | 四種成本情境（AUDIT_EXECUTION_COST） | 08 |
| Low | H-2 | CONFIRMED → 已修 | `hmm_high_vol()` | 樣本不足仍輸出判斷 | 資料異常時可能誤判 | 下限 500 筆（C1） | 13 |
| Low | F-1 | CONFIRMED | `score()` | 出場日換月時以調整價差近似舊合約價格 | ON2-D 每晚平均 5.37 → 5.79bp，影響小 | 建議保存各月合約原始資料 | 05、05b |
| Low | P-1 | CONFIRMED → 已修 | `page()` | 頁面仍寫「最差一晚 −6.4%」 | 低估風險 | 改文字（C6） | — |
| Low | H-3 | CONFIRMED（無害） | `hmm_high_vol()` | 每月重配時狀態索引交換 38/179 次；EM 未收斂警告 267 次（數值噪音） | 已以變異數對齊，判斷不受影響 | 新版記錄 `converged` | 03 |
| — | — | NOT_FOUND | `hmm_high_vol()` 即時使用 | 即時鎖定沒有前視偏誤：84 個歷史日期重播，與即時濾波一致 98.8%；5 個隨機種子結果 100% 一致 | — | — | 04 |

## B. 策略重新評估（基本成本、時點正確；每晚平均｜t｜勝過隨機比例）

| 策略 | 開發（ON1 2010～19；ON2 2018-06～19） | 驗證 2020～23 | 保留 2024～ | 評語 |
|---|---|---|---|---|
| ON1 | −0.032%｜−2.46｜5% | 0.065%｜2.32｜93% | 0.070%｜1.24｜11% | 三段不一致，保留段輸給隨機 |
| ON2 | −0.003%｜−0.10｜64% | 0.073%｜2.23｜98% | 0.146%｜2.42｜84% | 優勢只出現在用來訂門檻的期間 |
| ON2-D | −0.007%｜−0.21｜52% | 0.065%｜2.21｜89% | 0.083%｜1.72｜40% | 尾端較小（最差 1%：−2.46% 對 ON2 −3.37%），但平均報酬沒有贏過隨機 |
| R1 波動率濾網 | — | — | ATR<67 分位：最大回撤 −9.7%，Sharpe 0.68 | 都是少賺換少虧，沒有風險調整後的改善 |
| R2 隔夜拆解 | 約 76% 的隔夜報酬在 13:45～05:00 | 同 | 同 | 13:45 時已知的費半、VIX 與當晚報酬相關只有 ±0.05～0.16 |
| R3 趨勢濾網 | 全部為負 | 1.2～2.3 | 全部輸給無濾網 | 沒有穩定的增量價值 |

## C. 統計結果
- 完整統計（樣本數、平均、標準差、t、p、CI、Sharpe、最大回撤、最差 5%／1%、偏度、峰度）：AUDIT_STATISTICAL_VALIDATION 與 `audit/out/perf_basic.csv`、`results.json`。
- DSR（ON2-D、N＝10／30／40／100）：0.83／0.67／0.63／0.50，全部低於 0.95。
- 隨機基準：見 B 表。
- PBO：NOT_TESTABLE（原始試驗矩陣缺失）。

## D. 資金風險結論
- **5 萬元能否操作 1 口？不建議**：指數跌 2% → −15%；ON2-D 歷史最差 −4.32% → −33%；跨連假 −10% → −75%。
- **所需資金**（以指數跌 5% 為壓力情境）：單晚風險 0.5%／1%／2%／5% 分別需約 374 萬／187 萬／93 萬／37 萬元。
- **極端情境**：連假後跳空、停市後開盤、地緣事件；指數跌超過約 13.4% 時，損失會超過 5 萬元本金。
- **恢復實單條件：不符合**。統計上尚無足夠證據，資金也不足。

## E. 最終策略狀態：**INCONCLUSIVE**
- ON2-D 沒有被證明無效：驗證段 t＝2.21，保留段平均為正。
- 但經過多重檢定、隨機基準與成本調整後，也沒有可交易優勢的證據；DSR 未達標，保留段輸給隨機挑晚。
- ON2-D 的確定價值只有「降低尾端」，代價是報酬，與「降低曝險」的效果相當。
- **建議**：
  1. 繼續紙上交易，以雜湊鏈台帳和序貫信賴序列判定；預估要約 5 年，才能分辨每晚約 0.07% 的優勢。
  2. 不再增加新指標（停止堆疊）。
  3. 實單前，資金至少要滿足 AUDIT_CAPITAL_RISK 選定的風險比例。

## 文件路徑
`audit/docs/`：AUDIT_MASTER_REPORT、AUDIT_INVENTORY、AUDIT_MULTIPLE_TESTING、AUDIT_HMM、AUDIT_FUTURES_ROLL、AUDIT_EXECUTION_COST、AUDIT_EVENT_FILTER、AUDIT_STATISTICAL_VALIDATION、AUDIT_CAPITAL_RISK、FORWARD_RESEARCH_PLAN、FORWARD_LEDGER_SPEC、AUDIT_CHANGELOG
程式：`audit/harness.py`、`audit/analysis.py`、`audit/hmm_replay.py`、`audit/tests/test_audit.py`、`src/ttl/forward_ledger.py`
證據：`audit/out/`（frame.pkl、results.json、perf_basic.csv、cost_sensitivity.csv、hmm_replay.json/csv、hmm_exp_monthly_params.csv、data_version.json、test_results.txt、overnight_original.py）

## 測試結果（43 項全部通過；原有 25 項＋稽核 18 項）
| 測試 | 目的 | 預期 | 實際 | 結果 |
|---|---|---|---|---|
| 01 原始策略重現 | 重建的 ON1 與 12/23 損益和正式台帳一致 | 一致；5,360 元 | 一致；5,360 元 | PASS |
| 02 HMM 前視 | 濾波不受未來資料影響；平滑會 | 濾波相同、平滑不同 | 同預期 | PASS |
| 03 標籤翻轉 | 狀態交換後仍以變異數辨識高波動 | 正確 | 正確 | PASS |
| 04 歷史重播 | ≥30 日期、一致率 ≥95% | ≥95% | 84 日期、98.8% | PASS |
| 05／05b 換月 | 調整無跳空；換月晚可辨識 | 是 | 是 | PASS |
| 06 連假 | 2025-04-02→04-07 持有 5 天、約 −10% | 是 | 5 天、−10.03% | PASS |
| 07 事件時間 | 美東轉台北（冬令／夏令） | 21:30／20:30／03:00 | 同 | PASS |
| 08 成本 | 稅＋手續費＋滑價公式 | 6.52 點 | 6.52 點 | PASS |
| 09 隨機基準 | 交易數相同、比例 0～1 | 是 | 是 | PASS |
| 10／10b 台帳不可回寫 | 修改、刪除、重複被偵測；更正只追加 | 是 | 是 | PASS |
| 11/15 整合 | 鎖定→雜湊鏈→計分；鏈驗證通過 | 是 | 是 | PASS |
| 12／12b 資料缺漏 | 缺籌碼時不當 0 分；偵測美股舊資料 | 是 | 是 | PASS |
| 13 模型異常 | 樣本不足回報 error | error | error（修正後；修正前 FAIL） | PASS |
| 14 風險計算 | 跌 10%＝帳戶 −76.6% | 是 | 是 | PASS |
| 15b 序貫檢定 | 虛無假設下每 20 晚檢查，誤判 ≤ 5% | ≤5% | 通過 | PASS |

逐項清單：`audit/out/test_results.txt`。

## 未完成項目與原因
| 項目 | 原因 |
|---|---|
| 推上 GitHub、讓正式排程使用修正版 | 小N沒有 repo 寫入權限；patch 已附，需要在有內建瀏覽器的工作階段上傳，或由 Neo 操作 |
| 事件否決回測 | 沒有歷史事件資料，不可憑記憶補建 |
| PBO、原始家族的 SPA | 原始試驗紀錄缺失 |
| 實際滑價與保證金 | 沒有逐筆或委託簿資料；期交所保證金頁面這次讀取失敗 |
| 期交稅率十萬分之二的核定原文 | 只查得法定區間（期貨交易稅條例第 2 條），核定稅率待查證 |
