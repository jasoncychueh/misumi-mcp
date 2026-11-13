# Technology Stack

## Project Type

以 stdio 傳輸的 MCP server，打包成 Python 套件，以 console script 發布，用 `uvx misumi-mcp` 啟動。本機 Claude Code 與公司的遠端 harness 用同一種方式啟動它。

## Core Technologies

### Primary Language(s)
- **Language**: Python >= 3.10
- **Language-specific tools**: uv（依賴解析與鎖檔 `uv.lock`）、setuptools（build backend）

### Key Dependencies/Libraries
- **mcp[cli] >= 1.12, < 2**：FastMCP。上限 `< 2` 必須保留：2.0 搬動了 `mcp.server.fastmcp` 並改名 `FastMCP`。
- **aiohttp >= 3.9**：呼叫 MISUMI API 的 HTTP client，也是本機登入網頁的 HTTP server。
- **mini-racer >= 0.12.4, < 0.15**（嵌入 V8 的 JS 引擎）：執行 CADENAS 的規則 JS（外部來源的不可信程式碼）。pip 就能安裝，harness 機器不需要 Node。每次求值在短命的子行程中進行，有時限、記憶體上限並明確關閉 context，讓 V8 的崩潰、卡住或關機時的掛住不影響 MCP server 行程。
- **filelock**：資料目錄中狀態檔的跨行程鎖（session、條款同意、節流與封鎖冷卻、下載目標）。

### Application Architecture

一位操作者；同一位操作者可以同時執行多個 server 行程（例如同時開了兩個 Claude Code session），共用同一個資料目錄。資料目錄中的每個狀態檔都以跨行程鎖保護，多個行程同時讀寫是安全的。FastMCP app 註冊各領域的工具；工具透過 `api` 呼叫 MISUMI 的 JSON API，透過 `auth` 取得登入狀態。模組邊界與依賴方向見 `structure.md`。

```
 agent（Claude Code / 遠端 harness）
        │ stdio（MCP）
        ▼
 ┌──────────────── misumi-mcp 行程 ─────────────────┐
 │  main（FastMCP app）                              │
 │    └─ tools：search / series / price / cad / auth │
 │          │                 │                      │
 │          ▼                 ▼                      │
 │        auth ─────────────► api ──────────────────┼──► MISUMI JSON API（HTTPS）
 │      （token 存放、續期）   （HTTP、節流、解析）   │
 │          ▲                                        │
 │        web（127.0.0.1 登入網頁）◄─────────────────┼─── 真人的瀏覽器
 └───────────────────────────────────────────────────┘
        │
        ▼
 資料目錄：token、downloads/
```

**直接呼叫 JSON API，不用瀏覽器自動化**：型錄、價格、CAD 都用一般 HTTP 呼叫 MISUMI 前端本來就在呼叫的 JSON API。不使用 Playwright 這類瀏覽器自動化。各 API 的端點、參數與觀察到的行為記在 `docs/misumi-site-facts.md`，那份文件是 API 事實的唯一來源，steering 不重複。

### Data Storage
- **資料目錄**：Windows 預設 `%LOCALAPPDATA%\misumi-mcp`，其他平台依該平台的使用者資料目錄慣例；環境變數 `MISUMI_MCP_DATA_DIR` 可以覆寫。
- **登入狀態**：access token（MISUMI 的 `sessionId`）、refresh token 與到期時間存成資料目錄下的檔案。登出時刪除。密碼永不寫入。
- **CAD 檔**：存在資料目錄下的 `downloads/` 子目錄。
- **CAD 條款同意**：同意了哪些條款、日期與同意者的 `userCode` 存成資料目錄下的檔案。
- **Caching**：只有 CADENAS 規則的靜態檔（`find_type_service.js`、lookup、規則檔）放在行程記憶體中，依回應的 `Cache-Control: max-age` 過期；不寫入磁碟。其他回應都不快取。
- **Data formats**：JSON。
- **Log 等級**：log 寫到 stderr，等級預設 INFO，可用環境變數 `MISUMI_MCP_LOG_LEVEL`（DEBUG／INFO／WARNING／ERROR／CRITICAL）調整。

