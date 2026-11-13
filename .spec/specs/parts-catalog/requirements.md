# Requirements Document — parts-catalog

## Introduction

parts-catalog 是 misumi-mcp 的第一版：讓 agent 使用 MISUMI 台灣網站（tw.misumi-ec.com）的型錄，從工程師的零件需求一路做到「3D CAD 檔已經在磁碟上」。agent 可以搜尋零件、瀏覽分類、讀系列規格、依規格值組出完整型號、查價格與交期，並下載 SolidWorks 原生格式或 STEP AP214 的 CAD 檔。真人只出現一次：在本機登入網頁輸入 MISUMI 帳密登入，並明確同意 CAD 資料的使用條款。所有查詢、登入與下載都以一般 HTTP 進行：不需要另外安裝瀏覽器或瀏覽器驅動程式，系統也不會代替真人操作瀏覽器（真人只在登入時用自己的瀏覽器開啟登入網頁）。

CAD 檔由不同的 CAD 服務產生。第一版自動下載 MISUMI 自家的兩種服務（RapidDesign 與 CADENAS），以及製造商服務中的 SMC。其他服務（例如網站有 bot 挑戰或要求製造商帳號）無法自動下載的型號，回傳讓真人可以接手的結果。

## Alignment with Product Vision

- **端到端無人瀏覽**（product.md Success Metrics）：搜尋 → 規格 → 完整型號 → 價格 → CAD → 本機路徑，全部由工具完成（Requirement 4–10）。
- **密碼不經過 LLM**（Product Principle 1）：帳密只在本機登入網頁輸入，由 server 轉送給 MISUMI 一次，不經過 agent、不保存（Requirement 1）。
- **做一個守規矩的使用者**（Principle 2）：節流、被擋就停、不在沒有有效登入時呼叫 CAD 服務、不代替使用者同意條款（Requirement 3、12）。
- **說清楚資料從哪裡來**（Principle 3）：價格一定標明是客戶價還是定價（Requirement 8）。
- **錯誤要能採取行動**（Principle 4）：每個失敗都告訴 agent 下一步（Requirement 11、12 與所有錯誤路徑）。
- **結果交給下一個工具**（Principle 5）：CAD 下載回傳本機檔案路徑，主檔明確標出（Requirement 9）。
- **Non-goals**：不下單、不轉發 CAD 檔、不繞過 bot 保護。

## Requirements

### Requirement 1：真人登入

**User Story:** 身為使用 agent 的工程師，我希望在一個本機登入網頁輸入 MISUMI 帳密登入，並清楚知道登入有沒有成功、密碼會被怎麼處理，讓 agent 能用我的身分查價與下載 CAD，而我的密碼不會進入 LLM，也不會被保存。

#### Acceptance Criteria

