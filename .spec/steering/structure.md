# Project Structure

## Directory Organization

```
misumi-mcp/
├── pyproject.toml              # 套件設定、console script、pytest 設定
├── uv.lock
├── README.md
├── src/
│   └── misumi_mcp/
│       ├── __init__.py
│       ├── main.py             # FastMCP app、註冊工具、stdio 進入點
│       ├── config/             # 所有模組共用的設定與跨行程原語；__init__.py re-export 公開名稱
│       │   ├── settings.py     # Settings、load_settings、環境變數、資料目錄
│       │   ├── clock.py        # Clock 與系統時鐘
│       │   ├── locks.py        # ProcessLock（跨行程檔案鎖）
│       │   ├── state.py        # SharedState（JSON 狀態檔）
│       │   └── logging.py      # configure_logging、redaction filter
│       ├── api/                # 呼叫 MISUMI 與 CAD 服務的唯一位置
│       │   ├── client.py       # HTTP client（固定 header、錯誤分類）
│       │   ├── errors.py       # 所有層共用的錯誤型別
│       │   ├── endpoints.py    # 端點定義（主機、路徑、固定參數）
│       │   ├── throttle.py     # 用戶端節流
│       │   ├── models.py       # api 方法的參數與回傳型別
│       │   ├── misumi.py       # MISUMI JSON API 的方法
│       │   ├── parsing.py      # 把 MISUMI 回應轉成本專案的資料形狀
│       │   ├── spec_choices.py # 規格對照、驗證與剩餘選擇的純函式
│       │   ├── download_xml.py # CAD 服務 download.xml 的解析
│       │   ├── rapiddesign.py  # RapidDesign client
│       │   ├── cadenas.py      # CADENAS client
│       │   └── webassistant.py # 製造商 webassistant client
│       ├── auth/               # 登入狀態
│       │   ├── session.py      # AuthSession：登入、續期、有效 session
│       │   ├── token_store.py  # token 存檔、讀取、刪除
│       │   └── terms.py        # CAD 條款同意紀錄
│       ├── cad/                # CAD 下載流程（不 import MCP）
│       │   ├── models.py       # CAD 資訊、下載結果等跨模組型別
│       │   ├── registry.py     # 依 cadSiteType 選 provider
│       │   ├── providers/      # 一個 CAD 服務一個模組
│       │   ├── rules.py        # 在子行程中執行 CADENAS 規則 JS
│       │   ├── rules_worker.py # 子行程進入點（JS 引擎沙盒）
│       │   ├── archive.py      # 下載目錄、安全解壓、主檔選擇
│       │   ├── steps.py        # CAD 各步驟共用的 INFO log
│       │   └── service.py      # CAD 下載流程的協調者
│       ├── tools/              # MCP 工具，一個領域一個模組
│       │   ├── errors.py       # 所有工具共用的錯誤轉換（不是工具模組）
│       │   ├── search.py
│       │   ├── series.py       # 系列規格、完整型號
│       │   ├── price.py
│       │   ├── cad.py
│       │   └── auth.py         # login / logout 工具
│       └── web/                # 本機登入網頁
│           └── auth_server.py
├── tests/
│   ├── conftest.py
│   ├── fakes/                  # 測試替身：fake upstream server、受控時鐘、多行程輔助工具
│   ├── fixtures/*.json         # 錄下來、去識別化的 MISUMI 回應
│   └── test_*.py
└── docs/
    └── misumi-site-facts.md    # 觀察到的 MISUMI 網站與 API 事實
```

`docs/misumi-site-facts.md` 記錄觀察到的 MISUMI 網站與 API 事實，是端點、參數與回應形狀的唯一來源。重新驗證 API 時同步更新它。程式碼的 fixture 與端點定義和它不一致時，以重新觀察的結果為準，三者一起修正。

## Naming Conventions