### External Integrations
- **APIs**：MISUMI 台灣的型錄 API、價格微服務、登入與 token 續期 API、CAD 下載路由（主機與路徑見 `docs/misumi-site-facts.md`）。
- **Protocols**：HTTPS + JSON。
- **Authentication**：MISUMI 會員登入取得的 access token，同一個值同時用作價格 API 的 Bearer token 與型錄 API 的 query `sessionId`，效期約 1 小時；到期前用 refresh token 自動續期。

## Development Environment

### Build & Development Tools
- **Build System**：setuptools（`pyproject.toml`）
- **Package Management**：uv（`uv.lock` 進版控）

### Code Quality Tools
- **Static Analysis / Formatting**：ruff
- **Testing Framework**：pytest + pytest-asyncio

### Testing conventions
- **預設測試不連網**：預設執行的測試只用錄下來、去識別化的 fixture（`tests/fixtures/*.json`），不碰網路。
- **live 測試**：真的打 MISUMI 的測試標 `@pytest.mark.live`，預設不執行，只有明確選取時才執行。
- **spec 測試案例**：實作 spec 測試案例的測試標 `@pytest.mark.case("T-xx")`，可以用案例編號挑出來執行。除了這個標記，測試與程式碼都不引用 spec 或 review log 文件。

### Build and test scope
- **全部預設測試**：`uv run pytest`（`pyproject.toml` 設定預設排除 `live`）
- **單一模組**：`uv run pytest tests/test_<module>.py`
- **單一案例**：`uv run pytest --case T-xx`（由 `tests/conftest.py` 提供的選項）
- **live 測試**：`uv run pytest -m live tests/test_<module>.py`，只跑和變更有關的檔案
- **lint**：`uv run ruff check .`

### Version Control & Collaboration
- **VCS**：Git
- **Branching Strategy**：每個變更在短期的 git worktree 分支上做，完成後以 fast-forward 或 rebase 合併回 `main`，維持直線歷史。
- **Commit message**：繁體中文。

## Deployment & Distribution
- **Target Platform(s)**：執行 agent 的電腦（Windows 為主）或公司遠端 harness 的機器。
- **Distribution Method**：Python 套件，console script `misumi-mcp`，以 `uvx misumi-mcp` 啟動。
- **Installation Requirements**：uv。
- **Update Mechanism**：發布新版本套件；`uvx` 取得新版。

## Technical Requirements & Constraints

### Performance Requirements
- 每次工具呼叫只發出完成這件事所需的最少請求。
- 用戶端節流：兩次呼叫之間有最小間隔，另有滾動一小時的請求上限。數值是 `config.py` 中的常數，可以用環境變數覆寫；預設值是保守的估計，不是量測出的安全門檻（MISUMI 實際的限速門檻未知）。

### Compatibility Requirements
- **Platform Support**：Windows 為主要平台；程式碼不使用 Windows 專屬的 API，資料目錄依各平台慣例決定。
- **Dependency Versions**：見 Key Dependencies。

### Security & Compliance
- **密碼處理**：`login()` 工具只回傳本機登入網頁的網址。登入網頁只綁定 `127.0.0.1`。真人在網頁上輸入 MISUMI 帳號密碼，server 把它轉送給 MISUMI 的登入 API 一次，之後丟棄，不存檔、不寫 log、不出現在工具回應裡。
- **遠端 harness**：真人和 server 不在同一台機器時，`MISUMI_MCP_AUTH_BIND_PORT` 與 `MISUMI_MCP_AUTH_BASE_URL` 一起設定：server 綁定 `127.0.0.1:<port>`，`login()` 回傳 `MISUMI_MCP_AUTH_BASE_URL` 做為對外網址，由 harness 負責把對外網址接到這個埠。兩個只設定一個時，啟動就失敗。兩個都不設定時，使用臨時埠與 localhost 網址。
- **token**：只存在資料目錄；登出時刪除。log 不輸出 token 值。
- **CAD 檔使用範圍**：下載的 CAD 檔只供登入的公司使用者自己設計使用（MISUMI 使用條款第 3 條），server 不提供任何轉發功能。
- **Threat Model**：主要考慮密碼與 token 不進入 LLM 上下文與 log；本機登入網頁不對外開放。