1. WHEN agent 呼叫 `login` THEN 系統 SHALL 回傳一個本機登入網頁的網址與給真人的說明，且工具的參數與回應都不包含帳號密碼。
2. WHEN 真人在登入網頁輸入帳號密碼並送出 THEN 系統 SHALL 把帳密轉送給 MISUMI 的登入 API 一次，MISUMI 接受時保存登入狀態；密碼 SHALL NOT 出現在任何工具參數、工具回應、log 或檔案中。
3. IF MISUMI 拒絕帳密，或登入因其他原因沒有完成 THEN 頁面 SHALL 顯示失敗與原因（帳號或密碼不正確，與其他失敗分開說明）並再次提供表單；系統 SHALL NOT 保存新的登入狀態，送出前的登入狀態 SHALL 維持不變。
4. WHEN agent 呼叫 `get_login_status` THEN 系統 SHALL 回傳是否登入、登入的到期時間、已同意與尚未同意的 CAD 條款。「是否登入」SHALL 反映登入是否仍然有效，不只是本機有沒有保存登入：保存的登入已經到期或即將到期時，系統 SHALL 先依 Requirement 2 續期再回答；續期被 MISUMI 明確拒絕時 SHALL 回傳尚未登入；IF 登入已經到期而續期沒有完成（網路錯誤、逾時、限速或封鎖冷卻，或回應無法辨識） THEN 系統 SHALL 回傳尚未登入，說明登入已過期、暫時無法確認，並提供登入網頁網址。
5. WHEN agent 呼叫 `logout` THEN 系統 SHALL 通知 MISUMI 登出、刪除本機保存的登入狀態，之後的查詢都以匿名身分進行。
6. IF 有效的 `MISUMI_MCP_AUTH_BIND_PORT` 與 `MISUMI_MCP_AUTH_BASE_URL` 兩者都設定 THEN `login` 回傳的網址 SHALL 以 `MISUMI_MCP_AUTH_BASE_URL` 為基底；IF 只設定其中一個 THEN 系統 SHALL 在啟動時失敗並說明原因。
7. WHEN 對登入網頁的請求沒有帶這個行程的一次性識別 THEN 系統 SHALL 拒絕該請求，SHALL NOT 把任何帳密轉送給 MISUMI，也 SHALL NOT 記錄任何條款同意。
8. WHEN server 行程重新啟動 AND 資料目錄中有仍有效的登入狀態 THEN 系統 SHALL 繼續使用該登入，不要求真人重新登入。
9. 登入網頁 SHALL 清楚顯示目前的狀態：尚未登入時顯示帳密表單；送出後到回應之前顯示正在登入，且不能重複送出；登入成功時顯示已登入與到期時間；登入失敗時顯示原因（見第 3 點）；開啟時已經登入時顯示已登入與到期時間，預設不顯示帳密表單，只提供一個明確的操作讓真人重新輸入帳密以補同意條款；頁面的登入狀態 SHALL 與第 4 點的判斷相同，保存的登入已經到期而無法確認時，頁面 SHALL 說明登入已過期、暫時無法確認，並顯示帳密表單。表單旁 SHALL 有醒目的說明：密碼只在這次送出時經 HTTPS 轉送給 MISUMI 一次，不會被保存或寫入記錄；本機只保存 MISUMI 核發的登入 token、使用者代碼與條款同意的日期，帳號與密碼都不保存。IF 登入網頁的網址不是 https 而且不是本機（`127.0.0.1`）網址 THEN 頁面 SHALL 在表單旁警告帳密會以明文經過轉接。
10. WHEN 登入成功 THEN 頁面 SHALL 顯示成功狀態，並在短暫延遲後嘗試自動關閉這個頁面；從 `login` 網址的連結開啟的新分頁通常 SHALL 因此關閉。IF 瀏覽器不允許頁面自行關閉（例如網址貼進一個已有其他瀏覽紀錄的分頁） THEN 頁面 SHALL 停留在明確的「已登入，可以關閉此頁」狀態。IF 登入成功但勾選的條款沒有記錄成功 THEN 頁面 SHALL NOT 自動關閉，並 SHALL 說明如何補同意條款。頁面與工具說明 SHALL NOT 宣稱頁面一定會自動關閉；帳密 SHALL 在一次送出中只轉送給 MISUMI 一次，頁面 SHALL NOT 自行重送。

### Requirement 2：維持登入

**User Story:** 身為工程師，我希望登入一次就能持續使用，不需要每小時重新登入。

#### Acceptance Criteria

1. WHEN 一個需要登入身分的動作即將執行 AND 登入狀態在 5 分鐘內到期 THEN 系統 SHALL 先自動續期，再執行該動作。
2. WHEN 多個工具呼叫同時需要續期 THEN 系統 SHALL 只對 MISUMI 發出一次續期，所有呼叫都使用續期後的登入。
3. IF MISUMI 明確拒絕續期（拒絕 refresh，或表示續期後的登入無效） THEN 系統 SHALL 清除登入狀態，需要登入的工具 SHALL 回傳「請重新呼叫 `login`」的錯誤；IF 續期因網路錯誤、逾時或無法辨識的回應而未完成 THEN 系統 SHALL 保留保存的登入，並回傳可稍後再試的上游錯誤。
4. 系統 SHALL 只從一個仍然有效的登入取得使用者代碼，不使用沒有對應有效登入的使用者代碼。
5. IF MISUMI 拒絕一個本機認為仍有效的登入 THEN 系統 SHALL 續期一次並重試該動作一次；IF 續期被明確拒絕或重試仍被拒絕 THEN 系統 SHALL 回傳「請重新呼叫 `login`」的錯誤；IF 續期沒有完成（網路錯誤、逾時或無法辨識的回應） THEN 系統 SHALL 依第 3 點保留保存的登入，並回傳可稍後再試的上游錯誤。
6. WHEN 同一位使用者的多個 server 行程共用同一個資料目錄 THEN 一個行程的續期 SHALL NOT 讓其他行程被登出，所有行程 SHALL 使用最新的登入。
7. IF 啟動時無法連到 MISUMI 確認保存的登入 THEN 系統 SHALL 保留保存的登入並照常啟動；只有在 MISUMI 明確表示登入無效且續期失敗時才清除。