| 對象 | 規則 | 範例 |
|---|---|---|
| 套件與模組檔 | `snake_case` | `token_store.py` |
| 測試檔 | `test_<module>.py` | `test_token_store.py` |
| fixture 檔 | `<endpoint>_<情境>.json`，英文 | `price_check_anonymous.json` |
| 類別、dataclass | `PascalCase` | `TokenStore` |
| 函式、變數 | `snake_case` | `refresh_if_expiring` |
| 常數 | `UPPER_SNAKE_CASE` | `MIN_CALL_INTERVAL_SECONDS` |
| MCP 工具 | `snake_case` verb_noun | `download_cad` |
| 環境變數 | `MISUMI_MCP_` 前綴 + `UPPER_SNAKE_CASE` | `MISUMI_MCP_DATA_DIR` |
| 測試函式 | `test_` + 英文行為描述 | `test_expired_token_is_refreshed_before_call` |

## Import Patterns

### Import Order
1. 標準函式庫
2. 第三方套件（`mcp`、`aiohttp`）
3. 本專案模組

由 ruff 的 isort 規則檢查。

### Module/Package Organization
- 本專案模組一律用從 `misumi_mcp` 開始的絕對 import，例如 `from misumi_mcp.api.client import ...`。
- 只依下方 Module Boundaries 允許的方向 import。

## Code Structure Patterns

### Tool module
- 每個 `tools/<area>.py` 提供一個 `register_<area>_tools(mcp, ...)` 函式，由 `main.py` 呼叫；工具需要的元件（`MisumiApi`、`AuthSession`、`CadService` 等）由 `main` 以參數注入，工具模組不自己建立它們。
- 工具函式只做三件事：檢查參數、呼叫 `api`／`auth`、把結果整理成回傳的 dict。HTTP 細節與 MISUMI 回應的解析不寫在工具裡。

### Function Organization
- 先檢查輸入，不合法就直接回傳 `{"error": ...}`。
- 預期內的失敗（未登入、被擋、型號不存在）回傳錯誤 dict，不拋出例外到 MCP 層。

### File Organization Principles
- 一個模組一個清楚的責任；責任變多時拆檔，不做大雜燴的 `utils.py`。
- 公開函式放在檔案前面，內部函式以 `_` 開頭。

## Module Boundaries

依賴方向（箭頭表示「可以 import」）：

```
main ──► tools ──► cad ──► auth ──► api ──► config
  │        │        └──────────────► api
  │        └──► auth、api
  ├──► web ──► auth
  └──► config（所有模組都可以讀 config）
```

- **只有 `api` 對外發出 HTTP 請求**，包括 MISUMI 的主機與 CAD 服務的主機（例如 `*.partcommunity.com`）。`auth` 的登入、續期與 `cad` 的下載都透過 `api` 送出，所以所有對外請求都經過同一個節流與錯誤分類。
- **`api`、`auth`、`cad` 不依賴 MCP**：它們不 import `mcp`，可以在沒有 MCP 的情況下測試與重用。
- **`cad` 負責多步驟的 CAD 下載流程**：取 CAD 資訊、依 CAD 服務分流到 provider、驗證產出的型號、解壓。新增一個 CAD 服務是新增一個 provider 模組並註冊，不改既有 provider。
- **`tools` 是唯一接觸 MCP 的業務層**：工具依賴 `cad`、`api` 與 `auth`，工具之間不互相 import。
- **`web` 只服務本機登入網頁**：它把真人送來的帳密交給 `auth`，不直接呼叫 MISUMI，也不碰 MCP。
- **`main` 負責組裝**：建立 FastMCP app、載入設定、註冊工具、啟動與關閉登入網頁。

## Code Size Guidelines

- **File size**：一個模組超過約 400 行時，考慮依責任拆分。
- **Function size**：一個函式超過約 50 行時，考慮拆出子函式。
- **Nesting depth**：最多 3 層；更深時改用提早回傳。

這些是提醒拆分的訊號，不是硬性上限。

## Documentation Standards

- 每個公開函式、類別與工具都有繁體中文 docstring；工具的 docstring 就是 agent 看到的工具說明，寫清楚用途、參數意義與錯誤時該怎麼做。
- 註解說明「為什麼」，不重述程式碼在做什麼。
- 程式碼、註解與測試不引用 spec 或 review log 文件；唯一的例外是測試上的 `@pytest.mark.case("T-xx")` 標記（見 `tech.md` Testing conventions）。
- README 說明安裝、設定（環境變數）與登入方式，用繁體中文。