### Bot protection
- 每個請求使用固定的真實瀏覽器 User-Agent（不能含 `HeadlessChrome` 這類特徵）與 `Accept-Language: zh-TW`。
- 收到 Akamai 的封鎖回應（HTTP 403 加 HTML 內容）時，工具回傳錯誤，告訴 agent 暫停一段時間再試，不重試、不嘗試繞過。

### Scalability & Reliability
- **Expected Load**：一位操作者，可能有多個共用資料目錄的行程；低頻、互動式的使用。節流與封鎖冷卻的狀態也存在資料目錄，所有行程合計計算。
- **登入狀態**：access token 到期前自動用 refresh token 續期；續期失敗時清除登入狀態，工具回傳「請重新呼叫 `login()`」的錯誤。

## Tool conventions

- **命名**：snake_case 的 verb_noun，例如 `search_series`、`get_price`、`download_cad`。
- **schema**：由有型別的參數產生，不手寫 schema。
- **說明**：工具函式的 docstring 就是工具說明，用繁體中文寫。
- **回傳**：dict。
- **錯誤**：回傳 `{"error": "..."}`，訊息告訴 agent 下一步該做什麼。
- **分頁**：列表類工具用 `page` 參數分頁。

## Language conventions

- **繁體中文**：文件、程式碼註解與 docstring（含工具說明）、README、commit message。
- **英文**：所有識別字、runtime log 訊息、測試名稱、斷言訊息。

## Technical Decisions & Rationale

### Decision Log
1. **直接呼叫 JSON API，不用瀏覽器自動化**：MISUMI 前端使用的 JSON API 大多可以用一般 HTTP 呼叫（見 `docs/misumi-site-facts.md`）。比起操作瀏覽器，HTTP 呼叫請求少、速度快、行為可預測，也不需要在 harness 機器上安裝瀏覽器。
2. **只支援 stdio 傳輸**：本機 Claude Code 與遠端 harness 都用 `uvx` 以 stdio 啟動 MCP server；不需要 HTTP 傳輸，也就不需要處理 MCP 層的認證。
3. **本機登入網頁轉送帳密**：真人必須自己登入，而密碼不能經過 LLM。登入網頁讓真人直接把帳密交給 server，server 再交給 MISUMI；agent 只看到網址和登入結果。
4. **登入時用登入身分查價**：匿名查價得到的是定價（標準價），登入查價得到的是客戶價，可能含折扣。有登入就用登入身分，並在回應中標出查詢身分，讓 agent 知道得到的是哪一種價格。
5. **用戶端節流與「被擋就停」**：MISUMI 沒有公開 API 授權，實際限速門檻也未知。保守地節流並在被擋時停下，是對網站與帳號最安全的做法。

## Known Limitations

- **部分主機在 Akamai 後面**：一般 HTTP 的登入與續期請求已驗證不會被擋，但部分主機（例如 `tw.misumi-ec.com` 上的 CAD 路由）在 Akamai Bot Manager 後面。收到 403 HTML 封鎖回應時，工具停下並告訴 agent 暫停（見 Bot protection）。
- **只有部分 CAD 服務能自動下載**：RapidDesign、MISUMI 的 CADENAS（有規則檔的系列）與 WEB2CAD 中的 SMC 用一般 HTTP 自動下載。其他（THK、CHELIC 在 Cloudflare 後面；Panasonic 要 email 認證；其他 WEB2CAD 品牌；沒有規則檔的 CADENAS 系列；沒有 CAD）回傳「需要真人處理」的結果與給真人用的網址。SINUS 只在驗證可用一般 HTTP 完成後才支援。refresh token 的效期未知。細節見 `docs/misumi-site-facts.md` §5.6、§10。
- **mini-racer 需要對應平台的 wheel**：有 wheel 的平台是 Windows x64／arm64、macOS x86_64／arm64、glibc >= 2.27 的 Linux x86_64／aarch64、musl Linux。其他平台的安裝會嘗試從原始碼編譯 V8，並且失敗。JS 引擎無法載入時，CADENAS 的下載改回「需要真人處理」。
- **限速門檻未知**：節流預設值是保守估計，觀察到實際門檻後再調整。
- **檔案路徑只在 server 的機器上有效**：CAD 下載回傳的是執行 misumi-mcp 那台機器上的路徑。開啟檔案的工具必須在同一台機器上，才能直接使用這個路徑。