### Requirement 3：CAD 條款同意

**User Story:** 身為工程師，我希望在下載任何 CAD 檔之前，親自看到並同意 MISUMI、CADENAS 與 SMC 的 CAD 資料使用條款，讓下載符合條款，而且 agent 不能代替我同意。

#### Acceptance Criteria

1. 登入網頁的帳密表單 SHALL 列出三份條款（MISUMI CAD 資料使用規範、CADENAS 3D CAD 模型使用條款與 CC BY-ND 4.0 聲明、SMC 使用者授權條款），每份附官方原文連結與各自的同意勾選，已同意的標示日期；不勾任何條款也 SHALL 可以登入。
2. WHEN 真人勾選條款並以 MISUMI 接受的帳密送出 THEN 系統 SHALL 記錄同意了哪幾份、日期與這次登入的帳號，且這個紀錄在 server 重新啟動後仍然存在；IF 帳密被拒絕或登入沒有完成 THEN 系統 SHALL NOT 記錄任何同意。登入結果與條款記錄的結果 SHALL 分開顯示。
3. 系統 SHALL NOT 提供任何讓 agent 同意條款的工具或參數，也 SHALL NOT 在沒有真人操作的情況下記錄同意；只拿到 `login` 網址而沒有 MISUMI 接受的帳密的一方 SHALL NOT 能記錄同意。
4. IF 某次 CAD 下載需要的條款還沒有全部被目前登入的帳號同意 THEN `download_cad` SHALL 回傳錯誤，列出缺少的條款，並說明要呼叫 `login`、請真人在登入網頁重新輸入帳密並勾選這些條款，且 SHALL NOT 對任何 CAD 服務發出請求。
5. 每次下載需要的條款 SHALL 依產生 CAD 的服務決定：MISUMI 自家的 RapidDesign 需要 MISUMI 條款；MISUMI 的 CADENAS 需要 MISUMI 與 CADENAS 條款；SMC 需要 MISUMI、CADENAS 與 SMC 條款。
6. WHEN 真人登出 THEN 已記錄的同意 SHALL 保留；WHEN 換成另一個帳號登入 THEN 該帳號 SHALL 需要自己同意。
7. WHEN 真人已經登入 AND 需要補同意條款 THEN 真人 SHALL 在登入網頁以明確的操作開啟帳密表單，重新輸入帳密並勾選條款；系統 SHALL NOT 提供不需重新輸入 MISUMI 接受的帳密就能記錄同意的方式。
8. WHEN 多個 server 行程共用同一個資料目錄 THEN 任一行程記錄的同意 SHALL 對其他行程立即有效，且同時記錄 SHALL NOT 遺失任何一筆。

### Requirement 4：搜尋零件

**User Story:** 身為 agent，我希望用關鍵字、型號或分類代碼搜尋，並依規格值篩選，以找到符合需求的系列與型號。

#### Acceptance Criteria

1. WHEN agent 以看起來是型號的字串搜尋 AND MISUMI 有對應的型號 THEN 系統 SHALL 回傳符合的型號與它們所屬的系列。
2. WHEN agent 以關鍵字搜尋 AND 沒有型號命中 THEN 系統 SHALL 回傳符合的系列清單（系列代碼、名稱、品牌、分類、標準出貨天數、是否有 3D CAD）與總筆數。
3. WHEN agent 指定分類代碼 THEN 系統 SHALL 回傳該分類下的系列，且可再依規格值篩選。
4. WHEN agent 指定 `page` THEN 系統 SHALL 回傳該頁，並說明總筆數與是否還有下一頁。
5. IF 搜尋沒有任何結果 THEN 系統 SHALL 回傳空結果並建議改用其他關鍵字或分類。

