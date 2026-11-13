# Tasks Document — parts-catalog

## Task Status Markers

| Marker | Meaning | Description |
|------|------|------|
| `[ ]` | To do | Task not yet started |
| `[x]` | Done | Implemented and verified to pass |
| `[~]` | Needs rework | Affected by a design change, needs reimplementation |
| `[-]` | Removed | Removed by a design change, code already cleaned up |

## 共通約定

- 路徑都相對於 repository 根目錄（這個 repository 的最上層目錄，不論目錄名稱）。104mcp 的 repo 根目錄是 `C:\Users\jasoncychueh\source\repos\104mcp\`：`pyproject.toml` 與 `tests/conftest.py` 在 repo 根目錄下，其餘模組（`config.py`、`main.py`、`browser/`、`web/`、`tools/`）在 `src\mcp104\` 下（只參考結構）。
- **同一個 phase 內**，`File:` 集合互不重疊的任務可以並行；每個任務的「依賴」列出必須先完成的任務。
- **測試任務**（標題有「測試」）交給盲測的 tester：只依 design.md 的介面與 Test Cases 撰寫，不讀同一 phase 實作任務正在寫的原始碼。每個測試都標 `@pytest.mark.case("T-xx")`；真的連網的測試另標 `@pytest.mark.live`。
- **Fixture**：放在 `tests/fixtures/`，命名 `<endpoint>_<情境>.json`（XML、HTML、JS、zip 用對應副檔名），使用者代碼、客戶代碼、token、公司與人名一律去識別化。
  - 匿名可取得的回應（型錄、分類、匿名價格、`cad/preview`、CADENAS 與 SMC 的公開端點）以匿名 HTTP 錄下，遵守預設節流。
  - 需要登入才拿得到的回應（客戶價、`cad/download`、RapidDesign、`cadLog/add`）先依 `docs/misumi-site-facts.md` §5.6 的去識別化節錄建立，在 Phase 11（任務 11.3）以真實登入重新錄製並取代。
- 「在實作時確認」的事實由該任務以匿名 HTTP 確認，結果寫回 `docs/misumi-site-facts.md`；需要登入才能確認的留到 Phase 11。

---

## Phase 1: 基礎（套件、設定、跨行程狀態、HTTP 出口、log、測試基礎）

- [x] 1. 套件骨架與 pyproject
  - File: `pyproject.toml`、`uv.lock`、`src/misumi_mcp/__init__.py`、`src/misumi_mcp/api/__init__.py`、`src/misumi_mcp/auth/__init__.py`、`src/misumi_mcp/cad/__init__.py`、`src/misumi_mcp/cad/providers/__init__.py`、`src/misumi_mcp/tools/__init__.py`、`src/misumi_mcp/web/__init__.py`
  - 建立 src layout 與各子套件的空 `__init__.py`。
  - `pyproject.toml`：Python `>=3.10`；相依 `mcp[cli]>=1.12,<2`、`aiohttp>=3.9`、`mini-racer>=0.12.4,<0.15`、`filelock`；dev 相依 pytest、pytest-asyncio、ruff；setuptools build backend；console script `misumi-mcp = "misumi_mcp.main:run"`。
  - pytest 設定：註冊 `live` 與 `case` 兩個 marker，預設 `-m "not live"`，asyncio 模式；ruff 啟用 isort 規則。
  - 以 `uv lock` 產生 `uv.lock`。
  - Purpose: 讓後續所有任務有可安裝、可測試的套件。
  - Design ref: Steering Document Alignment（Technical Standards、Project Structure）
  - _Leverage: 104mcp 的 `pyproject.toml` 結構_
  - _Requirements: 非功能需求（整體）_

- [x] 2. 設定、時鐘、跨行程鎖、共用狀態檔、log
  - File: `src/misumi_mcp/config/__init__.py`、`src/misumi_mcp/config/settings.py`、`src/misumi_mcp/config/clock.py`、`src/misumi_mcp/config/locks.py`、`src/misumi_mcp/config/state.py`、`src/misumi_mcp/config/logging.py`
  - 依賴：任務 1.1。
  - `Settings`、`load_settings(env)`：平台預設資料目錄與 `MISUMI_MCP_DATA_DIR`；所有數值常數與 `MISUMI_MCP_*` 覆寫；兩個 auth 環境變數只設一個時 `ConfigError`；`state_lock_timeout_seconds` 不大於 `2 × (http_total_timeout_seconds + min_request_interval_seconds)` 時 `ConfigError`（預設 90）。另含 zip 上限、逐一排除的檢查上限（3）等常數。
  - `Clock` Protocol 與系統時鐘實作（UTC `now`、`monotonic`、`sleep`）。
  - `ProcessLock`：行程內 asyncio lock + 專屬單執行緒 executor 上的 filelock 取得與釋放；`held()` 可跨越 await；`run(fn)` 為單次鎖定呼叫；取得逾時 raise `StateBusy`；取得途中被取消時仍在同一個 executor 上釋放；可設定為「取得時建立、釋放後關閉 executor」（下載目標用）。`StateBusy` 定義在 `config`（`config` 不 import `api`）。
  - `SharedState`／`StateTxn`：`locked()`、`update(fn)`、`read()`；寫入是暫存檔 + `os.replace`，`PermissionError` 時在 executor 上以 0.05、0.1、0.2、0.4 秒重試，仍失敗時刪除暫存檔、原檔不變並 raise `StateBusy`；無法解析的檔案視為空狀態並記 WARNING。
  - `configure_logging(settings)`：只寫 stderr，等級 `MISUMI_MCP_LOG_LEVEL`；安裝 redaction filter，提供登記待遮蔽值的入口（`AuthSession` 取得新 token、refresh hash、使用者代碼時呼叫）。
  - Purpose: 所有模組共用的設定、時間來源與跨行程狀態原語。
  - Design ref: config — `Settings`；Architecture — Modular Design Principles（跨行程狀態）；Logging
  - _Leverage: 104mcp `config.py` 的資料目錄與環境變數處理_
  - _Requirements: R1.6、R2.6、R3.8、R12.6、非功能需求 Reliability、Security（log）_

- [x] 3. 錯誤型別與節流
  - File: `src/misumi_mcp/api/errors.py`、`src/misumi_mcp/api/throttle.py`
  - 依賴：任務 1.2。
  - `api/errors.py`：`Blocked(host, kind, until)`、`RateLimited(retry_at)`、`UpstreamError(host, status, detail)`、`DeadlineExceeded`、`ApiError(code, message)`、`AuthRejected`，以及之後各層共用的基底例外。
  - `api/throttle.py`：`Throttle(state, min_interval, hourly_cap, clock)`；`acquire()` 以一次 `SharedState.update` 保留時段 `max(now, last + min_interval)` 並更新一小時內的請求時刻，放開鎖後經 `Clock` 等待；一小時已達上限時 raise `RateLimited(retry_at)` 且不等待。
  - Purpose: 錯誤分類的單一定義，以及所有行程合計的節流。
  - Design ref: api — `HttpClient`、`Throttle`（錯誤分類、保留時段、跨行程）
  - _Leverage: 104mcp `browser/throttle.py` 的節流概念_
  - _Requirements: R12.1、R12.2、R12.6_

- [x] 4. HTTP 出口
  - File: `src/misumi_mcp/api/client.py`、`src/misumi_mcp/api/endpoints.py`
  - 依賴：任務 1.3。
  - `HttpRequest`／`HttpResponse`；`HttpClient.request`：固定瀏覽器 User-Agent 與 `Accept-Language: zh-TW`；轉址不跟隨（`location` 可讀）；連線與總時間上限；逾時與連線失敗 raise `UpstreamError`，不重試。
  - 封鎖：送出前以 `SharedState.read` 檢查主機的 `blocked_until`；403 + HTML 分類為 `Blocked(akamai|cloudflare)`（`cf-mitigated: challenge` 或挑戰頁內容），以一次 `update` 寫入冷卻。
  - `within(deadline)`：以 `ContextVar` 保存期限；範圍內的請求上限取較短者；保留到的節流時段在期限之後時不等待並 raise `DeadlineExceeded`；等待後、送出前再檢查一次；因剩餘時間用完而中止的請求 raise `DeadlineExceeded`。提供清除期限範圍的方法（給續期 task 用）。
  - `download(url, dest, *, max_bytes)`：串流寫檔，超過 `max_bytes` raise 且不留下目的檔；上限是 `within` 的剩餘時間。
  - `close()`：關閉底層的 aiohttp session；由 `main` 在結束時呼叫。
  - `api/endpoints.py`：主機基底表（MISUMI 各主機、CAD 服務主機），可由設定替換成測試 server；此任務只建立主機表，各 phase 再加入自己的端點。
  - Purpose: 唯一的對外 HTTP 出口。
  - Design ref: api — `HttpClient`、`Throttle`
  - _Leverage: 無（新寫）_
  - _Requirements: R12.1、R12.3、R12.4、R12.7_

- [x] 5. 工具層錯誤對應的骨架
  - File: `src/misumi_mcp/tools/errors.py`
  - 依賴：任務 1.3。
  - `error_response(exc) -> dict`：先涵蓋 `Blocked`、`RateLimited`、`UpstreamError`、`StateBusy`（情境 17 的訊息）、`DeadlineExceeded`、`ApiError`；訊息告訴 agent 下一步。之後各 phase 加入自己的例外對應。
  - Purpose: 所有工具共用的錯誤轉換，讓預期內的例外不傳到 MCP 層。
  - Design ref: tools — MCP 工具（錯誤對應）；Error Handling
  - _Leverage: 無_
  - _Requirements: 非功能需求 Usability_

- [x] 6. main 進入點骨架
  - File: `src/misumi_mcp/main.py`
  - 依賴：任務 1.2、1.4。
  - `run()`：`load_settings` → `configure_logging`；`ConfigError` 時在 stderr 說明哪些環境變數要一起設定並以非零狀態結束；建立 `SharedState` 們、`Throttle`、`HttpClient`、FastMCP app；stdio 執行；結束時關閉 `HttpClient`。之後各 phase 在這裡組裝自己的元件與工具。
  - Purpose: 可執行的 `misumi-mcp`。
  - Design ref: main
  - _Leverage: 104mcp `main.py` 的組裝方式_
  - _Requirements: R1.6_

- [x] 7. 測試：測試基礎設施、設定與 main
  - File: `tests/conftest.py`、`tests/fakes/__init__.py`、`tests/fakes/upstream.py`、`tests/fakes/clock.py`、`tests/fakes/processes.py`、`tests/test_config.py`、`tests/test_main.py`
  - `conftest.py`：`--case T-xx` 選項（只執行帶該 `case` marker 的測試）；暫存資料目錄 fixture；指向 fake upstream 的 `Settings` fixture。
  - `fakes/upstream.py`：以 aiohttp 測試 server 扮演 MISUMI 與 CAD 服務主機；測試註冊「(主機, 方法, 路徑, query／body 條件) → fixture 或狀態碼」，server 記錄收到的每個請求，可斷言次數與「沒有收到」。
  - `fakes/clock.py`：受控時鐘（手動推進 `now`／`monotonic`，`sleep` 等到被推進）。
  - `fakes/processes.py`：以 `multiprocessing` 啟動第二個行程、共用同一個資料目錄與 fake upstream 的輔助工具。
  - 這個任務先於同 phase 的其他測試任務完成，它們使用這裡的 fixture。
  - Cases: T-56, T-101
  - Design ref: Testing Strategy
  - _Leverage: 104mcp `tests/conftest.py` 的 fixture 與 `--case` 選項_

- [x] 8. 測試：跨行程鎖與共用狀態檔
  - File: `tests/test_shared_state.py`
  - 依賴：任務 1.7。
  - Cases: T-104, T-105, T-106
  - Design ref: Testing Strategy

- [x] 9. 測試：節流、封鎖與 HTTP 出口
  - File: `tests/test_throttle.py`、`tests/test_http_client.py`、`tests/fixtures/blocked_*.html`
  - 依賴：任務 1.7（T-94 使用 `fakes/processes.py` 的多行程輔助工具）。
  - Cases: T-51, T-52, T-53, T-54, T-57, T-58, T-59, T-81, T-94, T-95, T-116, T-123
  - Design ref: Testing Strategy

---

## Phase 2: 登入、條款、登入頁與登入工具

- [x] 1. MISUMI auth API
  - File: `src/misumi_mcp/api/misumi.py`、`src/misumi_mcp/api/models.py`、`src/misumi_mcp/api/parsing.py`、`src/misumi_mcp/api/endpoints.py`
  - 建立 `MisumiApi` 與 auth 方法：`auth_login`、`auth_check`（回 `userCode`，被拒 raise `AuthRejected`）、`auth_refresh`、`auth_logout`（facts §5.6.1–§5.6.2）；`LoginGrant` 等型別；sessionId 錯誤的 `errorList` 分類為 `AuthRejected`。
  - Purpose: 登入與續期的 HTTP 端點。
  - Design ref: api — `MisumiApi` 與 CAD 服務 client（auth、認證拒絕的分類）
  - _Leverage: 無_
  - _Requirements: R1.2、R1.5、R2.1、R2.4_

- [x] 2. session 存檔
  - File: `src/misumi_mcp/auth/token_store.py`
  - `TokenStore`：包 `SharedState`（`session.json` + `locks/session.lock`）；`snapshot()`（單次鎖定讀取）、`locked()`（可 save／delete）；`StoredSession` 型別。
  - Purpose: `session.json` 的唯一存取點。
  - Design ref: auth — `TokenStore`、`AuthSession`、`LoginPage`；Data Models（資料目錄中的檔案）
  - _Leverage: 無_
  - _Requirements: R1.8、R2.6、非功能需求 Reliability_

- [x] 3. 條款同意紀錄
  - File: `src/misumi_mcp/auth/terms.py`
  - `TermId`、`TERMS_CATALOG`（標題、說明、官方原文網址）、`TermsStore.accepted`（`read`）／`accept`（`update` 讀-合併-寫）。
  - 以匿名 HTTP 確認 MISUMI「CAD資料・簡易圖面資料使用規範」的單獨網址；找不到時用 `https://tw.misumi-ec.com/contents/terms/`，結果寫回 facts。
  - Purpose: 條款同意的唯一擁有者。
  - Design ref: auth — `TermsStore`
  - _Leverage: 無_
  - _Requirements: R3.1、R3.2、R3.5、R3.6、R3.8_

- [x] 4. AuthSession
  - File: `src/misumi_mcp/auth/session.py`
  - 依賴：任務 2.1、2.2。
  - `AuthSession`：`login`（`auth_login` → `auth_check` → 鎖內寫入，`expires_at = now + 1 小時`）、`valid_session`、`require_session`、`with_session`、`logout`、`status`、`start_restore`（背景、`restore_timeout_seconds` 上限，網路錯誤保留檔案）。
  - 續期：由 `AuthSession` 擁有的 task 執行（取鎖、重讀、已被其他行程續期就採用、`auth_refresh` → `auth_check` → 寫回）；task 開始時清除 `within` 期限；呼叫者以 `asyncio.shield` 等待；行程內單一飛行；只有 MISUMI 明確拒絕時才刪除 `session.json`。
  - `ValidSession`、`LoginOutcome`、`NotLoggedIn`；`LoginPage` Protocol（由 web 實作、main 注入）。
  - 每次取得新 token、refresh hash、使用者代碼時登記到 log 的 redaction filter。
  - Purpose: 登入狀態的唯一擁有者。
  - Design ref: auth — `TokenStore`、`AuthSession`、`LoginPage`
  - _Leverage: 無_
  - _Requirements: R1.2、R1.3、R1.5、R1.8、R2.1–R2.7_

