## Problem

有些型號在 `cad/download` 只有 `fixed3DCadList`（固定的 3D 檔，靜態檔案在 `tw.misumi-ec.com/linked/...`），沒有動態產生的 CAD。第一版對這類型號回傳 manual（`fixed_reference_only`），因為不知道固定檔是逐型號還是系列層級的代表模型，也不知道格式。

## Context

- 2026-11-12 抽樣 30 個系列中有 1 個（品牌代碼 SA11，`CSH-64TI-M5-5`）只有固定 3D 檔。
- parts-catalog 的設計審查（D1）判定：固定檔名通常不含型號，型號完整性檢查無法通過；為了通過而放寬會削弱「絕不回傳錯的模型」。

## Suggested next step

登入後對幾個只有固定 3D 檔的型號呼叫 `cad/download`，看檔名、格式、是否逐型號；若是逐型號且有可驗證的型號資訊，再做 FixedFile provider。

## Why deferrable

抽樣比例低；第一版的 manual 結果已讓真人能從 MISUMI 頁面下載。