### Requirement 5：瀏覽分類

**User Story:** 身為 agent，我希望瀏覽 MISUMI 的分類樹，以找到要搜尋的分類代碼。

#### Acceptance Criteria

1. WHEN agent 不帶參數呼叫 `browse_categories` THEN 系統 SHALL 回傳大分類與其下一層的子分類（代碼與名稱）。
2. WHEN agent 指定一個分類代碼 THEN 系統 SHALL 回傳該分類的下一層子分類；IF 它沒有子分類 THEN 系統 SHALL 說明它是最底層分類，可以直接用於搜尋。
3. IF 分類代碼不存在 THEN 系統 SHALL 回傳錯誤並建議不帶參數重新瀏覽。

### Requirement 6：系列資訊

**User Story:** 身為 agent，我希望讀取一個系列的規格欄與可選值，以及它有沒有 3D CAD，以決定要問工程師哪些規格。

#### Acceptance Criteria

1. WHEN agent 以系列代碼呼叫 `get_series` THEN 系統 SHALL 回傳系列名稱、品牌、分類、規格欄（代碼、名稱、單位）與各欄的可選值，以及是否提供 3D CAD。
2. WHEN 系列有規格表文字 THEN 系統 SHALL 回傳精簡的純文字摘要，不回傳 HTML。
3. IF 系列代碼不存在 THEN 系統 SHALL 回傳錯誤並建議先用 `search_parts` 找系列。

### Requirement 7：組出完整型號

**User Story:** 身為 agent，我希望依規格值逐步縮小一個系列的範圍，直到得到完整型號，並且每一步都知道還剩哪些選擇。

#### Acceptance Criteria

1. WHEN agent 提供系列代碼與一組規格值 AND MISUMI 判定所有規格都已決定 AND 只剩一個型號 THEN 系統 SHALL 回傳該完整型號；只剩一個型號但仍有未決定的規格時 SHALL NOT 視為完整。
2. WHEN 結果還不唯一 THEN 系統 SHALL 回傳 agent 已選定的規格欄與選定的值（列為已選定）、其餘仍有兩個以上可選值的規格欄與它們的可選值，以及已經只剩一個值的規格欄（列為已固定）；已選定的規格欄 SHALL NOT 列在仍可選的規格欄中。
3. WHEN 剩下的型號不超過 10 筆 THEN 系統 SHALL 一併列出這些候選型號。
4. WHEN 某個規格欄的可選值超過 30 個 THEN 系統 SHALL 只列出前 30 個，並說明還有多少個沒有列出。
5. WHEN 規格是需要輸入數值的尺寸或加工選項（例如可指定長度） THEN 系統 SHALL 回傳允許的最小值、最大值與間隔；IF agent 給的數值不在允許範圍或不符間隔 THEN 系統 SHALL 回傳錯誤並附上允許範圍，SHALL NOT 回傳一個沒有套用該數值的型號；允許範圍會隨其他輸入改變時，以這組輸入下的範圍為準。
6. 規格值 SHALL 可以用 MISUMI 的值代碼或完全相同的顯示文字指定；IF 指定的值不是該欄的可選值 THEN 系統 SHALL 回傳錯誤並列出可選值。
7. WHEN 得到完整型號 THEN 系統 SHALL 同時說明這個型號的 CAD 檔能否自動下載；不能時說明原因。
8. WHEN agent 提供一個型號 THEN 系統 SHALL 說明它是否為完整型號；不完整時回傳與第 2 條相同的剩餘選擇。
9. IF 各規格值本身都合法 AND 它們的組合沒有任何型號 THEN 系統 SHALL 回傳「沒有符合的組合」的錯誤，列出 agent 指定的規格與各欄的可選值。

### Requirement 8：價格與交期

**User Story:** 身為 agent，我希望查一個完整型號在指定數量下的價格、數量折扣、出貨天數與庫存，並清楚知道這是客戶價還是定價。

#### Acceptance Criteria