- [x] 5. 本機登入頁
  - （變更：頁面的狀態、密碼說明、明文轉接的警告、已登入時預設不顯示表單（`?relogin=1` 才顯示）與成功後嘗試關閉頁面的 `page.js`；重做由任務 9.3 執行。綁定、nonce 路徑、`POST /<nonce>/login`、header 與條款只隨成功登入記錄的規則不變。）
  - File: `src/misumi_mcp/web/auth_server.py`
  - 依賴：任務 2.3、2.4。
  - `AuthServer`（實作 `LoginPage`）：綁 `127.0.0.1`、`auth_bind_port` 或臨時埠；網址基底 `auth_base_url`；每行程一個 nonce 路徑，錯誤識別回 404；未設定 base URL 時檢查 `Host`；base URL 不是 https 時記 WARNING。
  - 單一表單：帳號、密碼、`TERMS_CATALOG` 每份條款一列（標題、說明、原文連結、勾選），已同意的標日期，已登入時仍顯示表單；不含外部資源。
  - `POST /<nonce>/login`：`AuthSession.login` 成功且有勾選時以同一次結果的 `user_code` 呼叫 `TermsStore.accept`；失敗不記錄；分開顯示登入結果與條款記錄結果。
  - 所有回應帶 `Cache-Control: no-store`、`Content-Security-Policy: frame-ancestors 'none'; default-src 'self'`、`X-Frame-Options: DENY`、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`；不記錄表單內容。
  - `stop()`：關閉 server 並釋放埠；未啟動時不做事；由 `main` 在結束時呼叫。
  - Purpose: 真人輸入帳密並同意條款的唯一入口。
  - Design ref: web — `AuthServer`
  - _Leverage: 104mcp `web/auth_server.py`_
  - _Requirements: R1.2、R1.3、R1.6、R1.7、R3.1、R3.2、R3.3、R3.7、非功能需求 Security_

- [x] 6. 登入工具與組裝
  - （變更：`login` 的說明文字與 docstring（補同意條款的操作、頁面可能嘗試自動關閉）；重做由任務 9.3 執行；回應的鍵、`get_login_status`、組裝不變。）
  - File: `src/misumi_mcp/tools/auth.py`、`src/misumi_mcp/tools/errors.py`、`src/misumi_mcp/main.py`、`README.md`
  - 依賴：任務 2.4、2.5。
  - `register_auth_tools(mcp, auth, terms, login_page)`：`login`、`logout`、`get_login_status`（回應形狀依 design）；docstring 繁體中文。
  - `error_response` 加入 `NotLoggedIn`、`AuthRejected` 的對應。
  - `main`：建立 `MisumiApi`、`TokenStore`、`AuthSession`、`TermsStore`、`AuthServer`；把 `AuthServer` 當 `LoginPage` 注入；`start_restore()`；結束時關閉 `AuthServer`。
  - `README.md`：安裝、環境變數、登入方式（繁體中文）。
  - Purpose: agent 可以要求登入、查看狀態、登出。
  - Design ref: tools — MCP 工具；main
  - _Leverage: 104mcp `tools/auth.py`_
  - _Requirements: R1.1、R1.4、R1.5、R1.6、R3.3_

- [x] 7. 測試：session 存檔與條款紀錄
  - File: `tests/test_token_store.py`、`tests/test_terms.py`
  - Cases: T-62, T-64, T-91
  - Design ref: Testing Strategy

- [x] 8. 測試：AuthSession
  - File: `tests/test_auth_session.py`、`tests/test_misumi_auth_api.py`、`tests/test_endpoints.py`、`tests/fixtures/auth_login_*.json`、`tests/fixtures/auth_check_*.json`、`tests/fixtures/auth_refresh_*.json`
  - Cases: T-8, T-9, T-10, T-11, T-63, T-88, T-89, T-90, T-103, T-119, T-121, T-124, T-125, T-126, T-128, T-130
  - T-130（`HostTable`，Phase 1 的 `api/endpoints.py`）放在這裡，因為 Phase 1 的測試任務已完成；寫在 `tests/test_endpoints.py`。
  - Design ref: Testing Strategy

- [x] 9. 測試：登入頁與登入工具
  - File: `tests/test_auth_server.py`、`tests/test_tools_auth.py`
  - 依賴：任務 2.8 的 auth fixture。
  - （變更：重做由任務 9.6 執行：已登入時預設不再顯示帳密表單，所以 `tests/test_auth_server.py` 的 `test_logged_in_user_records_consent_only_by_resubmitting_the_correct_password` 已不適用，由任務 9.6 刪除，已登入時補同意條款的行為改屬 T-183；T-65 的 header 斷言涵蓋 design 列出的全部回應 header。其餘案例不變。）
  - Cases: T-1, T-2, T-3, T-4, T-6, T-7, T-13, T-14, T-18, T-65, T-127, T-129
  - Design ref: Testing Strategy

---

## Phase 3: 型錄（搜尋、分類、系列、組型號）

- [x] 1. 型錄 API 與回應解析
  - File: `src/misumi_mcp/api/misumi.py`、`src/misumi_mcp/api/models.py`、`src/misumi_mcp/api/parsing.py`、`src/misumi_mcp/api/endpoints.py`
  - `suggest_part_numbers`、`search_types`、`search_series`、`category_tree`（`categoryLevel=2&brandModeFlag=0`；葉的判斷只對被查詢節點；不存在 → `ApiError("category_not_found")`）、`series_detail`、`search_part_numbers`（規格參數形狀 `<specCode>=<代碼>`、`typeCode`、數值欄、加工選項；解析 `completeFlag`、`guideCount`／`maxGuideCount`、子值、`selected`／`hidden`、`numericSpec` 範圍與 echo、`alterationSpecList`、`cadIdList`）。
  - Data Models：`PartNumberHit`、`SeriesSummary`、`SpecField`、`SpecValue`、`PartNumberPage`、`Category`、`SeriesDetail` 等；`CadRef` 也在這裡定義（`resolve_part_number` 傳給 `availability`），Phase 5 沿用。
  - Purpose: 型錄端點的型別化方法。
  - Design ref: api — `MisumiApi` 與 CAD 服務 client（分類樹、規格縮小的參數形狀、MISUMI 不驗證輸入）；Data Models
  - _Leverage: 無_
  - _Requirements: R4.1–R4.5、R5.1–R5.3、R6.1–R6.3、R7.1–R7.9_

- [x] 2. 規格對照與剩餘選擇的純函式
  - File: `src/misumi_mcp/api/spec_choices.py`、`src/misumi_mcp/api/errors.py`
  - `SpecInputError(problem, message, fields)` 加入 `api/errors.py`（problem 與欄位依 design 的「規格輸入的錯誤」）。
  - 依賴：任務 3.1 的 Data Models。
  - `build_spec_table(base)`、`validate_specs(table, specs)`（代碼 → 「父值 / 子值」→ 唯一的子值文字；歧義時錯誤附候選；數值依 min／max／step）、`summarize_choices(page, table)`（`selected_specs`／`open_specs`／`fixed_specs` 互斥、30 個上限與 `more_count`、`numeric_specs`、候選 ≤10）、判斷完整、判斷「無法從回應判斷原因」的狀態、由逐一排除回應算出 `dependent_specs` 與 `unaccepted_hint`。
  - Purpose: 規格驗證與整理，可直接用值測試。
  - Design ref: tools — MCP 工具（`resolve_part_number` 的請求與驗證、回應）
  - _Leverage: 無_
  - _Requirements: R7.1–R7.6、R7.9_

- [x] 3. 搜尋與分類工具
  - File: `src/misumi_mcp/tools/search.py`
  - 依賴：任務 3.1。
  - `search_parts`（有 `keyword` 時先打 `suggest_part_numbers`；型號完全命中（正規化後相等）時以 `search_types` 取系列、不再打 `search_series`，否則 `search_series`；`category_code` 直接 `search_series`；規格篩選；分頁與是否有下一頁；空結果的建議）、`browse_categories`（只回報被查詢節點的 `is_leaf`；子分類只有代碼與名稱）。
  - Purpose: 找系列與分類代碼。
  - Design ref: tools — MCP 工具（`search_parts` 的請求順序、`browse_categories`）
  - _Leverage: 104mcp `tools/search.py`、`tools/categories.py` 的工具模組形式_
  - _Requirements: R4.1–R4.5、R5.1–R5.3_

- [x] 4. 系列與組型號工具
  - File: `src/misumi_mcp/tools/series.py`
  - 依賴：任務 3.1、3.2。
  - `get_series`（規格欄、可選值、有無 3D、HTML → 精簡純文字摘要）、`resolve_part_number`（基礎回應 → 驗證 → 縮小回應 → echo 檢查 → 完整判定 → 無法判斷原因時的逐一排除，最多 3 個數值輸入，超過時 `unaccepted_hint`）。
  - 完整時的 `cad` 欄位來自 `CadService.availability`：`register_series_tools` 接受一個 `availability` 依賴（`CadService.availability` 的簽名）。Phase 3 中 main 不傳入時，完整回應不含 `cad`；Phase 5 任務 5.6 接上真正的 `CadService`。
  - Purpose: 依規格逐步得到完整型號。
  - Design ref: tools — MCP 工具（`resolve_part_number`）
  - _Leverage: 無_
  - _Requirements: R6.1–R6.3、R7.1–R7.9_

- [x] 5. 型錄工具組裝與錯誤對應
  - File: `src/misumi_mcp/main.py`、`src/misumi_mcp/tools/errors.py`
  - 依賴：任務 3.3、3.4。
  - 註冊 search 與 series 工具；`error_response` 加入型號問題（規格值無效、子值歧義、數值範圍、組合沒有型號、分類不存在、系列不存在）的對應與結構化欄位。
  - Purpose: 型錄工具可用。
  - Design ref: main；Error Handling（情境 6、7）
  - _Leverage: 無_
  - _Requirements: R4.5、R5.3、R6.3、R7.5、R7.6、R7.9_

- [x] 6. 測試：搜尋、分類與型錄 API 的解析
  - File: `tests/test_tools_search.py`、`tests/test_misumi_catalog_api.py`、`tests/fixtures/suggest_*.json`、`tests/fixtures/type_search_*.json`、`tests/fixtures/series_search_*.json`、`tests/fixtures/category_search_*.json`、`tests/fixtures/series_detail_*.json`、`tests/fixtures/part_number_search_*.json`
  - T-25 的 fixture 要有一個非最底層節點，且它的子分類自己也還有子分類。
  - SFJ6-100 的 fixture 依 facts §3.3.2 的匿名觀察錄製（FC10、FC10-A500、FC10-A20 與只帶型號的回應）。
  - 錄製規則：以匿名 HTTP 對正式型錄 API 實際呼叫（不登入、不帶 `sessionId`、請求間隔至少 1 秒），去識別化，可刪減無關的陣列項目但保留結構（design Testing Strategy 的 Fixture）。
  - Cases: T-20, T-21, T-22, T-23, T-24, T-25, T-60, T-135
  - Design ref: Testing Strategy

- [x] 7. 測試：系列與組型號
  - File: `tests/test_tools_series.py`
  - 依賴：任務 3.6 的系列與型號 fixture。
  - Cases: T-26, T-27, T-28, T-29, T-30, T-31, T-32, T-34, T-92, T-96, T-110, T-112, T-113, T-115, T-131, T-132, T-133, T-134, T-136, T-137, T-138, T-139, T-140
  - 沒有真實系列符合前提的案例（T-30、T-110、T-133）可以用衍生的 `*_synthetic.json` fixture（design Testing Strategy 的 Fixture）。
  - Design ref: Testing Strategy

---

## Phase 4: 價格

- [x] 1. 價格 API
  - File: `src/misumi_mcp/api/misumi.py`、`src/misumi_mcp/api/models.py`、`src/misumi_mcp/api/parsing.py`、`src/misumi_mcp/api/endpoints.py`
  - `check_price(lines, session) -> PriceQuote`：請求依 design 的「`check_price` 的請求」（`price` 角色、`POST`、header、只在帶 session 時送 `Authorization: Bearer`、`detailList` 與固定的 `useSlideFlag`），回應依「`check_price` 的回應解析」（`lineNumber` 對回輸入順序、欄位對應表、`ccyCode`、每筆的 `errorMessageList` → 該筆 `messages`、`2737` → `ApiError("price_part_not_found")`、401 → `AuthRejected`）。
  - 計價基礎：頂層或任一筆有 `customer` → CUSTOMER；沒帶 session → LIST；帶了 session 但沒有 `customer` → 一次 `auth_check`，通過 → LIST 且 `no_customer_pricing`，被拒 → `AuthRejected`。
  - `PriceBasis`、`PriceQuote`（含 `currency`）、`PriceLine`、`PriceLineResult`。
  - 不做 live 探測（`brandCode` 的探測在任務 4.3）。
  - Purpose: 價格查詢與計價基礎的唯一判斷。
  - Design ref: api — `MisumiApi` 與 CAD 服務 client（`check_price` 的請求、回應解析、價格的計價基礎、`check_price` 的 `brandCode`）
  - _Leverage: 無_
  - _Requirements: R8.1–R8.5_

- [x] 2. 價格工具與組裝
  - File: `src/misumi_mcp/tools/price.py`、`src/misumi_mcp/tools/errors.py`、`src/misumi_mcp/main.py`
  - 依賴：任務 4.1。
  - `register_price_tools(mcp, api, auth)` 與 `get_price`：依 design 的「`get_price` 的請求順序」（參數檢查；未給 `brand_code` 時一律先 `search_types`，空 → `price_part_not_found`、多個品牌 → `ambiguous_brand`；以 `auth.status().logged_in` 判斷登入，已登入經 `with_session`，未登入匿名）；`no_customer_pricing` 時加上 `message`；回應形狀依「`get_price` 的回應」。
  - `error_response` 加入 `price_part_not_found`（訊息建議 `resolve_part_number`）與 `ambiguous_brand`（附 `brand_codes`）。`main` 註冊 `register_price_tools(mcp, api, auth_session)`。
  - Purpose: agent 可查價並知道計價基礎。
  - Design ref: tools — MCP 工具（`get_price` 的請求順序、回應、錯誤）
  - _Leverage: 無_
  - _Requirements: R2.1、R2.2、R2.5、R8.1–R8.5_

- [x] 3. 測試：價格 API 的解析
  - File: `tests/test_misumi_price_api.py`、`tests/fixtures/price_check_*.json`、`tests/fixtures/type_search_not_found.json`、`tests/fixtures/type_search_two_brands_synthetic.json`、`docs/misumi-site-facts.md`
  - **錄製步驟（live，只有這個任務做）**：依 design Testing Strategy 的「價格 fixture」，以匿名 HTTP 錄下定價回應（不登入、不帶 `Authorization`、間隔至少 1.5 秒、最多 4 個價格請求，遇到 403／429／HTML 立即停止並回報），另以 1 個匿名型錄請求錄 `type_search_not_found.json`。
  - **`brandCode` 必要性的探測**：用錄製步驟的第 1、2 個請求比較（不另外送請求），結果寫進 facts §4「`brandCode` 是否必要」並更新 §10 第 24 項。
  - **客戶價的 fixture 不錄製**：由錄下的定價回應依 facts §5.6.3 的形狀衍生 `*_synthetic.json`（虛構的值，不含真實客戶代碼與價格）。任何 subagent 都不登入、不使用真實 session。
  - Cases: T-108, T-142, T-143, T-144
  - Design ref: Testing Strategy（價格 fixture）

- [x] 4. 測試：價格與需要登入的呼叫
  - File: `tests/test_tools_price.py`
  - 依賴：任務 4.3 的價格 fixture。
  - 組裝依 design 的「測試時的組裝」（價格工具）：`make_auth_stack` + `register_price_tools(mcp, stack.api, stack.auth)`；已登入以 `seed_session` 寫入 session，匿名不寫入。
  - 除了 T-141 之外的案例都給 `brand_code`，讓它們只驗證自己的行為。
  - Cases: T-5, T-35, T-36, T-37, T-107, T-141, T-145
  - Design ref: Testing Strategy

---

## Phase 5: CAD 核心

- [x] 1. CAD 資訊的 API 與型別
  - （變更：`firm`／`firmId`、`parameterMap.web2cadUrl` 與 `format_versions` 的形狀；重做由任務 9.1 執行。）
  - File: `src/misumi_mcp/api/misumi.py`、`src/misumi_mcp/api/models.py`、`src/misumi_mcp/api/parsing.py`、`src/misumi_mcp/api/endpoints.py`
  - `cad_preview`（匿名）、`cad_download_info`（query `sessionId`）、`add_cad_log`（`POST`，query `sessionId`）：路徑、契約參數與 body 依 design 的「CAD 資訊的端點」；`CadInfo` 依「`CadInfo` 的解析」（含 `has_dynamic_3d`、`fixed_3d_files`、`format_versions`、`vendor_url` 原值）。`CadSiteType`、`CadInfo`、`CadLogEntry`。
  - `CadRef` 已在任務 3.1 定義於 `api/models.py`，這裡不重新定義。
  - 型別位置說明：`CadInfo` 等是 `api` 方法的回傳型別，而 `api` 不能 import `cad`，所以定義在 `api/models.py`，`cad.models` 從這裡 import。
  - Purpose: CAD 流程需要的 MISUMI 端點。
  - Design ref: api — `MisumiApi` 與 CAD 服務 client；Data Models（CAD）
  - _Leverage: 無_
  - _Requirements: R7.7、R9.8、R11.1_

- [x] 2. CAD 型別與比對規則
  - File: `src/misumi_mcp/cad/models.py`
  - 依賴：任務 5.1。
  - `CadFormat`、`ManualReason`、`ManualVerdict`、`ManualResult`、`Downloaded`、`CadJob`（含 `deadline`）、`PartEvidence`、`GeneratedCad`、`StagedArchive`、`CadAvailability`、`Supported`；例外 `TermsMissing`、`PartNotFound`、`PartIncomplete`、`AmbiguousSeries`、`PartMismatch`、`ArchiveError`、`TargetInUse`（欄位依 design 的「CAD 的例外」）；`ensure_same_part`、`part_dir_name`、`vendor_url_from`（允許清單）、`manual_result`。
  - Purpose: CAD 跨元件型別與唯一的型號比對規則。
  - Design ref: cad — 型別與比對規則（`cad.models`）
  - _Leverage: 無_
  - _Requirements: R10.1、R10.2、R11.1–R11.3_

- [x] 3. Provider 介面與註冊表
  - File: `src/misumi_mcp/cad/registry.py`
  - 依賴：任務 5.2。
  - `CadProvider` Protocol（含 `log_format_code(fmt)`）、`ProviderRegistry(by_site_type)`：分派表（未登記的服務類型與 `site_type is None` 但有動態 3D → `unsupported_site_type`，`NONE` 或沒有動態 3D → `no_cad`）、`assess`（回 `(CadProvider, Supported)` 或 `ManualVerdict`）、`choose`（四條規則，回 `CadChoice` = `Chosen(cad_id, info, provider) | ManualVerdict`）；對應表在建構時注入。`Supported` 定義在 `cad/models.py`（任務 5.2），`CadChoice`／`Chosen` 定義在這個模組。
  - Purpose: 依 CAD 服務類型分流，新增服務是加法。
  - Design ref: cad — `CadProvider` 與 `ProviderRegistry`
  - _Leverage: 無_
  - _Requirements: R7.7、R11.1、R11.2_

- [x] 4. 下載目錄
  - File: `src/misumi_mcp/cad/archive.py`
  - 依賴：任務 5.2。
  - `DownloadArea(settings, clock, *, max_total_bytes, max_files)`：`work_dir`、`stage`（拒絕不安全與 Windows 不合法項目、邊解邊計大小與檔案數、依 `fmt` 的主檔選擇規則；`zip_path` 不在工作目錄內時 raise `ValueError`）、`stage` 把原 zip 移進內容目錄；`commit(staged, *, provider)`（只換名內容目錄；換名經 `os.replace`、刪除經 `shutil.rmtree`；目標 `ProcessLock`；舊目錄先換名到 `.orphaned/`；`PermissionError` 有限重試；`TargetInUse`；成功後建立 `.superseded` 標記再刪除）、`discard`、`sweep_stale_work`（`.work/` 超過 1 小時、`.orphaned/` 只刪有標記的）。
  - Purpose: `downloads/` 的唯一寫入者。
  - Design ref: cad — `DownloadArea`
  - _Leverage: 無_
  - _Requirements: R9.3、R9.4、R9.9、非功能需求 Security（壓縮檔）_

- [x] 5. CadService
  - File: `src/misumi_mcp/cad/service.py`、`src/misumi_mcp/cad/steps.py`
  - 依賴：任務 5.3、5.4。
  - `CadService(api, auth, terms, registry, area, http, settings, clock)`。`download`：`require_session` → MISUMI 條款 → 解析型號（`AmbiguousSeries`、`PartNotFound`、`PartIncomplete`；`brand_code` 取自 `SeriesSummary`）→ `_choose`（`cad_download_info` 經 `with_session`）→ provider 條款 → `generate` → `stage` → `ensure_same_part` → `commit` → 下載紀錄（`logs_download` 時，`check_price` 經 `with_session` 後 `add_cad_log`，失敗只記 log）。單一期限 `deadline` 放進 `CadJob`，以 `HttpClient.within` 包住第 3–6 步。`ArchiveError`／`PartMismatch` 補上 `misumi_url`；第 4–6 步的 `Blocked`／`UpstreamError` 包成 `CadStepFailed`；`_choose` 之後重取 session 放進 `CadJob.session`；`generate` 之後不另做期限檢查。每一步一則 INFO log。
  - `cad/steps.py`：`cad_step(clock, name, provider, part_number)`，CAD 流程每一步的 INFO log（步驟名、provider、型號、經過時間）共用的 context manager；`CadService` 與各 provider 的步驟 log 都經它。
  - `availability(refs, has_3d)`：同一個 `_choose`，`fetch` 是匿名 `cad_preview`；`refs` 為空時不送請求。
  - Purpose: CAD 下載與可用性判斷的協調者。
  - Design ref: cad — `CadService`
  - _Leverage: 無_
  - _Requirements: R3.4、R3.5、R7.7、R9.1–R9.8、R10.1、R10.2、R11.1、R11.4、非功能需求 Performance_

- [x] 6. download_cad 工具與組裝
  - File: `src/misumi_mcp/tools/cad.py`、`src/misumi_mcp/tools/errors.py`、`src/misumi_mcp/main.py`、`src/misumi_mcp/tools/series.py`、`src/misumi_mcp/config/settings.py`
  - 依賴：任務 5.5。
  - `resolve_part_number` 的可用性降級（`availability` raise 本專案例外時 `cad` 為 `{"auto": null, "reason": "unknown", "message"}`，WARNING log）；`error_response` 加入 `CadStepFailed`（`cause` 的對應加 `misumi_url`）；`load_settings` 驗證 `cad_timeout_seconds` 在 (0, 1800] 內，否則 `ConfigError`。
  - `register_cad_tools(mcp, cad, login_page)` 與 `download_cad`（格式預設 SolidWorks；成功與 manual 的回應形狀依 design；`TermsMissing` 時以 `login_page.ensure_started()` 取得 `login_url`）；`error_response` 依 design 的 CAD 錯誤對應表加入 `TermsMissing`、`PartNotFound`、`PartIncomplete`、`AmbiguousSeries`、`PartMismatch`、`ArchiveError`、`TargetInUse`（`DeadlineExceeded` 沿用共用的對應）。
  - `main`：依 design 的「CAD 的組裝」建立 `DownloadArea`（`sweep_stale_work`）、`ProviderRegistry`（空對應表）、`CadService`；`register_series_tools(mcp, api, availability=cad_service.availability)`、`register_cad_tools(mcp, cad_service, auth_server)`。
  - Purpose: agent 可以要求下載 CAD；完整型號回報 CAD 可用性。
  - Design ref: tools — MCP 工具（`download_cad` 的回應、錯誤對應）；main
  - _Leverage: 無_
  - _Requirements: R3.4、R7.7、R9.1、R9.5、R9.6、R9.7_

- [x] 7. 測試：CAD 型別與註冊表
  - File: `tests/test_cad_models.py`、`tests/test_registry.py`
  - Cases: T-66, T-67, T-68
  - Design ref: Testing Strategy

- [x] 8. 測試：下載目錄
  - File: `tests/test_archive.py`、`tests/fakes/archives.py`
  - 壓縮檔由 `tests/fakes/archives.py` 在測試時產生，不提交 `.zip`（design Testing Strategy 的「壓縮檔 fixture」）；任務 5.9 的測試用 provider 也用它產生 zip。
  - Cases: T-40, T-74, T-75, T-93, T-102, T-111, T-117
  - Design ref: Testing Strategy

- [x] 9. 測試：CadService 與 download_cad 的前置條件
  - （變更：重做由任務 9.4 執行：T-146 在 `tests/test_misumi_cad_api.py` 中對 `format_versions` 的斷言改為新的形狀（組的 `label` → `FormatOption(label, format)` 的 tuple），使用任務 9.4 改寫的 `cad_download_*_synthetic.json`；其餘不變。）
  - File: `tests/test_cad_service.py`、`tests/test_tools_cad.py`、`tests/test_no_consent_tool.py`、`tests/test_misumi_cad_api.py`、`tests/fixtures/cad_preview_*.json`、`tests/fixtures/cad_download_*_synthetic.json`、`tests/fixtures/part_number_search_mgclb12_10.json`、`tests/test_tools_series.py`、`tests/test_config.py`
  - 依賴：任務 5.8 的 `tests/fakes/archives.py`。
  - 組裝依 design 的「測試時的組裝」（CAD）：CadService 的介面案例以建構時注入的 provider 對應表使用測試用 provider。
  - **錄製步驟（live，只有這個任務做）**：依 design Testing Strategy 的「CAD 資訊 fixture」，以匿名 HTTP 錄 `cad_preview`（不登入、間隔至少 1.5 秒、含取得 `cadId` 的型錄請求最多 6 個，遇到 403／429／HTML 立即停止並回報）。`cad_download_info`／`add_cad_log` 的 fixture 不錄製，由 facts §5.6.4 的形狀衍生 `*_synthetic.json`（虛構的使用者代碼與值）；任何 subagent 都不登入。
  - Cases: T-15, T-16, T-33, T-41, T-42, T-43, T-49, T-76, T-77, T-109, T-114, T-122, T-146, T-147, T-148, T-149, T-150, T-151, T-152
  - Design ref: Testing Strategy

---

## Phase 6: RapidDesign

- [x] 1. RapidDesign client
  - File: `src/misumi_mcp/api/rapiddesign.py`、`src/misumi_mcp/api/models.py`、`src/misumi_mcp/api/endpoints.py`
  - `RdTicket`、`RdStatus` 加入 `api/models.py`。
  - `RapidDesignClient(http, hosts)`、`request_cad(brand_code, product_code, series_code, format_type, user_id)`／`inquire(reception_code, series_code)`：`site` 角色的路徑、body 與 header 依 design 的「RapidDesign 的同源 API」；`status != "1"` raise `UpstreamError`；解析 `outPutPath`、`receptionCode`、`processing_status`；解析後以 `register_redaction` 登記 `receptionCode` 與 `outPutPath`。
  - Purpose: RapidDesign 的 HTTP 端點。
  - Design ref: api — `MisumiApi` 與 CAD 服務 client（RapidDesign 的同源 API、`request_cad` 的回應）
  - _Leverage: 無_
  - _Requirements: R2.4、R10.3、非功能需求 Security（log）_

- [x] 2. RapidDesignProvider
  - File: `src/misumi_mcp/cad/providers/rapiddesign.py`
  - 依賴：任務 6.1。
  - `RapidDesignProvider(client, http, clock)` 實作 `CadProvider` 的七個成員：`assess`；格式代碼與 `log_format_code`（`SW`／`STEP_AP214`）；`user_id` 取自 `job.session.user_code`；輪詢（首次 5 秒、之後每 2 秒，經 `Clock`，等待會超過 `job.deadline` 時 raise `DeadlineExceeded`）；以 `HttpClient.download` 下載 `outPutPath` 到 `job.work_dir`；證據（zip 檔名型號、主檔 stem）；條款 `{MISUMI_CAD}`；`logs_download = True`。
  - Purpose: RapidDesign 型號的自動下載。
  - Design ref: cad — `RapidDesignProvider`
  - _Leverage: 無_
  - _Requirements: R3.5、R9.1、R9.2、R9.8、R10.1–R10.3_

- [x] 3. 登記 RapidDesign
  - File: `src/misumi_mcp/main.py`
  - 依賴：任務 6.2。
  - 建立 `RapidDesignClient(http, hosts)` 與 `RapidDesignProvider(client, http, clock)`，在 `ProviderRegistry` 的對應表登記 `RAPIDDESIGN(7) → RapidDesignProvider`。
  - Purpose: 讓 `download_cad` 使用 RapidDesign。
  - Design ref: cad — `CadProvider` 與 `ProviderRegistry`（分派表）
  - _Leverage: 無_
  - _Requirements: R9.1_

- [x] 4. 測試：RapidDesign client 與 provider
  - File: `tests/test_rapiddesign.py`、`tests/fakes/rapiddesign.py`、`tests/fixtures/rapiddesign_*_synthetic.json`
  - 不做 live 呼叫、不登入：fixture 全部由 facts §5.6.5 的形狀衍生（design Testing Strategy 的「RapidDesign fixture」）。`tests/fakes/rapiddesign.py` 是 `site` 角色的 RapidDesign 假路由與 zip 網址的替換，任務 6.5 共用。
  - Cases: T-78, T-98, T-153
  - Design ref: Testing Strategy

- [x] 5. 測試：RapidDesign 的下載行為與 log
  - File: `tests/test_download_rapiddesign.py`、`tests/test_logging.py`
  - 依賴：任務 6.4 的 RapidDesign fixture 與 `tests/fakes/rapiddesign.py`。
  - zip 以 `tests/fakes/archives.py` 的 `write_zip` 在測試時產生，不提交 `.zip`。T-97 的 log 擷取依 design Logging 的「測試如何擷取 log」。
  - Cases: T-12, T-39, T-44, T-97
  - Design ref: Testing Strategy

---

## Phase 7: CADENAS 與規則沙盒

- [x] 1. CADENAS client 與 download.xml 解析
  - File: `src/misumi_mcp/api/cadenas.py`、`src/misumi_mcp/api/download_xml.py`、`src/misumi_mcp/api/models.py`、`src/misumi_mcp/api/endpoints.py`
  - `StaticFile`、`CadenasValidation` 加入 `api/models.py`。
  - `CadenasClient(http, hosts)` 與 `host`：`cadenas` 角色的路徑、契約參數與固定參數依 design 的「CADENAS 的端點」表；`fetch_static(path)`（404 → `None`，`Cache-Control` 的 `max-age` 解析成 `max_age_seconds`）、`validate_vars`（`prjOK`、`LINA`、`tblVars` 依順序字串化，整數不帶小數點；`prjOK` 為假時 `tbl_vars` 為空）、`generate`（302 `Location` 的 `xmlfile`，非 302 raise `UpstreamError`）、`download_xml`。
  - `api/endpoints.py`：CADENAS 的路徑常數（cgi 路徑、規則靜態檔的 service／lookup／規則檔路徑）、固定參數，以及零件字串的組法 `cadenas_part_string(prj, tbl_vars)`。
  - `api/download_xml.py`：`OrderPart`、`CadOrder` 與 `parse_download_xml(body, xml_url)`（zip 網址與 download.xml 同目錄、各 PART 的 NB／格式／檔名／根檔、`<MESSAGE>`；不解析含 DOCTYPE 的文件；`ZIPFILE` 必須是單一檔名），Phase 8 的 `WebAssistantClient` 共用。
  - Purpose: CADENAS 的 HTTP 端點。
  - Design ref: api — `MisumiApi` 與 CAD 服務 client（CAD 服務、`CadOrder`、CADENAS 的端點與各方法的解析）
  - _Leverage: 無_
  - _Requirements: R10.1、R10.3、R12.5_

- [x] 2. 規則 JS 沙盒與規則的例外
  - File: `src/misumi_mcp/cad/rules.py`、`src/misumi_mcp/cad/rules_worker.py`、`src/misumi_mcp/cad/models.py`、`src/misumi_mcp/cad/archive.py`、`src/misumi_mcp/cad/providers/rapiddesign.py`
  - `cad/archive.py`：`download_file_name(url)`，與壓縮檔項目共用同一個名稱檢查函式，不通過時 `UpstreamError`；`RapidDesignProvider` 改用它決定 zip 的本機檔名（刪除自己的解析）。
  - `cad/models.py`：新增 `PageLinkedError`（`misumi_url: str | None = None`），`PartMismatch` 與 `ArchiveError` 改為它的子類別（欄位不變）；新增 `RuleEvaluationFailed(reason)`、`RulesFormatChanged(marker)`（都是 `PageLinkedError`）與 `RuleEngineUnavailable`。訊息不含規則值。
  - `RuleEvaluator(settings, *, engine_module="py_mini_racer")`、`session()`、`active_workers`：啟動 `sys.executable -I -m misumi_mcp.cad.rules_worker --engine … --memory-limit-mb … --eval-timeout …`，stderr 丟棄；握手、一行一個 JSON 的請求與回應依 design 的協定表；每個回應最多等 `rules_eval_timeout_seconds` + 2 秒，逾時殺掉子行程並 `RuleEvaluationFailed("timeout")`；任何失敗之後 session 關閉；離開 session（含取消）一律回收子行程；引擎無法載入時 `RuleEngineUnavailable`。
  - `rules_worker`：匯入 `--engine` 指定的模組、建立 `MiniRacer` 並求值 `1+1` 作為握手；硬性記憶體上限、每次 eval 有時限、結束前 `close()`；前置程式只定義 `window`、`location`、空 `console`、`$_POST`；`load_service` 以 banner 標記移除 jQuery（`/****` 從 banner 之後找），原始碼必須以 `if(window.HOSTNAME != undefined){ onPN(); }` 保護區塊結束（空白與 CRLF 不拘、區塊內恰好一個 `onPN();`）並移除整個區塊，標記不符回 `format_changed`（`jquery_banner`／`onpn_autostart`）；啟動子行程的 `OSError` 也是 `RuleEngineUnavailable`；`find_type`／`lookup`／`run_rule` 的行為與錯誤種類依 design。
  - Purpose: 在隔離環境中計算 CADENAS 規則。
  - Design ref: cad — 型別與比對規則（CAD 的例外）；cad — `CadenasProvider`、`CadenasRuleCache`、`RuleEvaluator`（規則 JS 沙盒）
  - _Leverage: 無_
  - _Requirements: 非功能需求 Security（不可信規則程式碼）、R11.2_

- [x] 3. CadenasProvider 與規則快取
  - （變更：SolidWorks 格式代碼依新的 `format_versions` 形狀、download.xml 與 zip 的 404 重試；重做由任務 9.2 執行。）
  - File: `src/misumi_mcp/cad/providers/cadenas.py`
  - 依賴：任務 7.1、7.2。
  - `CadenasRuleCache(client, clock)`：記憶體、以 path 為鍵、依 `max_age_seconds` 以 `Clock.monotonic` 判斷過期、沒有 `max-age` 或 404 不快取、同一 path 的並行未命中只發一次請求、寫入時移除過期項目。
  - `CadenasProvider(client, cache, rules, http, clock)` 實作 `CadProvider` 的七個成員：`assess`（沒有 prj → `no_rule_file`）；`required_terms` `{MISUMI_CAD, CADENAS}`；`logs_download = False`（Phase 11 確認）；格式代碼與 `versionList` 的 Native SolidWorks 代碼對應（`generate` 與 `log_format_code` 共用）；`generate` 的流程 1–6（`rules`、`validate`、`download` 三個步驟都經 `cad_step`；`rules` 步驟先開 `rules.session()` 再取 service，引擎無法載入時不送任何 CADENAS 請求；`no_rule_file` 的各情況；prj 不一致的 `UpstreamError` 在取規則檔之前；`prjOK`／`LINA` 檢查在產生之前；零件字串用伺服器的 `tblVars`；`MESSAGE` 或缺 zip 是 `UpstreamError`；證據只有 `NB`；`ROOT="1"` 主檔提示）；`file_evidence` 回 `[]`；`RuleEngineUnavailable` → `ManualVerdict(js_engine_unavailable)`。不組商品頁網址（由 `CadService` 補上），不把 vars、`tblVars`、零件字串寫進 log。
  - Purpose: CADENAS 型號的自動下載。
  - Design ref: cad — `CadenasProvider`、`CadenasRuleCache`、`RuleEvaluator`
  - _Leverage: `cad/steps.py` 的 `cad_step`（任務 5.5 已完成）、`cad/providers/rapiddesign.py` 的結構_
  - _Requirements: R3.5、R9.1、R9.2、R10.1–R10.3、R11.2、R12.5_

- [x] 4. 登記 CADENAS、商品頁網址的統一補上與錯誤對應
  - File: `src/misumi_mcp/main.py`、`src/misumi_mcp/cad/service.py`、`src/misumi_mcp/tools/errors.py`
  - 依賴：任務 7.2、7.3。
  - `main`：建立 `CadenasClient`、`CadenasRuleCache`、`RuleEvaluator(settings)`、`CadenasProvider`，登記 `CADENAS(1) → CadenasProvider`。
  - `CadService._with_page_url`：除了把 `Blocked`／`UpstreamError` 包成 `CadStepFailed`，也替 `misumi_url` 為 `None` 的 `PageLinkedError` 設上商品頁網址後原樣再 raise；刪除 `_stage` 與 `_verify` 中各自重建 `ArchiveError`／`PartMismatch` 的寫法。
  - `error_response` 加入 `RuleEvaluationFailed`、`RulesFormatChanged` 的訊息（附 `misumi_url`，不含規則值）。
  - Purpose: 讓 `download_cad` 使用 CADENAS；任何 provider 在型號確定後 raise 的 CAD 錯誤都帶商品頁網址。
  - Design ref: cad — `CadProvider` 與 `ProviderRegistry`；cad — `CadService`（CAD 步驟中的錯誤附上商品頁網址）；tools — MCP 工具（錯誤對應）；Error Handling（情境 8、11）；main
  - _Leverage: 無_
  - _Requirements: R9.1、R10.2、非功能需求 Usability_

- [x] 5. 測試：規則沙盒（含 CADENAS 規則與 test.vbs 的匿名錄製）
  - File: `tests/test_rules.py`、`tests/fixtures/cadenas/vona/**/*.js`、`tests/fixtures/cadenas/expected_vars.json`、`tests/fixtures/cadenas_validate_*.json`
  - 錄製依 design Testing Strategy 的「CADENAS fixture（Phase 7）」：只對 CADENAS 主機匿名 GET 規則靜態檔與 `test.vbs`，整個 Phase 7 最多 15 個請求、間隔至少 1.5 秒、不登入不帶 cookie，403／429／HTML 挑戰頁時停止並回報；不錄 `cgi2pview`、download.xml、zip。`test.vbs` 以 aiohttp 送出，確認編碼後的 `vars[…]` 被接受，結果寫回 `docs/misumi-site-facts.md` §5.6.6。
  - 規則 fixture 只保留三個樣本（`MGCLB12-10`、`C-VUF5-15`、`C-UH4-5`）所需的 lookup 項目與規則檔；`find_type_service.js` 只把 jQuery 本體換成註解，banner、`/****` 標記與結尾的 `if(window.HOSTNAME != undefined){ onPN(); }` 保護區塊原樣保留。`expected_vars.json` 的 vars 以一次性的暫存腳本算出並由 `test.vbs` 確認（`prjOK` 1、`LINA` 等於型號），不使用被測的 `RuleEvaluator`。
  - 規則 JS 只經 `RuleEvaluator` 執行；子行程是否結束以 `active_workers` 判斷；引擎缺少時不略過。
  - Cases: T-70, T-71, T-72
  - Design ref: Testing Strategy

- [x] 6. 測試：CADENAS client、provider 與下載行為
  - File: `tests/test_cadenas.py`、`tests/fakes/cadenas.py`、`tests/fixtures/cadenas_*_synthetic.json`、`tests/fixtures/cadenas_download_*_synthetic.xml`、`tests/fixtures/type_search_mgclb12_10_synthetic.json`、`tests/fixtures/cad_download_mgclb12_10_synthetic.json`
  - 依賴：任務 7.5 的規則 fixture 與 `test.vbs` 錄製。
  - 不做 live 呼叫。`cgi2pview`、download.xml 與 zip 都是 synthetic（facts §5.6.6 的形狀）；zip 以 `tests/fakes/archives.py` 的 `write_zip` 在測試時產生，不提交 `.zip`。`tests/fakes/cadenas.py` 是 `cadenas` 角色的假路由（規則靜態檔目錄、`test.vbs`、`cgi2pview` 的 302、download.xml、zip），Phase 8 的任務 8.5 共用。
  - provider 與下載流程使用真的 `RuleEvaluator`；引擎無法載入以 `engine_module` 注入不存在的模組名。
  - （變更：重做由任務 9.5 執行：`tests/test_cadenas.py` 中格式代碼、條款與 `no_rule_file` 的舊測試（第 691–803 行附近的 8 個）由任務 9.5 刪除，行為改屬 T-178。其餘案例不變。）
  - Cases: T-45, T-47, T-55, T-61, T-73, T-87, T-99, T-155, T-156
  - Design ref: Testing Strategy

---

## Phase 8: SMC（WEB2CAD）

- [x] 1. WebAssistant client
  - File: `src/misumi_mcp/api/webassistant.py`、`src/misumi_mcp/api/models.py`、`src/misumi_mcp/api/endpoints.py`、`src/misumi_mcp/api/parsing.py`、`src/misumi_mcp/api/download_xml.py`、`src/misumi_mcp/api/cadenas.py`
  - 共用函式：`query_value`、`resolve_redirect_target`（`api/parsing.py`）、`fetch_download_xml`（`api/download_xml.py`）；`CadenasClient.generate`／`download_xml` 改用它們（刪除 `api/cadenas.py` 自己的 `_query_value` 與同主機檢查），行為不變。
  - `WebAssistantEndpoint`（`api.models`）；`WebAssistantClient(http, hosts)` 與 `host`；所有請求經 `Host.WEBASSISTANTS`。
  - `resolve_part`：`POST /cgi-bin/vbshtmlcgi.exe` 的 form（契約欄位 `script`、`cname`、`orderno`，固定欄位在 `api.endpoints`）；以 `html.parser` 取 `varset` 的 `value` 並 percent 解碼一次；0 位元組或只有空白的 body → `None`；非空而沒有 `varset` → `UpstreamError`。
  - `generate`：`POST /cgi-bin/cgi2pview.exe` 的 form（契約 `cgiaction`、`firm`、`server_type`、`format`、`part`；`ok_url` 依 firm 組出）；只接受 302，以 `resolve_redirect_target(location, "xml", hosts, Host.WEBASSISTANTS)` 取 download.xml 網址。
  - `download_xml`：呼叫 `fetch_download_xml`。
  - 零件字串與 HTML 不寫進任何 log。
  - Purpose: SMC webassistant 的 HTTP 端點。
  - Design ref: api — `MisumiApi` 與 CAD 服務 client（Interfaces（CAD 服務）、webassistant 的端點）；Data Models（`WebAssistantEndpoint`）
  - _Leverage: 任務 7.1 的 `api/download_xml.py`；`api/cadenas.py` 現有的 `_query_value` 與同主機檢查（搬成共用函式）_
  - _Requirements: R10.1、R10.3_

- [x] 2. Web2CadProvider 與製造商表
  - （變更：`download` 步驟的 download.xml 與 zip 的 GET 改經共用的 `retry_not_found`；重做由任務 9.2 執行。）
  - File: `src/misumi_mcp/cad/providers/web2cad.py`
  - 依賴：任務 8.1。
  - `WebAssistantFirm`（`endpoint`、`vendor_host`、`format_codes`、`terms`）、`SMC_FORMAT_CODES`、`WEBASSISTANT_FIRMS`（`smc_jp` 一列）；`Web2CadProvider(client, http, clock, *, firms=WEBASSISTANT_FIRMS)`，`name = "smc"`、`logs_download = False`（Phase 11 確認）。
  - `assess`：`no_cad` → firm 與 `vendor_host` 都符合為支援 → 主機分類表（`cloudflare_portal`、`vendor_auth_required`）→ `unsupported_vendor`；`vendor_url` 一律 `vendor_url_from(info)`。
  - `required_terms` 取自 firm 的列（不在表中時三份條款都要）；`format` 取自 firm 的 `format_codes`，`log_format_code` 回 `SMC_FORMAT_CODES`。
  - `generate`：再判定一次 → `validate` 步驟（製造商網址 `info` 的型號比對（以 `query_value` 讀取；缺少或為空時略過）、`resolve_part`，`None` 是 `UpstreamError`）→ `download` 步驟（`generate`、`download_xml`；`MESSAGE` 是 `UpstreamError`；尚未完成時在 `poll` 步驟中經 `Clock` 每 1 秒重抓，下一次等待會超過 `job.deadline` 時 raise `DeadlineExceeded`；zip 以 `download_file_name` 命名下載）；證據是 `OrderPart.nb`，根檔提示取自 `ROOT="1"`。
  - `file_evidence`：主檔 stem 去掉結尾一組括號字尾。步驟 log 一律經 `cad_step`。
  - Purpose: SMC 型號的自動下載與其他製造商的 manual 判定。
  - Design ref: cad — `Web2CadProvider` 與 `WEBASSISTANT_FIRMS`
  - _Leverage: `cad/providers/cadenas.py`（download.xml 的判斷、證據與根檔提示）、`cad/providers/rapiddesign.py`（以 `Clock` 輪詢到期限）、`cad/archive.py` 的 `download_file_name`、`cad/steps.py` 的 `cad_step`（任務 5.5 已完成）_
  - _Requirements: R3.5、R9.1、R9.2、R10.1–R10.3、R11.1、R11.2、R11.4_

- [x] 3. 登記 WEB2CAD 並補齊錯誤對應
  - File: `src/misumi_mcp/main.py`、`src/misumi_mcp/tools/errors.py`
  - 依賴：任務 8.2。
  - `main`：`WebAssistantClient(http, hosts)` → `Web2CadProvider(client, http, clock)`，登記成 `CadSiteType.WEB2CAD`。
  - `error_response`：逐列對照 Error Handling「`error_response` 的對應表」（情境 1–13、16–18 的例外與必須的鍵；`CadStepFailed` 保留 cause 的鍵並加 `misumi_url`），缺的補上；`ConfigError`、`RuleEngineUnavailable` 與表中沒有的例外原樣再 raise。Phase 8 不新增例外類別，所以預期只需確認。
  - Purpose: 三個 CAD 服務都可用，錯誤對應完整。
  - Design ref: cad — `CadProvider` 與 `ProviderRegistry`；main；Error Handling（`error_response` 的對應表）
  - _Leverage: 無_
  - _Requirements: R9.1、R11.1、非功能需求 Usability_

- [x] 4. 測試：WebAssistant client、Web2CadProvider、製造商表擴充與錯誤對應（含 SMC 的匿名錄製）
  - （變更：T-158 的 `NB` 證據改為與主檔 stem 相同的括號字尾正規化，`webassistant_download_cxsl6_10_solidworks_synthetic.xml` 的 `NB` 改為 live 觀察到的 `CXSL6-10(0_0_0)`；重做由任務 10.2 執行；T-158 已從這個任務的 Cases 移到任務 10.2，由 10.2 擁有。其餘案例不變。）
  - File: `tests/test_webassistant.py`、`tests/test_redirect_target.py`、`tests/test_web2cad.py`、`tests/test_web2cad_registry.py`、`tests/test_error_response.py`、`tests/fakes/webassistant.py`、`tests/fixtures/webassistant_resolve_*.html`、`tests/fixtures/webassistant_download_*_synthetic.xml`、`tests/fixtures/type_search_cxsl6_10_synthetic.json`、`tests/fixtures/type_search_kq2l01_34ap_synthetic.json`、`tests/fixtures/part_number_search_cxsl6_10_synthetic.json`、`tests/fixtures/part_number_search_kq2l01_34ap_synthetic.json`、`tests/fixtures/cad_download_cxsl6_10_synthetic.json`、`tests/fixtures/cad_download_kq2l01_34ap_synthetic.json`、`docs/misumi-site-facts.md`（§5.6.7 的錄製結果）
  - 錄製依 design Testing Strategy 的「SMC（webassistant）fixture（Phase 8）」：只對 webassistant 主機匿名 `POST /cgi-bin/vbshtmlcgi.exe`（`resolve_part`），整個 Phase 8 最多 6 個請求、間隔至少 1.5 秒、不登入不帶 cookie，403／429／HTML 挑戰頁時停止並回報；**不**對 `cgi2pview`、download.xml 或 zip 送任何請求（不代替真人同意 SMC EULA），它們都是 `*_synthetic`。
  - zip 以 `tests/fakes/archives.py` 的 `write_zip` 在測試時產生，不提交 `.zip`。`tests/fakes/webassistant.py` 是 `webassistants` 角色的假路由，任務 8.5 共用。
  - 時間經受控時鐘；測試在 Windows 與 Linux 都要通過（`pathlib`，不用平台專屬 API）。
  - Cases: T-69, T-79, T-80, T-100, T-118, T-120, T-157, T-159
  - Design ref: Testing Strategy

- [x] 5. 測試：三個服務的下載與 manual 行為
  - File: `tests/test_download_providers.py`
  - 依賴：任務 8.4 的 WebAssistant fixture 與假服務；共用 `tests/fakes/rapiddesign.py`、`tests/fakes/cadenas.py`、`tests/fakes/webassistant.py`、`tests/fakes/archives.py`。
  - 不做 live 呼叫；CADENAS 的部分使用真的 `RuleEvaluator`（`js_engine_unavailable` 以 `engine_module` 注入不存在的模組名）；THK／CHELIC／Panasonic／未支援製造商與 SINUS 等以直接建構的 `CadInfo` 或衍生的 `cad/download` 回應表示。測試在 Windows 與 Linux 都要通過。
  - Cases: T-17, T-38, T-46, T-48, T-50
  - Design ref: Testing Strategy

---

## Phase 9: 登入後 CAD 回應的修正、CADENAS 404 重試、登入網頁的狀態與說明

> 這個 phase 的變更讓之前完成的幾個任務需要重做（標 `[~]`）。每個 `[~]` 任務下面註明「重做由任務 9.x 執行」：重做就在那個 Phase 9 任務之內完成，依 Phase 9 的順序進行（實作 9.1 → 9.2 → 9.3；測試 9.4–9.6），舊任務本身不另外執行，也不依賴之後的任務。那個 Phase 9 任務完成時，一併把被它處理的舊任務改回 `[x]`。舊的測試任務標 `[~]` 時，在自己的測試檔中重做，仍擁有它們列出的案例。
> 這個 phase 不做任何 live 呼叫，也不登入：登入後的 CAD 回應依 facts §5.6.4、§5.6.7 的去識別化形狀建立 fixture；登入網頁以 MISUMI 登入替身測試。`page.js` 在真的瀏覽器中的行為在 Phase 11 由真人確認（任務 11.1）。

- [x] 1. 登入後 `cad/download` 的實際形狀
  - File: `src/misumi_mcp/api/parsing.py`、`src/misumi_mcp/api/models.py`
  - `FormatOption(label, format)` 加入 `api/models.py`；`CadInfo.format_versions` 改為 `Mapping[str, tuple[FormatOption, ...]]`（組的 `label` → 選項）。
  - `_cad_info`：`firm` 取 `parameterMap.firm`，沒有或空字串時取 `parameterMap.firmId`。
  - 製造商網址：`parameterMap.web2cadUrl`（去掉前後空白後非空）優先，否則網址形狀的 `prj`；刪除在回應頂層與清單項目其他位置尋找 `web2cadUrl` 的部分。
  - `_format_versions`：依 design「`CadInfo` 的解析」的 `format_versions` 列，逐一讀 `fileTypeList[{type, formatList: [{label, versionList: [{label, format}]}]}]` 中每個 `fileTypeList[].formatList[]` 的組（`fileTypeList` 的元素是檔案類型，不是組）：`versionList` 中帶 `format` 的物件各一個選項；`versionList` 為空而組帶 `format` 時一個以組 `label` 為名的選項；沒有 `label` 或沒有選項的組不列入；不讀 `otherFileTypeList`。
  - 處理任務 5.1 的 `[~]`。
  - Purpose: SMC 型號在登入後能被判定為支援；格式清單依網站實際的形狀解析。
  - Design ref: api — `MisumiApi` 與 CAD 服務 client（`CadInfo` 的解析）；Data Models（CAD）
  - _Leverage: 現有的 `_cad_info`、`_vendor_url`、`_format_versions`_
  - _Requirements: R7.7、R9.1、R11.1_

- [x] 2. CADENAS 的格式代碼與 download.xml／zip 的共用 404 重試
  - File: `src/misumi_mcp/api/download_xml.py`、`src/misumi_mcp/cad/providers/cadenas.py`、`src/misumi_mcp/cad/providers/web2cad.py`
  - 依賴：任務 9.1（`FormatOption`）。
  - SolidWorks 的格式代碼依新的 `format_versions`：`SolidWorks®` 組（去掉 `®`、不分大小寫）中第一個 `label` 含 `native` 的選項，`format` 是 `SOLIDWORKS` 或 `SOLIDWORKS-…` 時採用它的原文，否則 `SOLIDWORKS-NATIVE`；刪除舊的 `SOLIDWORKS-…NATIVE` 字串比對。STEP AP214 不變（`STEP-AP214`）。
  - `api/download_xml.py`：`NOT_FOUND_ATTEMPTS = 3`、`NOT_FOUND_RETRY_SECONDS = 1.0` 與 `retry_not_found(clock, url, fetch, *, deadline)`，規則依 design「redirect 與 download.xml 的共用函式」：只重試 `status == 404` 的 `UpstreamError`；每次重試前以 `clock.sleep` 等待；`deadline` 不是 `None` 且下一次等待會超過它時不等待、raise 這次的 404；每次重試記 WARNING（主機、路徑、第幾次，不含 query）；`Blocked` 與其他錯誤照舊立即傳出。常數與規則只在這裡。
  - `cad/providers/cadenas.py`：`download` 步驟的 `client.download_xml` 與 `http.download` 都經 `retry_not_found(..., deadline=job.deadline)`；provider 不定義自己的重試常數。
  - `cad/providers/web2cad.py`：`download` 步驟的第一次 `client.download_xml`、輪詢中的每次重抓與 zip 的 `http.download` 都經 `retry_not_found(..., deadline=job.deadline)`（與輪詢判斷停止的是同一個 `job.deadline`）；輪詢（200 而沒有 zip）不變。
  - 處理任務 7.3、8.2 的 `[~]`。
  - Purpose: 依網站實際的格式清單選 SolidWorks 代碼；302 之後檔案短暫還沒放上時，CADENAS 與 SMC 的下載都不因此失敗，重試的規則只有一份。
  - Design ref: api — `MisumiApi` 與 CAD 服務 client（redirect 與 download.xml 的共用函式：`retry_not_found`）；cad — `CadenasProvider`、`CadenasRuleCache`、`RuleEvaluator`（格式代碼與 `log_format_code`、`generate(job)` 的流程第 5 步）；cad — `Web2CadProvider` 與 `WEBASSISTANT_FIRMS`（`generate(job)` 的 `download` 步驟）
  - _Leverage: `api/download_xml.py` 的 `fetch_download_xml`；`cad/providers/web2cad.py` 以 `Clock` 判斷期限的重抓_
  - _Requirements: R9.1、R9.2、R12.5_

- [x] 3. 登入網頁的狀態、密碼說明與成功後的關閉
  - File: `src/misumi_mcp/web/auth_server.py`、`src/misumi_mcp/tools/auth.py`
  - `AuthServer` 依 design「web — `AuthServer`」改寫頁面，綁定、nonce 路徑、`Host` 檢查、`POST /<nonce>/login` 的處理與 `stop` 不變。下列行為現有程式已經具備，改寫時保留：
    - 送出的欄位檢查：請求本文上限 16 KiB（`client_max_size`）；帳號去掉前後空白後為空或沒有密碼 → 400 `rejected_input`（「請輸入帳號與密碼」）；任一欄位超過 128 字元（`_MAX_FIELD_LENGTH`）→ 400 `rejected_input`（「帳號或密碼太長」）；兩者都不呼叫 MISUMI。
    - 回應 header：所有回應（含 404、403、500）帶 design「回應 header」列的五個：`Cache-Control: no-store`、`Content-Security-Policy`、`X-Frame-Options: DENY`、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`。
    - 處理請求時的未預期例外只記例外型別，回 500 與固定的本文；aiohttp 的 access log 關閉。
  - 改寫的部分：
    - 讀不到登入狀態（`StateBusy`、`OSError`）時，狀態列說明目前無法讀取登入狀態，並照 `logged-out` 顯示帳密表單。
    - `<body data-state>` 依「頁面」表的 `logged-out`／`logged-in`／`relogin`／`login-ok`／`login-failed`；已登入的 `GET` 不顯示帳密表單，只顯示到期時間、各條款的狀態與 `id="relogin"` 指向 `?relogin=1` 的連結；`?relogin=1` 時顯示表單與補同意條款的說明；`login-ok` 不顯示表單，顯示「已登入，可以關閉此頁」與 `data-auto-close-ms`（2500）。
    - `login-result` 的 `data-outcome`（`ok`、`invalid_credentials`、`failed`、`rejected_input`）與 `terms-result` 依「結果元素」；失敗時帳號保留、密碼欄空白。
    - 有帳密表單的頁面在帳密欄位之前加 `id="password-notice"`（文字依 design，與 `session.json`／`terms.json` 實際保存的欄位一致）；`auth_base_url` 有設定、不是 `https://`、且主機不是 `127.0.0.1` 時另加 `id="plain-http-warning"`（沒有設定、`https://`、`http://127.0.0.1:<port>` 都不加）。帳號與密碼欄位都帶 `required` 與 `maxlength=128`。
    - 新路由 `GET`／`HEAD /<nonce>/page.js`（`application/javascript`，固定內容，在 `<head>` 以 `defer` 載入一次），行為依 design「頁面腳本」：在 `document` 上以事件委派攔下表單送出，以 `fetch` 把 `new URLSearchParams(new FormData(form))` POST 到同一個 `login` 路由；狀態 200 或 400 且 `Content-Type` 是 `text/html` 時以 `DOMParser` 取代 `<body>` 並重讀 `data-state` 與 `data-auto-close-ms`；404 時顯示 `submit-error` 並說明網址已失效、請 AI agent 重新呼叫 `login`；網路錯誤、其他狀態或其他 content type 時顯示一般的 `submit-error` 訊息；兩者都不改用一般表單送出；`login-ok` 且帶 `data-auto-close-ms` 時呼叫 `window.close()`，頁面仍在時改說明。伺服器端不分辨送出方式；欄位不合格的 400 是完整的 `text/html` 結果頁。`GET`／`HEAD /<nonce>`（沒有結尾 `/`）在 nonce 與 `Host` 檢查通過後回 302、相對的 `Location: <nonce>/` 並保留 query；`POST /<nonce>` 回固定的 404。nonce 不符與路徑不存在的 404 都回 design「固定的 404 本文」（網址已失效、請 agent 重新呼叫 `login`；不含任何識別值）。頁面沒有 inline script、inline style 或 inline 事件處理器，CSP 不改。
    - 條款記錄失敗的 `login-ok`：不帶 `data-auto-close-ms`，顯示 `id="relogin"` 連結，`terms-result` 指向它。`login-failed` 的狀態列依送出之後讀到的登入狀態。明文轉接的警告只在 `auth_base_url` 不是 `https://` 且主機不是 `127.0.0.1` 時顯示。
  - `tools/auth.py`：`login` 的 `message` 與 docstring 依 design「`login` 的回應」（已登入時說明按「補同意條款」重新輸入帳密；頁面可能嘗試自動關閉但不一定能關閉，以 `get_login_status` 為準）；回應的鍵不變。
  - 處理任務 2.5、2.6 的 `[~]`。
  - Purpose: 真人清楚知道登入的每個狀態、密碼如何被處理；登入成功後頁面在瀏覽器允許時自動關閉，否則明確告知可以關閉。
  - Design ref: web — `AuthServer`（本機登入網頁）；tools — MCP 工具（`login` 的回應）
  - _Leverage: 現有 `web/auth_server.py` 的 `_render_page`、`_result_box`、`_form`、`_STYLE` 與 `style.css` 路由；現有 `tools/auth.py`_
  - _Requirements: R1.3、R1.9、R1.10、R3.1、R3.2、R3.7、非功能需求 Security_

- [x] 4. 測試：登入後 CAD 回應的形狀（含 SMC 的 fixture 與假服務修正）
  - File: `tests/test_cad_shapes.py`、`tests/test_misumi_cad_api.py`、`tests/fakes/webassistant.py`、`tests/fixtures/cad_download_cxsl6_10_synthetic.json`、`tests/fixtures/cad_download_kq2l01_34ap_synthetic.json`、`tests/fixtures/cad_download_web2cad_synthetic.json`、`tests/fixtures/cad_download_mgclb12_10_synthetic.json`、`tests/fixtures/cad_download_lhfrw4_d1_synthetic.json`
  - fixture 與 `smc_cad_body` 依 design Testing Strategy 的「`cad/download` 的 SMC 形狀」改寫：`parameterMap` 帶 `firmId` 與 `web2cadUrl`，不帶 `firm` 與 `prj`，頂層沒有 `web2cadUrl`；`fileTypeList` 改為實際的 `fileTypeList[{type, formatList: [{label, versionList: [{label, format}]}]}]` 形狀：格式的組在 `fileTypeList[].formatList[]`，不是 `fileTypeList` 的元素本身（`mgclb12_10` 依 facts §5.6.4 的節錄，含 `SolidWorks®` 的 Native 選項）。身分值一律虛構。已完成的任務 8.4、8.5 的測試經 `smc_cad_body` 與這些 fixture 使用新形狀，斷言不變；新形狀讓它們失敗時回報，不改它們的斷言。
  - `tests/fakes/webassistant.py` 的 download.xml 與 zip 路由另加「前 N 次回 404」的選項（預設 0，既有測試不受影響），供任務 9.5 的 T-188 使用。
  - `tests/test_misumi_cad_api.py`：T-146 對 `format_versions` 的斷言改為新的形狀（組的 `label` → `FormatOption(label, format)` 的 tuple），使用這個任務改寫的 fixture；T-146 的其他斷言不動。
  - 處理任務 5.9 的 `[~]`。
  - Cases: T-175, T-176, T-177
  - Design ref: Testing Strategy

- [x] 5. 測試：CADENAS 的格式代碼與共用的 404 重試（CADENAS、SMC）
  - File: `tests/test_cadenas_codes_and_retry.py`、`tests/test_not_found_retry.py`、`tests/fakes/cadenas.py`、`tests/test_cadenas.py`
  - 依賴：任務 9.4 的 `cad_download_mgclb12_10_synthetic.json` 與 `tests/fakes/webassistant.py` 的 404 選項。
  - `tests/fakes/cadenas.py`：download.xml 與 zip 的路由可指定前幾次回 404；`cadenas_info` 的 `format_versions` 改為新的形狀（組的 `label` → `FormatOption(label, format)` 的 tuple）。
  - `tests/test_cadenas.py`：刪除第 691–803 行附近的 8 個舊測試：`test_the_provider_is_named_cadenas_needs_both_terms_and_records_no_download`、`test_the_log_format_codes_for_solidworks_and_step_are_the_cadenas_codes`、`test_generation_sends_the_cadenas_format_code_for_each_format`、`test_a_native_solidworks_version_from_the_catalog_is_sent_instead_of_the_default`、`test_assess_supports_a_dynamic_3d_entry_with_a_prj_and_is_manual_without_one`、`test_assess_is_manual_without_a_rule_file_for_a_prj_with_fewer_than_three_segments`、`test_generate_is_manual_without_a_rule_file_for_a_prj_with_fewer_than_three_segments`、`test_without_a_js_engine_the_verdict_is_manual_and_cadenas_gets_no_request`（其中以舊形狀 `format_versions={"SOLIDWORKS": ("SOLIDWORKS-NATIVE2015",)}` 建構的是 `test_a_native_solidworks_version_from_the_catalog_is_sent_instead_of_the_default`）；它們的行為由 T-178 取代。檔中其他案例的測試不動；它們若因 `cadenas_info` 的新形狀失敗，回報而不改斷言。
  - T-178、T-179 寫在 `tests/test_cadenas_codes_and_retry.py`；T-188（SMC，經 `tests/fakes/webassistant.py`）與 T-189（`retry_not_found`）寫在 `tests/test_not_found_retry.py`。時間經受控時鐘；CADENAS 的部分使用真的 `RuleEvaluator`。不做 live 呼叫。
  - 處理任務 7.6 的 `[~]`。
  - Cases: T-178, T-179, T-188, T-189
  - Design ref: Testing Strategy

- [x] 6. 測試：登入網頁的狀態、密碼說明與成功後的關閉
  - File: `tests/test_login_page.py`、`tests/test_auth_server.py`
  - 依賴：任務 2.8 的 auth fixture 與 MISUMI 登入替身。
  - 在 `tests/test_auth_server.py` 中只刪除 `test_logged_in_user_records_consent_only_by_resubmitting_the_correct_password`（已登入時預設不再顯示帳密表單，它的行為改屬 T-183）；T-65 的 header 測試補上 `X-Content-Type-Options: nosniff` 與 `Referrer-Policy: no-referrer`；其他案例的測試不動。新案例寫在 `tests/test_login_page.py`。
  - 以 aiohttp 的 client 扮演真人的瀏覽器，讀 HTML 的標記（`data-state`、`login-result` 的 `data-outcome`、`terms-result`、`password-notice`、`plain-http-warning`、`relogin`、`data-auto-close-ms`）；`page.js` 只驗證它的提供方式與 header，不在瀏覽器中執行；它依賴的伺服器契約由 T-186 固定：欄位不合格的回應是狀態 400 的完整 `text/html` 結果頁，nonce 不符的 404 本文帶重新取得網址的說明。
  - 處理任務 2.9 的 `[~]`。
  - T-187 的條款寫入失敗，以另一個行程（或另一個 `ProcessLock`）持有 `terms.lock` 並把測試 `Settings` 的 `state_lock_timeout_seconds` 設得很小來造成；T-184 的「讀不到登入狀態」以同樣方式持有 `session.lock` 造成。
  - T-186 另斷言沒有結尾 `/` 的 `/<nonce>`：`GET`（含 `?relogin=1`）回 302、`Location` 是相對的 `<nonce>/` 並保留 query，依它前往得到登入網頁；`POST /<nonce>` 與錯誤識別是固定的 404；未設定 base URL 而 `Host` 不符時是 403。client 不自動跟隨轉址，以便讀 `Location`。
  - T-184 另斷言：帳號或密碼超過 128 字元的送出回 400、`data-outcome` 是 `rejected_input` 並說明太長，MISUMI 登入替身沒有收到請求。
  - Cases: T-183, T-184, T-185, T-186, T-187
  - Design ref: Testing Strategy

---

## Phase 10: live 驗證中發現的修正

> 這個 phase 是 live 驗證中發現的修正（SMC 的 `NB` 形狀、過期 session 的登入狀態與續期回應、「補同意條款」後分頁無法自動關閉、續期回應實際的 snake_case 鍵與 `auth_check` 的 400、續期回應的 `expires_in` 是 Unix 時間戳），不需要 live，也不需要真人；Phase 11 的 live 驗證在這個 phase 完成之後進行。任務 10.9、10.10 來自任務 11.4 的觀察，在 Phase 11 已開始之後加入：它們在 Phase 11 其餘的 live 任務之前完成。
> 舊任務的 `[~]`：任務 8.4 由 10.1、10.2 處理（已改回 `[x]`）；任務 10.3、10.4 的 `[~]` 由 10.7、10.8 重做，舊任務本身不另外執行，10.7、10.8 都完成時把 10.3、10.4 改回 `[x]`。
> 同一 phase 內的順序：10.1 與 10.3 的 `File:` 不重疊，可以並行；10.5、10.6 依賴 10.3；10.7 接手原本寫在 10.3 的 `auth_refresh`／`auth_check` 回應分類（`api/misumi.py`、`api/parsing.py`），並在 `auth/session.py` 的續期寫回加一行 WARNING；10.3 的 `[~]` 不另外執行，所以 10.7 與 Phase 10 中會執行的任務沒有檔案重疊，依賴：無。測試任務與它涵蓋的實作同一輪派出（10.2 與 10.1；10.4 與 10.3、10.5、10.6；10.8 與 10.7），不讀同時寫的實作；10.4 與 10.8 共用兩個測試檔，10.4 先、10.8 後。10.9 在 10.7 之後（同樣的 `api/parsing.py`、`api/misumi.py`、`auth/session.py`），10.10 在 10.8 之後（同樣的測試檔與 fixture）；10.9 與 10.10 同一輪並行派出。

- [x] 1. SMC 的 `NB` 證據與主檔 stem 用同一個正規化
  - File: `src/misumi_mcp/cad/providers/web2cad.py`
  - `smc_part_name(value)`：模組層級函式，是 SMC 型號字串唯一的正規化規則：去掉結尾一組括號字尾（括號內不含 `(`、`)`），只去一組，結果為空時回原值（例子依 design）。
  - `generate` 的證據改為每個 `nb` 非 `None` 的 PART 一筆 `PartEvidence("download.xml NB", smc_part_name(nb))`；`file_evidence` 改呼叫同一個函式，刪除自己的去字尾程式。`CadenasProvider` 不變。
  - 處理任務 8.4 的 `[~]`（與任務 10.2 一起）。
  - Purpose: SMC 的 download.xml 帶括號字尾的 `NB`（facts §5.6.7）時，正確的型號被接受，不同的型號仍是 `PartMismatch`。
  - Design ref: cad — `Web2CadProvider` 與 `WEBASSISTANT_FIRMS`（`generate(job)` 的流程第 4 步、`smc_part_name`、`file_evidence`）
  - _Leverage: 現有 `file_evidence` 的 `_PAREN_SUFFIX`_
  - _Requirements: R10.1、R10.2_

- [x] 2. 測試：SMC 的 `NB` 證據
  - File: `tests/test_web2cad.py`、`tests/fixtures/webassistant_download_cxsl6_10_solidworks_synthetic.xml`
  - `webassistant_download_cxsl6_10_solidworks_synthetic.xml` 的 `NB` 改為 `CXSL6-10(0_0_0)`（design Testing Strategy 的「SMC（webassistant）fixture」）；使用它的其他測試（任務 8.5 的 T-17、T-38、T-46 等）斷言不變，因新的 `NB` 失敗時回報，不改它們。
  - `tests/test_web2cad.py` 中 T-158 的測試依更新後的案例調整並補上：`NB` 帶括號字尾而去掉後等於型號時被接受；`NB` 是另一個型號加字尾時是 `PartMismatch`。檔中其他案例的測試不動。
  - 處理任務 8.4 的 `[~]`。
  - Cases: T-158
  - Design ref: Testing Strategy

- [x] 3. 登入狀態（`LoginState`、`status`、`has_stored_session`）
  - （變更：原本在這個任務的 `auth_refresh` 分類已移到任務 10.7，並依實際的續期回應與 `auth_check` 的 400 改寫；重做由任務 10.7 執行。這個任務其餘的部分不變。）
  - File: `src/misumi_mcp/auth/session.py`、`src/misumi_mcp/auth/__init__.py`
  - `auth/session.py`：`LoginState` 與新的 `LoginStatus`（`state` 欄位，`logged_in` 改為 property）；`status()` 依 design「登入狀態（`status`）」：剩餘 300 秒以上只讀本機；否則經 `_renew(..., force=False)`（同一個單一飛行 task）；`_renew` raise 時以重讀的 `snapshot` 判定 `LOGGED_IN`／`LOGGED_OUT`／`EXPIRED_UNCONFIRMED`；不等 restore；`StateBusy`、`OSError` 照舊往外傳。另加 `has_stored_session()`（只讀 `snapshot`，不連線、不續期、不等 restore）。
  - `auth/__init__.py` re-export `LoginState`。
  - `auth_refresh` 與 `auth_check` 的回應分類（`api/misumi.py`、`api/parsing.py`）屬於任務 10.7。
  - Purpose: 已經過期的 session 不再被判定為已登入；續期沒有完成時如實回報「登入已過期，暫時無法確認」。
  - Design ref: auth — `TokenStore`、`AuthSession`、`LoginPage`（登入狀態（`status`）、`has_stored_session`）；Data Models（`LoginState`、`LoginStatus`）
  - _Leverage: 現有 `AuthSession._renew`_
  - _Requirements: R1.4_

- [x] 4. 測試：過期 session 的登入狀態與過期時的查價
  - （變更：T-193、T-195 改寫為續期回應的實際形狀，已從這個任務的 Cases 移到任務 10.8（T-195 之後再依 `expires_in` 是時間戳的觀察移到任務 10.10，現由 10.10 擁有）；`tests/test_login_status.py` 中它們的測試、續期 200 本文的 fixture 與替身的對應選項由 10.8 重做；重做由任務 10.8 執行。T-194 新增的「無法辨識的 200 續期回應」與「未經確認寫回時的 WARNING」也由 10.8 寫在 `tests/test_login_status.py` 的 T-194 測試中（在這個任務已寫好的部分上修改），T-194 仍由這個任務擁有。其餘案例不變。）
  - 與任務 10.3、10.5、10.6 在同一輪並行派出（不讀它們正在寫的實作）。這個任務已完成的測試先存在；`[~]` 的部分不另外派出，由任務 10.8 在同樣的兩個檔（`tests/test_login_status.py`、`tests/fakes/misumi_auth.py`）上接著修改。
  - File: `tests/test_login_status.py`、`tests/fakes/misumi_auth.py`
  - `tests/fakes/misumi_auth.py`（既有的 MISUMI 登入替身，任務 2.8 起的測試共用）另加兩個選項（預設關閉，既有測試不受影響）：refresh 路由連線失敗或逾時；refresh 成功之後的 `auth/check` 連線失敗（T-194 的「`auth_refresh` 成功而 `auth_check` 連線失敗」）。續期 200 本文的形狀與 `auth/check` 的 400 由任務 10.8 處理。
  - T-196 以既有的 `tests/fakes/price.py`（價格假服務，任務 4.4 的價格測試共用）記錄的請求，判斷價格主機有沒有收到不帶 session 的請求（這個任務不改 `tests/fakes/price.py`）。
  - 過期以受控時鐘推進到保存的 `expires_at` 之後表示；session 以既有的 `seed_session` 寫入。登入網頁以 aiohttp 的 client 讀 `data-state` 與表單標記，比照任務 9.6。
  - 既有測試若因 `LoginStatus` 改為 `state` 欄位或 `status()` 會續期而失敗，回報而不改它們的斷言。
  - T-197 的埠占用比照 T-129，以另一個 socket 先占住 `MISUMI_MCP_AUTH_BIND_PORT` 指定的埠。
  - Cases: T-190, T-191, T-192, T-194, T-196, T-197
  - Design ref: Testing Strategy

- [x] 5. 登入狀態工具的欄位與 `get_price` 的分流
  - File: `src/misumi_mcp/tools/auth.py`、`src/misumi_mcp/tools/price.py`
  - 依賴：任務 10.3。
  - `tools/auth.py`：`get_login_status` 在 `EXPIRED_UNCONFIRMED` 時加 `reason` 與 `message`（與登入網頁無法啟動的說明接在同一個 `message`）、提供 `login_url`；docstring 說明到期或即將到期時會先續期；`login` 的 `logged_in` 取自 `status.logged_in`。
  - `tools/price.py`：`get_price` 的分流改為 `auth.has_stored_session()`（不再用 `status().logged_in`）；有保存的 session 時一律經 `with_session`，續期被拒是請重新 `login` 的錯誤、續期沒有完成是可稍後再試的錯誤，不改用匿名查價。
  - Purpose: agent 看到的登入狀態反映登入是否仍有效；有保存登入的查價不因過期而悄悄改成匿名。
  - Design ref: tools — MCP 工具（`get_login_status` 的狀態、`get_login_status` 的 `login_url`、`get_price` 的請求順序第 3 步）
  - _Leverage: 現有 `get_login_status`、`get_price`_
  - _Requirements: R1.4、R8.6、R2.3_

- [x] 6. 登入網頁的過期狀態與「補同意條款」不增加歷史紀錄
  - File: `src/misumi_mcp/web/auth_server.py`、`src/misumi_mcp/web/assets.py`
  - 依賴：任務 10.3。
  - `web/auth_server.py`：`EXPIRED_UNCONFIRMED` 時 `GET` 的 `data-state="expired-unconfirmed"`、狀態列與說明、帳密表單；`login-failed` 的狀態列也依它。
  - `web/assets.py` 的 `page.js`：依 design「頁面腳本」的「『補同意條款』不增加歷史紀錄」，以事件委派攔下 `#relogin` 的一般點擊，改以 `location.replace(<解析後的 href>)` 前往；帶修飾鍵或中鍵的點擊不攔。沒有腳本時的連結不變。
  - Purpose: 登入網頁如實顯示過期而無法確認的登入；按「補同意條款」再登入的分頁也能自動關閉（自動化測試無法涵蓋，由任務 11.1 的真人操作確認）。
  - Design ref: web — `AuthServer`（本機登入網頁：頁面、頁面腳本）
  - _Leverage: `AuthServer._read_status`；`web/assets.py` 中 `page.js` 既有的 `submit` 事件委派_
  - _Requirements: R1.9、R1.10_

- [x] 7. 續期回應的實際鍵名（snake_case）、無法辨識的本文與 `auth_check` 的 400
  - File: `src/misumi_mcp/api/parsing.py`、`src/misumi_mcp/api/misumi.py`、`src/misumi_mcp/auth/session.py`
  - 修改 `api/misumi.py` 的 `auth_refresh`（任務 10.3 原本改過的分類）與 `auth_check`（Phase 2 的任務），以及 `api/parsing.py` 的 `parse_refresh_grant`（Phase 2 的任務）。
  - 依賴：無。任務 10.3 的 `[~]` 不另外執行，重做就是這個任務；10.3 已完成的 `auth/session.py` 只改下面一處 WARNING，`auth/__init__.py` 不在這個任務的檔案中。
  - `api/parsing.py` 的 `parse_refresh_grant`：依 design「auth 方法的回應分類」的「200 的本文」逐欄讀取，session 取 `access_token_key`（否則 `accessTokenKey`）、refresh hash 取 `refresh_token_hash`（否則 `refreshTokenHash`）、效期取 `expires_in`（否則 `expiresIn`；整數或只含數字的字串，布林值不算，1 到 86400 秒之間）；效期沒有、不能用或超過 86400 秒時取 3600 秒並記 WARNING（只列頂層鍵名稱）；成功回傳的 `LoginGrant.expires_in` 一定是整數。
  - `api/misumi.py` 的 `auth_refresh`：刪除「200 而沒有 `accessTokenKey` 是 `AuthRejected`」；兩種 session 欄都沒有、或有 session 欄而兩種 refresh hash 欄都沒有時，記 WARNING（只列頂層鍵名稱，排序，不含值）並 raise `UpstreamError`。400 `invalid_token` 仍是 `AuthRejected`；docstring 依新規則。`AuthSession` 不需要改：`UpstreamError` 已依「續期失敗的處理」保留 `session.json`。
  - `api/misumi.py` 的 `auth_check`：HTTP 400（不論有沒有 `errorList`、本文是不是 JSON）與 401 raise `AuthRejected`，在 `api_json` 之前判斷；其他分類不變。`AuthSession` 已在續期後的 `auth_check` 被拒時刪除 `session.json`，不需要改。
  - `auth/session.py`：依 design「續期失敗的處理」，`auth_refresh` 成功而 `auth_check` 以拒絕以外的原因失敗（網路錯誤、逾時、被取消）時，把輪替後的值寫回之後記固定文字的 WARNING `Session renewed but not confirmed; the rotated session was saved unconfirmed`（不含 token、hash、使用者代碼或例外訊息的值），再把原例外拋出；這個分支的其他行為不變。
  - 處理任務 10.3 的 `[~]`（與任務 10.8 一起）。
  - Purpose: MISUMI 實際的續期回應被接受；回應格式改變時不清除有效的登入；續期後的 token 被 `auth_check` 拒絕時清除登入，不保存無法使用的 token；未經確認寫回的續期在 log 中可以分辨。
  - Design ref: api — `MisumiApi` 與 CAD 服務 client（auth 方法的回應分類：`auth_check`、`auth_refresh`）；auth — `TokenStore`、`AuthSession`、`LoginPage`（續期失敗的處理）
  - _Leverage: 現有 `parse_refresh_grant` 的 `_grant`_
  - _Requirements: R2.1、R2.3_

- [x] 8. 測試：續期回應的實際形狀
  - File: `tests/test_login_status.py`、`tests/fakes/misumi_auth.py`、`tests/fixtures/auth_refresh_ok.json`、`tests/fixtures/auth_refresh_ok_camel_synthetic.json`、`tests/fixtures/auth_refresh_unknown_shape_synthetic.json`、`tests/fixtures/auth_refresh_no_expiry_synthetic.json`、`tests/fixtures/auth_refresh_no_access_token_synthetic.json`（刪除）、`tests/test_auth_session.py`、`tests/test_misumi_auth_api.py`、`tests/test_cad_service.py`、`tests/test_logging.py`、`tests/test_tools_price.py`
  - 與任務 10.7 在同一輪並行派出（不讀它正在寫的實作）。與任務 10.4 共用 `tests/test_login_status.py`、`tests/fakes/misumi_auth.py`：這個任務在 10.4 已寫好的部分上修改，兩者不並行。
  - Fixture：`auth_refresh_ok.json` 改為實際的 snake_case 形狀（facts §5.6.1 的五個鍵，值都是虛構的，`access_token` 與 `access_token_key` 的值不同，`refresh_token` 與 `refresh_token_hash` 的值不同）；新增 `auth_refresh_ok_camel_synthetic.json`（原本 camelCase 的三個鍵）、`auth_refresh_unknown_shape_synthetic.json`（JSON 物件，兩種寫法的 session 欄都沒有，鍵與值都是虛構的）與 `auth_refresh_no_expiry_synthetic.json`（snake_case 的 session 與 refresh hash 欄都有，沒有任何效期欄，值是虛構的；T-195 的「沒有效期時以 3600 秒接受」；效期超過 86400 秒的變化以測試內改寫這個 fixture 的 `expires_in` 表示），刪除 `auth_refresh_no_access_token_synthetic.json`。
  - `tests/fakes/misumi_auth.py`：被接受的續期預設回 `auth_refresh_ok.json`（snake_case）；原本「200 而沒有 `accessTokenKey`」的選項改為回 `auth_refresh_unknown_shape_synthetic.json`，另加回 camelCase 形狀的選項，以及 refresh 成功之後 `auth/check` 對續期後的 token 回 400（沒有 `errorList`）的選項（T-199）；替身登記被接受的 token 與 hash 時讀 `access_token_key` 與 `refresh_token_hash`。
  - `tests/test_auth_session.py`、`tests/test_misumi_auth_api.py`、`tests/test_cad_service.py`、`tests/test_logging.py`、`tests/test_tools_price.py`、`tests/test_login_status.py` 中以 `REFRESH_OK["accessTokenKey"]` 等讀 fixture 值的地方改讀 snake_case 的鍵；只改讀取的鍵，斷言的行為不變，因新形狀失敗時回報，不改斷言。
  - `tests/test_login_status.py` 中 T-193、T-195 的舊測試依改寫後的案例重做（T-195 現由任務 10.10 擁有，見下面的變更）；T-194 新增的「無法辨識的 200 續期回應」與「`auth_check` 連線失敗而未經確認寫回時記 `Session renewed but not confirmed; the rotated session was saved unconfirmed`、log 中沒有輪替後的 token 或 hash 的值」寫進 T-194 的測試（T-194 仍由任務 10.4 擁有，這部分屬於 10.4 的 `[~]` 重做）；檔中其他案例的測試不動。
  - 處理任務 10.4 的 `[~]`。
  - T-198 寫在 `tests/test_misumi_auth_api.py`，以固定回應表示 400（沒有 `errorList`、帶 `errorList`、不是 JSON）、500 與連線失敗。
  - T-193、T-199 寫在 `tests/test_login_status.py`（T-195 也寫在同一檔，現由任務 10.10 擁有）。
  - （變更：T-195 依 `expires_in` 是 Unix 時間戳的觀察改寫，已從這個任務的 Cases 移到任務 10.10，它的測試由 10.10 修改；這個任務已完成的部分不重做。）
  - Cases: T-193, T-198, T-199
  - Design ref: Testing Strategy

- [x] 9. `MisumiApi.auth_refresh` 與 `AuthSession` 續期：`expires_in` 的時間戳換算
  - File: `src/misumi_mcp/api/parsing.py`、`src/misumi_mcp/api/misumi.py`、`src/misumi_mcp/auth/session.py`
  - 依賴：任務 10.7（同樣的三個檔）。
  - `api/parsing.py` 的 `parse_refresh_grant(resp, body, now)`：依 design「auth 方法的回應分類」的「效期的換算」，效期欄（`expires_in`，否則 `expiresIn`；整數或只含數字的字串，布林值不算）的值大於或等於 1,000,000,000 時是 Unix 時間戳（秒），效期 = 值 − 基準時刻的 Unix 秒數，差值捨去小數，基準時刻是 `resp.headers` 的 `Date`（HTTP 日期，以 UTC 解讀），沒有或無法解析時是 `now`；否則是秒數。換算後不在 600 到 86400 秒之間、或沒有可用的效期欄時，取 3600 秒並記現有的 WARNING（只列頂層鍵名稱，不含值）。成功回傳的 `LoginGrant.expires_in` 一定是剩餘秒數的整數。函式不讀時鐘；docstring 依新規則。
  - `api/misumi.py` 的 `auth_refresh(refresh_token_hash, *, now: datetime)`：把 `now` 傳給 `parse_refresh_grant`；其餘分類不變。`MisumiApi` 的建構參數不變（不持有 `Clock`）。
  - `auth/session.py` 的續期（`_refresh_locked`）：在呼叫 `auth_refresh` 之前從 `Clock` 讀一次 `now`，以 `now=now` 傳入，`expires_at` 以同一個 `now` 加上 `LoginGrant.expires_in` 計算（design「續期」第 4 步）；其他行為不變。
  - live 確認：這個任務完成後重做任務 11.4 的強制續期，就是它的 live 驗證；成功的條件是三次續期都沒有效期改用預設值的 WARNING。
  - Purpose: `MisumiApi.auth_refresh`（`parse_refresh_grant`）與 `AuthSession` 續期：MISUMI 實際的續期回應給的到期時刻以 MISUMI 的時間換算後被採用，不再每次續期都改用預設的 1 小時並記 WARNING；早期的秒數寫法仍被接受。
  - Design ref: api — `MisumiApi` 與 CAD 服務 client（auth 方法的回應分類：`auth_refresh` 的「效期的換算」）；auth — `TokenStore`、`AuthSession`、`LoginPage`（續期第 4 步）；Data Models（`LoginGrant`）
  - _Leverage: 現有 `parse_refresh_grant` 的效期讀取（`_seconds`）_
  - _Requirements: R2.1_

- [x] 10. 測試：`MisumiApi.auth_refresh` 與 `AuthSession` 續期：`expires_in` 的時間戳換算
  - File: `tests/test_login_status.py`、`tests/test_misumi_auth_api.py`、`tests/test_cad_service.py`、`tests/fakes/misumi_auth.py`、`tests/fakes/upstream.py`、`tests/conftest.py`、`tests/fixtures/auth_refresh_ok.json`
  - 與任務 10.9 在同一輪並行派出（不讀它正在寫的實作）。
  - 測試的時間固定在 `FakeClock`：起點是 2026-01-01T00:00:00Z（Unix 1767225600），只在測試推進時前進；時間戳的期望值一律由測試當下的時鐘算出，不寫死。續期後到期時間的期望值依 design 的同一個定義計算（`now` 加上「時間戳 − `Date`（沒有時是 `now`）」捨去小數後的秒數），或讓續期的測試只在整數秒的時刻續期，不假設 `expires_at` 恰好等於時間戳。
  - Fixture：`auth_refresh_ok.json` 的 `expires_in` 改為虛構的 Unix 時間戳整數 `1767229200`（`FakeClock` 起點加 3600 秒），與實際回應同形；其他鍵與值不變。`FakeUpstream` 是真的 aiohttp 伺服器，aiohttp 會替沒有 `Date` 的回應補上真實時間的 `Date`；直接以 `read_fixture` 回這個檔的路由（`tests/test_cad_service.py` 的兩個續期路由）因此會拿到與受控時鐘無關的 `Date`，所以改用下面替身的輔助函式產生續期回應，走與其他測試相同的換算路徑；只改產生回應的方式，斷言不變。`auth_refresh_ok_camel_synthetic.json` 的 `expiresIn` 維持秒數 `3600`（早期讀碼的寫法，仍被接受），不改。
  - `tests/fakes/upstream.py`：`FakeUpstream` 加一個小的公開方法，回傳它的時鐘當下的 UTC `datetime`（沒有時鐘時回真實時間）；替身產生 `Date` 與時間戳都用它。
  - `tests/fakes/misumi_auth.py`：替身使用它所掛載的 `FakeUpstream` 的時鐘（經上面的方法）（`FakeUpstream` 沒有時鐘時用真的時間，例如跨行程案例的 wall 版本；`tests/test_login_status.py` 中直接建立替身的地方也一樣），每個被接受的續期回應（預設的 fixture、`refresh_fixture`、`refresh_body`，以及提供給測試 `route_fn` 使用的輔助函式）都明確設定以這個時鐘當下時間產生的 `Date` 標頭（不依賴 aiohttp 自動補上的真實時間）；回 `auth_refresh_ok.json` 時把 `expires_in` 換成同一時刻加 3600 秒的 Unix 時間戳整數，與 MISUMI 相同；`refresh_body` 指定的本文中：由 `REFRESH_OK` 衍生、只為了換 token 或 hash 的本文，`expires_in` 也取送出當下的時鐘加 3600 秒（由替身的輔助函式產生，或測試在送出前覆寫）；只有刻意指定效期的本文（`_renewal_body(...)` 與效期不能用的案例）照原樣送出。另提供一個輔助函式，以給定的時鐘產生同樣的續期回應（`Date` 與 `expires_in`），給測試自己的 `route_fn` 使用。`tests/conftest.py` 只在需要讓替身取得這個時鐘時修改。這樣先把時鐘推進接近到期再續期的測試，續期後的效期仍是 1 小時，不會落在 300 秒的續期範圍內而再續期。
  - `tests/test_login_status.py`、`tests/test_misumi_auth_api.py` 中直接呼叫 `auth_refresh` 的地方加上 `now=`（測試的時鐘當下時間）；以 `REFRESH_OK["expires_in"]` 當秒數計算續期後到期時間的地方（例如 `_renewed_expiry`）改為續期當下的時鐘加 3600 秒；只改這些讀取與期望值的算法，斷言的行為不變，因新規則失敗時回報，不改斷言。T-193 的測試（任務 10.8 擁有）只依此調整期望的到期時間；其中第二次續期以 `refresh_body` 送出由 `REFRESH_OK` 衍生的本文（`tests/test_login_status.py` 約第 398–405 行），改為依上面的規則以送出當下的時鐘產生 `expires_in`。
  - T-195 的測試依改寫後的案例補上：沒有 `Date` 標頭時，`now` 加 3600 秒的時間戳（整數與只含數字的字串）回傳效期 3600 秒、不記 WARNING，已經過去、離 `now` 不到 600 秒與超過 `now` 加 86400 秒的時間戳取 3600 秒並記只含頂層鍵名稱的 WARNING（不含任何值）；有 `Date` 標頭而傳入的 `now` 與它相差（本機時鐘偏差）時，效期以 `Date` 換算；`Date` 無法解析時以 `now` 換算。秒數案例：`600` 與 `86400` 照原值接受、`"1800"` 以秒解讀，`599`、`1`、`0`、負數、`90000`、布林值、非數字字串、沒有效期欄取 3600 秒並記 WARNING。經 `FakeUpstream` 的回應一定帶 `Date`，所以「沒有 `Date`」的案例不經 HTTP：以 `MisumiApi(http, hosts)` 的 `http` 參數傳入只實作 `request` 的替身（寫在 `tests/test_login_status.py`），回傳測試自己建構、`headers` 中沒有 `Date` 的 `HttpResponse`；「`Date` 無法解析」與時鐘偏差的案例經 MISUMI 登入替身，以明確設定的 `Date` 表示。
  - T-195 中與效期無關的行為（snake_case 與 camelCase 形狀的接受、session 欄沒有或是空值、refresh hash 欄沒有、400 `invalid_token`）由任務 10.8 寫在 `tests/test_login_status.py` 的既有測試涵蓋；這些測試保留，在這個任務之後仍要通過；它們的案例標記若已不是 T-195，由這個任務改回 `@pytest.mark.case("T-195")`。
  - T-195 寫在 `tests/test_login_status.py`。
  - Purpose: 以測試固定 `MisumiApi.auth_refresh` 與 `AuthSession` 續期的效期換算（時間戳、`Date` 標頭、600–86400 秒的範圍），以及經 MISUMI 登入替身的續期在新規則下照常運作。
  - Cases: T-195
  - Design ref: Testing Strategy

---

## Phase 11: live 驗證

> 這個 phase 需要真人：一位真人要透過 `login` 回傳的網址，在登入網頁輸入 MISUMI 帳密登入一次，並勾選三份條款。agent 不能代替真人完成這一步，也不能用其他方式取得 session。
> live 案例（T-82–T-86，`e2e`）是「測試任務與它涵蓋的實作在同一個 phase」的例外：它們只能在真人登入之後對真的網站執行，而那要等所有實作的 phase 完成，所以由這個 phase 的任務 11.7 擁有；全部標 `@pytest.mark.live`，一般的測試執行不包含它們。
> 任務 11.8 是同一條規則的第二個例外，理由相同：它依任務 11.3 以真實登入重錄的 fixture 調整既有測試，那些 fixture 要等真人登入之後才有。它調整的是既有案例的測試：任務 4.3、4.4 的價格案例，任務 5.9 的 `cad/download` 案例，任務 6.4、6.5 的 RapidDesign 案例，以及 11.2 改變 `logs_download` 時任務 7.6、8.4 的相關案例；只改資料值，不擁有這些案例，它們仍由原本的測試任務擁有，所以 11.8 的 Cases 是「無新案例」。
> Phase 10 的修正都在這個 phase 之前完成；任務 10.9、10.10（任務 11.4 觀察到的 `expires_in` 時間戳）在任務 11.4 之後加入，要在這個 phase 其餘尚未完成的任務之前完成，之後的 live 任務才以修正後的續期執行。所以這裡的「依賴」只列同一 phase 內的順序（同一個檔案、同一個資料目錄、需要先有的結果）。兩個測試任務的順序：11.7（live 端到端）使用任務 11.1 建立的 live 資料目錄，在 11.1 之後執行；11.8（改用重錄的 fixture）在 11.2（`logs_download` 的結果）與 11.3（重錄的 fixture）之後執行。

- [ ] 1. 真人登入並同意條款（真人操作）
  - File: `README.md`（登入一節的瀏覽器行為紀錄；另產生 live 用的資料目錄，不是 repo 中的檔案）、`docs/misumi-site-facts.md`（只在做了下面的選做觀察時）
  - 以 `MISUMI_MCP_DATA_DIR` 指向一個專供 live 測試的資料目錄，啟動 `misumi-mcp`，呼叫 `login` 取得網址。
  - 真人在瀏覽器開啟網址，輸入 MISUMI 帳密並勾選 MISUMI、CADENAS、SMC 三份條款送出；以 `get_login_status` 確認已登入、三份條款都已同意。
  - 同時以瀏覽器確認 `page.js` 的行為（自動化測試不執行）：送出後按鈕停用並顯示「登入中…」，網址列與歷史紀錄沒有新增項目（以 fetch 送出）；成功頁顯示「已登入，可以關閉此頁」。在 Windows 上從終端機的連結開啟網址（預設瀏覽器 Edge 的新分頁），登入成功後約 2.5 秒分頁自動關閉；把網址貼進一個已有其他瀏覽紀錄的分頁時，分頁不關閉，說明改為請直接關閉；再次開啟網址時預設不顯示帳密表單，「補同意條款」才顯示；從終端機的連結開啟網址、按「補同意條款」、再登入成功後，分頁同樣約 2.5 秒後自動關閉（「補同意條款」以 `location.replace` 前往，不增加歷史紀錄）。結果記在 README 的登入一節（只記行為，不記任何帳號資訊）。
  - 選做（同一次真人登入的瀏覽器中，以開發者工具的 Network 觀察）：MISUMI 網站查價回應中 `customer` 區塊的位置（頂層或 `detailList` 的每一筆，facts §10 第 25 項）；網站下載 CAD 時 `cadLog/add` 的完整 request body（facts §10 第 26 項）。在瀏覽器中實際下載一次 CAD 會在使用者的 MISUMI 帳號寫下一筆下載歷史，所以要先取得真人同意才做。觀察結果去識別化後寫回 facts；與 design 不同時回報為修正項目（以 `/update-spec` 處理）。沒有做時，這兩項維持 facts §10 的未確認項目。
  - 之後的 live 任務都使用這個資料目錄；session 過期或被拒時，重做這一步。
  - Purpose: `AuthServer`（本機登入網頁）與 `TermsStore`：live 測試需要的登入與條款同意，並在真的瀏覽器中確認登入網頁的行為。
  - Design ref: web — `AuthServer`（本機登入網頁）；Testing Strategy（Test Approach 的 live 案例）
  - _Leverage: 無_
  - _Requirements: R1.2、R1.9、R1.10、R3.1、R3.2_

- [ ] 2. 確認需要登入才能觀察的事實與常數
  - File: `docs/misumi-site-facts.md`、`src/misumi_mcp/auth/terms.py`、`src/misumi_mcp/api/endpoints.py`、`src/misumi_mcp/cad/providers/cadenas.py`、`src/misumi_mcp/cad/providers/web2cad.py`
  - 依賴：任務 11.1。
  - 以 live 資料目錄確認：網站在 CADENAS 與 SMC 下載後是否寫下載歷史（決定兩者的 `logs_download`）。結果寫回 facts；觀察使 CADENAS 或 SMC 的 `logs_download` 需要改變時，先以 `/update-spec` 更新 design 與相關案例，再改 provider 的設定值，受影響的既有測試由任務 11.8 調整。
  - 同時確認 facts §10 第 14、15、17–20 項（登入、條款與型錄請求的未驗證事實；第 16 項續期回應效期 `expires_in` 的單位由任務 11.4 確認）：MISUMI CAD 資料使用規範的單獨網址、SMC EULA 的網址、`auth/check` 對失效 session 的回應形狀、`auth/logout` 的回應形狀；`partNumber/search` 的型號列是否帶 `brandCode`；型錄請求的固定參數是否正確。網址不同時更新 `TERMS_CATALOG`；回應形狀或單位與 design 的分類不同時，回報為修正項目（以 `/update-spec` 或修正任務處理），不在這個任務改 api 的程式。
  - Purpose: `TermsStore`（`TERMS_CATALOG` 的網址）、`api.endpoints` 的端點常數、`CadenasProvider` 與 `Web2CadProvider`（`logs_download`）：以真實登入驗證設計中延後確認的事實、條款網址與端點常數。
  - Design ref: cad — `CadenasProvider`（格式代碼、條款）；cad — `Web2CadProvider`（條款與紀錄）；api — `MisumiApi` 與 CAD 服務 client（auth 方法的回應分類）；auth — `TermsStore`（官方原文網址）
  - _Leverage: 無_
  - _Requirements: R9.8_

- [ ] 3. 重錄登入後的 fixture
  - File: `tests/fixtures/price_check_sfj6_100_customer_synthetic.json`、`tests/fixtures/price_check_sfj6_100_customer_line_synthetic.json`、`tests/fixtures/price_check_sfj6_100_customer_salesprice_discount_synthetic.json`、`tests/fixtures/cad_download_cxsl6_10_synthetic.json`、`tests/fixtures/cad_download_kq2l01_34ap_synthetic.json`、`tests/fixtures/cad_download_web2cad_synthetic.json`、`tests/fixtures/cad_download_mgclb12_10_synthetic.json`、`tests/fixtures/cad_download_lhfrw4_d1_synthetic.json`、`tests/fixtures/cad_download_fixed3d_only_synthetic.json`、`tests/fixtures/cad_download_no_cad_synthetic.json`、`tests/fixtures/rapiddesign_download_cache_hit_synthetic.json`、`tests/fixtures/rapiddesign_download_cache_miss_synthetic.json`、`tests/fixtures/rapiddesign_inquiry_done_synthetic.json`、`tests/fixtures/rapiddesign_inquiry_failed_synthetic.json`、`tests/fixtures/rapiddesign_inquiry_processing_synthetic.json`、`tests/fixtures/rapiddesign_no_user_id_synthetic.json`
  - 依賴：任務 11.1。
  - 以 live 資料目錄錄下客戶價、`cad/download`、RapidDesign 的實際回應，去識別化（使用者代碼、客戶代碼、token、公司與人名）後取代上列依 facts 節錄建立的 fixture；錄不到的變化（例如失敗的 inquiry、沒有 `userId`）以錄下的回應為底改寫，仍保留 `_synthetic` 的名稱。`cadLog/add` 的回應由 `tests/fakes/rapiddesign.py` 直接產生，沒有 fixture 檔，不在這裡重錄。
  - 不寫 `auth_refresh_*.json`（任務 10.8、10.10 擁有）與 `webassistant_download_*_synthetic.xml`（任務 8.4、10.2 擁有）：它們在 Phase 10 已經依實際形狀改好，這個任務不覆蓋。
  - 這個任務不改測試檔，使用這些 fixture 的測試由任務 11.8 調整。
  - Purpose: `MisumiApi.check_price`、`MisumiApi.cad_download_info` 與 `RapidDesignClient` 的登入後 fixture：依登入後的實際回應測試。
  - Design ref: Testing Strategy（fixture）
  - _Leverage: 無_
  - _Requirements: R8.2、R9.8_

- [x] 4. 以真實登入確認續期回應的欄位
  - File: `docs/misumi-site-facts.md`（§10 第 16、28 項、§5.6.1；scratch 腳本不放進 repo）
  - 依賴：任務 11.1；任務 11.2（兩者都寫 `docs/misumi-site-facts.md`）。
  - 以一支 scratch 腳本（不放進 repo）對 live 資料目錄走真實的續期路徑：讓續期依 design「登入狀態（`status`）」第 3 步發生：先以 scratch 編輯把 live 資料目錄中 `session.json` 的 `expires_at` 改成現在加 60 秒（只改這個欄位，不讀出也不印出其他欄位的值），使 session 落在 300 秒的續期範圍內，再呼叫一次 `get_login_status`（或以與 `main` 相同方式建立的 `AuthSession.status()`），由它經同一個單一飛行的續期 task 續期。同樣的步驟做兩次：第二次用的是第一次續期寫回的 refresh hash。
    - 一次續期算「成功」要同時符合：`status()` 是 `LOGGED_IN`、到期時間比改過的值延後，而且那一次的 log 沒有 `Session renewed but not confirmed; the rotated session was saved unconfirmed`（design「續期失敗的處理」定義的未經確認寫回），也沒有效期改用預設值的 WARNING。`auth_check` 連線失敗時輪替後的值也會在未經確認下寫回並延後到期時間，只看狀態會把它誤算成確認，所以 WARNING 也要檢查。第一次續期成功表示 `auth_check` 接受了 `access_token_key` 的值；第二次成功表示 `refresh_token_hash` 是下一次要送的 hash。
    - 腳本與 log 都不印任何 token、hash 或使用者代碼的值，只比較長度（例如新的 session 值與 §5.6.2 記錄的 448 字元是否相同）與是否被接受。結果與日期寫進 facts §10 第 28 項與 §5.6.1。
    - 每次成功的續期後，把續期後的 `expires_at` 減去當下時間（四捨五入到分鐘）寫進 facts §10 第 16 項，作為時間戳換算後效期的樣本；與約 60 分鐘差很多（例如少於 50 或多於 70 分鐘）時回報為修正項目（以 `/update-spec` 處理），不在這個任務改程式。
    - `status()` 不把續期的例外往外傳，所以以結果判斷：任一次續期後狀態不是 `LOGGED_IN`，或到期時間仍是改過的值（沒有延後），就是那一次續期失敗。這時記下是哪一次與結果（狀態、到期時間是否延後）；misumi-mcp 的 log 中若有說明原因的訊息，可另記其例外型別與狀態碼作為參考（沒有時記「無」，不記任何值），回報為修正項目（以 `/update-spec` 處理，例如改用另一個欄位），不在這個任務改 api 的程式。繼續之前清理 live 資料目錄：刪除 `session.json`（或請真人重新登入一次取代它），不留下可能無法使用的 token，然後重做任務 11.1。
    - 只有 session 確實被清除時（`get_login_status` 回尚未登入、資料目錄沒有 `session.json`），才重做任務 11.1，再進行需要登入的任務。
  - 同時記錄續期回應是否帶 `Date` 標頭（只記有或沒有，不記值），寫進 facts §5.6.1。
  - 觀察結果（2026-11-13 約 14:36 UTC，三次強制續期）：三次續期都被接受，`access_token_key` 是 session 值（續期後的 `auth_check` 接受）、`refresh_token_hash` 是下一次的 hash（以它再續期成功）；但每次都記了效期改用預設值的 WARNING，因為 `expires_in` 是到期時刻的 Unix 時間戳（秒）而不是秒數。結果已寫進 facts §5.6.1、§10 第 16、28 項；時間戳的解讀由任務 10.9、10.10 修正。任務 10.9 完成後重做這個任務的強制續期，作為 10.9 的 live 驗證：三次續期都沒有效期改用預設值的 WARNING 才算成功。
  - Purpose: `MisumiApi.auth_refresh` 與 `AuthSession` 續期的 live 確認：續期回應中 session 值、refresh hash 與效期的欄位。
  - Design ref: api — `MisumiApi` 與 CAD 服務 client（auth 方法的回應分類：`auth_refresh`）；auth — `TokenStore`、`AuthSession`、`LoginPage`（續期失敗的處理）
  - _Leverage: 無_
  - _Requirements: R2.1、R2.3_

- [ ] 5. SINUS 驗證
  - File: `docs/misumi-site-facts.md`
  - 依賴：任務 11.1；任務 11.2、11.4（都寫 `docs/misumi-site-facts.md`）。
  - 以 live 資料目錄驗證 SINUS（`cadSiteType` 4）型號能否只用一般 HTTP 完成下載，結果寫回 facts §5.2／§5.6.8。
  - 只用一般 HTTP 可以完成時：以 `/update-spec` 為 SINUS 新增一個 provider 的 design 段落與測試案例，再依更新後的 spec 實作；不可以時維持 `unsupported_site_type`。
  - Purpose: `ProviderRegistry` 的 SINUS 分派：決定 SINUS 是否能自動下載。
  - Design ref: cad — `CadProvider` 與 `ProviderRegistry`（分派表的 SINUS 說明）
  - _Leverage: 無_
  - _Requirements: R11.2_

- [ ] 6. Linux 上的 mini-racer 檢查
  - File: `README.md`
  - 依賴：任務 11.1（同一個檔案）。
  - 有 Linux 環境（最好是公司的遠端 harness）時，在該環境執行 `uv run pytest --case T-70`、`T-71`、`T-72`，確認 mini-racer 的安裝與子行程結束行為，結果與限制寫進 README。沒有 Linux 環境時跳過，並在 README 註明未驗證。
  - Purpose: `RuleEvaluator`（規則 JS 沙盒）：確認在 Linux 上可用。
  - Design ref: cad — `CadenasProvider`、`CadenasRuleCache`、`RuleEvaluator`（規則 JS 沙盒）
  - _Leverage: 無_
  - _Requirements: 非功能需求 Security（不可信規則程式碼）_

- [ ] 7. 測試：live 端到端
  - File: `tests/test_live.py`
  - 全部標 `@pytest.mark.live`，以 `MISUMI_MCP_DATA_DIR` 指向任務 11.1 的資料目錄；遵守預設節流。
  - Purpose: `MisumiApi` 與 `CadProvider`（`RapidDesignProvider`、`CadenasProvider`、`Web2CadProvider`）的 live 端到端：對真的網站確認型錄、價格與 CAD 下載。
  - Cases: T-82, T-83, T-84, T-85, T-86
  - Design ref: Testing Strategy

- [ ] 8. 測試：改用重錄的登入後 fixture
  - File: `tests/test_misumi_price_api.py`、`tests/test_tools_price.py`、`tests/test_cad_service.py`、`tests/test_tools_cad.py`、`tests/test_rapiddesign.py`、`tests/test_download_rapiddesign.py`、`tests/test_cadenas.py`、`tests/test_web2cad.py`
  - 使用任務 11.3 重錄的客戶價、`cad/download`、RapidDesign、`cadLog/add` fixture 的既有測試，依新 fixture 調整資料值（欄位值、檔名、去識別化後的代碼），斷言的行為不變；新 fixture 與 design 的介面不一致時回報，不改斷言去配合。任務 11.2 經 `/update-spec` 改變了 CADENAS 或 SMC 的 `logs_download` 時，`tests/test_cadenas.py`、`tests/test_web2cad.py` 中斷言 `logs_download` 的測試依更新後的案例調整；沒有改變時這兩個檔不動。
  - Purpose: `MisumiApi.check_price`、`MisumiApi.cad_download_info`、`RapidDesignClient`、`CadenasProvider` 與 `Web2CadProvider` 的既有測試改用重錄的登入後 fixture（只改資料值），斷言的行為不變。
  - Cases: 無新案例（調整既有案例的測試）
  - 這個任務依設計不擁有任何案例 ID：它只依重錄的 fixture 調整既有測試的資料值，被調整的案例仍由原本的測試任務擁有。
  - Design ref: Testing Strategy；api — `MisumiApi` 與 CAD 服務 client；cad — `RapidDesignProvider`、`CadenasProvider`、`Web2CadProvider`

- [ ] 9. README 完稿
  - File: `README.md`
  - 依賴：任務 11.1、11.6（同一個檔案）。
  - 補齊並核對 README（繁體中文）：以 uv 安裝與執行；在 MCP client 中的設定方式；登入流程（`login` 回傳網址 → 真人在瀏覽器開啟、輸入 MISUMI 帳密並勾選條款（密碼只轉送給 MISUMI 一次，不保存）→ 成功頁可能自動關閉，不能關閉時直接關閉分頁 → `get_login_status` 確認；已登入時以「補同意條款」重新輸入帳密）；遠端 harness 要把 `MISUMI_MCP_AUTH_BASE_URL` 轉接到 `MISUMI_MCP_AUTH_BIND_PORT`，對外網址應為 https（不是 https 時帳密以明文經過轉接）；所有 `MISUMI_MCP_*` 環境變數與預設值（與 `config` 的常數一致）；proxy：自動使用系統的 proxy 設定（環境變數，以及 Windows 上的系統 proxy）並遵守 `NO_PROXY`、不讀 `.netrc`；不支援 SOCKS proxy（會立即回錯誤並寫明 scheme）；TLS 攔截式的 proxy 需要系統信任其根憑證。
  - Purpose: `Settings`、`HttpClient`（proxy）與 `AuthServer` 的使用說明（README）：使用者只看 README 就能安裝、設定與登入。
  - Design ref: config — `Settings`；api — `HttpClient`、`Throttle`（Proxy）；web — `AuthServer`（本機登入網頁）
  - _Leverage: 無_
  - _Requirements: 非功能需求 Usability_