1. WHEN agent 以完整型號與一個或多個數量呼叫 `get_price` THEN 系統 SHALL 對每個數量回傳單價、含稅單價、小計、出貨天數與可訂購數量。
2. IF 已登入 THEN 系統 SHALL 以登入身分查詢；WHEN MISUMI 的回應是以客戶身分計價 THEN 回應 SHALL 標明 `price_basis: customer`，並包含折扣前單價與折扣資訊；IF MISUMI 的回應不是客戶價 THEN 系統 SHALL 向 MISUMI 確認目前的登入：登入有效時回應標明 `price_basis: list` 並說明這個帳號沒有客戶價；登入被拒絕時依 Requirement 2.5 處理。不是客戶價的回應 SHALL NOT 被標為 `customer`。
3. IF 未登入 THEN 系統 SHALL 匿名查詢，回應標明 `price_basis: list`。
4. WHEN 某個數量有 MISUMI 的提示或錯誤（例如超過可訂購數量） THEN 系統 SHALL 在該數量的結果中附上 MISUMI 的訊息，不讓整個查詢失敗。
5. IF 型號不存在 THEN 系統 SHALL 回傳錯誤並建議用 `resolve_part_number` 確認型號。
6. IF 本機保存了登入 AND（MISUMI 拒絕這個登入且續期被明確拒絕，或續期沒有完成） THEN `get_price` SHALL NOT 改以匿名身分回傳定價，SHALL 依 Requirement 2.3／2.5 回傳錯誤（續期被拒絕時請重新呼叫 `login`，續期沒有完成時是可稍後再試的上游錯誤）。

### Requirement 9：下載 CAD

**User Story:** 身為 agent，我希望用完整型號下載 3D CAD 檔，得到本機檔案路徑，讓 SolidWorks 相關工具直接開啟。

#### Acceptance Criteria

1. WHEN agent 以完整型號呼叫 `download_cad` 而沒有指定格式 THEN 系統 SHALL 下載 SolidWorks 原生格式；WHEN agent 指定 STEP AP214 THEN 系統 SHALL 下載 STEP AP214。
2. WHEN 下載成功 THEN 系統 SHALL 回傳主檔的本機絕對路徑（組合件是 `.sldasm`，否則是 `.sldprt` 或 `.stp`）、所有解出的檔案路徑與原始 zip 的路徑，以及產生 CAD 的服務名稱。
3. 下載的檔案 SHALL 存在資料目錄下依型號與格式區分的目錄中。
4. WHEN 同一個型號與格式再次下載 THEN 系統 SHALL 以新的下載取代舊的；IF 下載中途失敗 THEN 系統 SHALL NOT 留下看起來完整但其實不完整的目錄。
5. IF 未登入 THEN `download_cad` SHALL 回傳「請先呼叫 `login`」的錯誤，且 SHALL NOT 對任何 CAD 服務發出請求。
6. IF 型號不是完整型號 THEN `download_cad` SHALL 回傳錯誤並建議用 `resolve_part_number`。
7. IF 一個型號屬於多個系列（例如不同品牌） AND agent 沒有指定系列 THEN 系統 SHALL 回傳錯誤並列出可選的系列。
8. WHEN 下載成功 AND 網站本身在這種下載後會記錄下載歷史 THEN 系統 SHALL 同樣記錄，讓下載出現在使用者的 MISUMI 下載歷史中；記錄失敗 SHALL NOT 讓下載失敗。
9. IF 重新下載時舊的檔案正被其他程式（例如 SolidWorks）開啟而無法取代 THEN 系統 SHALL 回傳錯誤請真人關閉該檔案後重試，舊的檔案 SHALL 保持完整可用。

### Requirement 10：型號正確性

**User Story:** 身為工程師，我需要確定拿到的 CAD 模型就是我要的型號，因為錯的模型放進組合件會造成設計錯誤。

#### Acceptance Criteria

1. WHEN 任何 CAD 服務產生了模型 THEN 系統 SHALL 在回傳之前確認產生的型號等於要求的型號。
2. IF 產生的型號與要求的型號不同 THEN 系統 SHALL 回傳錯誤（列出要求的與實際的型號），SHALL NOT 回傳或保留該模型，並提供給真人用的網址。
3. IF CAD 服務的回應表示失敗（即使 HTTP 狀態是成功） THEN 系統 SHALL 回傳錯誤，SHALL NOT 回傳模型。

### Requirement 11：無法自動下載的型號

**User Story:** 身為 agent，當一個型號的 CAD 檔無法自動下載時，我希望知道原因與真人可以去哪裡下載，讓我能告訴工程師下一步。

#### Acceptance Criteria

1. WHEN 型號的 CAD 由無法自動下載的服務提供 THEN `download_cad` SHALL 回傳「需要真人處理」的結果，包含原因、MISUMI 的商品頁網址，以及已知時的製造商 CAD 頁網址。
2. 原因 SHALL 是固定的幾種之一：製造商網站有 bot 挑戰、製造商要求自己的帳號或 email 驗證、尚未支援的製造商、這個系列沒有可自動計算的規則、JS 引擎無法使用、這個型號沒有 3D CAD、只有無法確認對應型號的固定 3D 檔、尚未支援的 CAD 服務類型。
3. 回傳給 agent 的網址 SHALL NOT 包含使用者代碼或 token。
4. WHEN 「需要真人處理」 THEN 系統 SHALL NOT 嘗試任何繞過方式。

### Requirement 12：守規矩的存取

**User Story:** 身為公司，我希望這個工具對 MISUMI 與 CAD 服務的存取像一個正常的使用者，不觸發封鎖、不給網站帶來異常負擔。

#### Acceptance Criteria

1. 系統 SHALL 對所有對外請求套用同一個節流：兩次請求之間有最小間隔，另有滾動一小時的請求上限；兩者都可以用環境變數調整。
2. IF 達到一小時的請求上限 THEN 系統 SHALL 回傳錯誤，說明何時可以再試，SHALL NOT 自行排隊等待超過最小間隔。
3. WHEN 收到 bot 保護的封鎖回應（Akamai 或 Cloudflare 的 403 HTML 頁） THEN 系統 SHALL 回傳錯誤，告訴 agent 暫停並在適用時提供給真人用的網址，SHALL NOT 重試。
4. WHEN 某個主機回了封鎖 THEN 系統 SHALL 在一段可設定的冷卻時間內不再對該主機發出請求，對該主機的呼叫直接回傳同一個封鎖錯誤。
5. 系統 SHALL 只發出完成一次工具呼叫所需的請求；CADENAS 規則靜態檔 SHALL 在其快取效期內重用，不重複下載。
6. WHEN 多個 server 行程共用同一個資料目錄 THEN 節流的間隔與一小時上限、以及封鎖後的冷卻 SHALL 對所有行程合計，不因行程數增加而放寬。
7. 每個對外請求 SHALL 有連線與總時間的上限；超過時回傳可稍後再試的錯誤，不無限等待。

## Non-Functional Requirements

### Performance
- 搜尋、系列、組型號、查價的單次工具呼叫，在預設節流下 SHALL 在 10 秒內完成（不含節流等待以外的網路延遲異常）。
- 單次 CAD 下載在 CAD 服務正常回應時 SHALL 在 60 秒內完成；超過時回傳逾時錯誤。

### Security
- 密碼 SHALL NOT 出現在任何工具參數、工具回應、log 或磁碟檔案中；server 只把它轉送給 MISUMI 一次。
- token 與使用者代碼 SHALL NOT 出現在 log 或回給 agent 的網址中；token 只存在資料目錄。
- 本機網頁 SHALL 只綁定 `127.0.0.1`，回應 SHALL 不被快取、不能被其他網頁嵌入；遠端 harness 的對外網址不是 https 時 SHALL 在啟動時警告。
- CAD 服務提供的規則程式碼是不可信的外部程式碼，SHALL 在沒有檔案、網路與行程存取能力的隔離環境中執行，且有時間與記憶體上限；它的崩潰或卡住 SHALL NOT 影響 server 的其他功能。
- 下載的壓縮檔是不可信資料：解壓 SHALL NOT 寫到目標目錄之外，且有總大小與檔案數上限。

### Reliability
- 登入狀態的檔案寫入 SHALL 是不可分割的：中途當機不會留下半寫的狀態檔。
- 外部服務格式改變（例如規則檔的結構變了）時，系統 SHALL 明確回報錯誤或「需要真人處理」，SHALL NOT 猜測並產出可能錯誤的結果。

### Usability
- 每個錯誤回應 SHALL 告訴 agent 下一步（重新登入、暫停、換參數、請真人處理）。
- 工具說明以繁體中文撰寫，說明用途、參數與錯誤時該怎麼做。
