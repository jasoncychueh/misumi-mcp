# Design Document — parts-catalog

## Overview

misumi-mcp 第一版是一個 stdio 的 FastMCP server（Python），提供九個工具：`login`、`logout`、`get_login_status`、`search_parts`、`browse_categories`、`get_series`、`resolve_part_number`、`get_price`、`download_cad`。

查詢、價格與 CAD 下載只用一般 HTTP（aiohttp），呼叫 MISUMI 前端本來就在用的 JSON API，以及 CAD 服務（RapidDesign、CADENAS PARTcommunity、SMC webassistant）的 HTTP 端點。端點、參數與回應形狀的唯一來源是 `docs/misumi-site-facts.md`（下稱 facts），本文件只引用章節，不重複。

登入也是一般 HTTP：真人在本機登入網頁（只綁定 `127.0.0.1`）輸入 MISUMI 帳密，server 把它轉送給 MISUMI 的 `auth/login` 一次，以 `auth/check` 確認後保存 session；agent 只拿到網頁的網址。整個專案不使用瀏覽器自動化。

設計的三個重心：

1. **一個 HTTP 出口**：節流、bot 封鎖辨識與冷卻、錯誤分類只有一份。
2. **一個登入狀態擁有者**：續期是單一飛行；使用者代碼只來自有效的 session。
3. **CAD provider 框架**：用註冊表依 CAD 服務類型分流。每次產生 CAD 後都以集中的規則比對型號；任何不符都不回傳模型。無法自動下載時回傳結構化的「需要真人處理」結果。

## Steering Document Alignment

### Technical Standards (tech.md)
- Python >= 3.10、`mcp[cli] >= 1.12, < 2`（FastMCP）、`aiohttp >= 3.9`、`mini-racer >= 0.12.4, < 0.15`（CADENAS 規則 JS）、`filelock`（跨行程鎖），uv 管理相依、setuptools 打包、console script `misumi-mcp`。
- 工具 schema 由型別參數產生；docstring 用繁體中文；回傳 dict；預期內的失敗回傳 `{"error": "..."}`（可附帶 `missing_terms`、`series_candidates` 等結構化欄位），訊息告訴 agent 下一步。
- 固定的真實瀏覽器 User-Agent 與 `Accept-Language: zh-TW`；節流常數在 `config.py`，可用環境變數覆寫。
- 資料目錄、`MISUMI_MCP_DATA_DIR`、`MISUMI_MCP_AUTH_BIND_PORT`／`MISUMI_MCP_AUTH_BASE_URL` 的行為依 tech.md。
- 快取只有 CADENAS 規則靜態檔：放在行程記憶體，依 `max-age` 過期。
- 支援 Python 3.10：列舉一律寫成 `class X(str, Enum)`，不用 3.11 才有的 `StrEnum`。
- 同一位使用者的多個 server 行程可以共用一個資料目錄，例如本機 Claude Code 同時開了兩個 session。資料目錄中的每個狀態檔都以跨行程檔案鎖（`filelock`）保護，見「跨行程狀態」。
- 測試：pytest + pytest-asyncio；預設不連網，用去識別化 fixture；`@pytest.mark.live` 預設排除；`@pytest.mark.case("T-xx")` 標記案例。

### Project Structure (structure.md)
- 依賴方向：`main → tools → cad → auth → api → config`；`cad → api`；`tools → auth, api`；`web → auth`。
- 只有 `api` 發出 HTTP 請求（MISUMI 主機與 CAD 服務主機都是）。`api`、`auth`、`cad` 不 import `mcp`。
- 每個 `tools/<area>.py` 提供 `register_<area>_tools(mcp, ...)`，需要的元件由 `main` 以參數注入；工具只做三件事：檢查參數、呼叫下層、整理回傳。
- 命名依 structure.md 的表格；fixture 檔名 `<endpoint>_<情境>.json`。

**Code location:** `src/misumi_mcp/`（`main.py`、`config/`、`api/`、`auth/`、`cad/`、`tools/`、`web/`）、`tests/`（`conftest.py`、`fixtures/`、`test_*.py`）、`pyproject.toml`、`uv.lock`、`README.md`；`docs/misumi-site-facts.md` 在 live 探測確認新事實時同步更新。

## Code Reuse Analysis

這是新專案，沒有既有程式碼。

### Existing Components to Leverage
- **104mcp（`C:\Users\jasoncychueh\source\repos\104mcp`）的模式**：`config.py` 的資料目錄與環境變數處理、`browser/throttle.py` 的節流概念、`tests/conftest.py` 的 fixture 與 `--case` 選項，可以參考其結構。
  - 本機登入網頁參考 104mcp `web/auth_server.py` 的綁定與 nonce 路徑，登入工具參考 `tools/auth.py`。
- **研究時的參考實作**：CADENAS 的 pn → vars 流程（facts §5.6.6）、SMC 的 webassistant 流程（facts §5.6.7）。它們只是行為參考，不搬進專案。

### Integration Points
- **MISUMI JSON API**：`api.tw.misumi-ec.com`（型錄、`auth/*`、`cad/*`、`cadLog/add`）、`api-tw.misumi-ec.com`（價格）、`tw.mauth.misumi-ec.com`（續期）、`tw.misumi-ec.com/vona2/pc/system/api/*`（RapidDesign）。
- **CAD 服務**：`misumi-configurator-jp.partcommunity.com`（CADENAS）、`webassistants.partcommunity.com`（SMC）、RapidDesign 的 S3 下載網址。
- **資料目錄**：`session.json`、`terms.json`、`throttle_state.json`、`locks/`、`downloads/`（格式見 Data Models）。

## Architecture

```mermaid
graph TD
    Agent[agent / harness] -->|stdio MCP| Main[main: FastMCP app]
    Main --> Tools[tools: auth / search / series / price / cad]
    Main --> Web[web: AuthServer 127.0.0.1]
    Human[真人的瀏覽器] -->|帳密 + 條款表單| Web
    Tools --> Cad[cad: CadService]
    Tools --> Auth[auth: AuthSession / TermsStore]
    Tools --> Api[api: MisumiApi]
    Tools -.->|auth.LoginPage port| Web
    Web --> Auth
    Cad --> Reg[ProviderRegistry]
    Reg --> RD[RapidDesignProvider]
    Reg --> CD[CadenasProvider]
    Reg --> W2[Web2CadProvider]
    CD --> Rules[RuleEvaluator]
    Rules -->|stdin/stdout JSON| Worker[rules_worker 子行程: mini-racer]
    Cad --> Area[DownloadArea]
    Cad --> Auth
    Cad --> Api
    Auth --> Api
    Api --> Http[HttpClient + Throttle]
    Http --> Ext[(MISUMI / CAD 服務主機)]
    Area --> Disk[(資料目錄 downloads/)]
    Auth --> Disk2[(session.json / terms.json)]
```

### Modular Design Principles
- **單一出口**：所有對外請求經過 `HttpClient`。CAD 服務的端點與回應解析也在 `api` 裡（例如 `CadenasClient`），provider 只負責流程順序，不處理 HTTP 細節。
- **單一擁有者**：在行程內，每個狀態檔只有一個寫入元件。
  - `AuthSession` 寫 `session.json`。
  - `TermsStore` 寫 `terms.json`。
  - `Throttle` 與 `HttpClient` 的封鎖冷卻寫 `throttle_state.json`。
  - `DownloadArea` 寫 `downloads/`。

  跨行程時，每個元件在自己的跨行程鎖內做「讀 → 決定 → 寫」，所以多個行程也只會一個接一個寫入（見下方）。
- **跨行程狀態**：
  - **鎖**：每個狀態有一把獨立的檔案鎖，放在 `<data_dir>/locks/`：`session.lock`、`terms.lock`、`throttle.lock`，以及每個下載目標一把 `download-<part_dir_name>-<fmt>.lock`。
    - 下載目標的鎖檔不刪除，會隨下載過的（型號, 格式）累積。這是接受的代價：每個都是空檔；而在另一個行程可能正在等待時刪除鎖檔，兩個行程會各自鎖到不同的檔案，互斥就失效。
  - **加鎖順序**：只允許固定的順序 `session → throttle`。續期時拿著 session 鎖送出請求，請求又要拿 throttle 鎖。沒有任何路徑反向加鎖，所以不會死結。
  - **鎖由哪個執行緒持有**：`filelock` 是同步 API，而且鎖屬於取得它的執行緒：在一個執行緒取得、在另一個執行緒釋放時，釋放不會生效，鎖會一直被占住到行程結束。`asyncio.to_thread` 每次可能用不同的工作執行緒，所以不能用它。
    - 每把鎖由一個 `ProcessLock`（見 `config`）包住，它有自己專屬的單執行緒 executor（`ThreadPoolExecutor(max_workers=1)`）。取得與釋放都送到這個 executor，所以一定在同一個執行緒上。
    - 取得設 `state_lock_timeout_seconds` 的逾時；逾時 raise `StateBusy`（定義在 `config`，因為 `config` 不 import `api`）。
    - 取得中的呼叫被取消（例如 CAD 流程逾時）時，仍等執行緒上的取得結束，再在同一個 executor 上釋放，不會留下沒有人持有、卻也沒有釋放的鎖。
  - **行程內排隊**：`ProcessLock` 在 executor 之前先取得自己的 asyncio lock。`filelock` 在同一個執行緒上可重入，如果同一行程的第二個呼叫直接把取得送進同一個 executor，它會立刻成功，兩個呼叫就同時在臨界區內；先排 asyncio lock 才能讓同一行程的呼叫真的一個接一個。
  - **持鎖期間可以 await**：鎖由 executor 的執行緒持有，不是由 event loop 上的程式持有，所以持鎖的一方可以在鎖內 await 網路請求（session 續期）或 `Clock` 的等待（下載 commit 的重試），其他 task 照常執行。
  - **單次鎖定呼叫**：純同步的臨界區不需要持鎖跨越 await，就在 executor 上一次做完「取得 → 讀 → 決定 → 寫 → 釋放」：條款的讀-合併-寫、節流時段的保留、主機封鎖的寫入，以及所有狀態檔的讀取（見 `SharedState.update`／`read`）。
- **新增 CAD 服務是加法**：
  - 新的 `cadSiteType` → 新的 provider 模組 + 在註冊表登記一行。
  - 新的 webassistant 製造商 → `WEBASSISTANT_FIRMS` 表加一列。
  - 兩者都不改既有 provider。
- **純邏輯與 I/O 分開**：規格選擇的整理、provider 的可用性判斷、型號比對規則、目錄名編碼都是純函式，可以直接用值測試。

## Components and Interfaces

以下簽名是元件邊界的契約；內部 helper 由程式碼決定。所有 async 介面在同一個 event loop 上執行。

### config — `Settings`
- **Purpose:** 讀取環境變數與平台慣例，產生不可變的設定。
- **Interfaces:**
  ```python
  @dataclass(frozen=True)
  class Settings:
      data_dir: Path
      auth_bind_port: int | None
      auth_base_url: str | None
      min_request_interval_seconds: float
      hourly_request_cap: int
      block_cooldown_seconds: float
      cad_timeout_seconds: float              # 預設 60；整個 CAD 流程的單一期限（非功能需求 Performance 的 60 秒）
      rules_eval_timeout_seconds: float
      rules_memory_limit_mb: int
      http_connect_timeout_seconds: float     # 預設 10
      http_total_timeout_seconds: float       # 預設 30（單一請求；CAD 流程中另受剩餘期限限制）
      restore_timeout_seconds: float          # 預設 15
      state_lock_timeout_seconds: float       # 預設 90；必須大於 session 鎖最長的持有時間（見下方）
      log_level: str = "INFO"                 # MISUMI_MCP_LOG_LEVEL
      use_env_proxy: bool = True              # 是否使用環境的 proxy 設定（見 HttpClient）；測試設為 False
      host_overrides: Mapping[str, str] = {}  # 主機角色名稱 → 基底網址；只由建構 Settings 的程式注入（測試），不從環境變數讀取

      # 資料目錄下的路徑，所有元件從這裡取得，不各自拼接
      @property
      def locks_dir(self) -> Path: ...            # <data_dir>/locks
      @property
      def session_path(self) -> Path: ...         # <data_dir>/session.json
      @property
      def terms_path(self) -> Path: ...           # <data_dir>/terms.json
      @property
      def throttle_state_path(self) -> Path: ...  # <data_dir>/throttle_state.json
      @property
      def downloads_dir(self) -> Path: ...        # <data_dir>/downloads

  def load_settings(env: Mapping[str, str]) -> Settings:
      """只設定 MISUMI_MCP_AUTH_BIND_PORT 與 MISUMI_MCP_AUTH_BASE_URL 其中一個時 raise ConfigError；
      state_lock_timeout_seconds 不大於 2 × (http_total_timeout_seconds + min_request_interval_seconds) 時也 raise ConfigError；
      cad_timeout_seconds 大於 1800（CAD_TIMEOUT_MAX_SECONDS）或不大於 0 時也 raise ConfigError。"""

  class Clock(Protocol):
      def now(self) -> datetime: ...          # UTC
      def monotonic(self) -> float: ...
      async def sleep(self, seconds: float) -> None: ...

  def configure_logging(settings: Settings) -> None: ...   # 見「Logging」

  class ProcessLock:
      """一把跨行程檔案鎖（filelock）：行程內的 asyncio lock + 專屬單執行緒 executor 上的取得與釋放。"""
      def __init__(self, lock_path: Path, timeout: float, *, ephemeral_executor: bool = False): ...
          # ephemeral_executor=True：executor 在取得時建立、釋放後關閉（下載目標用）
      def held(self) -> AbstractAsyncContextManager[None]: ...   # 持鎖期間可以 await；逾時 raise StateBusy
      async def run(self, fn: Callable[[], R]) -> R: ...         # 單次鎖定呼叫：在 executor 上取得 → fn() → 釋放
      async def run_held(self, fn: Callable[[], R]) -> R: ...    # 只能在 held() 之內：在持鎖的同一個 executor 上執行 fn
      def close(self) -> None: ...                               # 關閉常駐的 executor（行程結束時）

  class SharedState:
      """資料目錄中的一個 JSON 狀態檔加上它的 ProcessLock（鎖檔放在 locks/）。"""
      def __init__(self, path: Path, lock_path: Path, lock_timeout: float): ...
      def locked(self) -> AbstractAsyncContextManager[StateTxn]: ...    # 持鎖跨越 await；進入時在鎖內讀取目前內容
      async def update(self, fn: Callable[[dict | None], dict | None]) -> dict | None: ...
          # 單次鎖定呼叫：讀 → fn → 寫，回傳寫入的內容；fn raise 時不寫入，例外原樣傳出
      async def read(self) -> dict | None: ...                          # 單次鎖定呼叫的讀取
      def close(self) -> None: ...                                      # 關閉它的 ProcessLock 的 executor

  class StateTxn(Protocol):
      data: dict | None
      async def write(self, data: dict | None) -> None: ...   # 在鎖的 executor 上：暫存檔 + os.replace；None 表示刪除
  ```
  `config` 是一個 package，依職責分成 `settings`、`clock`、`locks`、`state`、`logging` 子模組；`config/__init__.py` re-export 上面所有公開名稱，其他模組一律 `from misumi_mcp.config import ...`，不 import 子模組。

  `ProcessLock` 與 `SharedState` 放在 `config`，因為 `api`、`auth`、`cad` 都需要它們，而所有模組都可以讀 `config`。它們只負責檔案與鎖，不知道內容的意義。
  - **讀取也在鎖內**：Windows 上，另一個行程開著目標檔讀取時，`os.replace` 會以 `PermissionError` 失敗。所有讀取都經過 `read`／`locked`，所以本專案的行程不會在別人寫入時開著檔案。
  - **`os.replace` 的有限重試**：防毒軟體等外部程式仍可能短暫開著檔案，所以 `os.replace` 遇到 `PermissionError` 時在 executor 上等 0.05、0.1、0.2、0.4 秒，最多重試 4 次。仍失敗時刪除暫存檔、原檔不變，raise `StateBusy`。
  - **鎖的逾時下限**：session 鎖持有最久的是續期，它在鎖內送出 `auth_refresh` 與 `auth_check` 兩個請求，每個最多是一個節流間隔加上 `http_total_timeout_seconds`。`state_lock_timeout_seconds` 必須大於這個時間，否則等待的一方會在正常的續期期間就收到 `StateBusy`，所以 `load_settings` 檢查這個下限。節流在多個行程同時大量請求時的排隊時間不在這個下限內；這時等待的一方回可稍後再試的錯誤，狀態不會損壞。
  - **下載目標的鎖**：`DownloadArea` 對每個目標使用一個 `ProcessLock(..., ephemeral_executor=True)`，executor 在取得時建立、釋放後關閉，所以執行緒不會隨下載過的目標累積。
  - **鎖內的檔案操作**：`SharedState.locked()` 在 `held()` 之內以 `run_held` 讀取與寫入，所以 filelock 的取得、檔案 I/O 與釋放都在同一個執行緒上。
  - 所有數值的預設值都是 `config` 的常數，環境變數名稱是 `MISUMI_MCP_` 前綴加大寫欄位名。`use_env_proxy` 與 `host_overrides` 不從環境變數讀取。
  - 非功能需求的「單次工具呼叫 10 秒內」是 MISUMI 正常回應時的目標；`http_total_timeout_seconds`（30 秒）是對方卡住時單一請求的硬上限（R12.7），不是正常情況的預期時間。
  - `Clock` 是等待與到期判斷的時間來源：節流、續期判斷、RapidDesign 與 SMC 的輪詢、download.xml／zip 的 404 重試的等待（`retry_not_found`）、CAD 逾時、規則快取的 `max-age`、條款同意的時刻。正式執行用系統時鐘，測試注入受控時鐘。
  - 例外是網路等待的上限：HTTP 的連線與總時間逾時，以及 restore 的 `restore_timeout_seconds` 上限，都以真實時間計，不經 `Clock`。它們保護的是「對方卡住」時不無限等待，與受控時鐘推進的邏輯時間無關；測試以較小的設定值驗證。
- **Dependencies:** 無。

### api — `HttpClient`、`Throttle`
- **Purpose:** 唯一的對外 HTTP 出口。負責固定 header、節流、bot 封鎖辨識與每主機冷卻、錯誤分類、串流下載。
- **Interfaces:**
  ```python
  @dataclass(frozen=True)
  class HttpRequest:
      method: str
      url: str
      query: Mapping[str, str | Sequence[str]] | Sequence[tuple[str, str]] | None = None
      json: Any = None                           # json 與 form 最多一個
      form: Mapping[str, str] | None = None
      headers: Mapping[str, str] | None = None   # 加在固定 header 之上

  @dataclass(frozen=True)
  class HttpResponse:
      status: int
      headers: Mapping[str, str]
      body: bytes
      url: str                                   # 實際請求的網址
      def text(self) -> str: ...
      def json(self) -> Any: ...
      @property
      def location(self) -> str | None: ...

  class HttpClient:
      def __init__(self, settings: Settings, throttle: Throttle, state: SharedState, clock: Clock): ...
          # state 是 throttle_state.json 的 SharedState（與 Throttle 共用），用來讀寫封鎖冷卻
      async def request(self, req: HttpRequest) -> HttpResponse: ...
      async def download(self, url: str, dest: Path, *, max_bytes: int) -> Path: ...   # 只在 within() 內使用
      def within(self, deadline: float) -> AbstractAsyncContextManager[None]: ...      # 巢狀時取較早的期限
      def without_deadline(self) -> AbstractContextManager[None]: ...                  # 範圍內不受任何期限限制
      async def close(self) -> None: ...                                               # 關閉底層的 aiohttp session

  class Throttle:
      def __init__(self, state: SharedState, min_interval: float, hourly_cap: int, clock: Clock): ...
      async def reserve(self) -> float: ...          # 在鎖內保留下一個時段並回傳（epoch 秒），不等待；已達一小時上限時 raise RateLimited(retry_at)
      async def wait_until(self, slot: float) -> None: ...   # 經 Clock 等到 slot；已過時不等待
      async def acquire(self) -> None: ...           # reserve() 後 wait_until()
  ```
  `HttpClient` 分開呼叫 `reserve` 與 `wait_until`，才能在等待之前判斷保留到的時段是否已在期限之後（見「期限範圍」）。
  - **跨行程**：節流與封鎖冷卻的狀態存在 `throttle_state.json`，包括最後保留的時段、一小時內的請求時刻、各主機的 `blocked_until` 與封鎖種類 `blocked_kind`。所有讀寫都在 `throttle.lock` 內。
  - **保留時段**：`reserve` 以一次 `SharedState.update` 讀取最後保留的時段，算出自己的時段 `max(now, last + min_interval)` 並寫回，然後放開鎖再等待。因此並行的呼叫（同一行程或不同行程）都拿到彼此相隔至少 `min_interval` 的時段，不會同時送出。
  - **封鎖的檢查**：送出前以 `SharedState.read` 讀取該主機的 `blocked_until`；冷卻中時 raise 的 `Blocked` 帶記錄下來的 `blocked_kind`，所以其他行程看到的錯誤與第一次遇到封鎖時相同。
  - **主機基底網址**：`endpoints.HostTable` 由 `Settings.host_overrides` 建立，未覆寫的主機用正式網址。
    ```python
    class Host(str, Enum):                 # 對外主機的邏輯角色；值就是 host_overrides 的 key
        CATALOG = "catalog"; MAUTH = "mauth"; PRICE = "price"
        SITE = "site"; CADENAS = "cadenas"; WEBASSISTANTS = "webassistants"

    @dataclass(frozen=True)
    class HostTable:
        bases: Mapping[Host, str]
        @classmethod
        def from_settings(cls, settings: Settings) -> HostTable: ...   # 未知角色或非 http(s) 值 raise ConfigError
        def url(self, host: Host, path: str) -> str: ...              # 基底網址 + path（path 以 / 開頭）
    ```
    `Host` 是 `str` 的子類別，成員與同值的字串相等（`Host.CATALOG == "catalog"`），所以 `host_overrides` 的 key 寫成一般字串即可。
    - 覆寫的 key 是主機的邏輯角色名稱，不是主機名稱：`catalog`（型錄 API、`auth/*`、`cad/*`、`cadLog/add`）、`mauth`（token 續期）、`price`（價格微服務）、`site`（`tw.misumi-ec.com` 前端與 RapidDesign 的同源 API）、`cadenas`（CADENAS 設定器）、`webassistants`（製造商的 webassistant）。這是封閉的集合：建立 `HostTable` 時，未知的角色名稱或不是 `http://`／`https://` 開頭的值 raise `ConfigError`。
    - 覆寫只作用在由 `HostTable.url(host, path)` 組出的網址。從 MISUMI 或 CAD 服務的回應中取得的絕對網址（例如 302 的 `Location`、download.xml 的 zip 網址、`outPutPath`）照原樣請求，不經覆寫；測試的假服務要回傳指向測試 server 的網址。
    - 封鎖冷卻以實際請求的主機（網址的 host:port）為鍵，不是角色。多個角色覆寫到同一個假服務時共用同一個冷卻；要驗證「某主機封鎖不影響其他主機」的測試，需讓不同角色指向不同的 server 或埠。
  - **Proxy**：aiohttp session 不信任環境（`trust_env=False`），proxy 由 `HttpClient` 自己決定：`Settings.use_env_proxy` 為真時，以 `urllib.request.getproxies()` 取得系統的 proxy 設定（環境變數；Windows 上沒有設定 proxy 環境變數時，還包括登錄檔 Internet Settings 中的系統 proxy），依請求的 scheme 選出 proxy 並以 `proxy=` 帶在每個請求上；只支援 HTTP proxy，選出的 proxy 是 SOCKS（`socks4`／`socks5` 等 scheme）時不送出請求，直接 raise 寫明該 scheme 不支援的 `UpstreamError`；`urllib.request.proxy_bypass` 判定符合 `NO_PROXY` 的主機不經 proxy。`.netrc` 永不讀取，所以不會意外附加帳密。HTTPS 經 proxy 的 CONNECT 轉送，proxy 看不到 token。TLS 攔截式的 proxy 需要系統信任它的根憑證，這一點寫在 README。`use_env_proxy` 為假時一律直連；測試的 `Settings` 都設為假，避免開發機的 proxy 設定把請求送離測試 server。
  - **期限範圍**：`HttpClient.within(deadline)` 是一個 async context manager。範圍內的每個請求，總時間上限取 `http_total_timeout_seconds` 與到 `deadline` 的剩餘時間（以 `Clock.monotonic` 計）中較短的一個；`download` 的上限就是剩餘時間。剩餘時間已經用完時不送出請求，直接 raise `DeadlineExceeded`。CAD 流程用它讓所有步驟共用一個期限（見 `CadService`）。
    - **以 task 為單位**：期限存在一個 `ContextVar`，不存在 `HttpClient` 的欄位。並行的工具呼叫各在自己的 task 中，彼此的期限互不影響；在範圍內建立的 task 繼承建立當時的期限。需要不受期限限制的工作（`AuthSession` 的續期）在自己的 task 開始時進入 `without_deadline()`，範圍內的請求不受任何期限限制。
    - **節流等待之後再檢查**：保留到的時段已經在期限之後時不等待，直接 raise `DeadlineExceeded`；等到時段之後、送出之前再檢查一次剩餘時間。
    - **進行中的請求**：`within` 不另設計時器取消呼叫者的 task。期限只在兩個地方生效：送出前的檢查（以 `Clock.monotonic` 計），以及送出時把 aiohttp 的總逾時設為剩餘時間（較短時）——這個逾時由 aiohttp 以真實時間計，到期時那個請求被中止並 raise `DeadlineExceeded`。所以在受控時鐘下推進時間不會中止已經送出的請求，只會讓下一個請求在送出前 raise `DeadlineExceeded`。不經 `HttpClient` 的等待（例如等待續期 task）不受期限影響。
  - **轉址一律不跟隨**：呼叫端讀 `location`（CADENAS／SMC 的 302 就是結果）。
  - **逾時**：每個請求都有 `http_connect_timeout_seconds` 的連線上限與 `http_total_timeout_seconds` 的總時間上限；在 `within` 範圍內再受剩餘時間限制（見上）。因剩餘時間用完而中止的請求 raise `DeadlineExceeded`，其他逾時是 `UpstreamError`。逾時不自動重試。
- **錯誤分類**（定義在 `api` 的錯誤型別中，所有層共用）：
  - `Blocked(host, kind, until)`：只有 HTTP 403 且內容是 HTML（`Content-Type` 含 `html`，或 body 去掉開頭空白後、不分大小寫以 `<!doctype html` 或 `<html` 開頭；以 `<` 開頭的 XML 錯誤回應不算）才是 bot 封鎖。`kind` 是 `cloudflare`（有 `cf-mitigated: challenge` header 或 Cloudflare 挑戰頁內容），否則是 `akamai`。
    - 觸發後以一次 `update` 把該主機的 `blocked_until` 與 `blocked_kind` 寫進共用狀態。
    - 不是 HTML 的 403（例如 JSON 錯誤）是 `UpstreamError`，不寫入冷卻，也不影響之後的請求。
    - 任何行程在 `blocked_until` 之前對該主機的請求都不送出，直接 raise 同一個 `Blocked`。
  - `RateLimited(retry_at)`。
  - `UpstreamError(host, status, detail)`：連線失敗、逾時、非預期的狀態碼（含非 HTML 的 403）、`download` 超過 `max_bytes`（不留下目的檔與暫存檔）。
  - `DeadlineExceeded`：`within` 範圍的期限已到（CAD 流程逾時）。
  - `ApiError(code, message)`：MISUMI 的 `errorList`，由 `MisumiApi` 解析產生。
  - `AuthRejected`：MISUMI 拒絕請求中的 session（`errorList` 的 sessionId 錯誤，例如 `API000100`，或價格 API 回 401）。由 `MisumiApi` 分類，`AuthSession.with_session` 處理。
- **節流**：全域一個 `Throttle`，所有主機共用。CADENAS 規則檔的快取命中不經過 `HttpClient`，所以不計入。
- **Dependencies:** aiohttp、config。

### api — `MisumiApi` 與 CAD 服務 client
- **Purpose:** 把 MISUMI 與 CAD 服務的端點變成有型別的方法，回應在這裡解析成本專案的資料形狀（Data Models）。
- **Interfaces（型錄與價格，facts §2–§4）:**
  ```python
  class MisumiApi:
      def __init__(self, http: HttpClient, hosts: HostTable): ...
          # 不擁有 http（由 main 建立與關閉）；hosts = HostTable.from_settings(settings)，所有網址經 hosts.url(host, path) 組出（host 是 Host 成員）
      async def suggest_part_numbers(self, keyword: str, count: int) -> list[PartNumberHit]: ...
      async def search_types(self, part_number: str) -> list[SeriesSummary]: ...
      async def search_series(self, q: SeriesQuery) -> SeriesPage: ...
      async def category_tree(self, category_code: str | None) -> list[Category]: ...  # categoryLevel=2
      async def series_detail(self, series_code: str) -> SeriesDetail: ...
      async def search_part_numbers(self, q: PartNumberQuery, session: SessionToken | None) -> PartNumberPage: ...
      async def check_price(self, lines: list[PriceLine], session: SessionToken | None) -> PriceQuote: ...
      async def cad_preview(self, ref: CadRef) -> CadInfo: ...
      async def cad_download_info(self, ref: CadRef, session: SessionToken) -> CadInfo: ...
      async def add_cad_log(self, entry: CadLogEntry, session: SessionToken) -> None: ...
      # auth（facts §5.5、§5.6.1–5.6.2）
      async def auth_login(self, login_id: str, password: str) -> LoginGrant: ...   # 帳密錯誤是 ApiError（API001100／API000100），由 AuthSession 判讀
      async def auth_check(self, session: SessionToken) -> str:  # 回傳 userCode；被拒絕 raise AuthRejected
      async def auth_refresh(self, refresh_token_hash: str, *, now: datetime) -> LoginGrant: ...   # now：呼叫者時鐘的當下時間，用來把時間戳形式的效期換成秒；400 invalid_token raise AuthRejected；200 而本文沒有可辨識的 token 欄位是 UpstreamError
      async def auth_logout(self, session: SessionToken) -> None: ...            # 401 視為成功
  ```
- **型錄方法的端點**（facts §2、§3；角色見 `Host`）：全部是 `catalog` 角色的 GET，每個請求都帶 `applicationId` 與 `lang=CHI`。下表的「契約參數」是方法輸入對應到的 query 參數，假服務以路徑加這些參數辨識請求；其他固定參數（`field`、`sort`、`discontinuedProductFlag`、`specSortFlag`、`allSpecFlag` 等，facts 中的值）定義在 `api.endpoints`，不屬於契約。
  | 方法 | 路徑 | 契約參數 |
  |---|---|---|
  | `suggest_part_numbers` | `/api/v1/partNumber/suggest` | `keyword`、`count` |
  | `search_types` | `/api/v1/type/search` | `partNumber` |
  | `search_series` | `/api/v1/series/search` | `keyword` 或 `categoryCode`、`page`、`pageSize`（固定 20，`SERIES_PAGE_SIZE`）、規格篩選 `<specCode>=<值1,值2>`（同欄多值以逗號表示 OR） |
  | `category_tree` | `/api/v1/category/search` | `categoryLevel=2`、`brandModeFlag=0`，指定節點時加 `categoryCode` |
  | `series_detail` | `/api/v1/series/search` | `seriesCode`、`field=@detail`（與 `search_series` 同路徑，以 `seriesCode` 與 `field=@detail` 區分） |
  | `search_part_numbers` | `/api/v1/partNumber/search` | `seriesCode`；有型號時 `partNumber`；規格 `<specCode>=<代碼>`、數值 `<specCode>=<數值字串>`；帶 session 時 `sessionId` |
  - 不存在的系列：`series_detail` 的回應沒有 `totalCount`（鍵只有 `specList`、`seriesList`、`currencyCode`），所以以 `seriesList` 是否為空判斷：為空時 raise `ApiError("series_not_found")`。不存在系列的 `partNumber/search` 回應沒有 `totalCount` 與 `seriesList`，`partNumberList`、`partNumberSpecList`、`cadIdList` 都是空的（存在的系列一定帶 `totalCount`）；`search_part_numbers` 只在查詢不帶任何規格與型號、且 `totalCount` 缺少或為 0 時，才解讀為 `series_not_found`；帶了規格時照常回傳 `totalCount == 0` 的 `PartNumberPage`，由工具層判定為 `no_match`（R7.9）。帶了 `partNumber` 而 `totalCount:0` 時無法分辨是系列還是型號不存在，所以工具層再打一次 `series_detail`：系列不存在 → `series_not_found`；系列存在 → `ApiError("part_number_not_found")`。不存在的分類是 `ApiError("category_not_found")`（見「分類樹」）。這三個代碼都經 `error_response` 的 `ApiError` 對應（`code` 欄位），訊息建議以 `search_parts`／`get_series` 確認。
- **auth 方法的回應分類**：
  - `auth_login`：`catalog` 角色的 `POST /api/v1/auth/login`，body `{loginId, password}`；回應的 `errorList` 轉成 `ApiError`（帳密錯誤的代碼由 `AuthSession` 判讀，`auth_login` 本身不分類）；成功回應缺 `sessionId` 或 `refreshTokenHash` 是 `UpstreamError`。登入回應沒有效期，`LoginGrant.expires_in` 為 `None`。密碼只放在這個請求的 body，不寫進 log（請求 log 不含 body）。
  - `auth_check`：HTTP 400（不論有沒有 `errorList`）、401、回應有 `errorList`，或成功回應中沒有 `userCode`，都是 session 被拒絕，raise `AuthRejected`。這個端點只用來確認 session：未登入時它回 400（facts §5.1、§10 第 17 項），請求只帶 `sessionId` 與固定參數，沒有其他會造成 400 的輸入，所以不另外區分錯誤代碼。其他非 2xx、不是 JSON 物件的回應與網路錯誤是 `UpstreamError`。
  - `auth_refresh`：HTTP 400（`invalid_token`）是 MISUMI 明確拒絕這個 refresh hash，raise `AuthRejected`；這是唯一會清除登入的續期回應。其他非 200 狀態、不是 JSON 物件的回應與網路錯誤是 `UpstreamError`。
    - **200 的本文**（facts §5.6.1）：實際的鍵是 snake_case，`access_token`、`access_token_key`、`expires_in`、`refresh_token`、`refresh_token_hash`。`parse_refresh_grant`（`api/parsing.py`）逐欄讀取，每一欄先讀 snake_case、沒有時退回早期讀碼記下的 camelCase：新的 session（access token）取 `access_token_key`，否則 `accessTokenKey`；新的 refresh hash 取 `refresh_token_hash`，否則 `refreshTokenHash`；效期取 `expires_in`，否則 `expiresIn`。session 與 refresh hash 欄的值要是非空字串才算有。
    - **效期的換算**：效期欄接受整數或只含數字的字串（例如 `"3600"`，轉成整數；布林值不算）。實際的 `expires_in` 是到期時刻的 Unix 時間戳（秒），不是剩餘秒數（facts §5.6.1、§10 第 16 項）；為了相容早期讀碼記下的秒數寫法，兩種都接受，以數值大小分辨：值大於或等於 1,000,000,000 時是時間戳，小於這個值時就是秒數（效期 = 值）。時間戳以 MISUMI 自己的時間換算，不受本機時鐘偏差影響：效期 = 值 − 基準時刻的 Unix 秒數，差值捨去小數，基準時刻是回應的 `Date` 標頭（HTTP 日期，以 UTC 解讀）；沒有 `Date` 標頭或無法解析時，基準時刻改用 `now`。`now` 是 `auth_refresh` 的參數，由呼叫者 `AuthSession` 從注入的 `Clock` 取得後傳入（續期第 4 步）；`parse_refresh_grant(resp, body, now)` 從 `resp.headers` 讀 `Date`，不自己讀時鐘，所以 `api` 不需要持有 `Clock`。換算後的效期要是 600 到 86400 秒（10 分鐘到一天）之間：下限高於 `AuthSession` 的續期提前量（`REFRESH_MARGIN_SECONDS` 300 秒），以免剛續期的 session 一寫回就又落在續期範圍內而反覆續期；上限一天，以免一個異常的值讓保存的 session 長期被當成有效。時間戳已經過去、離基準時刻不到 600 秒或超過一天，或秒數不在這個範圍，都視為不能用。兩種寫法都沒有或都不能用時，續期仍然成功，效期取 1 小時（MISUMI 前端同樣以登入時刻加 1 小時計算到期時間，facts §5.5），並記一則只列頂層鍵名稱的 WARNING。所以成功時回傳的 `LoginGrant.expires_in` 一定是整數，而且是換算後的剩餘秒數（不是時間戳）。剩下的偏差：有 `Date` 時，到期時間只差在 `Date` 的秒級精度與捨去的小數（各不到 1 秒）以及請求的往返時間（從送出前的 `now` 算起，所以只會提早）；沒有 `Date` 時，本機時鐘比 MISUMI 快多少，到期時間就提早多少，慢多少就延後多少。延後的部分由 300 秒的續期提前量吸收；超過它時，第一個被 MISUMI 拒絕的請求經 `with_session` 續期一次（「續期失敗的處理」）。
    - **哪一個是 session 的值**：本文同時有 `access_token` 與 `access_token_key`；session 值是 `access_token_key`，下一次續期要送的是 `refresh_token_hash`，兩者都已以真實登入的強制續期確認（facts §10 第 28 項）。續期流程中緊接著的 `auth_check`（`AuthSession` 續期的第 4 步）仍以這個值確認 session，以防回應的意義日後改變：取到的值不是 session 時 MISUMI 對 `auth_check` 回 400，分類為 `AuthRejected`，`AuthSession` 在鎖內刪除 `session.json`（「續期失敗的處理」），所以結果是看得見的「尚未登入、請重新 `login`」，不會把取錯的值寫回 `session.json`。只有 `auth_check` 連線失敗或逾時時，輪替後的值會在未經確認的情況下寫回（同一節的第二種情況）；之後第一個使用它的請求被拒時，`with_session` 續期一次，仍被拒就是 `NotLoggedIn`。
    - **本文形狀無法辨識**：200 的 JSON 物件中兩種寫法的 session 欄都沒有，或有 session 欄而兩種寫法的 refresh hash 欄都沒有時（沒有可以寫回的新 token 與 hash），是回應格式改變，不是 MISUMI 拒絕：記一則 WARNING，內容只列回應頂層的鍵名稱（依字母排序，不含任何值），然後 raise `UpstreamError`。`session.json` 因此保留（R2.3 的「續期沒有完成」）；這次續期若已讓舊的 refresh hash 失效，之後的續期會收到 400 而依明確拒絕清除，由真人重新登入。WARNING 的分類與記錄在 `MisumiApi.auth_refresh`（`api/misumi.py`），欄位的讀取在 `parse_refresh_grant`。
  - `auth_logout`：HTTP 401 表示 session 已經無效，登出的目的已達成，視為成功；其他非 2xx 依 `errorList` 轉成 `ApiError`，否則 `UpstreamError`。
- **Interfaces（CAD 服務）:**
  ```python
  class RapidDesignClient:   # facts §5.6.5
      def __init__(self, http: HttpClient, hosts: HostTable): ...
      async def request_cad(self, brand_code: str, product_code: str, series_code: str,
                            format_type: str, user_id: str) -> RdTicket: ...
      async def inquire(self, reception_code: str, series_code: str) -> RdStatus: ...
          # series_code 只用來組 Referer

  class CadenasClient:       # facts §5.6.6；所有請求都是 cadenas 角色（Host.CADENAS）
      def __init__(self, http: HttpClient, hosts: HostTable): ...
      @property
      def host(self) -> str: ...                                          # 實際呼叫的主機（含埠），套用 host_overrides 之後；UpstreamError 的 host
      async def fetch_static(self, path: str) -> StaticFile | None: ...  # path 以 / 開頭；404 → None
      async def validate_vars(self, prj: str, vars: Mapping[str, str]) -> CadenasValidation: ...  # test.vbs；prj 不含開頭的 /
      async def generate(self, part: str, format_code: str) -> str: ...  # 回傳 download.xml 的絕對網址（取自 302 Location 的 xmlfile）
      async def download_xml(self, url: str) -> CadOrder: ...

  class WebAssistantClient:  # facts §5.6.7；api/webassistant.py；所有請求都是 webassistants 角色（Host.WEBASSISTANTS）
      def __init__(self, http: HttpClient, hosts: HostTable): ...
      @property
      def host(self) -> str: ...                                          # 實際呼叫的主機（含埠），套用 host_overrides 之後；UpstreamError 的 host
      async def resolve_part(self, endpoint: WebAssistantEndpoint, part_number: str) -> str | None: ...  # 零件字串（varset 解碼一次）；body 空 → None
      async def generate(self, endpoint: WebAssistantEndpoint, part: str, format_code: str) -> str: ...  # download.xml 的絕對網址（取自 302 Location 的 xml）
      async def download_xml(self, url: str) -> CadOrder: ...
  ```
  `WebAssistantEndpoint`（`api.models`）是一個製造商在 webassistant 上的請求參數：`firm`（`"smc_jp"`）、`entry_script`（`"$CADENAS_DATA/23d-libs/smc_jp_assistant/entry.vbb"`）、`cname`（`"smc_jp"`）、`server_type`（`"SUPPLIER_EXTERNAL_smc_jp"`）。client 收這個 api 層的型別，不收 `cad` 的 `WebAssistantFirm`，因為 `api` 不 import `cad`（steering structure.md 的依賴方向）；`WebAssistantFirm` 持有一個 `WebAssistantEndpoint`。
  `CadOrder` 是 download.xml 的解析結果：`zip_url | None`、`message | None`、`parts: tuple[OrderPart(nb, cad_format, file_names, root_file), ...]`。`message` 存在或 `zip_url` 缺少時，呼叫端視為失敗，即使 HTTP 狀態是 200。
- **CADENAS 的端點**（facts §5.6.6）：全部是 `cadenas` 角色的 GET，網址經 `hosts.url(Host.CADENAS, path)` 組出。不送 `Authorization`、cookie、`sessionId` 或 `userId`，也不送 `Origin`／`Referer`；只有 `HttpClient` 固定的 `User-Agent`、`Accept-Language`。假服務以 method、路徑與下表的契約參數辨識請求；固定參數的值定義在 `api.endpoints`，不屬於契約（假服務不以它們比對）。
  | 方法 | 路徑 | 契約參數 | 固定參數 |
  |---|---|---|---|
  | `fetch_static(path)` | 呼叫端給的 `path`（`/23d-libs/misumi_schematic/vona/...`，見 `CadenasProvider` 的路徑） | 無 | 無 |
  | `validate_vars` | `/cgi-bin/vbshtmlcgi.cgi` | `prj`（呼叫端給的值，不含開頭的 `/`）；`vars` 的每一項一個 `vars[<K>]=<V>`（依 `vars` 的順序；假服務看到的是解碼後的參數名 `vars[TB]`） | `script=$CADENAS_DATA/23d-libs/misumi_jp/service/v1/vbx/test.vbs`、`catalog=misumi` |
  | `generate` | `/cgi-bin/cgi2pview.exe` | `cgiaction=download`、`format`（= `format_code`）、`part`（= 零件字串原文） | `downloadflags=ZIP`、`firm=misumi`、`language=taiwanese`、`ok_url=https://tw.misumi-ec.com/vona2/cad-download/cadenas.html?xmlfile=<%download_xml%>` |
  | `download_xml(url)` | `url` 照原樣（`generate` 的回傳值） | 無 | 無 |
  - 參數經 aiohttp 照一般規則編碼（`[`、`]`、`{`、`}`、`$` 等以 `%XX` 送出）。CADENAS 是否接受編碼後的 `vars%5B…%5D` 與 `part`，由任務 7.5 的錄製確認（test.vbs 以和 `HttpClient` 相同的編碼送出），結果寫回 facts §5.6.6；`generate` 的編碼留到 Phase 11 的 live 案例（T-84）確認。
  - 非 2xx（`fetch_static` 的 404、`generate` 的 302 除外）是 `UpstreamError`；HTML 的 403 由 `HttpClient` 分類為 `Blocked`。
- **`fetch_static` 的解析**：200 → `StaticFile(text, max_age_seconds)`。`text` 依回應的 charset 解碼（沒有時 UTF-8，同 `HttpResponse.text()`）。`max_age_seconds` 取自 `Cache-Control` 的 `max-age=<N>` 指令（不分大小寫、逗號分隔的任一項）；沒有這個 header、沒有 `max-age`、`N` 不是正整數，或同時有 `no-store`／`no-cache` 時為 `None`。404 → `None`。其他狀態是 `UpstreamError`。
- **`validate_vars` 的解析**：回應本文不論 `Content-Type` 都以 JSON 解析；不是 JSON 物件時 `UpstreamError`。
  - `prj_ok`：`prjOK` 是 `1` 或 `"1"` 時為真，其他（含缺少）為假。
  - `lina`：`LINA` 是非空字串時取它，否則 `None`。
  - `tbl_vars`：`tblVars` 的每一項依回應中的順序；值的字串化與 facts §5.6.6 的 JS 字串化相同：字串照原樣；整數值的數字（`12`、`12.0`）不帶小數點（`"12"`）；其他數字取最短的十進位表示（`2.5` → `"2.5"`）；`null` → `""`；`true`／`false` → `"true"`／`"false"`。`prj_ok` 為真而 `tblVars` 不是物件，或任一值是陣列或物件時，`UpstreamError`。`prj_ok` 為假時不解析 `tblVars`，`tbl_vars` 一律為空（伺服器拒絕的 vars 沒有可用的正規化結果）。
  - client 不判斷 `prj_ok` 與 `lina` 的意義，由 `CadenasProvider` 判斷。
- **`generate` 的解析**：只接受 302（非 302 是 `UpstreamError`）。之後的判斷交給共用的 `resolve_redirect_target(resp.location, "xmlfile", hosts, Host.CADENAS)`（見下方「redirect 與 download.xml 的共用函式」），回傳值就是 download.xml 的絕對網址。download.xml 與 zip 一定在 CADENAS 主機上（facts §5.6.6），回應中的網址不能讓 client 改向其他主機送請求；測試的假服務回傳指向自己的網址，所以同主機檢查在測試中成立。
- **redirect 與 download.xml 的共用函式**（`api` 層；`CadenasClient` 與 `WebAssistantClient` 都用它們，不各自寫一份）：
  - `query_value(url: str, name: str) -> str | None`（`api/parsing.py`）：`url` 的 query 中第一個 `name` 參數，解碼一次（`parse_qsl`，保留空值）；沒有這個參數時 `None`，有但為空時回 `""`。`url` 可以是相對網址。`Web2CadProvider` 讀製造商網址的 `info` 也用它。
  - `resolve_redirect_target(location: str | None, param: str, hosts: HostTable, host: Host) -> str`（`api/parsing.py`）：`value = query_value(location, param)`。`location` 為 `None`／空、`value` 為 `None` 或空字串 → `UpstreamError`。`value` 是絕對網址（有 scheme）時，scheme 必須是 `http`／`https`，且 scheme 與 host（含埠，不分大小寫）必須等於 `hosts.url(host, "/")` 的（套用 `host_overrides` 之後），相同時照原樣回傳，不同時 `UpstreamError`；以單一 `/` 開頭（root-relative）→ `hosts.url(host, value)`；其他相對路徑（不以 `/` 開頭）與 `//other.example/...` 這種沒有 scheme 的網路路徑都是 `UpstreamError`。所有 `UpstreamError` 都是 `UpstreamError(<實際呼叫的主機（含埠）>, 302, <說明>)`。
  - `fetch_download_xml(http: HttpClient, url: str) -> CadOrder`（`api/download_xml.py`）：`GET url`，非 200 是 `UpstreamError(<url 的 host>, status, ...)`；200 時 `parse_download_xml(body, url)`，`ValueError` 轉成 `UpstreamError(host, 200, "unusable download.xml: ...")`。兩個 client 的 `download_xml(url)` 都只呼叫它。
  - `retry_not_found(clock: Clock, url: str, fetch: Callable[[], Awaitable[T]], *, deadline: float | None) -> T`（`api/download_xml.py`）：CAD 服務的 download.xml 與 zip 在產生請求（302）剛回來時偶爾短暫回 404（facts §5.6.6）。CADENAS 與 SMC 的這兩種 GET 都是同一套 CADENAS PARTserver 的 `partserver/preview/<orderNo>/` 路徑，所以兩個 provider 的 download.xml 與 zip 的 GET 都經這一個函式，規則與常數只在這裡：
    - `fetch` 是一次 GET（`lambda: client.download_xml(xml_url)` 或 `lambda: http.download(zip_url, dest, max_bytes=...)`），`url` 只用於 log。`fetch` raise `UpstreamError` 且 `status == 404` 時重試；其他例外（其他狀態碼、連線錯誤與逾時、`Blocked`、`DeadlineExceeded`）照舊立即傳出。
    - 最多送 `NOT_FOUND_ATTEMPTS = 3` 次（第一次加 2 次重試），每次重試前 `await clock.sleep(NOT_FOUND_RETRY_SECONDS)`（1.0 秒）。
    - 期限：`deadline` 是 keyword-only 的必要參數（`Clock.monotonic` 的時刻），兩個 provider 都傳 `job.deadline`，與 SMC 輪詢判斷停止的是同一個值。每次等待之前，`deadline` 不是 `None` 且 `clock.monotonic() + NOT_FOUND_RETRY_SECONDS > deadline` 時不等待也不重試，直接 raise 這次的 404 `UpstreamError`；`None` 表示沒有期限，只受次數限制。函式不從其他地方推得期限，所以呼叫端一定明確寫出它依的是哪個期限。`fetch` 的請求照常經 `HttpClient`，受節流與 `within` 的總時間限制（CAD 流程以 `within(job.deadline)` 包住，見 `CadService`），所以兩道限制來自同一個 `job.deadline`。
    - 每次重試前記一則 WARNING：主機、路徑與第幾次重試（例如 `misumi-configurator-jp.partcommunity.com returned 404 for /partserver/preview/<orderNo>/download.xml, retry 1 of 2`）；路徑不含 query，記法與 `HttpClient` 的請求 log 相同，經 log 的 redaction filter。
    - 3 次都是 404 時 raise 最後一次的 `UpstreamError`（與沒有重試時同樣的錯誤，`CadService` 包成 `CadStepFailed`）。
    - `HttpClient` 本身對所有請求都不自動重試；這個重試只在呼叫端明確經過這個函式時發生。
- **`download_xml` 與 download.xml 的解析**（`api/download_xml.py` 的 `parse_download_xml(body: bytes, xml_url: str) -> CadOrder`，Phase 8 的 `WebAssistantClient.download_xml` 共用）：`download_xml` 以 GET 取 `url`，非 200 是 `UpstreamError`，200 時交給解析函式；解析函式遇到下列情況 raise `ValueError`，client 轉成 `UpstreamError(host, status, ...)`。
  - 以 `xml.etree.ElementTree` 解析；含 `<!DOCTYPE` 的文件不解析（不處理實體展開），直接視為錯誤；不是合法 XML 也是錯誤。
  - `message`：任一個 `MESSAGE` 元素（任何深度）的文字去掉前後空白後非空時取第一個，否則 `None`。
  - `zip_url`：第一個文字非空的 `ZIPFILE` 元素。它必須是單一檔名（不含 `/`、`\`、控制字元，不是 `.`／`..`），否則是錯誤；`zip_url` = 以 `xml_url` 所在目錄為基底接上這個檔名（URL 編碼），所以 zip 與 download.xml 在同一主機、同一目錄（facts：`PC/partserver/preview/<orderNo>/<ZIPFILE>`）。沒有 `ZIPFILE` 時 `None`。
  - `parts`：每個 `PART` 元素（文件順序）一筆：`nb` = `NB` 的文字（去掉前後空白，空時 `None`）；`cad_format` = `CADFORMAT` 的文字（空時 `None`）；`file_names` = 該 `PART` 內所有 `FILENAME` 的文字（依順序、去掉空的）；`root_file` = 第一個帶屬性 `ROOT="1"` 的 `FILENAME` 的文字，沒有時 `None`。
  - 呼叫端的判斷：`message` 非 `None` → 失敗；`message` 為 `None` 而 `zip_url` 為 `None` → 尚未完成（CADENAS 是同步產生，所以 `CadenasProvider` 把它當成失敗；SMC 會重抓，見 `Web2CadProvider`）。
- **CADENAS 的值不進 log**：vars、`tblVars`、零件字串與規則檔內容都不寫進任何 log 訊息。它們只出現在 query 中，而 `HttpClient` 的請求 log 本來就不含 query；`CadenasClient` 與 `CadenasProvider` 自己的 log 也只記主機、路徑、型號與結果。這些值不是機密，不登記 redaction；不寫進 log 是因為它們只對除錯有意義，而規則檔是 MB 級的外部程式碼。
- **webassistant 的端點**（facts §5.6.7）：網址一律經 `hosts.url(Host.WEBASSISTANTS, path)` 組出（`download_xml` 例外，照原樣用 `generate` 的回傳值）。`resolve_part` 與 `generate` 是 `application/x-www-form-urlencoded` 的 `POST`（`HttpRequest.form`），沒有 query 參數。不送 `Authorization`、cookie、`sessionId`、`userId`、`vonaid`，也不送 `Origin`／`Referer`；只有 `HttpClient` 固定的 `User-Agent`、`Accept-Language`。假服務以 method、路徑與下表的契約欄位辨識請求；固定欄位的值定義在 `api.endpoints`，不屬於契約（假服務不以它們比對）。
  | 方法 | method 與路徑 | 契約欄位（form） | 固定欄位（form） |
  |---|---|---|---|
  | `resolve_part` | `POST /cgi-bin/vbshtmlcgi.exe` | `script`（= `endpoint.entry_script`）、`cname`（= `endpoint.cname`）、`orderno`（= `part_number` 原文） | `language=english`、`shortcut=format`、`from=VONA_web`、`id=`、`treeStatus=`（後兩者是空字串） |
  | `generate` | `POST /cgi-bin/cgi2pview.exe` | `cgiaction=download`、`firm`（= `endpoint.firm`）、`server_type`（= `endpoint.server_type`）、`format`（= `format_code`）、`part`（= 零件字串原文） | `downloadflags=zip`、`language=english`、`ok_url=/23d-libs/<endpoint.firm>_assistant/webassistant/evalxml.html?xml=<%download_xml%>` |
  | `download_xml(url)` | `GET <url>`（照原樣） | 無 | 無 |
  - `ok_url` 由 `api.endpoints` 依 `firm` 組出；`<%download_xml%>` 是伺服器替換的佔位字串，原樣送出。
  - **`resolve_part` 的解析**：非 200 是 `UpstreamError`（HTML 的 403 由 `HttpClient` 分類為 `Blocked`）。200 時：
    - body 是 0 位元組，或只有空白 → `None`（facts：型號不存在時 HTTP 200、body 長度 0）。
    - 否則依回應的 charset 解碼（沒有時 UTF-8，同 `HttpResponse.text()`），以標準函式庫的 `html.parser` 找第一個 `name` 屬性等於 `varset` 的 `<input>` 元素（屬性順序、單或雙引號、標籤名大小寫都不影響；屬性值的 HTML 實體由解析器還原，例如 `&amp;` → `&`），取它的 `value` 屬性，再以 `urllib.parse.unquote` 做**一次** percent 解碼（`%7B%24CADENAS_DATA` → `{$CADENAS_DATA`；`%257B` → `%7B`，不再解第二次；`+` 不轉成空白），結果就是零件字串。
    - body 非空但沒有這個元素、或 `value` 缺少、或解碼後是空字串 → `UpstreamError(host, 200, "webassistant response has no varset")`：伺服器回了東西但不是預期的表單，是網站改版，不是型號不存在。
    - client 不檢查零件字串的內容（不比對型號、不解析 `{K=V}`）；型號的判斷在 `Web2CadProvider`。
  - **`generate` 的解析**：只接受 302（非 302，包括缺 `server_type` 時伺服器回的 401，是帶狀態碼的 `UpstreamError`）。之後交給 `resolve_redirect_target(resp.location, "xml", hosts, Host.WEBASSISTANTS)`：`Location` 本身可以是相對網址（`/23d-libs/.../evalxml.html?xml=...`），只讀它的 query；同主機規則與 CADENAS 相同，download.xml 與 zip 一定在 webassistant 主機上（facts §5.6.7）。
  - **`download_xml`**：`fetch_download_xml(http, url)`（與 `CadenasClient.download_xml` 共用）。`zip_url` 因此與 download.xml 同主機同目錄。`message`、`zip_url` 的意義由呼叫端判斷（見 `Web2CadProvider`）。
  - **webassistant 的值不進 log**：零件字串（varset 與 `part`）與 HTML 本文都不寫進任何 log 訊息；它們只出現在 form body 中，而 `HttpClient` 的請求 log 本來就不含 body。`WebAssistantClient` 與 `Web2CadProvider` 自己的 log 只記主機、路徑、型號與結果。理由同 CADENAS：不是機密，不登記 redaction。
- **分類樹**（facts §3.1.1）：`category_tree` 送 `categoryCode=<code>&categoryLevel=2&brandModeFlag=0`，回傳該節點加上直接子分類；不帶 code 時回頂層分類各自加上子分類。
  - `categoryLevel` 是回傳樹的深度上限，不是「第幾層」。
  - 最底層的判斷：在 `categoryLevel=2` 的回應中，該節點的 `childCategoryList` 為空。`specSearchFlag` 不能用來判斷。
  - 不存在的代碼回 `totalCount:0`，解析為 `ApiError("category_not_found")`。
- **規格縮小的參數形狀**（facts §3.3.1–§3.3.3）：
  - 規格值以 `<specCode>=<specValue 代碼>` 送出，`specCode`／`specValue` 取自 `partNumberSpecList`，包括 `childSpecValueList` 的子值。同欄多值以逗號表示 OR。
  - `typeCode` 是一個虛擬規格欄，送法相同。
  - 數值欄與加工選項（`numericSpec`，在 `partNumberSpecList` 或 `alterationSpecList` 中）以 `<specCode>=<數值字串>` 送出。
  - `PartNumberPage` 帶出 `completeFlag`、`guideCount`／`maxGuideCount`、各欄的 `selected`／`hidden` 標記與 `numericSpec` 的範圍及 echo 的 `specValue`。
  - 參數形狀只存在 `api.endpoints`。
- **MISUMI 在這裡不驗證輸入**：不合法的值、超出範圍的數值都回 HTTP 200 加 `totalCount:0`，或者被靜默忽略，不會有 `errorList`。所以驗證由 `tools` 依據未縮小的基礎回應自己做（見 `resolve_part_number`），`MisumiApi` 只如實解析。
- **`check_price` 的請求**（facts §4、§5.6.3）：`price` 角色的 `POST /price-delivery-calculation/v1/sales-price-delivery/check`，沒有 query 參數（不帶 `applicationId`、`lang`）。假服務以 method、路徑、`Authorization` header 與 body 的 `detailList` 辨識請求。
  - Header：`Content-Type: application/json`、`X-Client-Program: TW_EC`、`X-Language-Code: CHI`（`api.endpoints.CLIENT_HEADERS`）。帶 session 時另加 `Authorization: Bearer <session token>`；`session` 為 `None` 時不送 `Authorization` header。
  - Body：`{"detailList": [{"inputProductCode": <part_number>, "qty": <qty>, "brandCode": <brand_code>}, ...], "useSlideFlag": "1"}`。每個 `PriceLine` 依輸入順序一筆；`brand_code` 為 `None` 時那一筆不含 `brandCode` 這個 key。`qty` 是 JSON 整數。`useSlideFlag` 是網站送的固定值，定義在 `api.endpoints`，不屬於契約（假服務不以它比對）。
- **`check_price` 的回應解析**：
  - 回應的 `detailList` 每筆以 `lineNumber`（從 1 起算，對應請求的第幾筆）對回輸入的 `PriceLine`；`PriceQuote.lines` 依輸入順序排列，與輸入一樣多筆。
  - 欄位對應（字串的金額與比率轉成 `Decimal`；缺少、`null` 或空字串時為 `None`）：
    | `PriceLineResult` | 回應欄位 |
    |---|---|
    | `qty` | 該筆的 `qty` |
    | `unit_price` | `salesPrice.salesUnitPrice` |
    | `unit_price_incl_tax` | `salesPrice.salesUnitPriceIncludingTax` |
    | `amount` | `salesPrice.salesAmount` |
    | `unit_price_before_discount` | `salesPrice.salesUnitPriceBeforeDiscount` |
    | `discount_rate` | `salesPrice.discount.discountRate`，沒有時取該筆的 `discount.discountRate`（facts §5.6.3 沒有記錄 `discount` 的位置；匿名錄製的 `discount` 在 `salesPrice` 下、只有 `couponApplicableFlag`、`productCustomerDiscountType`，沒有 `discountRate`）；兩處都沒有時 `None` |
    | `days_to_ship` | `leadTime.actualShippingDays`（`leadTime` 為空物件時 `None`，例如超過可訂購數量的那一筆） |
    | `orderable_qty` | `trade.orderableQty` |
    | `messages` | 該筆 `errorMessageList` 的每一項一個字串，包含該項的 `code` 與 `message` 原文（例如 `"0523 超過可訂購數量"`；字串的確切組法不是契約，必須包含兩者） |
  - `PriceQuote.currency` 取自頂層的 `ccyCode`。
  - **MISUMI 的訊息屬於該筆**：某一筆有 `errorMessageList` 時，它只進該筆的 `messages`，其他筆照常解析，整個呼叫不失敗（R8.4）。頂層的 `errorMessageList` 在有可解析的 `detailList` 時附加到每一筆的 `messages`。
  - **型號不存在**：任何一個 `errorMessageList`（頂層或任一筆）出現代碼 `2737` 或 `CE7067`（兩者的訊息都是「無此型號規格。」，facts §4）時 raise `ApiError("price_part_not_found", <MISUMI 的訊息>)`，不回傳 `PriceQuote`。`CE7067` 是在那一筆的 `errorMessageList` 觀察到的（頂層為空）；`2737` 的位置沒有記錄。MISUMI 可能以任一個代碼、在任一個位置表示，所以兩個代碼都在頂層與每一筆檢查。
  - 頂層 `errorMessageList` 非空而回應沒有 `detailList`（或為空）時，以第一項 raise `ApiError(<code>, <message>)`。
  - HTTP 401 → `AuthRejected`（帶不帶 session 都一樣）。其他非 2xx 與不是 JSON 物件的回應是 `UpstreamError`；HTML 的 403 由 `HttpClient` 分類為 `Blocked`。
- **`check_price` 的 `brandCode`**：已知時就帶。是否必要由任務 4.3 的錄製步驟以匿名 HTTP 探測，結果寫在 facts §4（「`brandCode` 是否必要」）與 §10 第 24 項。網站的價格請求一律帶 `brandCode`，所以呼叫端沒提供時，`get_price` 不論探測結果都先以 `search_types` 取得（見 `get_price` 的請求順序）；探測結果只記錄事實，不改變這一版的行為。
- **CAD 資訊的端點**（facts §5.1、§5.4、§5.6.4、§5.6.5）：都是 `catalog` 角色，每個請求都帶 `applicationId` 與 `lang=CHI`（與型錄方法相同）。假服務以路徑加下表的契約參數辨識請求。
  | 方法 | method 與路徑 | 契約參數 | 身分 |
  |---|---|---|---|
  | `cad_preview` | `GET /api/v1/cad/preview` | `seriesCode`、`partNumber`、`cadId`（取自 `CadRef`） | 匿名：不帶 `sessionId` |
  | `cad_download_info` | `GET /api/v1/cad/download` | `sessionId`、`seriesCode`、`partNumber`、`cadId` | query 的 `sessionId` = session token |
  | `add_cad_log` | `POST /api/v1/cadLog/add`，JSON body | query `sessionId`；body 見下 | query 的 `sessionId` |
  - 三者都不送 `Authorization` header；`userId` 只屬於 RapidDesign 的同源 API（Phase 6），不送到這些端點。
  - 錯誤：sessionId 錯誤的 `errorList`（例如 facts §5.1 的 `API000100`）raise `AuthRejected`；其他 `errorList` 是 `ApiError`；非 2xx 且沒有 `errorList` 是 `UpstreamError`（與型錄方法共用同一個分類）。
- **`CadInfo` 的解析**（`cad_preview` 的 `dynamic3DCadPreviewList` 與 `cad_download_info` 的 `dynamic3DCadList` 同樣處理，下稱「動態清單」）：
  | `CadInfo` | 回應欄位 |
  |---|---|
  | `site_type` | `cadSiteType`（字串，例如 `"7"`）轉成整數；是 `CadSiteType` 的成員時為該成員，缺少、空字串、不是整數或不是已知值時為 `None` |
  | `has_dynamic_3d` | 動態清單非空 |
  | `parameter_map` | 動態清單第一筆的 `parameterMap`，值一律轉成字串；沒有時為空 |
  | `prj` | `parameter_map["prj"]`（CADENAS 是 prj 路徑，匿名 preview 的 WEB2CAD 是製造商網址，facts §5.6.6、§5.6.7）；沒有時 `None`。登入的 WEB2CAD `cad/download` 沒有 `prj` |
  | `firm` | `parameter_map["firm"]`，沒有或空字串時改取 `parameter_map["firmId"]`；兩者都沒有或為空時 `None`。匿名的 `cad_preview` 用 `firm`，登入的 `cad_download_info` 用 `firmId`（facts §5.6.7 的登入後形狀），兩個名稱指的是同一個製造商代碼 |
  | `vendor_url` | 製造商網址的原值：`parameter_map["web2cadUrl"]`（登入的 `cad/download` 才有）去掉前後空白後非空時用它；沒有時，`prj` 是 `http://`／`https://` 開頭的網址就用它；都沒有時 `None`。這是未過濾的原值（含 `vonaid`、`id` 等身分參數），對外一律經 `vendor_url_from` 重新組成 |
  | `format_versions` | `fileTypeList[].formatList[]` 的每一組（facts §5.6.4 的登入後形狀）：key 是該組的 `label`（例如 `"SolidWorks®"`、`"STEP"`），值是該組的選項 `FormatOption(label, format)`，依原順序。選項取自該組 `versionList` 中每個帶非空 `format` 的物件（`label` 缺少時為空字串）；`versionList` 為空或缺少、而該組自己帶非空的 `format` 時（例如 `{"label": "IGES", "format": "IGES", "versionList": []}`），是一個選項 `FormatOption(<組的 label>, <組的 format>)`。沒有 `label` 的組、沒有任何選項的組不列入。只讀 `fileTypeList`，不讀 `otherFileTypeList`；`cad_preview` 沒有這些欄位，所以為空 |
  | `fixed_3d_files` | `fixed3DCadList[].fileName`；`cad_preview` 沒有這個欄位，所以為空 |
  - `cad_preview` 與 `cad_download_info` 的回應都可以沒有動態清單（沒有 CAD 的型號）；這不是錯誤，解析成 `has_dynamic_3d=False` 的 `CadInfo`。
  - 製造商網址只從 `parameterMap` 與 `prj` 取：真實的登入回應中 `web2cadUrl` 在 `dynamic3DCadList[0].parameterMap` 內，不在回應頂層或清單項目的其他位置，所以不在其他位置尋找。測試的 SMC fixture 與假服務（`cad_download_*_synthetic.json`、`tests/fakes/webassistant.py` 的 `smc_cad_body`）依這個形狀建立：`parameterMap` 帶 `firmId` 與 `web2cadUrl`，不帶 `firm` 與 `prj`，頂層沒有 `web2cadUrl`。
- **`add_cad_log` 的 body**：`{"partNumber", "seriesCode", "brandCode", "cadId", "cadFormat": <fmt_code>, "cadProvider": <provider>, "unitPrice": <字串>, "daysToShip": <整數>}`，`unit_price`／`days_to_ship` 為 `None` 時那個 key 不送。網站的 body 含 `productId`、價格、`cadFormat`、`fileName` 等（facts §5.6.5），完整欄位未錄到（facts §10 第 26 項），Phase 11 以真實登入確認後調整（任務 11.1）；這只影響 MISUMI 的下載歷史，失敗只記 log（見 `CadService` 第 7 步）。2xx 視為成功。
- **認證拒絕的分類**：sessionId 錯誤的 `errorList`（`fieldList` 含 `sessionId`）與價格 API 的 401 一律 raise `AuthRejected`，不歸類為一般 `ApiError`。
- **價格的計價基礎**（facts §5.6.3）：`check_price` 依回應判斷，不依呼叫端有沒有帶 session。這條規則只寫在 `check_price`，`get_price` 與下載紀錄的查價都經過它。
  - 回應有 `customer` 區塊 → `PriceBasis.CUSTOMER`。「有 `customer` 區塊」是指頂層或 `detailList` 任一筆帶有非空的 `customer` 物件：facts §5.6.3 沒有記錄這個區塊的位置，Phase 11 以真實登入確認（facts §10 第 25 項，任務 11.1），所以兩個位置都接受。
  - 沒有帶 session → `PriceBasis.LIST`。
  - 帶了 session 但回應沒有 `customer` 區塊：回應只說明這次不是客戶價，不說明原因，可能是 session 無效，也可能是這個帳號本來就沒有客戶價。所以 `check_price` 以同一個 session 呼叫一次 `auth_check` 確認：
    - 通過 → `PriceBasis.LIST`，並設 `no_customer_pricing = True`（session 有效，這個帳號沒有客戶價）。
    - 這次 `auth_check` 就是一般的 `catalog` 角色 `GET /api/v1/auth/check?sessionId=<token>`（與登入時相同），不重送價格請求。有 `customer` 區塊或沒有帶 session 時不呼叫 `auth_check`。
    - 其他情況 `no_customer_pricing` 都是 `False`。
    - 被拒 → raise `AuthRejected`，交給 `with_session` 續期並重試。
  - 沒有 `customer` 區塊的回應在任何情況下都不會被標成客戶價。
- **RapidDesign 的同源 API**（`tw.misumi-ec.com/vona2/pc/system/api/*`，facts §5.3、§5.6.5）：`site` 角色（`Host.SITE`，已在 `Host` 中），JSON 的 `POST`，沒有 query 參數。
  | 方法 | 路徑 | body |
  |---|---|---|
  | `request_cad` | `/vona2/pc/system/api/cadDownload/` | `{"brandCode", "productCode", "formatType", "userId"}`（對應 `brand_code`、`product_code`、`format_type`、`user_id`） |
  | `inquire` | `/vona2/pc/system/api/cadSupplyInquiry/` | `{"request_code": <reception_code>}` |
  - Header：`Content-Type: application/json`、`Origin: https://tw.misumi-ec.com`、`Referer: https://tw.misumi-ec.com/vona2/detail/<series_code>/`，和網站一致。`Origin` 與 `Referer` 是固定的正式網址，不隨 `host_overrides` 改變（覆寫只作用在請求的網址）。不送 `Authorization`、cookie 或 `sessionId`：伺服器只看 `userId`（facts §5.6.5）。
  - **`request_cad` 的解析**：`status != "1"`（例如缺 `userId` 的 `"5"`）是 `UpstreamError`，不當成「處理中」；`status == "1"` 時 `receptionCode` 必須是非空字串，否則 `UpstreamError`。結果是 `RdTicket(reception_code, output_path)`；`outPutPath` 為空字串或缺少時 `output_path = None`（快取未命中，要輪詢）。
  - **`inquire` 的解析**：`status != "1"` 是 `UpstreamError`。`processing_status` 為 `"1"` → `RdStatus("1", outPutPath)`，此時 `outPutPath` 必須非空，否則 `UpstreamError`；`"0"` → `RdStatus("0", None)`（失敗）；其他值或缺少 → `RdStatus("2", None)`（處理中）。
  - 非 2xx 或不是 JSON 物件的回應是 `UpstreamError`；HTML 的 403 由 `HttpClient` 分類為 `Blocked`。
  - **不進 log**：`receptionCode` 與 `outPutPath` 一經解析，client 就以 `register_redaction` 登記，之後任何 log 訊息中出現都會被替換成 `<redacted>`。`outPutPath` 登記完整網址、它的路徑部分（只有 `/` 時不登記，否則所有 log 中的 `/` 都會被遮蔽），以及非空時的 query 部分，因為 `HttpClient` 的請求 log 把主機與路徑分開記錄，只登記完整網址遮不到路徑。原因：`receptionCode` 含使用者代碼（`GC_TIW_<userCode>_<ms>`）；`outPutPath` 本身不含使用者代碼（路徑是數字與 base64 的型號，facts §5.6.5），但它是不需認證、任何人拿到都能下載所產生檔案的直接連結。`HttpClient` 的請求 log 本來就不含 query 與 body。
- **Dependencies:** `HttpClient`。

### auth — `TokenStore`、`AuthSession`、`LoginPage`
- **Purpose:** 登入狀態的唯一擁有者：以真人在登入網頁送來的帳密登入、續期 token、提供有效的 session 與使用者代碼。
- **Interfaces:**
  ```python
  class TokenStore:                                   # 包一個 SharedState（session.json + locks/session.lock）
      def __init__(self, state: SharedState): ...     # state 由 main 建立並在結束時關閉
      async def snapshot(self) -> StoredSession | None: ...   # 單次鎖定呼叫的讀取
      def locked(self) -> AbstractAsyncContextManager[SessionTxn]: ...   # 鎖內讀取最新內容，可 save / delete

  class AuthSession:
      def __init__(self, api: MisumiApi, store: TokenStore, terms: TermsStore,
                   http: HttpClient, settings: Settings, clock: Clock): ...
          # http 只用來在續期 task 中進入 without_deadline()；terms 只供 status() 讀取已同意的條款
      def start_restore(self) -> None: ...            # 啟動時排入背景，不阻塞啟動
      async def login(self, login_id: str, password: str) -> LoginOutcome: ...   # 轉送帳密一次；成功才保存
      async def valid_session(self) -> ValidSession | None: ...
      async def require_session(self) -> ValidSession: ...   # 未登入或續期被明確拒絕 raise NotLoggedIn；續期沒有完成 raise UpstreamError（登入保留）
      async def with_session(self, op: Callable[[ValidSession], Awaitable[T]]) -> T: ...
      async def logout(self) -> None: ...
      async def status(self) -> LoginStatus: ...      # 見「登入狀態（`status`）」；需要時經同一個續期 task 續期
      async def has_stored_session(self) -> bool: ...  # 只讀本機的 session 檔，不連線（見下方）
      async def close(self) -> None: ...              # 放棄背景 restore，等進行中的續期寫回後才返回；最壞約 state_lock_timeout_seconds + 2 × http_total_timeout_seconds（預設約 2.5 分鐘）

  class LoginPage(Protocol):                          # 由 web 的 AuthServer 實作、由 main 注入給 tools
      async def ensure_started(self) -> str: ...      # 回傳登入網頁網址；第一次呼叫時才啟動，之後回同一個網址
          # 綁定失敗 raise LoginPageUnavailable

  class LoginPageUnavailable(MisumiMcpError): ...    # 登入網頁無法啟動（例如指定的埠被占用）
  ```
  `misumi_mcp.auth` 套件 re-export 公開名稱（`AuthSession`、`LoginOutcome` 與 `LoggedIn`／`InvalidCredentials`／`Failed`、`LoginPage`、`LoginPageUnavailable`、`LoginState`、`LoginStatus`、`NotLoggedIn`、`ValidSession`、`TokenStore`、`SessionTxn`、`StoredSession`、`TermsStore`、`TermId`、`TermInfo`、`TERMS_CATALOG`）；其他套件一律從 `misumi_mcp.auth` import，不 import 子模組。
  `LoginPage` 定義在 `auth`，讓 `login` 工具只依賴 `auth` 就能取得網址，不 import `web`；`main` 把 `AuthServer` 當成這個 port 注入。
- **登入（`login`）**：只由 `AuthServer` 在真人送出帳密表單時呼叫。
  1. `auth_login(login_id, password)` 取得 `sessionId` 與 `refreshTokenHash`，立即以 `register_redaction` 登記。
  2. 以 `sessionId` 呼叫 `auth_check`，取得 `userCode`，登記到 redaction。
  3. 兩個請求都成功才在 `session.lock` 內寫入 `StoredSession(session_id, refresh_token_hash, now + 1 小時, user_code)`（登入回應沒有效期，用 MISUMI 前端相同的算法，facts §5.5）。寫入會取代原本保存的 session（同一個帳號或另一個帳號都一樣）。
  4. `LoginOutcome` 是 `LoggedIn(user_code) | InvalidCredentials | Failed(reason)`：`auth_login` 的 `ApiError` 代碼是 `API001100` 或 `API000100`（帳密錯誤，facts §5.5）→ `InvalidCredentials`；其他 `ApiError` → `Failed`（含 MISUMI 的代碼與訊息）；`auth_check` raise `AuthRejected` → `Failed`（MISUMI 沒有接受剛取得的登入）；其他本專案的例外（`UpstreamError`、`RateLimited`、`Blocked`、`StateBusy` 等）→ `Failed(<說明>)`。不是 `LoggedIn` 時 `session.json` 不變，送出前的登入狀態原樣保留（R1.3）。
  5. 密碼只存在這次呼叫的參數與區域變數中，不寫進任何狀態、log 或例外訊息。
- **續期（跨行程單一飛行）**：
  1. `valid_session` 先以 `snapshot`（單次鎖定的讀取，不持鎖等待網路）讀取。距離到期還有 300 秒以上就直接使用。另一個行程正在續期時，這次讀取會等到續期寫完，讀到的就是新的 session。
  2. 否則以 `TokenStore.locked` 取得 `session.lock`（`ProcessLock` 先排行程內的 asyncio lock），並在鎖內重讀 `session.json`。
  3. 若檔案中的 session 已被其他行程續期（`expires_at` 已延後，或 `refresh_token_hash` 已不同），直接採用，不再續期。
  4. 否則先從 `Clock` 讀一次 `now`，呼叫 `auth_refresh(refresh_token_hash, now=now)`，`expires_at = now + LoginGrant.expires_in`（秒）；效期一律從送出請求前的 `now` 算起，所以回應是秒數時，到期時間不會晚於 MISUMI 的計算；回應是時間戳而帶 `Date` 標頭時，除了 `Date` 秒級精度造成的不到 1 秒之外，也不會晚於 MISUMI 的計算（見「效期的換算」最後關於剩下偏差的說明）。回應是時間戳而沒有 `Date` 標頭時，`expires_at` 落在那個時間戳之前 1 秒以內（捨去小數），但時間戳是以本機時鐘換算的，所以會隨本機與 MISUMI 的時鐘偏差提早或延後（見「效期的換算」最後關於剩下偏差的說明）；有 `Date` 標頭時，`expires_at` 與 `now` 的距離等於時間戳與 `Date` 的距離（捨去小數），與本機時鐘的偏差無關。接著 `auth_check` 取 `userCode`，再寫回。

  以上都在同一把鎖內完成，鎖在兩個網路請求的 await 期間一直持有（見「跨行程狀態」）。這樣做的原因：refresh hash 每次續期都會輪替，兩個行程或兩個並行呼叫各自續期時，後到的會拿已失效的 hash 而被登出。
- **續期是 `AuthSession` 擁有的工作**：第 2–4 步（取鎖、重讀、`auth_refresh` → `auth_check` → 寫回）在 `AuthSession` 以 `asyncio.create_task` 建立的一個 task 中執行，不在呼叫者的 task 中。
  - **原因**：`auth_refresh` 成功的那一刻，舊的 refresh hash 就已失效。這時如果呼叫者被取消或逾時，而續期在寫回之前中止，新的 hash 就遺失了，資料目錄中只剩失效的 hash，所有共用資料目錄的行程都被登出。
  - **不受呼叫者影響**：呼叫者以 `asyncio.shield` 等待這個 task，可以放棄等待（被取消、CAD 期限到），task 照樣做完並寫回。
  - **自己的上限**：task 一開始就進入 `HttpClient.without_deadline()`，所以它的請求不受呼叫者 CAD 期限的限制，只受自己的 `http_total_timeout_seconds`；它持鎖的最長時間就是 `state_lock_timeout_seconds` 下限所依據的兩個請求。
  - **行程內單一飛行**：續期進行中時，其他需要續期的呼叫等同一個 task，不建立第二個；task 結束後清除。`with_session` 遇到 `AuthRejected` 的續期與 restore 的續期也走同一個 task。
- **續期失敗的處理**：只有在 MISUMI 明確拒絕時（`auth_refresh` raise `AuthRejected`，也就是 400 `invalid_token`；或續期後 `auth_check` raise `AuthRejected`），才在鎖內刪除 `session.json`。
  - `auth_refresh` 遇到網路錯誤、逾時或無法辨識的 200 本文（沒有 session 欄或沒有 refresh hash 欄）：`session.json` 不變，這次呼叫回 `UpstreamError`。只缺效期的 200 不在此列：它以 1 小時的效期照常續期。
  - `auth_refresh` 成功、`auth_check` 以 `AuthRejected`（包括 400）拒絕：在鎖內刪除 `session.json`，不寫回輪替後的 token；需要登入的工具回請重新 `login` 的錯誤。
  - `auth_refresh` 成功、`auth_check` 卻以拒絕以外的原因失敗（網路錯誤、逾時、被取消）：舊的 refresh hash 已經失效，所以仍在鎖內把輪替後的 token 與 hash 寫回 `session.json`，`user_code` 沿用檔案中原本的值（同一個帳號），寫回後記一行固定文字的 WARNING `Session renewed but not confirmed; the rotated session was saved unconfirmed`（不含 token、hash、使用者代碼或例外訊息中的值；被取消時也記），然後把原例外再拋出。之後的呼叫用新的 token，不需要重新登入。這行 WARNING 是分辨「續期已確認」與「輪替後的值未經確認寫回」的唯一依據：兩者的 `status()` 都是 `LOGGED_IN` 且到期時間延後。
- **登入狀態（`status`）**：`get_login_status`、`login` 工具與登入網頁都只經 `status()` 判斷登入狀態，它與需要登入的工具用同一條判斷：保存的 session 存在不代表已登入，到期或即將到期時要先續期成功。
  1. `snapshot` 讀取；沒有 session → `LoginState.LOGGED_OUT`。
  2. 距離到期還有 `REFRESH_MARGIN_SECONDS`（300 秒）以上 → `LOGGED_IN`，`expires_at` 是保存的值。這一步只讀本機檔案，不連線；大多數的呼叫在這裡結束。
  3. 否則以 `_renew(<保存的 token>, force=False)` 續期，也就是 `valid_session` 用的同一個續期 task（行程內單一飛行；另一個呼叫或 restore 正在續期時加入它，不發第二個 `auth_refresh`）：
     - 得到 `ValidSession` → `LOGGED_IN`，`expires_at` 是續期後的值。
     - 回 `None`（MISUMI 明確拒絕，`session.json` 已在鎖內刪除）→ `LOGGED_OUT`。
     - raise `UpstreamError`、`RateLimited` 或 `Blocked`（續期沒有完成：連線失敗、逾時、限速或封鎖冷卻，或 200 的本文無法辨識）：這個例外不往外傳，改以**重新讀一次**的 `snapshot` 判斷（續期可能已部分完成，例如 `auth_refresh` 成功而 `auth_check` 失敗時，輪替後的 token 與延後的到期時間已寫回）：沒有 session → `LOGGED_OUT`；`expires_at` 還沒到 → `LOGGED_IN`，`expires_at` 是重讀到的值（token 在到期前仍然有效，所以如實回報已登入；需要登入的工具在同一個 5 分鐘內，仍由 `valid_session` 先重試續期，續期沒有完成時回可稍後再試的上游錯誤，不改用保存的 token）；已經過了 → `LoginState.EXPIRED_UNCONFIRMED`，`expires_at` 是重讀到的（已過去的）值。重讀本身 raise `StateBusy`、`OSError` 時照下一點往外傳。
     - `StateBusy`、`OSError`（狀態檔被占住或無法讀寫）照舊往外傳，由呼叫者顯示「無法讀取登入狀態」。
  4. `LOGGED_IN` 與 `EXPIRED_UNCONFIRMED` 的條款依該 session 的 `user_code` 讀 `TermsStore`；`LOGGED_OUT` 的已同意條款是空集合。
  - `status()` 不等背景的 restore（`_after_restore`），以免開啟登入網頁時等到 `restore_timeout_seconds`；restore 若正在續期，第 3 步加入同一個 task。
- **`has_stored_session() -> bool`**：只以 `snapshot` 判斷本機是否保存了 session，不連線、不續期、不等 restore；`StateBusy`、`OSError` 往外傳。它只回答「這個呼叫要不要以登入身分進行」，不代表登入仍有效：有保存的 session 時，有效性與續期一律交給 `with_session`（`get_price` 用它分流，見 tools）。
  - **等待的上限**：只有第 3 步會連線，等待的就是一次續期，上限與續期相同、沒有新的逾時：`session.lock` 沒有被占住時，最多是 `auth_refresh` 與 `auth_check` 各一個節流間隔加 `http_total_timeout_seconds`（預設約 2 × 31 秒），通常是一次來回；鎖被另一個行程的續期占住時再加上等鎖的時間（最多 `state_lock_timeout_seconds`）。登入網頁與 `get_login_status` 只有在 session 即將到期或已經到期時才會等待。
- **`with_session`**：用目前的 `ValidSession` 執行 `op`。
  - `op` raise `AuthRejected` 時，以「被拒絕的那個 token」為條件做一次續期：鎖內若檔案中的 token 已經不同，表示別人已續期，直接用新的。
  - 續期後重試 `op` 一次。第二次仍被拒絕，或續期被 MISUMI 明確拒絕（`session.json` 已刪除）→ `NotLoggedIn`。續期沒有完成（網路錯誤、逾時或無法辨識的回應）→ 續期的 `UpstreamError` 原樣傳出，`session.json` 保留（R2.3、R2.5）。
  - 需要登入的 API 呼叫一律經過 `with_session`。
- **啟動時的 restore**：`start_restore` 在背景執行，上限是 `restore_timeout_seconds`。它需要執行中的 event loop，所以由 `main` 在 FastMCP 的 lifespan 開始時呼叫。
  - 它讀取 `session.json`，並以 `auth_check` 確認；被拒絕時走與 `with_session` 相同的續期路徑。
  - 網路錯誤或逾時就保留檔案，視為「已登入、尚未確認」，之後第一次使用時再確認。
  - 工具在 restore 進行中呼叫需要登入的動作時，最多等到 restore 結束（受同一個上限）。MISUMI 在啟動時沒有回應時，到上限後工具照常繼續，`session.json` 保留。
- **結束時的 `close`**：放棄還在進行的背景 restore；有進行中的續期時等它做完並寫回才返回。refresh 成功的那一刻舊的 hash 已經失效，若在寫回之前關閉 `HttpClient` 或狀態檔，輪替後的 hash 會遺失。續期有自己的逾時上限，所以這個等待是有界的：最壞情況是續期先等 `session.lock`（最多 `state_lock_timeout_seconds`），再送出 `auth_refresh` 與 `auth_check`（各最多一個節流間隔加 `http_total_timeout_seconds`），預設值下約 90 + 2 × 31 ≈ 150 秒。harness 的關閉逾時要容許這段時間，否則強制結束可能遺失輪替後的 hash。
- **使用者代碼的來源**：`ValidSession` 是 `(token, user_code, expires_at)`，只能由 `AuthSession` 建立。需要使用者代碼的地方（RapidDesign 的 `userId`、條款紀錄）只接受 `ValidSession` 或 `LoggedIn.user_code`，沒有其他取得使用者代碼的路徑。
- **Dependencies:** `MisumiApi`、`TokenStore`、`TermsStore`（唯讀）、`HttpClient`（`without_deadline`）、`Settings`、`Clock`。

### auth — `TermsStore`
- **Purpose:** CAD 條款同意紀錄的唯一擁有者。
- **Interfaces:**
  ```python
  class TermId(str, Enum):
      MISUMI_CAD = "misumi_cad"
      CADENAS = "cadenas"
      SMC_EULA = "smc_eula"

  TERMS_CATALOG: Mapping[TermId, TermInfo]   # 標題、說明、官方原文網址；頁面與錯誤訊息都讀這張表

  class TermsStore:                          # 包一個 SharedState（terms.json + locks/terms.lock）
      def __init__(self, state: SharedState): ...   # state 由 main 建立並在結束時關閉
      async def accepted(self, user_code: str) -> frozenset[TermId]: ...     # 每次都讀檔（SharedState.read），不在記憶體保留
      async def accepted_at(self, user_code: str) -> Mapping[TermId, datetime]: ...  # 已同意的條款與同意時間；同樣每次讀檔
      async def accept(self, user_code: str, terms: Iterable[TermId], at: datetime) -> None: ...  # SharedState.update：讀-合併-寫
  ```
  - `accepted` 每次讀檔：另一個行程剛記錄的同意立即生效。
  - `accept` 是一次鎖定呼叫內的合併：同時記錄不會互相覆蓋。
- **官方原文網址**：
  - CADENAS：`https://www.cadenas.de/terms-of-use-3d-cad-models`。
  - SMC：webassistant 的 EULA 頁（facts §5.6.7）。
  - MISUMI：「CAD資料・簡易圖面資料使用規範」的頁面網址在實作時確認；找不到單獨的網址時，連到 MISUMI 的使用條款總頁 `https://tw.misumi-ec.com/contents/terms/`。
- **綁定**：同意綁定同意時的 `user_code`，因為同意是真人的行為，不是 session 的屬性。登出不清除；別的帳號登入時，`accepted` 回空集合。
- **誰可以記錄同意**：`accept` 只由 `AuthServer` 在一次帳密送出被 MISUMI 接受（`AuthSession.login` 回 `LoggedIn`）時、以同一次結果的 `user_code` 呼叫（見 `AuthServer`「送出」），沒有任何工具會呼叫它。
  - agent 沒有密碼，即使拿到登入網頁的網址，也無法產生會被 MISUMI 接受的送出，所以無法記錄同意。
  - 因此已登入時補同意條款，也要在登入網頁重新輸入帳密：沒有不經過一次成功登入就能記錄同意的路徑。
- **Dependencies:** `Settings`、`SharedState`。

### web — `AuthServer`（本機登入網頁）
- **Purpose:** 真人輸入 MISUMI 帳密並同意 CAD 條款的唯一入口。它把帳密交給 `AuthSession.login`，在同一次成功的送出中記錄所勾選的條款，並清楚顯示登入的每個狀態。它不直接呼叫 MISUMI，也不碰 MCP。實作 `auth.LoginPage`。
- **Interfaces:**
  ```python
  class AuthServer:   # implements auth.LoginPage
      def __init__(self, settings: Settings, auth: AuthSession, terms: TermsStore, clock: Clock): ...
          # settings 提供 auth_bind_port、auth_base_url
      async def ensure_started(self) -> str: ...   # 回傳登入網頁網址 <基底>/<nonce>/；第一次呼叫時才啟動，之後回同一個網址；綁定失敗 raise LoginPageUnavailable
      async def stop(self) -> None: ...            # 關閉 server 並釋放埠；從未啟動時不做事
  ```
- **綁定與網址**：
  - 一律綁定 `127.0.0.1`。有 `auth_bind_port` 時用它，否則用臨時埠。
  - 每個行程在第一次啟動時以 `secrets.token_urlsafe(18)` 產生一個 nonce；網址是 `<基底>/<nonce>/`。基底是 `auth_base_url`（去掉結尾的 `/`），沒有時是 `http://127.0.0.1:<port>`。
  - `auth_base_url` 不是 `https://` 時，啟動時在 log 寫一則 WARNING（帳密會以明文經過 harness 的轉接），頁面也顯示同樣的警告（見「頁面」）。沒有設定 `auth_base_url` 時網址是本機的 loopback，不警告。
- **路由**（全部在 `/<nonce>/` 之下；路徑的第一段與 nonce 以固定時間的比較不相等時，所有方法與路徑都回同一個 404 與固定的本文）：
  - **固定的 404 本文**：一個 `text/html; charset=utf-8` 的短頁面，標題「登入 MISUMI」，內容只有「這個登入網頁的網址已失效（例如 misumi-mcp 已重新啟動）或不正確。請 AI agent 重新呼叫 `login`，取得新的登入網址。」本文是固定的文字，不含請求的路徑、送出的識別值或正確的 nonce，也不說明是哪一段不符；nonce 正確而路徑不存在時回同一個本文，所以從 404 看不出 nonce 是否正確。
  | 路由 | 回應 |
  |---|---|
  | `GET`／`HEAD /<nonce>`（沒有結尾的 `/`） | nonce 相符且通過來源檢查後，302 轉到相對的 `Location: <nonce>/`，原本的 query 原樣保留（例如 `<nonce>/?relogin=1`）。頁面中的 `style.css`、`page.js`、表單的 `action="login"` 與 `./?relogin=1` 連結都是相對網址，只有網址以 `/<nonce>/` 結尾時才會解析到 nonce 之下；`Location` 用相對網址，所以在會去掉路徑前綴的遠端轉接之後也指向同一個位置。`POST /<nonce>` 不轉址，回固定的 404 |
  | `GET`／`HEAD /<nonce>/` | 登入網頁（見「頁面」）；query `relogin=1` 時，已登入也顯示帳密表單 |
  | `GET`／`HEAD /<nonce>/style.css` | 固定的樣式表（`text/css`） |
  | `GET`／`HEAD /<nonce>/page.js` | 固定的頁面腳本（`application/javascript`，見「頁面腳本」） |
  | `POST /<nonce>/login` | 帳密表單的送出（見「送出」），回應是結果頁 |
  | 其他 | 404（同上的固定本文） |
- **來源檢查**：只在 `auth_base_url` 未設定時檢查 `Host` header 必須是 `127.0.0.1:<port>`，不符回 403，用來阻擋 DNS rebinding；遠端 harness 由 harness 自己負責轉接。
- **送出**（`POST /<nonce>/login`；表單欄位 `login_id`、`password`、零到多個 `terms`）：
  1. 請求本文上限 16 KiB。`login_id` 去掉前後空白後為空、或沒有 `password` → 400，結果頁的 `login-result` 為 `rejected_input`（「請輸入帳號與密碼」），不呼叫 MISUMI。任一欄位超過 128 字元（MISUMI 登入欄位的上限）→ 400，`rejected_input`（「帳號或密碼太長」），不呼叫 MISUMI。這兩種 400 的回應都是完整的 `text/html` 結果頁（`data-state="login-failed"`，與其他結果頁同一個版面），頁面腳本以同樣的方式呈現它。
  2. 呼叫 `AuthSession.login(login_id, password)` 一次；之後不再使用密碼，也不把它放進回應、log 或例外訊息。
  3. `LoggedIn(user_code)`：有勾選條款時以這個 `user_code` 與 `clock.now()` 呼叫 `TermsStore.accept`（未知的 `terms` 值丟棄）；沒有勾選時不呼叫，登入照樣有效（R3.1）。`TermsStore.accept` 失敗（`StateBusy`、`OSError`）時登入結果仍是成功，條款結果說明條款沒有記錄成功、請按下方的「補同意條款」重新輸入帳密再送一次（見「頁面」的 `login-ok`，這時頁面不嘗試自動關閉）。
  4. `InvalidCredentials`／`Failed`：不呼叫 `TermsStore.accept`；條款結果說明登入沒有成功，所以沒有記錄任何條款（R3.2）。
  - 這是唯一會呼叫 `TermsStore.accept` 的地方；條款同意只與一次被 MISUMI 接受的帳密送出一起記錄，沒有獨立的條款端點，所以只拿到網址、沒有正確帳密的一方無法記錄同意（R3.3）。
- **頁面**（伺服器端產生的 HTML，繁體中文；不含任何外部資源）：每一頁都顯示同一個標題「登入 MISUMI」，`<body>` 的 `data-state` 屬性是頁面狀態的標記，測試與頁面腳本都讀它。
  | `data-state` | 何時 | 頁面顯示 |
  |---|---|---|
  | `logged-out` | `GET`，尚未登入（包括續期被 MISUMI 拒絕而刪除了保存的登入） | 狀態「尚未登入」；帳密表單 |
  | `expired-unconfirmed` | `GET`（有沒有 `relogin=1` 都是），`status()` 是 `EXPIRED_UNCONFIRMED` | 狀態「登入已過期，暫時無法確認」與保存的到期時間，說明「續期沒有完成（無法連到 MISUMI、逾時、暫時被限速或封鎖，或回應無法辨識），目前無法確認登入能否延續。可以在下方重新輸入帳號與密碼登入，或稍後重新整理此頁再確認」；帳密表單 |
  | `logged-in` | `GET`（沒有 `relogin=1`），已登入 | 狀態「已登入」與到期時間；三份條款各自已同意（附日期）或尚未同意；**不顯示帳密表單**；一個 `id="relogin"` 的連結「補同意條款（需重新輸入帳密）」指向 `./?relogin=1`（以 `./` 開頭，所以從 `/<nonce>/` 與結果頁 `/<nonce>/login` 都解析到 `/<nonce>/?relogin=1`） |
  | `relogin` | `GET ?relogin=1`，已登入 | 狀態「已登入」與到期時間，說明「要補同意條款，請重新輸入 MISUMI 帳號與密碼並勾選條款；條款只會和一次成功的登入一起記錄」；帳密表單 |
  | `login-ok` | `POST` 的結果是 `LoggedIn` | `login-result`（成功）與 `terms-result`；狀態「已登入」與到期時間；「已登入，可以關閉此頁」；不顯示帳密表單。條款有勾選且記錄成功、或沒有勾選時，帶 `data-auto-close-ms` 並顯示「此頁將嘗試在幾秒後自動關閉」。條款**記錄失敗**時**不帶** `data-auto-close-ms`（頁面不會自行關閉），並顯示與 `logged-in` 相同的 `id="relogin"` 連結（`./?relogin=1`，從結果頁 `/<nonce>/login` 也解析到 `/<nonce>/?relogin=1`），`terms-result` 的訊息指向它；這時不再讀一次登入狀態（那次讀取會等同一個被占住的 `terms.lock`），狀態列只顯示「已登入」、不顯示到期時間。其他的 `login-ok` 照常讀取登入狀態並顯示到期時間 |
  | `login-failed` | `POST` 的結果不是 `LoggedIn`，或欄位不合格 | `login-result`（失敗與原因）與 `terms-result`（有呼叫 MISUMI 時）；狀態列與 `GET` 相同，依送出之後讀到的登入狀態：保存的登入仍有效時是「已登入」與到期時間，`EXPIRED_UNCONFIRMED` 時是「登入已過期，暫時無法確認」，否則是「尚未登入」；帳密表單（帳號保留剛才輸入的值，密碼欄一律空白） |
  - 頁面的登入狀態一律來自 `AuthSession.status()`（見 auth「登入狀態（`status`）」），不自己讀 `session.json`：保存的 session 已經到期或即將到期時，產生頁面前會先等一次續期，等待的上限是續期本身的 HTTP 逾時（同一節的「等待的上限」），頁面沒有另外的等待。
  - 讀不到登入狀態（`StateBusy`、`OSError`）時，狀態列說明目前無法讀取登入狀態，並照 `logged-out` 顯示表單。
  - **結果元素**：`id="login-result"` 是登入結果，`data-outcome` 是 `ok`、`invalid_credentials`（「帳號或密碼不正確，請再試一次」）、`failed`（「登入沒有完成：<原因>」，原因是 `Failed.reason`）或 `rejected_input`；`id="terms-result"` 是條款記錄結果（記錄了哪幾份、沒有勾選、記錄失敗，或登入沒有成功所以沒有記錄）。兩者是分開的元素（R3.2）；只在 `POST` 的結果頁出現。
  - **帳密表單**：`method="post" action="login" autocomplete="off"`；帳號（`required`、`maxlength=128`）、密碼（`type=password`、`required`、`maxlength=128`）；瀏覽器因此在送出前就擋下空白的欄位，伺服器端的檢查（「送出」第 1 步）照常存在；條款區塊列出 `TERMS_CATALOG` 的每份條款：標題、說明、`target="_blank" rel="noopener noreferrer"` 的官方原文連結、一個 `name="terms"` 的勾選框，已同意的標示同意日期；區塊標題說明可以不勾、之後下載 CAD 前再補；送出按鈕「登入」。
  - **密碼說明**：每一頁有帳密表單時，在表單的帳密欄位之前顯示一個醒目的 `id="password-notice"` 區塊，內容與程式的實際行為一致：「密碼只在你按下『登入』時，由 misumi-mcp 經 HTTPS 轉送給 MISUMI 一次，不會存檔、不會寫入記錄，也不會經過 AI。本機只保存 MISUMI 核發的登入 token（含續期用的 token）與到期時間、你的 MISUMI 使用者代碼，以及條款同意的日期，存在 misumi-mcp 的資料目錄；帳號與密碼都不保存。登出會刪除保存的 token。」保存的內容就是 `session.json` 與 `terms.json` 的欄位（見 Data Models），兩者改變時這段文字一起改。
  - **明文轉接的警告**：`auth_base_url` 有設定、不是 `https://`、且它的主機不是 `127.0.0.1` 時（R1.9），有帳密表單的頁面在密碼說明旁另顯示 `id="plain-http-warning"`：「這個登入網頁的網址不是 https：帳號與密碼會以明文經過遠端的轉接才到達 misumi-mcp。」沒有設定 `auth_base_url`（本機 loopback）、是 `https://`、或是 `http://127.0.0.1:<port>` 時不顯示。啟動時 log 的 WARNING 條件不變（`auth_base_url` 不是 `https://` 就警告）。
- **頁面腳本**（`page.js`，固定內容，與 `style.css` 一樣從同一個 nonce 路徑提供，以 `<head>` 中的 `<script src="page.js" defer>` 載入，一頁只載入一次）：頁面在沒有腳本時也完整可用（帳密表單是一般的 `POST`）。有腳本時：
  - **以 fetch 送出**：在 `document` 上以事件委派監聽 `submit`（替換 `<body>` 之後新的表單也由同一個監聽處理，不需要重新綁定，也不重新載入腳本）。帳密表單送出時 `preventDefault()`；已有送出進行中時忽略這次送出。把 `data-state` 改為 `submitting`、送出按鈕停用並顯示「登入中…」，然後 `fetch(form.action, {method: "POST", body: new URLSearchParams(new FormData(form)), credentials: "same-origin"})`：路由與 `application/x-www-form-urlencoded` 的本文與一般表單送出完全相同，伺服器不分辨送出方式，也沒有只給腳本用的分支。
  - **回應的呈現**：狀態是 200 或 400、且 `Content-Type` 是 `text/html`（不分大小寫，忽略 `charset` 等參數）時，以 `DOMParser` 把回應解析成 HTML，以它的 `<body>` 取代目前的 `<body>`（`document.title` 也一併更新）；舊表單連同密碼欄一起消失。之後重新讀新內容的 `data-state` 與 `data-auto-close-ms`。400 是欄位不合格的結果頁（`rejected_input`），和帳密錯誤一樣以新內容的表單讓真人改正後再送出；這次送出已經結束，所以不違反下方「不重送」的規則。新 `<body>` 中的 `<script>`（伺服器不放）不會執行。
  - **送出失敗**：上一點以外的情況都只把頁面改成失敗狀態（`data-state="submit-error"`），按鈕維持停用，**不**改用一般的表單送出重試，避免密碼被送出第二次。訊息依情況：
    - 狀態 404（nonce 不再有效，例如 misumi-mcp 已重新啟動）：與固定的 404 本文相同的說明，「這個登入網頁的網址已失效（例如 misumi-mcp 已重新啟動）或不正確。請 AI agent 重新呼叫 `login`，取得新的登入網址。」重新整理此頁也只會再得到 404，所以不叫真人重新整理。
    - `fetch` 本身失敗（網路錯誤）、其他狀態，或 200／400 而不是 `text/html`：「登入沒有完成（無法連到本機登入網頁或回應錯誤）。請重新整理此頁再試一次。」
  - **「補同意條款」不增加歷史紀錄**：在 `document` 上以事件委派攔下對 `id="relogin"` 連結的點擊（一般的左鍵點擊；帶修飾鍵或中鍵的點擊照瀏覽器預設，在新分頁開啟），`preventDefault()` 後以 `location.replace(<連結 href 以目前網址解析後的絕對網址>)` 前往 `/<nonce>/?relogin=1`。一般的連結導覽會在歷史紀錄加一筆，登入成功後 `window.close()` 就會被瀏覽器拒絕（從連結開啟、按「補同意條款」再登入的分頁因此關不掉）；`replace` 取代目前這一筆，分頁的歷史紀錄仍只有一筆。沒有腳本時是一般的連結，行為與現在相同（之後不能自動關閉，頁面照「成功後嘗試關閉」的說明請真人直接關閉）。伺服器端不變：連結的 `href` 仍是相對的 `./?relogin=1`。
  - **成功後嘗試關閉**：讀到的 `data-state` 是 `login-ok` 且帶 `data-auto-close-ms` 時（2500 毫秒，`AUTO_CLOSE_DELAY_MS`），等待後呼叫 `window.close()`。瀏覽器只允許腳本關閉由腳本開啟的視窗，或歷史紀錄只有一筆的分頁；以 fetch 送出不會增加歷史紀錄，所以從連結（例如終端機中的網址）開在新分頁的登入網頁通常可以關閉。網址貼進一個已有其他歷史紀錄的分頁、或在沒有腳本時以一般表單送出時，分頁不會關閉：呼叫後約 0.5 秒頁面仍在時，把說明改為「瀏覽器不允許自動關閉這個分頁，請直接關閉它」。頁面在呼叫之前就顯示「已登入，可以關閉此頁」，所以不論能否關閉，成功狀態都明確；頁面與工具說明都不宣稱一定會自動關閉。沒有 `data-auto-close-ms`（條款記錄失敗）時不呼叫 `window.close()`。
  - 腳本不讀取、不保存、不記錄任何欄位的值；`FormData` 只在送出的那一刻建立並直接交給 `fetch`。
- **回應 header**：所有回應（含 404、403 與錯誤）帶 `Cache-Control: no-store`、`Content-Security-Policy: frame-ancestors 'none'; default-src 'self'`、`X-Frame-Options: DENY`、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`（點條款原文連結時不帶出含 nonce 的網址）。`default-src 'self'` 不允許 inline script 與 inline style，所以腳本與樣式都是同一個 nonce 路徑下的檔案，頁面沒有 inline `<script>`、`style` 屬性或 inline 事件處理器。腳本的 `fetch` 是同源請求：沒有 `connect-src` 時它回落到 `default-src 'self'`，所以 CSP 不需要放寬。
- **不記錄**：log 只記結果類別（例如「登入成功、勾選了幾份條款」「帳密錯誤」「欄位不合格」）；表單內容（含帳號）不記錄。aiohttp 的 access log 關閉，因為路徑含 nonce。處理請求時發生未預期的例外，只記例外型別，回 500 與固定的本文。
- **Dependencies:** aiohttp（server）、`Settings`、`AuthSession`（`login`、`status`）、`TermsStore`（`accept`）、`TERMS_CATALOG`、`Clock`。

### cad — 型別與比對規則（`cad.models`）
- **Purpose:** CAD 流程跨元件的型別，以及唯一的型號比對規則。
- **Interfaces:**
  ```python
  class CadFormat(str, Enum):
      SOLIDWORKS = "solidworks"
      STEP_AP214 = "step_ap214"

  def ensure_same_part(requested: str, evidence: Sequence[PartEvidence]) -> None:
      """evidence 為空，或任一筆的 part_number 與 requested 不同（只去掉前後空白，不轉大小寫）時 raise PartMismatch。"""

  def part_dir_name(part_number: str) -> str: ...  # 可逆、Windows 合法、不受大小寫不分影響的目錄名
  def manual_result(ref: CadRef, verdict: ManualVerdict) -> ManualResult: ...  # 補上 misumi_url

  @dataclass(frozen=True)
  class ManualVerdict:      # provider 與 registry 的判定；不知道 CadRef，所以沒有 misumi_url
      reason: ManualReason
      message: str
      vendor_url: str | None
  ```
  - **CAD 的例外**（都是 `MisumiMcpError` 的子類別，定義在 `cad.models`；欄位是 `error_response` 讀取的結構化資料）：
    ```python
    class TermsMissing(MisumiMcpError):    missing: frozenset[TermId]
    class PartNotFound(MisumiMcpError):    part_number: str
    class PartIncomplete(MisumiMcpError):  part_number: str; series_code: str
    class AmbiguousSeries(MisumiMcpError): part_number: str; candidates: tuple[SeriesSummary, ...]
    class PageLinkedError(MisumiMcpError): misumi_url: str | None = None   # 型號確定之後的 CAD 錯誤；網址由 CadService 補上
    class PartMismatch(PageLinkedError):   requested: str; observed: tuple[str, ...]
    class ArchiveError(PageLinkedError):   message: str
    class RuleEvaluationFailed(PageLinkedError): reason: str   # "timeout" | "out_of_memory" | "js_error" | "worker_exited" | "protocol" | "session_closed"
    class RulesFormatChanged(PageLinkedError):   marker: str   # "jquery_banner" | "onpn_autostart" | "lookup" | "build_result"
    class RuleEngineUnavailable(MisumiMcpError): ...           # 只在 CadenasProvider 內部轉成 ManualVerdict(js_engine_unavailable)，不會傳到工具層
    class TargetInUse(MisumiMcpError):     path: Path      # 被鎖住的最終目錄；換回失敗時是 .orphaned/ 中保留的舊目錄
    class CadStepFailed(MisumiMcpError):   cause: Blocked | UpstreamError; misumi_url: str   # 見 CadService「CAD 步驟中的對外失敗附上商品頁網址」
    ```
    - `PartMismatch.observed` 是證據中與要求不同的 `part_number`（去重，依出現順序）；證據為空時是空 tuple。
    - `PageLinkedError` 的子類別由產生者以 `misumi_url=None` raise：`DownloadArea`、`ensure_same_part` 與 `RuleEvaluator` 都不知道型號頁，provider 也不需要知道。`CadService` 在型號確定之後的步驟中統一補上（見 `CadService`「CAD 步驟中的錯誤附上商品頁網址」），所以任何 provider（包括 Phase 8 的）raise 的這類錯誤都帶網址，provider 不各自組網址。
    - 規則的三個例外的訊息不含任何規則值、vars 或 JS 例外的原文（只有 `reason`／`marker`），因為它們會進 log 與工具回應。
  - `ensure_same_part`：所有 provider 都用這一個函式比對，不會有兩套規則各自漂移。沒有任何證據時視為無法驗證，因此也是錯誤。
  - `part_dir_name`：
    - 保留 `[A-Z0-9._+()-]`，其他字元（包括小寫字母）以 `%XX` 編碼。這樣只差大小寫的兩個型號在不分大小寫的 Windows 檔案系統上不會落在同一個目錄。
    - 結尾的 `.` 與空白也編碼。Windows 保留名稱（`CON`、`NUL`、`COM1` 等，不論副檔名）的檢查是對**編碼後**的名稱做：小寫字母一律被編碼，所以 `nul` 編碼成 `%6E%75%6C`，本身合法、不加前綴；只有編碼後仍是保留名稱的（大寫的 `NUL`、`COM1`、`CON.TXT` 等）加前綴 `_`（`NUL` → `_NUL`）。
  - `manual_result`：`misumi_url` 是 `https://tw.misumi-ec.com/vona2/detail/<seriesCode>/?ProductCode=<pn>&HissuCode=<pn>`。
  - **製造商網址的允許清單**：`vendor_url` 由 provider 從 `CadInfo` 的製造商網址重新組成，只保留 scheme、host、path，以及允許清單中的 query 參數（`info`、`language`、`operation`、`from`、`Maker`、`series_cd`、`part_no`）。
    - 用允許清單而不是黑名單：MISUMI 或製造商新增任何帶使用者身分的參數時，預設就不會外洩。
    - 允許清單只存在 `cad.models` 的 `vendor_url_from(info)`。
- **Dependencies:** `api.models`（`CadRef`、`CadInfo`、`CadSiteType`）、`auth`（`ValidSession`、`TermId`）。

### cad — `CadProvider` 與 `ProviderRegistry`
- **Purpose:** 依 `CadInfo` 選擇 CAD 服務，並宣告各服務需要的條款。
- **Interfaces:**
  ```python
  class CadProvider(Protocol):
      name: str                                   # "rapiddesign" / "cadenas" / "smc"
      logs_download: bool                         # 下載後是否寫 MISUMI 下載歷史
      def assess(self, info: CadInfo) -> Supported | ManualVerdict: ...         # 純函式，不發請求
      def required_terms(self, info: CadInfo) -> frozenset[TermId]: ...
      async def generate(self, job: CadJob) -> GeneratedCad | ManualVerdict: ...
      def file_evidence(self, staged: StagedArchive) -> list[PartEvidence]: ...
      def log_format_code(self, fmt: CadFormat) -> str: ...      # 下載紀錄的 cadFormat 值（例如 RapidDesign 的 "SW"／"STEP_AP214"）；只在 logs_download 為真時被呼叫

  class ProviderRegistry:
      def __init__(self, by_site_type: Mapping[CadSiteType, CadProvider]): ...
      def assess(self, info: CadInfo) -> tuple[CadProvider, Supported] | ManualVerdict: ...
      def choose(self, candidates: Sequence[tuple[str, CadInfo]], has_3d: bool) -> CadChoice: ...
  ```
  `CadChoice` 是 `Chosen(cad_id, info, provider) | ManualVerdict`。
  - `by_site_type` 在建構時注入，registry 不 import 任何 provider；`main` 建立對應表（Phase 5 為空，Phase 6–8 各自加入一項）。測試以只含測試用 provider 的對應表建構（T-68、T-76）。
  - `assess(info)` 對登記的 provider 回 `(provider, provider.assess(info))` 或 provider 自己的 `ManualVerdict`。
- **分派表**：
  - `RAPIDDESIGN(7)` → `RapidDesignProvider`。
  - `CADENAS(1)` → `CadenasProvider`。
  - `WEB2CAD(2)` → `Web2CadProvider`。
  - `NONE(0)`，或 `has_dynamic_3d` 為假 → `ManualVerdict(no_cad)`。
  - 其他（`SINUS(4)`、`CADENAS_TCR(5)`、`MEX(3)`、`CIMSOURCE(6)`、`site_type` 為 `None` 而 `has_dynamic_3d` 為真（未知的服務類型），以及對應表中沒有登記的類型）→ `ManualVerdict(unsupported_site_type)`。
  - SINUS 在實作時驗證能否用一般 HTTP 完成（facts §5.2）。可以時新增 `SinusProvider` 並登記，是只改註冊的加法。
- **選擇規則 `choose`**（純函式；`download_cad` 與 `resolve_part_number` 的可用性判斷都只呼叫它，所以兩者對同一型號的選擇一致）。`candidates` 依 `cadIdList` 的順序排列，`has_3d` 取自該型號的 `cadTypeList`：
  1. 第一個 `assess` 為支援的候選 → `Chosen`。
  2. 沒有支援的候選、但有候選帶動態 3D 資訊 → 第一個候選的 `ManualVerdict`。
  3. 沒有任何動態 3D 資訊（含 `cadIdList` 為空），但有固定 3D 檔（`CadInfo.fixed_3d_files` 非空），或 `has_3d` 為真 → `ManualVerdict(fixed_reference_only)`。固定檔可能是系列層級的代表模型，檔名不含型號，無法通過型號比對，所以不自動下載。
  4. 其他 → `ManualVerdict(no_cad)`。
- **Dependencies:** `cad.models`。

### cad — `RapidDesignProvider`
- **Purpose:** MISUMI RapidDesign 的 CAD 產生（facts §5.6.5）。
- **Interfaces:**
  ```python
  class RapidDesignProvider:            # 實作 CadProvider
      name = "rapiddesign"
      logs_download = True
      def __init__(self, client: RapidDesignClient, http: HttpClient, clock: Clock): ...
  ```
  `main` 建立 `RapidDesignClient(http, HostTable.from_settings(settings))` 與 `RapidDesignProvider(client, http, clock)`，登記成 `ProviderRegistry` 對應表的 `CadSiteType.RAPIDDESIGN` 項。
- **行為：**
  - **`assess`**：`info.has_dynamic_3d` 為真 → `Supported("rapiddesign")`；否則 `ManualVerdict(no_cad)`（registry 在這之前已把沒有動態 3D 的判定為 `no_cad`，這只是防守）。
  - **`required_terms`**：`{TermId.MISUMI_CAD}`。
  - **格式代碼**：`SOLIDWORKS → "SW"`，`STEP_AP214 → "STEP_AP214"`。`request_cad` 的 `format_type` 與 `log_format_code(fmt)` 用同一張表。
  - **呼叫 `request_cad`**：`brand_code`、`series_code` 取自 `job.ref`，`product_code` 是 `job.ref.part_number`，`user_id` 取自 `job.session.user_code`。
  - **輪詢**：沒有 `output_path` 時以 `inquire` 輪詢：先經注入的 `Clock.sleep` 等 5 秒再查第一次，之後每次間隔 2 秒，直到 `processing_status` 為 `"1"`（完成）或 `"0"`（失敗 → `UpstreamError`）。每次等待之前，若「現在 + 這次的等待」已超過 `job.deadline`，不等待，直接 raise `DeadlineExceeded`。
  - **下載 zip**：`outPutPath` 是 CAD 資料主機（S3）的絕對網址，不經 `host_overrides`，照原樣以 `HttpClient.download(output_path, job.work_dir / <檔名>, max_bytes=ZIP_MAX_TOTAL_BYTES)` 下載；`<檔名>` = `download_file_name(output_path)`（`DownloadArea` 一節，所有 provider 共用）。不需認證。測試的假服務回傳指向測試 server 的 `outPutPath`。
  - **`generate` 的結果**：`GeneratedCad(zip_path, evidence, root_hint=None)`。
  - **證據**：
    - zip 檔名 `<型號>_<格式字尾>.zip`（例如 `LHFRW3_SOLIDWORKS.zip`、`LHFRW3_STEP.zip`）去掉 `.zip` 後，最後一個 `_` 之前的部分 → `PartEvidence("zip file name", <型號>)`。檔名不是這個形狀（沒有 `_` 或不是 `.zip`）時不產生這筆證據。
    - `file_evidence(staged)` → `[PartEvidence("main file", staged.main_file.stem)]`（`LHFRW3.SLDPRT` → `LHFRW3`）。
  - **條款與紀錄**：需要的條款是 `{MISUMI_CAD}`；`logs_download = True`。
- **Dependencies:** `RapidDesignClient`、`HttpClient.download`。

### cad — `CadenasProvider`、`CadenasRuleCache`、`RuleEvaluator`
- **Purpose:** MISUMI 自家 CADENAS 的 CAD 產生（facts §5.6.6）。
- **Interfaces:**
  ```python
  class CadenasRuleCache:                       # cad/providers/cadenas.py
      def __init__(self, client: CadenasClient, clock: Clock): ...
      async def get(self, path: str) -> str | None: ...   # 404 → None；命中且未過 max-age 時不發請求

  class RuleEvaluator:                          # cad/rules.py
      def __init__(self, settings: Settings, *, engine_module: str = "py_mini_racer"): ...
          # 時限取 settings.rules_eval_timeout_seconds，記憶體上限取 settings.rules_memory_limit_mb；
          # engine_module 是子行程匯入的 JS 引擎模組名，測試以不存在的名稱模擬引擎無法載入
      def session(self) -> AbstractAsyncContextManager[RuleSession]: ...
          # 進入時啟動子行程並完成握手；引擎無法載入時 raise RuleEngineUnavailable
      @property
      def active_workers(self) -> int: ...      # 已啟動、尚未確認結束的子行程數

  class RuleSession(Protocol):
      async def load_service(self, source: str) -> None: ...   # find_type_service.js；標記找不到 raise RulesFormatChanged
      async def find_type(self, part_number: str) -> str | None: ...   # findType 沒有結果時 None
      async def lookup(self, lookup_source: str, type_: str) -> tuple[str, str] | None: ...  # (prj, 規則檔名)；型別不在 LOOKUP 中時 None
      async def run_rule(self, rule_source: str, part_number: str, type_: str, prj: str) -> dict[str, str]: ...  # vars

  class CadenasProvider:                        # 實作 CadProvider；cad/providers/cadenas.py
      name = "cadenas"
      logs_download = False
      def __init__(self, client: CadenasClient, cache: CadenasRuleCache, rules: RuleEvaluator,
                   http: HttpClient, clock: Clock): ...
  ```
  `main` 建立 `client = CadenasClient(http, HostTable.from_settings(settings))`、`cache = CadenasRuleCache(client, clock)`、`rules = RuleEvaluator(settings)` 與 `CadenasProvider(client, cache, rules, http, clock)`，登記成 `ProviderRegistry` 對應表的 `CadSiteType.CADENAS` 項。快取在行程中只有這一個。
- **`assess`**：`info.has_dynamic_3d` 為假 → `ManualVerdict(no_cad)`（防守，registry 已先判定）；`info.prj` 缺少或去掉開頭 `/` 後少於三段（兩段目錄加檔名）→ `ManualVerdict(no_rule_file)`；否則 `Supported("cadenas")`。純函式：規則檔存不存在、JS 引擎能不能載入都要到 `generate` 才知道，所以 `resolve_part_number` 的預測可能是 auto 而下載時是 manual。
- **`required_terms`**：`{MISUMI_CAD, CADENAS}`。
- **格式代碼與 `log_format_code`**：`STEP_AP214 → "STEP-AP214"`。`SOLIDWORKS` 預設 `"SOLIDWORKS-NATIVE"`；`job.info.format_versions` 中，key 去掉 `®` 並去掉前後空白後不分大小寫等於 `SOLIDWORKS` 的那一組裡，第一個 `label` 不分大小寫含 `native` 的選項，若它的 `format` 去掉前後空白後不分大小寫是 `SOLIDWORKS` 或以 `SOLIDWORKS-` 開頭，就改用這個 `format` 的原文（登入後的實際回應是 `{"label": "(Native) >=2015", "format": "SOLIDWORKS"}`，facts §5.6.4）。其他情況（沒有這一組、沒有 Native 選項、`format` 不是 SolidWorks 的代碼）用預設值。facts §5.6.6 確認 `SOLIDWORKS` 與 `SOLIDWORKS-<任意字尾>` 都有效、產出的檔案相同，所以只在網站明確標示為 Native 時才採用網站給的字串，其他時候用已驗證的預設值。`generate` 送出的 `format` 與 `log_format_code(fmt)` 用同一個函式；`log_format_code` 沒有 `CadInfo` 可看，回預設值。這張表與規則只存在 provider 內。
- **規則靜態檔的路徑**（`cadenas` 角色，常數在 `api.endpoints`）：
  - service：`/23d-libs/misumi_schematic/vona/find_type/find_type_service.js?2`（`?2` 是網站帶的版本參數，假服務只以路徑比對）。
  - lookup：`/23d-libs/misumi_schematic/vona/lookup/<型別第一個字元的小寫>.js`。
  - 規則檔：`/23d-libs/misumi_schematic/vona/rules/<prj 前兩段目錄>/<規則檔名>.js`，例：prj `metric/34_cylinders/mgclf_asmtab.prj`、規則檔名 `mgclf_asmtab.prj` → `rules/metric/34_cylinders/mgclf_asmtab.prj.js`。每一段以 URL 編碼（`safe=""`）放進路徑；規則檔名或 prj 的段落為空、是 `.`／`..`、含 `/` 或 `\` 時是 `UpstreamError("CADENAS rules returned an unusable path")`（規則檔名來自外部的 JS）。
- **`generate(job)` 的流程**（`pn = job.ref.part_number`；每一步的 INFO log 經 `cad_step(clock, <步驟>, "cadenas", pn)`，步驟名稱是 Logging 列出的 `rules`、`validate`、`download`；`CadService` 另外以 `generate` 步驟包住整個呼叫）：
  1. **prj**：`prj = job.info.prj` 去掉開頭的 `/`。
  2. **`rules` 步驟**（規則計算；這一步不送驗證或產生請求）：
     1. `async with rules.session() as s:`，先於任何 CADENAS 請求。`RuleEngineUnavailable` → 回 `ManualVerdict(js_engine_unavailable, <說明 JS 引擎無法載入，請真人用商品頁下載>, None)`，所以引擎無法載入時 CADENAS 主機不會收到任何請求（連規則靜態檔都不取）。
     2. `service = cache.get(<service 路徑>)`；`None`（404）→ `UpstreamError("CADENAS find_type_service.js not found")`，網站結構改了，不是這個型號的問題。
     3. `s.load_service(service)`；`type_ = s.find_type(pn)`。
     4. 以下情況回 `ManualVerdict(no_rule_file, <說明 CADENAS 沒有這個型號的規則，請真人用商品頁下載>, None)`，不送驗證與產生請求：`type_` 為 `None`；`cache.get(<lookup 路徑>)` 為 `None`；`s.lookup(lookup, type_)` 為 `None`。
     5. lookup 回傳的 prj 去掉開頭 `/` 後與第 1 步的 `prj` 不同 → `UpstreamError(client.host, None, "CADENAS rules disagree with MISUMI prj")`，不改用任一方猜測。這個比對在取規則檔之前，所以不送規則檔、驗證與產生請求。
     6. `rule = cache.get(<規則檔路徑>)`；`None`（404）→ `ManualVerdict(no_rule_file, ...)`（同第 4 點）。
     7. `vars = s.run_rule(rule, pn, type_, <lookup 回傳的 prj 原值>)`。
     session 在這一步結束時關閉（子行程結束），之後的 HTTP 請求不佔用子行程。
  3. **`validate` 步驟**：`v = client.validate_vars(prj, vars)`。
     - `v.prj_ok` 為假 → `UpstreamError(client.host, None, "CADENAS rejected the computed vars (prjOK != 1)")`。
     - `v.lina` 為 `None` → `UpstreamError(client.host, None, "test.vbs returned no LINA")`。
     - `ensure_same_part(pn, [PartEvidence("test.vbs LINA", v.lina)])`：不符時 raise `PartMismatch`（`CadService` 補上網址），不送產生請求。這是 facts 的「悄悄給錯型號」陷阱的第一道檢查：vars 不完整時 CADENAS 不報錯，會以預設列產生另一個型號。
  4. **零件字串**：`"{$CADENAS_DATA/23d-libs/misumi/" + prj + "}"` 後面依 `v.tbl_vars` 的順序接 `",{" + K + "=" + V + "}"`。一律用伺服器回傳的 `tblVars`，不用第 2 步算出的 vars（伺服器正規化過的值才是產生要的）。組法只存在 `api.endpoints` 的 `cadenas_part_string(prj, tbl_vars)`。
  5. **`download` 步驟**：`xml_url = client.generate(part, <格式代碼>)` → `order = client.download_xml(xml_url)`（經下方的 404 重試）。
     - `order.message` 非 `None` → `UpstreamError(client.host, None, "CADENAS: " + message)`（訊息是服務的錯誤文字，例如 `Invalid format X selected!`，不含使用者資料）。
     - `order.zip_url` 為 `None` → `UpstreamError(client.host, None, "download.xml lists no zip")`：CADENAS 在 302 時已經產生完成，不輪詢。
     - `http.download(order.zip_url, job.work_dir / <ZIPFILE 檔名>, max_bytes=ZIP_MAX_TOTAL_BYTES)`（經下方的 404 重試）；`<ZIPFILE 檔名>` = `download_file_name(order.zip_url)`（與 download.xml 中的名稱相同）。
     - 「經 404 重試」是指 `retry_not_found(clock, <url>, <這次 GET>, deadline=job.deadline)`（見 api「redirect 與 download.xml 的共用函式」）；download.xml 與 zip 各自是一次獨立的重試範圍。
  6. **結果**：`GeneratedCad(zip_path, evidence, root_hint)`。
     - `evidence`：每個 `nb` 非 `None` 的 `OrderPart` 一筆 `PartEvidence("download.xml NB", nb)`。LINA 已在第 3 步檢查過，不放進這裡：沒有任何 `NB` 時證據為空，`CadService` 的比對因此以「沒有證據」失敗，不會只憑 LINA 就接受一個無法確認型號的 zip。
     - `root_hint`：第一個 `root_file` 非 `None` 的 `OrderPart` 的 `root_file`（`ROOT="1"`）；沒有時 `None`。`DownloadArea` 以它和相對路徑及檔名比較，對不上時退回依副檔名選主檔。
- **`file_evidence(staged)`**：`[]`。型號的證據來自 `LINA` 與 download.xml 的 `NB`；STEP 檔名是否等於型號沒有確認（facts §5.6.6 只記錄 SolidWorks 的主檔名），所以不以檔名當證據。
- **錯誤**：`client`、`cache` 與 `http` 的 `UpstreamError`／`Blocked`，以及 `RuleEvaluationFailed`、`RulesFormatChanged`、`PartMismatch` 都原樣傳出，商品頁網址由 `CadService` 統一補上。`RuleEngineUnavailable` 是唯一在 provider 內轉成結果的例外。
- **`logs_download`**：`False`。網站在 CADENAS 下載後是否寫下載歷史沒有確認，Phase 11 以真實登入確認後決定。
- **規則靜態檔快取（`CadenasRuleCache`）**：在記憶體中以 `path` 為鍵（含 `?2`），不寫磁碟，只有它一個寫入者。
  - `get(path)`：有未過期的項目時直接回傳，不發請求。否則呼叫 `client.fetch_static(path)`：`None`（404）→ 回 `None`，不快取；`max_age_seconds` 為 `None` → 回傳內容，不快取；其他 → 存成 `(text, clock.monotonic() + max_age_seconds)` 並回傳。
  - 過期以注入的 `Clock.monotonic` 判斷：`clock.monotonic() < expires_at` 時命中。
  - 同一個 `path` 的並行未命中只發一次請求（以 `path` 為鍵的 `asyncio.Lock`；等待者在鎖內重新檢查快取）。
  - 每次寫入時順便移除已過期的項目，所以記憶體中只留最近一個 max-age 內用過的檔案（facts：`max-age=3600`；service 約 1 MB，lookup 與規則檔各數百 KB 級）。這是實作上的記憶體上限，從公開介面觀察不到（過期的 path 不論是否已被移除都會重新請求），所以不列入測試案例。
  - 為什麼快取：每次下載都重抓等於多三個 MB 級的請求（R12.5）。快取命中不經過 `HttpClient`，所以不計入節流。
- **規則 JS 沙盒（`RuleEvaluator` + `rules_worker`）**：
  - **子行程**：每個 `session()` 啟動一個短命子行程 `[sys.executable, "-I", "-m", "misumi_mcp.cad.rules_worker", "--engine", <engine_module>, "--memory-limit-mb", <n>, "--eval-timeout", <秒>]`（`asyncio.create_subprocess_exec`，stdin／stdout 為 pipe，stderr 為 `DEVNULL`）。`-I` 讓子行程不讀環境變數與使用者 site、不把目前目錄放進 `sys.path`；套件經安裝（uv 的 editable 安裝也是）才能以 `-m` 匯入。stderr 丟棄：子行程自己把所有錯誤轉成協定訊息，不印出 traceback（可能含規則值），也避免沒人讀的 pipe 塞滿而卡住。
  - **協定**：雙向都是一行一個 UTF-8 JSON 物件（`json.dumps` 的預設輸出不含換行），以 `\n` 結尾；讀取時去掉結尾的 `\r`。父行程讀取的單行上限 1 MiB（`asyncio` stream 的 `limit`），超過是 `RuleEvaluationFailed("protocol")`。子行程的 stdout 只寫協定訊息：啟動時先把 `sys.stdout` 換成 stderr，協定改寫原本的 stdout buffer。
    - **握手**（子行程啟動後第一行）：`{"ready": true}`；或 `{"ready": false, "error": "engine_unavailable"}` 後以狀態 0 結束。子行程以 `importlib.import_module(engine)` 匯入引擎，建立 `MiniRacer()` 並求值 `1+1`；三者任一失敗（`ImportError`、找不到原生程式庫等任何例外）都是 `engine_unavailable`。父行程收到後 raise `RuleEngineUnavailable`。啟動子行程本身失敗（`create_subprocess_exec` raise `OSError`，例如 `sys.executable` 無法執行）同樣 raise `RuleEngineUnavailable`：這台機器無法執行規則，結果與引擎缺少相同，都回 `js_engine_unavailable`。
    - **請求**：`{"id": <整數，從 1 遞增>, "op": <op>, ...}`，`op` 與欄位：
      | `op` | 欄位 | 成功時的 `result` |
      |---|---|---|
      | `load_service` | `source` | `null` |
      | `find_type` | `part_number` | 字串或 `null` |
      | `lookup` | `source`、`type` | `[prj, 規則檔名]` 或 `null` |
      | `run_rule` | `source`、`part_number`、`type`、`prj` | `{"<K>": "<V>", ...}` |
    - **回應**：`{"id": <同請求>, "ok": true, "result": ...}` 或 `{"id": ..., "ok": false, "error": <種類>}`。種類：`format_changed`（另有 `"marker"`）、`timeout`、`out_of_memory`、`js_error`、`bad_request`。回應不帶 JS 例外的訊息原文。父行程把 `format_changed` 轉成 `RulesFormatChanged(marker)`，其他轉成 `RuleEvaluationFailed(<種類>)`（`bad_request` 是 `"protocol"`）。
    - **結束**：父行程關閉 stdin；子行程讀到 EOF 後關閉 context 並以狀態 0 結束。
  - **時限**（真實時間，不經注入的 `Clock`：對象是真的子行程）：
    - 子行程內每次 `eval` 帶 `--eval-timeout` 的時限（= `rules_eval_timeout_seconds`），逾時回 `timeout`。
    - 父行程等待握手與每個回應最多 `rules_eval_timeout_seconds + RULES_KILL_GRACE_SECONDS`（常數 2 秒）；逾時就殺掉子行程並 raise `RuleEvaluationFailed("timeout")`。這是 V8 沒有依時限中止時的保險。
    - 子行程在回應之前結束（stdout EOF 或行程結束）→ `RuleEvaluationFailed("worker_exited")`；回應不是 JSON 物件或 `id` 不符 → `RuleEvaluationFailed("protocol")`。
  - **失敗後不重用**：任何錯誤回應或上述失敗之後，父行程殺掉子行程，session 進入關閉狀態，之後對同一個 session 的呼叫 raise `RuleEvaluationFailed("session_closed")`。新的 `session()` 啟動新的子行程，不受影響。
  - **一律回收**：`session()` 的離開（正常、例外或 task 被取消）都確保子行程結束：先關 stdin 等最多 `RULES_KILL_GRACE_SECONDS`，沒結束就 `kill()`（POSIX 的 SIGKILL、Windows 的 TerminateProcess），再 `wait()`。等待以 `asyncio.shield` 保護，所以取消不會留下沒回收的子行程。`active_workers` 在確認結束（`wait()` 返回）後減一，所以 `RuleEvaluationFailed` 或 `RulesFormatChanged` 傳到呼叫端時，該子行程已經不在。
  - **子行程內**：一個 `MiniRacer` context，以 `--memory-limit-mb` 設 V8 的硬性記憶體上限，超過時回 `out_of_memory`（V8 直接讓行程結束時，父行程看到的是 `worker_exited`）。結束前明確 `close()`：多個大型 context 留給直譯器關機時回收，會讓 mini-racer 0.14.1 的行程卡住不結束。
  - **context 的全域**：建立 context 後先求值一段固定的前置程式，只定義 `window`（指向全域物件自己）、`location = {search: ''}`、方法都是空函式的 `console`（`log`、`info`、`warn`、`error`、`debug`）、`$_POST = ''`。不註冊任何 Python 函式，所以沒有檔案、網路、行程存取；`require`、`process`、`fetch`、`XMLHttpRequest` 都不存在。mini-racer 自己安裝的 `setTimeout`／`clearTimeout` 只在 context 內排程，不提供對外能力。子行程本身不發請求，所有檔案內容都由父行程經 `CadenasRuleCache` 取得後傳入。
  - **各 op 在 context 中做的事**（呼叫參數一律以 JSON 字面值嵌入呼叫程式碼，不以字串拼接值）：
    - `load_service`：移除 jQuery 與自動啟動後求值。
      - jQuery：banner 是一行 `/*! jQuery v1.7.1 jquery.com | jquery.org/license */`（facts §5.6.6）。從第一個 `/*! jQuery v` 起，到它之後第一個 `/****` 為止（不含）的文字移除；`/****` 從 banner 之後開始找，所以 banner 之前的 `//****` 註解行不影響。任一個標記找不到 → `format_changed`（`marker: "jquery_banner"`），不猜行號。
      - 自動啟動：錄下的檔案以一個保護區塊結束，之後沒有其他內容：`if(window.HOSTNAME != undefined){`、`  onPN();`、`}`（CRLF 換行）。移除 jQuery 後，原始碼（去掉結尾空白）必須以這個區塊結束：`if`、`(window.HOSTNAME != undefined)`、`{`、`onPN();`、`}`，各記號之間的空白與換行（含 CRLF）都可以有或沒有、多寡不限；區塊內恰好一個 `onPN();`，沒有其他述句。整個區塊移除。不是這樣結束 → `format_changed`（`marker: "onpn_autostart"`）。
      - 每個 session 只求值一次；`find_type` 與 `run_rule` 在 `load_service` 成功之前呼叫是 `bad_request`。
    - `find_type`：求值 `findType(<pn>)`；結果是非空字串時回傳，`undefined`、`null`、`false`、空字串時 `null`，其他值以 `String()` 轉換。
    - `lookup`：求值 `source`（定義全域 `LOOKUP`），取 `LOOKUP[<type>]`。`LOOKUP` 不是物件 → `format_changed`（`marker: "lookup"`）；沒有這個 key → `null`；值不是至少兩個字串的陣列 → `format_changed`（`marker: "lookup"`）；否則回前兩個字串。不需要先 `load_service`。
    - `run_rule`：求值 `source`（定義全域 `RULES`，覆蓋前一次的），再呼叫 `m.run(<pn>, <type>)` 與 `m.build(<prj>)`（`m` 由 service 定義，facts §5.6.6 第 3 步）。`m.build` 的結果沒有物件型別的 `vars` → `format_changed`（`marker: "build_result"`）；`vars` 的每個值以 `String()` 轉成字串，依原順序回傳。
    - JS 例外 → `js_error`；引擎的時限 → `timeout`；記憶體上限 → `out_of_memory`。
  - **為什麼用子行程**：V8 的崩潰、卡住或記憶體暴增只影響子行程，不影響 MCP server；代價是每次 CADENAS 下載多約 0.2–1 秒的啟動時間（匯入 mini-racer 的原生程式庫）。
  - **平台**：只用 `asyncio.create_subprocess_exec`、pipe 與 `Process.kill()`／`wait()`，Windows（Proactor event loop，預設）與 Linux 行為相同，不用 `os.kill`、訊號或 POSIX 專屬的 API。mini-racer 0.14.1 的 wheel 是 `py3-none`（以 ctypes 載入，不綁 CPython 版本），提供 Windows x64／arm64、macOS、glibc >= 2.27 的 Linux x86_64／aarch64 與 musl Linux（steering tech.md 的 Known Limitations）。
- **Dependencies:** `CadenasClient`、`CadenasRuleCache`、`RuleEvaluator`、`HttpClient.download`、`api.download_xml.retry_not_found`、`Clock`、`cad.steps.cad_step`、`ensure_same_part`。

### cad — `Web2CadProvider` 與 `WEBASSISTANT_FIRMS`
- **Purpose:** 製造商 CAD 服務（`cadSiteType` 2）。第一版只有 SMC 能自動下載（facts §5.6.7）；其他製造商回讓真人接手的 manual 結果。
- **Interfaces:**（`cad/providers/web2cad.py`）
  ```python
  @dataclass(frozen=True)
  class WebAssistantFirm:
      endpoint: WebAssistantEndpoint          # api.models：firm、entry_script、cname、server_type（見 WebAssistantClient）
      vendor_host: str                        # "webassistants.partcommunity.com"：製造商網址的 host 必須等於它（小寫比較）
      format_codes: Mapping[CadFormat, str]   # SOLIDWORKS → "SOLIDWORKS", STEP_AP214 → "STEP-2.14a"
      terms: frozenset[TermId]                # {MISUMI_CAD, CADENAS, SMC_EULA}

  SMC_FORMAT_CODES: Mapping[CadFormat, str]   # {SOLIDWORKS: "SOLIDWORKS", STEP_AP214: "STEP-2.14a"}
  WEBASSISTANT_FIRMS: Mapping[str, WebAssistantFirm]   # 以 CadInfo.firm 為鍵；第一版只有 "smc_jp" 一列

  class Web2CadProvider:                      # 實作 CadProvider
      name = "smc"
      logs_download = False
      def __init__(self, client: WebAssistantClient, http: HttpClient, clock: Clock, *,
                   firms: Mapping[str, WebAssistantFirm] = WEBASSISTANT_FIRMS): ...
  ```
  `main` 建立 `Web2CadProvider(WebAssistantClient(http, HostTable.from_settings(settings)), http, clock)`，登記成 `ProviderRegistry` 對應表的 `CadSiteType.WEB2CAD` 項。測試以 `firms=` 注入含額外 firm 的表（T-69）；provider 不讀全域表以外的任何設定，加一個製造商就是表中加一列。
  - `smc_jp` 這一列：`endpoint = WebAssistantEndpoint(firm="smc_jp", entry_script="$CADENAS_DATA/23d-libs/smc_jp_assistant/entry.vbb", cname="smc_jp", server_type="SUPPLIER_EXTERNAL_smc_jp")`、`vendor_host="webassistants.partcommunity.com"`、`format_codes=SMC_FORMAT_CODES`、`terms={MISUMI_CAD, CADENAS, SMC_EULA}`。
  - 請求一律送到 `webassistants` 角色（`host_overrides` 可以覆寫）；`vendor_host` 只用來判斷 `CadInfo` 中的製造商網址，不用來組請求網址。所以測試中製造商網址是正式主機（fixture 的原值），請求卻到假服務。
- **製造商網址**：`assess` 與 `generate` 讀 `CadInfo.vendor_url`（`web2cadUrl` 優先，否則 `prj`，見 `CadInfo` 的解析）。主機 = `urlsplit(vendor_url).hostname`（小寫，不含埠）；`vendor_url` 為 `None`、不是 `http://`／`https://`、或沒有主機時視為「沒有主機」。原值可能帶 `vonaid`、`LogID`，所以 provider 不把它寫進 log 或結果；對外的網址一律是 `vendor_url_from(info)`。
- **`assess`**（純函式，不發請求）依下列順序判斷，第一個符合的就是結果：
  1. `info.has_dynamic_3d` 為假 → `ManualVerdict(no_cad, ...)`（防守，registry 已先判定）。
  2. `info.firm` 在 `firms` 中，且主機等於該列的 `vendor_host` → `Supported("smc")`。
  3. 主機分類表（只存在 provider 內）：
     | 主機 | 判定 | `message` 的意思 |
     |---|---|---|
     | `service.web2cad.co.jp`，或以 `.partcommunity.com` 結尾、且不是任何一列的 `vendor_host`（例：`thk-guest.partcommunity.com`、`chelic2.partcommunity.com`） | `ManualVerdict(cloudflare_portal, ...)` | 製造商的 CAD 入口有 bot 挑戰，無法自動下載，請真人從 `vendor_url` 或商品頁下載 |
     | `www3.panasonic.biz` 或 `industry.panasonic.com` | `ManualVerdict(vendor_auth_required, ...)` | 製造商的下載中心要求製造商帳號（email 驗證），請真人下載 |
  4. 其他（包括「沒有主機」、firm 不在表中但主機是某一列的 `vendor_host`、firm 在表中但主機不符）→ `ManualVerdict(unsupported_vendor, ...)`：說明這個製造商的 CAD 服務尚未支援自動下載，請真人下載。
  
  每個 `ManualVerdict` 的 `vendor_url` 都是 `vendor_url_from(info)`（可以是 `None`）。THK、CHELIC、Panasonic 是 facts §5.6.7 觀察到的樣本；判斷只看主機，不看 `firm`（Panasonic 的 `firm` 是空字串）。
- **`required_terms(info)`**：`info.firm` 在表中 → 該列的 `terms`；否則 `{MISUMI_CAD, CADENAS, SMC_EULA}`（registry 只對支援的判定呼叫它，這是防守：不在表中時要求最多，不會少要求）。
- **格式代碼**：`generate` 送出的 `format` = 該列的 `format_codes[job.fmt]`。`log_format_code(fmt)` 沒有 `CadInfo` 可看，回 `SMC_FORMAT_CODES[fmt]`；它只在 `logs_download` 為真時被呼叫，第一版不會被呼叫。
- **`generate(job)` 的流程**（`pn = job.ref.part_number`；每一步的 INFO log 經 `cad_step(clock, <步驟>, "smc", pn)`，步驟名稱取自 Logging 的清單：`validate`、`download`、`poll`；`CadService` 另外以 `generate` 步驟包住整個呼叫）：
  1. **再判定一次**：`v = self.assess(job.info)`；不是 `Supported` 時回 `v`，不發任何請求。`firm = firms[job.info.firm]`。
  2. **`validate` 步驟**：
     1. **製造商網址的型號**：`query_value(<製造商網址>, "info")`。值非空時 `ensure_same_part(pn, [PartEvidence("vendor URL info", <值>)])`：不同時 raise `PartMismatch`，不發任何 webassistant 請求。沒有 `info` 參數，或參數存在但為空字串時，視為沒有，不做這一步（型號仍由第 4 步的 `NB` 與 `file_evidence` 的主檔 stem 確認）。
     2. `part = client.resolve_part(firm.endpoint, pn)`（`orderno` 是要求的型號原文）。`None` → `UpstreamError(client.host, None, "the manufacturer does not know part number <pn>")`（Error Handling 情境 9 的「製造商找不到型號」），不送產生請求。
  3. **`download` 步驟**：
     1. `xml_url = client.generate(firm.endpoint, part, firm.format_codes[job.fmt])`。
     2. `order = retry_not_found(clock, xml_url, lambda: client.download_xml(xml_url), deadline=job.deadline)`，接著判斷，直到得到 zip 網址：
        - `order.message` 非 `None` → `UpstreamError(client.host, None, "SMC: " + message)`，不再重抓，不下載 zip。
        - `order.zip_url` 非 `None` → 結束重抓。
        - 兩者都是 `None`（尚未完成）→ 重抓：若 `clock.monotonic() + 1.0 > job.deadline`，不等待，raise `DeadlineExceeded("SMC did not list a zip before the deadline")`；否則 `await clock.sleep(1.0)` 後再以同樣經 `retry_not_found`（`deadline=job.deadline`）的 `client.download_xml(xml_url)` 重抓，回到判斷。第一次重抓之前進入 `poll` 步驟（`cad_step(clock, "poll", "smc", pn)`，包住所有重抓），第一次就列出 zip 時沒有 `poll` 步驟。
        
        重抓的間隔固定 1 秒（網站前端的輪詢間隔，facts §5.6.7），次數只受 `job.deadline` 限制；每次重抓都是一個經 `HttpClient` 的請求，所以也受節流與 `within(deadline)` 的總時間限制。「尚未完成」（200 而沒有 zip）是輪詢；404 是每一次 GET 自己的 `retry_not_found`，兩者分開計算。
     3. `zip_path = retry_not_found(clock, order.zip_url, lambda: http.download(order.zip_url, job.work_dir / download_file_name(order.zip_url), max_bytes=ZIP_MAX_TOTAL_BYTES), deadline=job.deadline)`；`download_file_name` 是 `DownloadArea` 一節的共用函式，名稱不可用時它 raise `UpstreamError`。
  4. **結果**：`GeneratedCad(zip_path, evidence, root_hint)`。
     - `evidence`：每個 `nb` 非 `None` 的 `OrderPart` 一筆 `PartEvidence("download.xml NB", smc_part_name(nb))`。SMC 的 download.xml 帶 `NB`，而且與主檔 stem 一樣帶括號字尾（`CXSL6-10` 的 `NB` 是 `CXSL6-10(0_0_0)`，facts §5.6.7），所以以同一個 `smc_part_name` 去掉字尾後才比對：`CXSL6-10(0_0_0)` → `CXSL6-10`，與要求的型號相同而被接受；`CXSL6-20(0_0_0)` → `CXSL6-20`，與要求的 `CXSL6-10` 不同，`CadService` 的比對 raise `PartMismatch`。download.xml 沒有 `NB` 時這裡是空的，型號由 `file_evidence` 確認。第 2 步的 `info` 不放進這裡：它說明的是 MISUMI 給的網址，不是產生出來的檔案。
     - CADENAS 的 `NB` 是型號原文、沒有這種字尾（facts §5.6.6），所以 `CadenasProvider` 的證據不經這個正規化；正規化只屬於 SMC 的檔名與 `NB` 形狀，不放進共用的 `ensure_same_part`。
     - `root_hint`：第一個 `root_file` 非 `None` 的 `OrderPart` 的 `root_file`；沒有時 `None`。
- **`smc_part_name(value)`**（`cad/providers/web2cad.py` 的模組層級函式，SMC 型號字串的唯一正規化規則，`NB` 證據與 `file_evidence` 都呼叫它）：去掉 `value` 結尾的一組「括號字尾」，也就是結尾的 `(…)`，括號內不含 `(` 或 `)`；只去掉一組：`CXSL6-10(0_0_0)` → `CXSL6-10`、`CDM2B32-100TZ(0_0)` → `CDM2B32-100TZ`、`KQ2L01-34AP` → `KQ2L01-34AP`（沒有字尾，不變）、`A(B(C))` → `A(B(C))`（括號內有括號，不是括號字尾，不變）。去掉之後是空字串時（例如 `(0_0)`）回原值。
- **`file_evidence(staged)`** → `[PartEvidence("main file", smc_part_name(staged.main_file.stem))]`。stem 只去掉最後一個副檔名（`CXSL6-10(0_0_0).sldasm` → `CXSL6-10(0_0_0)` → `CXSL6-10`）。SMC 組合件的零件檔名不等於型號（`CXSL610-10(0_0)_BODY.sldprt`），所以只看主檔。
- **錯誤**：`client` 與 `http` 的 `UpstreamError`／`Blocked`、`DeadlineExceeded` 與 `PartMismatch` 都原樣傳出，商品頁網址由 `CadService` 統一補上。provider 不 raise 其他例外，也不把錯誤轉成 manual 結果：`assess` 判定支援之後的失敗都是錯誤。
- **`logs_download`**：`False`。網站在 SMC 下載後是否寫下載歷史沒有確認，Phase 11 以真實登入確認後決定（任務 11.2）。
- **條款**：SMC 的 EULA 只是前端 cookie，伺服器端不記錄，`cgi2pview` 也沒有「已同意」欄位（facts §5.6.7）；本專案仍以 `terms` 要求真人在登入網頁同意（R3.5），在任何 webassistant 請求之前由 `CadService` 檢查。
- **Dependencies:** `WebAssistantClient`、`HttpClient.download`、`api.download_xml.retry_not_found`、`download_file_name`、`cad.steps.cad_step`、`ensure_same_part`、`vendor_url_from`。

### cad — `DownloadArea`
- **Purpose:** `downloads/` 的唯一寫入者。負責安全解壓、主檔選擇、原子就位。
- **Interfaces:**
  ```python
  class DownloadArea:
      def __init__(self, settings: Settings, clock: Clock, *,
                   max_total_bytes: int = ZIP_MAX_TOTAL_BYTES, max_files: int = ZIP_MAX_FILE_COUNT): ...
          # 根目錄是 settings.downloads_dir，鎖檔在 settings.locks_dir；上限可在建構時縮小，測試以 KB 級的 zip 驗證上限
      def work_dir(self) -> Path: ...                       # downloads/.work/<pid>-<uuid>/，provider 放 zip 的地方
      async def stage(self, part_number: str, fmt: CadFormat, zip_path: Path,
                      root_hint: str | None) -> StagedArchive: ...
      async def commit(self, staged: StagedArchive, *, provider: str) -> Downloaded: ...   # provider 只填進 Downloaded.provider
      async def discard(self, staged_or_work: StagedArchive | Path) -> None: ...
      def sweep_stale_work(self) -> None: ...               # 啟動時呼叫

  def download_file_name(url: str) -> str: ...   # cad/archive.py 的模組函式；provider 下載 zip 時的本機檔名
  ```
- **`download_file_name(url)`**：網址路徑的最後一段，URL 解碼一次，當成工作目錄中 zip 的本機檔名。這個名稱必須通過與 `stage` 檢查壓縮檔項目相同的名稱規則（同一個函式，不另寫一份）：不是空字串、`.`、`..`；不含 `/`、`\`、控制字元或 `<>:"|?*`；結尾不是 `.` 或空白；不是 Windows 保留名稱：取第一個 `.` 之前的部分（`CON.tar.zip` 取 `CON`），去掉結尾的空白與點後，不分大小寫地與保留名稱比較，因為 Windows 也是這樣判定。不通過時 raise `UpstreamError(<網址的 host>, None, "download URL has no usable file name")`，因為名稱來自 CAD 服務的回應。RapidDesign、CADENAS 與 Phase 8 的 Web2Cad 都用它決定 zip 的本機檔名，不各自解析網址。
- **最終位置**：`downloads/<part_dir_name(型號)>/<fmt.value>/`，內含解出的檔案與 `<原 zip 檔名>`。
- **`stage`**：`zip_path` 必須在 `work_dir()` 建立的工作目錄（即 `job.work_dir`）之內；不在時是呼叫端的程式錯誤，raise `ValueError`（不是 `ArchiveError`，`error_response` 不對應，會原樣傳出），不另寫搬移外部 zip 的分支。在工作目錄的內容目錄（`<work_dir>/content/`，即 `StagedArchive.extract_dir`）解壓，解壓成功後把原 zip 移進同一個內容目錄（`StagedArchive.zip_path` 指向那裡）。所以內容目錄就是最終目錄的完整內容，`commit` 只換名這一個目錄。
  - **拒絕的項目**：
    - 路徑類：絕對路徑、`..`、磁碟代號、符號連結。
    - Windows 不合法的名稱：含 `:` 或 `\`、Windows 保留名稱、結尾是 `.` 或空白。保留名稱的判定：路徑的每一段取第一個 `.` 之前的部分（`CON.tar.zip` 取 `CON`），去掉結尾的空白與點後，不分大小寫地與保留名稱比較（Windows 的判定方式）；`download_file_name` 用同一個規則。
    - 同一個 zip 中路徑只差大小寫的兩個項目。
    - 名稱（項目本身，或它的第一層目錄）與 zip 自己的檔名相同的項目（不分大小寫）：原 zip 會被移進同一個內容目錄，同名時會覆蓋或衝突。

    這些在 Windows 上會寫錯位置或互相覆蓋，所以整個 zip 視為 `ArchiveError`，不修正名稱。
    - 這些規則檢查項目的**原始名稱** `ZipInfo.orig_filename`，不是 `ZipInfo.filename`：`zipfile` 讀取時會把 `filename` 中的 `\` 換成 `/`，只看 `filename` 就看不到 `\`。
  - **大小上限**：解壓時邊寫邊計算實際寫出的位元組，不信任 zip 標頭宣告的大小。總量超過 500 MB 或項目數（檔案與目錄）超過 2000（`config.py` 常數）時立即停止，並 `ArchiveError`。
  - **主檔選擇**：候選是解出的全部一般檔案；副檔名比較不分大小寫（`.SLDPRT` 等同 `.sldprt`）。
    1. 有 `root_hint`：與每個檔案的相對路徑（以 `/` 分隔）及檔名比較，不分大小寫。恰好一個檔案相符 → 用它；沒有或多於一個相符 → 繼續下一步（提示不可靠不是錯誤）。
    2. 依 `fmt` 只看該格式的副檔名：
       - `SOLIDWORKS`：恰好一個 `.sldasm` → 用它；沒有 `.sldasm` 而恰好一個 `.sldprt` → 用它。有兩個以上 `.sldasm` 時不改看 `.sldprt`。
       - `STEP_AP214`：`.stp` 與 `.step` 合計恰好一個 → 用它。
    3. 都不成立（沒有、或多於一個）→ `ArchiveError`。
  - `StagedArchive.files` 是全部解出的檔案（不含 zip），`Downloaded.files` 是它們換到最終位置後的絕對路徑，依排序鍵 `(rel.casefold(), rel)` 排序，`rel` 是以 `/` 分隔的 POSIX 形式相對路徑字串（與平台無關）；`main_file` 也是最終位置的絕對路徑，`zip_path` 是最終目錄中的原 zip（`downloads/<part_dir_name>/<fmt>/<原 zip 檔名>`）。
- **`commit`**：
  - 以該目標的 `ProcessLock`（`locks/download-<part_dir_name>-<fmt>.lock`，先排行程內的 asyncio lock）持鎖，所以不論同一行程或不同行程，同一個（型號, 格式）一次只有一個 commit。鎖在換名重試的 `Clock` 等待期間一直持有。
  - 依序：
    1. 舊的最終目錄換名到 `downloads/.orphaned/<pid>-<uuid>/`。
    2. 內容目錄（`StagedArchive.extract_dir`，含解出的檔案與原 zip）換名成最終目錄。
    3. 在舊目錄旁建立空的標記檔 `.orphaned/<pid>-<uuid>.superseded`，再刪除舊目錄，最後刪除標記檔。
  - **為什麼舊目錄放在 `.orphaned/`**：第 2 步失敗而換回也失敗時，舊目錄是使用者唯一完整的版本，必須保留；`sweep_stale_work` 在 `.orphaned/` 中只刪除有被取代標記的目錄（見第 3 步）。第 1 步就直接換名到這裡，而不是之後再搬：換回失敗通常是因為檔案被其他程式開著，這時再換名一次也會因為同樣的原因失敗。
  - **Windows 的檔案鎖**：換名遇到 `PermissionError`（檔案被 SolidWorks 開啟、或被防毒軟體掃描中）時，以 0.2、0.4、0.8、1.6 秒做最多 4 次有限重試，等待經過 `Clock`。
    - 仍失敗、且是第 1 步失敗：舊目錄原封不動，新內容丟棄，raise `TargetInUse(path)`。
    - 仍失敗、且是第 2 步失敗：把舊目錄換名回原位再 raise `TargetInUse`。換回也失敗時，舊目錄留在 `.orphaned/`，錯誤中附上它的位置。
    - 第 3 步刪除失敗只記 log，標記檔留著，留給 `sweep_stale_work`。
  - **刪除目錄**：一律經 `shutil.rmtree`；遇到 `PermissionError` 時清除樹中檔案的唯讀屬性；只有確實清除了某個檔案的唯讀屬性時才重試一次，沒有任何檔案被改變時直接再 raise。重試仍失敗或沒有重試時就放著（`.superseded` 標記檔保留），留給 `sweep_stale_work`。所以模擬「持續鎖住」的測試要讓每一次呼叫都失敗，只讓第一次失敗時那一次重試就會成功。
  - **標記檔只標示已被取代的舊版本**：它在第 2 步成功之後才建立，所以換回失敗時保留的舊目錄永遠沒有標記，清理程序不會刪它。標記檔放在舊目錄旁邊而不是裡面，因為舊目錄中的檔案可能仍被其他程式開著。第 2 步成功後、建立標記檔前當機時，已被取代的舊版本沒有標記而留在 `.orphaned/`；這只會多留一份檔案，不會刪掉需要保留的版本。
  - 因此最終目錄要嘛是舊的完整版本、要嘛是新的完整版本，不會出現半成品；換回失敗時，舊的完整版本在 `.orphaned/` 中。
- **檔案操作的接點**：`DownloadArea` 的換名一律經 `os.replace`，刪除目錄一律經 `shutil.rmtree`（刪除標記檔經 `os.remove`／`Path.unlink`），不用其他換名或刪除函式。這是測試注入失敗的接點：T-93、T-111、T-117 可以 monkeypatch `os.replace`（與 `shutil.rmtree`）在指定的來源或目標上 raise `PermissionError`，模擬被鎖住的檔案；方便時也可以在 Windows 上以真的開啟中的檔案 handle 造成鎖定。
- **`sweep_stale_work`**：只刪除 `.work/` 中最後修改時間超過 1 小時的目錄，絕不清空整個 `.work/`。在 `.orphaned/` 中只刪除旁邊有 `.superseded` 標記檔的目錄（刪完再刪標記檔），沒有標記的目錄一律不碰。
  - 單次下載受單一期限 `cad_timeout_seconds` 限制（見 `CadService`），而 `load_settings` 不接受大於 1800 秒的值，遠小於 1 小時，所以超過 1 小時的目錄一定屬於已結束的行程；另一個行程正在使用的目錄不會被刪掉。
  - 刪除失敗（被鎖住）就跳過。
- **Dependencies:** `Settings`、`ProcessLock`、`Clock`、`cad.models`。

### cad — `CadService`
- **Purpose:** `download_cad` 與 CAD 可用性判斷的流程協調者。
- **Interfaces:**
  ```python
  class CadService:
      def __init__(self, api: MisumiApi, auth: AuthSession, terms: TermsStore, registry: ProviderRegistry,
                   area: DownloadArea, http: HttpClient, settings: Settings, clock: Clock): ...
          # http 只用來進入 within(deadline)；provider 自己持有它們需要的 client
      async def download(self, part_number: str, fmt: CadFormat,
                         series_code: str | None) -> Downloaded | ManualResult: ...
      async def availability(self, refs: Sequence[CadRef], has_3d: bool) -> CadAvailability: ...
          # refs：型號的 cadIdList 每個 cadId 一個 CadRef，順序不變；可為空
  ```
- **`_choose(cad_ids, has_3d, fetch)`**：`download` 與 `availability` 共用的唯一選擇流程。
  - 依 `cad_ids` 的順序以 `fetch` 取得 `CadInfo`。`registry.assess` 判定為支援時就停止，然後把已取得的候選交給 `registry.choose`。
  - 停止條件就是 `assess`，不另寫規則。提前停止不會改變結果：`choose` 取的是第一個支援的候選，它之後的候選不影響選擇。沒有支援的候選時，所有候選都已取得，`choose` 的其他規則看得到全部候選。
- **單一期限**：`download` 一開始取 `deadline = clock.monotonic() + cad_timeout_seconds`，放進 `CadJob.deadline`，並以 `HttpClient.within(deadline)` 包住第 3–6 步（到比對完成為止）。
  - 解析型號、取得 CAD 資訊、規則計算、產生、輪詢、檔案下載都共用這一個期限；各 provider 的輪詢迴圈以 `job.deadline` 判斷何時停止，不各自從 `cad_timeout_seconds` 重新計時。
  - 規則計算的子行程仍有自己的 `rules_eval_timeout_seconds`。
  - `commit`（本機換名，有自己的重試上限與鎖逾時）與第 7 步的下載紀錄不在期限內。
  - 期限只經 `HttpClient.within` 、provider 輪詢對 `job.deadline` 的判斷，以及 404 重試的 `deadline=job.deadline` 生效；`generate` 回來之後不另做期限檢查，`stage`、比對與 `commit` 照常進行。
- **CAD 步驟中的錯誤附上商品頁網址**：第 3 步解析出 `CadRef` 之後，第 4–6 步（選擇、條款、`generate`、`stage`、比對）的錯誤都經同一個範圍（`_with_page_url(page_url)`，包住第 4–6 步的唯一一處）補上商品頁網址，讓真人可以手動下載；`page_url` 與 `manual_result` 的 `misumi_url` 相同。
  - `Blocked` 與 `UpstreamError`（`api` 層的例外，沒有網址欄位）包成 `CadStepFailed(cause, misumi_url)`（`cad.models`，`MisumiMcpError` 的子類別）。`error_response(CadStepFailed)` 是 `error_response(cause)` 的結果再加上 `misumi_url`，所以 `Blocked` 的 `host`／`blocked_until` 與 `UpstreamError` 的 `host`／`status` 都保留。
  - `PageLinkedError` 的子類別（`PartMismatch`、`ArchiveError`、`RuleEvaluationFailed`、`RulesFormatChanged`）在 `misumi_url` 為 `None` 時設成 `page_url` 後原樣再 raise（同一個例外物件，型別與其他欄位不變）；已經有網址的不改。
  - 這取代原本在 `_stage`（`ArchiveError`）與 `_verify`（`PartMismatch`）中各自以新物件重新 raise 的寫法：兩處刪除，`_verify` 只呼叫 `ensure_same_part` 並記 WARNING。原因是 provider 在 `generate` 內也會 raise 這類錯誤（CADENAS 的 `LINA` 不符、規則失敗），逐一在呼叫點補網址會讓每個新的錯誤來源各寫一次，漏寫時錯誤就沒有網址。
  - 第 1–3 步（`require_session`、條款、`search_types`、`partNumber/search`）的失敗發生在系列確定之前，原樣 raise，不帶 `misumi_url`。
  - 期限到時 raise `DeadlineExceeded`，丟棄工作目錄（情境 10）。
- **`download` 流程**（順序是契約的一部分：登入與條款的檢查一律排在任何 CAD 服務請求之前，否則未同意條款或未登入時仍會對 CAD 服務送出請求）：
  1. `require_session()`，未登入時 raise `NotLoggedIn`。
  2. 若 `TermId.MISUMI_CAD` 未被同意，raise `TermsMissing`。
  3. 解析型號：
     - `search_types(pn)` 取系列：依 `series_code` 過濾；多於一個時 raise `AmbiguousSeries(candidates)`，沒有時 raise `PartNotFound`。
     - `search_part_numbers(series, partNumber=pn)`（匿名，不帶 session）：raise `ApiError("series_not_found")` 或回 `totalCount == 0` 時 raise `PartNotFound`；`completeFlag != "1"` 時 raise `PartIncomplete`；取得 `cadIdList` 與 `has_3d`。`CadRef.brand_code` 取自選中的 `SeriesSummary.brand_code`（匿名的型號列不帶 `brandCode`，facts §10 第 19 項），不另打 `series_detail`。
     - 這兩個是型錄請求，不屬於 CAD 服務；「CAD 服務主機沒有收到請求」的案例（T-16、T-41）指的是 `cad/download` 與 provider 的主機。
  4. 以 `_choose(cad_ids, has_3d, fetch)` 選擇 CAD 服務，`fetch` 是經 `with_session` 的 `cad_download_info`。一般只需一個請求。
     - `with_session` 可能已經續期，所以 `_choose` 之後以 `require_session()` 重新取得目前的 `ValidSession`，放進 `CadJob.session`。provider 可以使用 `job.session`（例如 RapidDesign 的 `user_code`），拿到的一定是續期後的 session。
     - `choose` 回 `ManualVerdict` 時，以 `manual_result` 補上 `misumi_url` 後回傳。
  5. 若 `provider.required_terms(info)` 有未同意的條款，raise `TermsMissing(missing)`。
  6. `provider.generate(job)`：
     - 回 `ManualVerdict` 時清理工作目錄，並回 `manual_result(...)`。
     - 否則用 `DownloadArea.stage` 解壓，`ensure_same_part(pn, generated.evidence + provider.file_evidence(staged))` 比對。不符時 `discard` 並 raise `PartMismatch`（補上 `misumi_url`）。`stage` 的 `ArchiveError` 同樣 `discard` 後補上 `misumi_url` 再 raise。
     - 比對通過才 `commit(staged, provider=provider.name)`。
  7. 若 `provider.logs_download`：`CadLogEntry.fmt_code` 取自 `provider.log_format_code(fmt)`（格式代碼是 provider 的知識，`CadService` 不維護對應表），`provider` 取自 `provider.name`；以 `check_price`（數量 1，經 `with_session`；計價基礎的判斷與 `get_price` 相同，見 `MisumiApi`）取得價格欄位，再呼叫 `add_cad_log`。查價失敗時記 log，仍以 `unit_price`／`days_to_ship` 為 `None` 送出下載紀錄（body 不含價格欄位）；`add_cad_log` 失敗也只記 log。兩者都不影響結果。
- **`availability`**：在 `resolve_part_number` 得到完整型號時呼叫。
  - 它以同一個 `_choose` 選擇，候選是 `refs` 的全部 cadId（與 `download` 相同的順序與停止條件），`fetch` 是匿名的 `cad_preview`（不需要登入）。回傳 `auto(provider)` 或 `manual(reason)`。
  - `refs` 為空時不送出請求，結果交給 `registry.choose` 的規則：`has_3d` 時為 `fixed_reference_only`，否則為 `no_cad`。所以 `resolve_part_number` 一律呼叫 `availability`，不自己判斷空清單。
  - 匿名的 preview 不含固定 3D 檔清單；只有固定 3D 檔的型號由 `has_3d` 判定為 `fixed_reference_only`，與下載時的判定相同。
  - 這仍是預測：CADENAS 的規則檔存不存在，要到下載時才知道，所以下載時仍可能回 `no_rule_file`。
- **Dependencies:** `AuthSession`、`TermsStore`、`MisumiApi`、`ProviderRegistry`、`DownloadArea`、`Clock`。

### tools — MCP 工具
- **Purpose:** 參數檢查、呼叫下層、把結果與錯誤整理成 dict。每個模組提供 `register_<area>_tools(mcp)`。
- **Interfaces:**
  ```python
  # tools/auth.py
  def register_auth_tools(mcp: FastMCP, auth: AuthSession, terms: TermsStore, login_page: LoginPage) -> None: ...
  async def login() -> dict: ...              # {"url", "message", "logged_in"}（見下方）
  async def logout() -> dict: ...             # {"logged_out": True}
  async def get_login_status() -> dict: ...   # {"logged_in", "expires_at", "accepted_terms", "missing_terms", "login_url"}，必要時加 "reason"、"message"（見下方）
  # tools/search.py
  def register_search_tools(mcp: FastMCP, api: MisumiApi) -> None: ...
  async def search_parts(keyword: str | None = None, category_code: str | None = None,
                         specs: dict[str, list[str]] | None = None, page: int = 1) -> dict: ...
  async def browse_categories(category_code: str | None = None) -> dict: ...
  # tools/series.py
  def register_series_tools(
      mcp: FastMCP, api: MisumiApi,
      availability: Callable[[Sequence[CadRef], bool], Awaitable[CadAvailability]] | None = None,
  ) -> None: ...   # availability 是 CadService.availability 的簽名；None 時完整回應不含 "cad" 欄位
  async def get_series(series_code: str) -> dict: ...
  async def resolve_part_number(series_code: str, specs: dict[str, str | int | float] | None = None,
                                part_number: str | None = None) -> dict: ...
  # tools/price.py
  def register_price_tools(mcp: FastMCP, api: MisumiApi, auth: AuthSession) -> None: ...
  async def get_price(part_number: str, quantities: list[Quantity], brand_code: str | None = None) -> dict: ...
  # Quantity：嚴格的整數型別（不把 JSON 的 true 轉成 1），以 WrapValidator 讓布林值原樣通過到工具本體，由工具回 {"error"} dict、不送出任何請求；
  # 其他不是整數的輸入（例如 "3"、1.5）在參數邊界就驗證失敗，成為 MCP 的工具錯誤
  # tools/cad.py
  def register_cad_tools(mcp: FastMCP, cad: CadService, login_page: LoginPage) -> None: ...
  async def download_cad(part_number: str, format: Literal["solidworks", "step_ap214"] = "solidworks",
                         series_code: str | None = None) -> dict: ...
  ```
- **`login` 的回應**：呼叫 `login_page.ensure_started()` 與 `auth.status()`，回傳 `{"url": <登入網頁網址>, "message": <給 agent 的說明>, "logged_in": <呼叫時是否已登入>}`。
  - `message` 請 agent 把 `url` 交給真人，由真人在瀏覽器開啟、輸入 MISUMI 的帳號與密碼並視需要勾選 CAD 條款，之後以 `get_login_status` 確認。已登入時說明目前已登入，要補同意條款時請真人開啟網址、按「補同意條款」重新輸入帳密並勾選。
  - docstring（繁體中文）說明：這個工具不接受帳號或密碼，密碼不會經過 agent；登入成功後頁面可能會嘗試自動關閉，不一定能關閉，以 `get_login_status` 為準。
  - `LoginPageUnavailable` 經 `error_response` 回錯誤（情境 18）。
- **`get_login_status` 的狀態**：取自 `auth.status()`（auth「登入狀態（`status`）」），所以保存的 session 即將到期或已經到期時，這個工具會先等一次續期；其他時候只讀本機狀態，不連線。`logged_in` 是 `status.logged_in`。
  - `EXPIRED_UNCONFIRMED` 時：`logged_in` 是 `false`、`expires_at` 是保存的（已過去的）到期時間，另加 `"reason": "expired_unconfirmed"` 與 `message`：「登入已過期，續期沒有完成（無法連到 MISUMI、逾時、暫時被限速或封鎖，或回應無法辨識），目前無法確認登入能否延續。可以稍後再呼叫 get_login_status，或請真人開啟 login_url 重新登入。」其他狀態沒有 `reason`。
  - 需要登入的工具在同一情況下回可稍後再試的上游錯誤（R2.3），兩者不矛盾：狀態工具說明「目前不能當作已登入」，工具的錯誤說明「這次呼叫沒有完成」。
- **`get_login_status` 的 `login_url`**：已登入且沒有缺少的條款時 `login_url` 是 `null`；否則是 `login_page.ensure_started()` 的網址。登入網頁無法啟動（`LoginPageUnavailable`）時狀態照樣回傳，`login_url` 是 `null`，並加上 `message` 說明登入網頁無法啟動、請確認 `MISUMI_MCP_AUTH_BIND_PORT` 指定的埠沒有被占用；`EXPIRED_UNCONFIRMED` 的說明已在 `message` 時，兩段說明依序接在同一個 `message` 中。
- **`search_parts` 的請求順序**：
  - 有 `keyword` 時先打 `suggest_part_numbers`。
  - 有型號完全命中（正規化後相等）時回 `{"part_numbers", "series"}`，`series` 來自 `search_types`，不再打 `search_series`。
  - 沒有命中才打 `search_series`。
  - 只有 `category_code` 時直接打 `search_series`。
  - `search_series` 的 `pageSize` 固定為 20（`tools.search` 的常數 `SERIES_PAGE_SIZE`）；`has_next_page` 依 `page * 20 < totalCount` 判斷。
  - 這和網站自己的順序相同，並讓每次呼叫的請求最少。
- **`search_parts` 的分頁**：每頁固定 20 筆（`SERIES_PAGE_SIZE`）；`has_next_page` 是 `page × 20 < total_count`。
- **`search_parts` 的回應**：
  - 型號命中：`{"part_numbers": [{"part_number", "series_code", "brand_code", "brand_name"}], "series": [<系列>]}`。
  - 系列清單：`{"series": [{"series_code", "series_name", "brand_code", "brand_name", "category_code", "category_name", "min_days_to_ship", "max_days_to_ship", "has_3d_cad"}], "total_count": 117, "page": 1, "has_next_page": true, "spec_filters": [...]}`。
  - `spec_filters` 是 `series/search` 回應的規格 facet（`seriesSpecList`），也就是 `search_parts` 的 `specs` 可用的代碼：`[{"spec_code", "name", "values": [{"value", "label"}], "more_count", "selected": ["<value>", ...]}]`。值的列法、30 個上限與 `more_count` 與 `open_specs` 相同（只列 `hiddenFlag=0` 的值；有子值時列子值，label 為「父值 / 子值」）；`selected` 是這次篩選中被選的值：該值本身或它的任一子值被標 `selectedFlag=1` 就算被選。回應沒有 facet 時為空清單。facet 是系列層級的規格，與 `get_series` 的型號規格（`partNumberSpecList`）是不同的代碼，`search_parts` 只接受 `spec_filters` 的代碼。
- **`search_parts` 的篩選驗證**：MISUMI 對未知的篩選代碼與值不報錯而是忽略，所以工具在回傳前檢查：每個 `specs` 的欄位代碼必須出現在回應的 `seriesSpecList`，每個值必須是該欄的值代碼，且被選（該值或它的任一子值被標 `selectedFlag=1`）。不符時回 `SpecInputError`（`unknown_spec` 附 `spec_codes`，或 `invalid_value` 附該欄的 `choices`）。篩選後的回應仍帶完整的 facet（MISUMI 計算一欄的 `hiddenFlag` 時不考慮該欄自己的選擇），所以一般不需要額外請求；篩選結果大於 0 筆而回應沒有任何 facet（`seriesSpecList` 為空，例如 `specSearchFlag=0` 的上層分類）時，表示這裡不支援規格篩選，回 `unknown_spec`，`spec_codes` 為空清單，訊息說明改用更下層的分類。只有篩選結果為 0 筆而回應沒有 facet 時，才以同一個關鍵字或分類、不帶篩選再打一次取得 facet 來驗證，驗證通過就回空結果與建議；這次不帶篩選的回應也沒有 facet 時，同樣回 `unknown_spec`、`spec_codes` 為空清單。這讓正常路徑維持一次請求，只在 0 筆時多一次。
  - 沒有結果：`{"series": [], "total_count": 0, "page": 1, "has_next_page": false, "suggestion": "..."}`。
- **`browse_categories`**：一次 `category_tree` 請求（`categoryLevel=2`）。
  - 回應：指定代碼時 `{"category_code", "category_name", "is_leaf", "children": [{"category_code", "category_name"}], "message"}`；不帶參數時 `{"categories": [{"category_code", "category_name", "children": [{"category_code", "category_name"}]}]}`。
  - 回傳該節點的直接子分類（代碼與名稱），以及被查詢節點本身的 `is_leaf`。子分類不標示是否為葉：`categoryLevel=2` 的回應深度只到直接子分類，子分類的 `childCategoryList` 一定是空的，不能用來判斷。要知道某個子分類是不是最底層，就以它的代碼再呼叫一次。
  - 指定的節點本身沒有子分類時（`is_leaf: true`），回應說明它是最底層、可直接當 `search_parts` 的 `category_code`。
  - 不帶參數時回傳頂層分類與各自的子分類，不含 `is_leaf`。
  - 不存在的代碼回錯誤。
- **`get_series` 的回應**：`{"series_code", "series_name", "brand_code", "brand_name", "category_code", "category_name", "has_3d_cad", "specs": [{"spec_code", "name", "unit", "values": [{"value", "label"}], "numeric": {"ranges": [{"min", "max", "step"}]} | null}], "spec_summary": "<純文字，可為 null>"}`。`specs` 取自不帶規格的 `search_part_numbers`。`values` 只列可以直接選的值：沒有子值的值，以及子值；有子值的父值不列（它仍可作為輸入，見 `resolve_part_number` 的比對）。子值的 label 是「父值 / 子值」，由 `api.spec_choices` 從 `SpecValue.label` 組出；`get_series`、`open_specs` 與錯誤的 `choices` 都用同一個組合 label。`spec_summary` 取自 `series_detail` 的規格 HTML 轉成的純文字。
- **`resolve_part_number` 的請求與驗證**：MISUMI 不驗證規格輸入（facts §3.3.1–§3.3.3）：
  - 不合法的值與越界的數值只得到 `totalCount:0`。
  - 加工選項低於下限會被靜默忽略。
  - 只剩一筆也不代表完整。

  因此驗證在這裡做：
  1. **基礎回應**：先打一次不帶任何規格的 `search_part_numbers(series)`（有 `part_number` 時帶 `partNumber`）。由它的 `partNumberSpecList`（含子值）建立「欄位 → {代碼, 顯示文字}」對照表與數值欄的範圍。
     - 每個 `specs` 項目依序比對，轉成代碼：
       1. 該欄任一值或子值的代碼。
       2. 完全相同的顯示文字：父值比對自己的顯示文字；子值比對回應中使用的 label「父值 / 子值」。
       3. 子值自己的顯示文字，只在它在該欄中唯一時才算相符。同一個子值文字出現在兩個以上的父值下時是錯誤，附上這些子值的「父值 / 子值」label 讓 agent 選。

       父值可以直接指定（MISUMI 接受父值代碼，facts §3.3.1）。
     - 都不符 → 錯誤，附上該欄在基礎回應中的可選值。
     - 數值依 `specValueRangeList`（任一範圍成立即可）檢查 min／max／step，不符 → 錯誤附範圍。
     - **數值的送法**：`specs` 的值可以是字串或 JSON 數字。數值欄與數值型加工選項的值一律轉成正規化的十進位字串再送出：去掉多餘的小數零與前導零、不用指數（`100`、`100.0`、`"100.0"` 都送 `100`；`2.50` 送 `2.5`）。MISUMI 以字串比對數值，`=4.0`、`=04` 都得到 0 筆（facts §3.3.1），所以不正規化就會誤判成沒有組合。離散欄位的數字值轉成同樣的字串後，再依上面的規則比對代碼與顯示文字。echo 檢查以正規化後的字串比較。
     - **加工選項的代碼**：不帶 `partNumber` 的基礎回應沒有 `alterationSpecList`（加工選項只在型號已確定的回應中出現），所以基礎回應的欄位中找不到的代碼不立即判為 `unknown_spec`，先保留為「延後的輸入」，第 2 步只以其他輸入縮小。
     - 沒有 `specs` 時，基礎回應本身就是結果，不再打第二次。
  2. **縮小回應**：以轉好的代碼打第二次 `search_part_numbers`。
     - `totalCount == 0` 且沒有數值輸入 → 「沒有符合的組合」錯誤（R7.9），附上指定的規格與基礎回應中各欄的可選值。
     - `totalCount == 0` 且有數值輸入：數值的範圍可能隨其他輸入改變，基礎回應的範圍檢查攔不到。對每個數值輸入 V（最多 3 個，與第 4 步共用上限）以「除了 V 以外的全部輸入」再打一次，檢查 V 是否在該回應中它的範圍內；只有該回應中 V 的範圍清單非空、且不包含 V 時才是 `out_of_range`（附該範圍與 `depends_on`）。範圍清單為空（例如 SFJ 軸徑 6 + 軸嵌合 b + `typeCode` SFJ，拿掉 L 也是 0 筆、`numericSpec` 沒有範圍）或都在範圍內 → `no_match`。這只發生在失敗路徑，正常路徑不增加請求；數值輸入超過上限時不檢查，直接 `no_match`。
     - 每個數值輸入都必須在回應中被 echo（`numericSpec.specValue` 等於輸入），否則是錯誤並附回應中目前的範圍。範圍會隨其他輸入改變，所以以縮小回應為準。這可以攔下被靜默忽略的加工選項。
     - 每個清單型加工選項的輸入都必須在回應中被選：該值（或它的任一子值）標為 `selectedFlag=1`。MISUMI 對不接受的加工選項值同樣靜默忽略（值代碼錯誤或送顯示文字時，型號不變、該值 `selectedFlag=0`，facts §3.3.2），所以沒有被選就是 `not_applied`，附該欄目前的可選值。`hiddenFlag=1` 的值不預先拒絕：hidden 標記隨其他輸入變動，而且是否被選才是 MISUMI 實際套用與否的依據，這個檢查已經涵蓋它。
  3. **完整的判定**：`completeFlag == "1"`、`partNumberList` 恰好一筆，且型號中不含 `[min-max/step]` 範本字樣。只看 `totalCount == 1` 不算完整。
  4. **不完整但無法從回應判斷原因時**：`completeFlag == "0"`、每個數值輸入都被 echo、且 `guideCount == maxGuideCount`（離散欄位都已決定）。這時有兩種可能，而單一回應分不出來（facts §3.3.2）：還有依賴其他輸入的加工選項沒有給值，或某個依賴其他輸入的數值超出了它真正的範圍（這時回應顯示的是未受其他輸入限制的範圍，所以第 2 步的範圍檢查攔不到）。
     - **逐一排除**：對 agent 給的每個數值輸入 V，以「除了 V 以外的全部輸入」再打一次 `search_part_numbers`，以該回應中 V 所在欄位的範圍檢查 V。拿掉 V 之後沒有其他輸入時，這個查詢就是第 1 步的基礎查詢，直接沿用基礎回應，不再送出（例如帶 `part_number` 只給 FC 一個數值時，整次呼叫只送 2 次 `partNumber/search`：基礎與縮小）。
     - 任一個 V 不在它的範圍內 → R7.5 的錯誤，指出 V 與該範圍，並說明範圍會隨其他輸入改變。
     - 全部通過 → 不完整，回傳與一般不完整相同的剩餘選擇（R7.1），另加 `dependent_specs`：尚未給值、而範圍在縮小回應與某個逐一排除回應中不同的數值欄或加工選項。這種欄位的範圍受 agent 給的輸入影響，很可能是那個輸入要求的後續選項（例如 SFJ6-100 給 FC=10 後，`[FC] A指定` 的範圍由 2–898 變成 2–90，facts §3.3.2）。每項附上縮小回應中的範圍，以及拿掉後範圍會改變的輸入。MISUMI 沒有標示哪些選項必填，所以這是推斷，訊息中照實說明。
     - 這一步最多檢查 3 個數值輸入（`config.py` 常數）。數值輸入更多時不做逐一排除，回傳不完整並加上 `unaccepted_hint`（一個字串）：列出每個給定的數值與它在縮小回應中的範圍，說明其中可能有依賴其他輸入而不被接受的值。
  5. **延後的輸入（加工選項）**：有延後的輸入時：
     - 縮小回應不完整 → 回傳不完整的結果，並加上 `deferred_specs`：尚未套用的延後輸入的 `spec_code` 清單，說明型號完整後才會套用與檢查。
     - 縮小回應完整 → 以縮小回應的 `alterationSpecList` 依第 1 步的規則轉換延後的輸入：找不到的代碼 → `unknown_spec`，清單選項的值不符 → `invalid_value`，數值選項依範圍檢查。完整的縮小回應會帶出這個型號的加工選項（錄製的 SFJ 完整回應有 18 項）；`alterationSpecList` 為空表示這個型號沒有加工選項（LHFRW 的完整回應即為空），所以延後的代碼都是 `unknown_spec`，不另外再查一次。
     - 轉換後打一次 `search_part_numbers`：`partNumber` 為完整型號，規格只帶延後的加工選項輸入（其他輸入已由型號決定）。這和 agent 直接以 `part_number` 加上這些加工選項呼叫是同一個請求，所以兩條路徑的結果相同。這次回應依第 2–4 步檢查（echo、`not_applied`、完整判定、`dependent_specs`）；第 4 步的逐一排除只對這些加工選項輸入做。
     - 所以只給 `series_code` 與 `specs`（含加工選項代碼）時，比先給 `part_number` 多 1 次請求；只有用到加工選項代碼時才發生。
  6. **完整時**：以完整型號的 `cadIdList` 組出 `CadRef` 清單（每個 cadId 一個），連同 `has_3d` 呼叫 `availability`。型號列沒有 `brandCode` 時，以一次 `series_detail` 取得系列的品牌代碼（回應的 `brand_code` 與 `CadRef` 都用它）。匿名的完整回應中型號列一律不帶 `brandCode`（facts §10 第 19 項），所以匿名時每次完整的 `resolve_part_number` 都會多這一次請求。

  一次呼叫通常最多 2 次型錄請求加 `availability`（匿名時另加品牌代碼的 `series_detail`）；第 2 步 0 筆或第 4 步的狀態下最多再加 3 次（逐一排除的查詢與基礎查詢相同時沿用基礎回應，不計入），第 5 步的加工選項再加 1 次（逐一排除另計）。對照表與檢查都是純函式 `build_spec_table(base)`、`validate_specs(table, specs)`、`summarize_choices(page, table)`（位於 `api.spec_choices`），可以直接用值測試。
- **`resolve_part_number` 的回應**：
  ```json
  {"complete": false,
   "open_specs": [{"spec_code": "...", "name": "...", "unit": "...",
                   "values": [{"value": "...", "label": "..."}], "more_count": 0}],
   "numeric_specs": [{"spec_code": "...", "name": "...", "ranges": [{"min": 1, "max": 100, "step": 1}],
                      "value": null, "optional": false}],
   "selected_specs": [{"spec_code": "...", "name": "...", "values": [{"value": "...", "label": "..."}]}],
   "fixed_specs": [{"spec_code": "...", "name": "...", "label": "..."}],
   "candidates": ["..."],
   "dependent_specs": [{"spec_code": "...", "name": "...", "ranges": [{"min": 2, "max": 90, "step": 1}],
                        "depends_on": ["..."]}],
   "unaccepted_hint": null,
   "total_count": 37}
  ```
  - 完整時：`{"complete": true, "part_number": "...", "brand_code": "...", "numeric_specs": [...加工選項...], "option_specs": [...]（有清單型加工選項時）, "cad": {"auto": true, "provider": "cadenas"} | {"auto": false, "reason": "..."} | {"auto": null, "reason": "unknown", "message": "..."}}`。沒有注入 `availability` 時不含 `cad`。
  - **可用性查不到時降級，不讓整次失敗**：`availability` raise 本專案的例外（`MisumiMcpError` 的子類別，例如 `Blocked`、`UpstreamError`、`RateLimited`、`DeadlineExceeded`、`ApiError`）時，完整型號照常回傳，`cad` 是 `{"auto": null, "reason": "unknown", "message": <說明暫時無法判斷 CAD 可用性，可直接呼叫 download_cad 或稍後再試>}`，並記一則 WARNING log（不含使用者識別值）。不是本專案例外的（程式錯誤）原樣傳出。
  - **規格輸入的錯誤**：`validate_specs` 與縮小回應的檢查 raise `SpecInputError(problem, message, fields)`（`api.errors`），`error_response` 回 `{"error": message, "problem": problem, ...fields}`：
    - `unknown_spec`：`spec_code` 不是這個系列的欄位 → `spec_code`、`spec_codes`（可用的欄位代碼）。
    - `invalid_value`：值不符任何代碼或顯示文字 → `spec_code`、`value`、`choices: [{"value", "label"}]`（基礎回應中該欄的可選值）。
    - `ambiguous_value`：子值文字對應到多個父值 → `spec_code`、`value`、`candidates: ["父值 / 子值", ...]`。
    - `out_of_range`：數值不符範圍或間隔，或依賴其他輸入的範圍（逐一排除）不接受 → `spec_code`、`value`、`ranges: [{"min", "max", "step"}]`；逐一排除時另加 `depends_on`：取得該範圍時生效的其他輸入（除了 V 以外的全部給定輸入）的 `spec_code`。要找出其中哪一個真正限制了範圍需要更多請求，所以不再細分。
    - `not_applied`：數值沒有被 echo（MISUMI 靜默忽略）→ `spec_code`、`value`、`ranges`（縮小回應中目前的範圍）。清單型加工選項的值沒有被選時 → `spec_code`、`value`（送出的選項值代碼，agent 給顯示文字時也是轉換後的代碼）、`choices: [{"value", "label"}]`（回應中該欄目前 `hiddenFlag=0` 的值）。
    - `no_match`：各值合法但組合沒有型號（R7.9）→ `specs`（指定的規格）、`choices: {"<spec_code>": [{"value", "label"}]}`（基礎回應中各欄的可選值）。
  - **`api.spec_choices` 的純函式**（工具內部使用，沒有直接錨定的案例，經 `resolve_part_number` 驗證）：
    ```python
    def build_spec_table(base: PartNumberPage) -> SpecTable: ...          # 欄位 → {代碼, 顯示文字, 子值 label} 與數值範圍
    def validate_specs(table: SpecTable, specs: Mapping[str, str]) -> dict[str, str]: ...  # spec_code → 代碼或數值字串；不符 raise SpecInputError
    def summarize_choices(page: PartNumberPage, table: SpecTable) -> dict: ...  # resolve_part_number 回應中 selected/open/fixed/numeric/candidates 的部分
    ```
  - `selected_specs` 是縮小回應中有值被標為 `selectedFlag=1`（含子值）的離散欄位，附上被選定的值。agent 已給值的數值欄（例如 SFJ 的 L=123，不在離散值中）也列在這裡，形狀與離散欄位相同：`{"spec_code", "name", "values": [{"value": "123", "label": "123"}]}`，`value` 與 `label` 都是送出的正規化數值字串。MISUMI 計算一個欄位自己的 `hiddenFlag` 時不考慮該欄自己的選擇（facts §3.3.1），所以已選的欄位仍會有多個可見值；它們只列在這裡，不列入 `open_specs`。
  - `open_specs` 是其餘的欄位中仍有兩個以上 `hiddenFlag=0` 值的欄位，每欄最多 30 個值，超過的數量放 `more_count`。值的列法與 `get_series` 相同：只列沒有子值的值與子值（以「父值 / 子值」為 label），有子值的父值不列；30 個上限與 `more_count` 都以這些可選的值計數。
  - 其餘只剩一個可見值的欄位放 `fixed_specs`。
  - 一個欄位只會出現在 `selected_specs`、`open_specs`、`fixed_specs` 其中之一。
  - `numeric_specs` 包含 `partNumberSpecList` 的數值欄，以及 `alterationSpecList` 的數值型加工選項（`optional: true`；加工選項只在型號完整後出現）。
  - **加工選項的分類**：`alterationSpecList` 的項目中，`numericSpec` 帶有非空的 `specValueRangeList` 的是數值型（列在 `numeric_specs`，即使同時有 `specValueList`）；沒有 `numericSpec`、或 `numericSpec` 的 `specValueRangeList` 為空，而 `specValueList` 非空的是清單型（列在 `option_specs`）；兩者都沒有的項目不列出。加工選項只在型號已確定的回應中出現：帶 `part_number` 的呼叫，或第 5 步以完整型號再查的回應。
  - `option_specs` 是清單型的加工選項：`[{"spec_code", "name", "values": [{"value", "label"}], "selected": "<value>" | null}]`，只在回應中有這種選項時出現（完整與不完整的回應都可能有）；沒有清單型加工選項時回應不含 `option_specs` 這個 key。它們與一般規格一樣以 `specs` 指定，依同樣的規則比對代碼與顯示文字（不符時 `invalid_value`）。加工選項會改變型號，不列出就無法指定，所以和數值型加工選項一樣回傳。
  - `candidates` 只在剩下 10 筆以內時出現；超過 10 筆時回應不含 `candidates` 這個 key。
  - `candidates` 只列具體的型號：含 `[min-max/step]` 範本字樣的列（例如 `PSFJ6-[15-900/1]`，需要先給數值才是型號）不列入，因為它們不能當 `part_number` 傳回；這些列所需的數值已列在 `numeric_specs`。10 筆的門檻以 `total_count` 計；排除範本後可以是空清單。
  - `dependent_specs[].depends_on` 與 `out_of_range` 錯誤的 `depends_on` 都是 `spec_code` 的清單，但意義不同：`dependent_specs` 的是「拿掉它之後該欄範圍改變」的輸入（逐一排除的回應直接顯示是哪一個）；`out_of_range` 的是取得範圍時生效的全部其他輸入。
  - `deferred_specs` 只在第 5 步「縮小回應不完整」時出現。
  - `unaccepted_hint` 是一個字串（給 agent 的說明），不需要時為 `null`。字串必須包含每個未經逐一排除檢查的數值輸入的值，以及它在縮小回應中的範圍（min 與 max）；其餘措辭不是契約。
- **`get_price` 的請求順序**：
  1. 參數檢查：`part_number` 去掉前後空白後不得為空；`quantities` 至少一個、每個都是正整數（`0`、負數與布林值 `true`／`false` 都不接受；布林值不會被轉成 `1`，由工具本體回錯誤 dict。字串、小數等非整數在參數邊界就是 MCP 的工具錯誤，不進到這一步）。不符時回 `{"error": ...}`，不送出任何請求（價格與 `search_types` 都不送）。
  2. **`brandCode`**：`brand_code` 有給就直接用。沒給時先打一次 `search_types(part_number)`，取結果的 `brand_code`。
     - 結果為空 → 型號不存在，回與價格 API 的型號不存在相同的錯誤（`price_part_not_found`），不送出價格請求。
     - 結果有兩個以上不同的 `brand_code` → 回錯誤 `{"error": ..., "code": "ambiguous_brand", "brand_codes": [...]}`，請 agent 以 `brand_code` 指定，不送出價格請求。
     - 網站的價格請求一律帶 `brandCode`，所以不論任務 4.3 的探測結果，沒給時都先查。探測得出「不必要」時，這一步是否省略是之後的獨立變更，不影響這一版的行為。
  3. **登入與否**：以 `auth.has_stored_session()`（只讀本機的 session 檔，不連線、不續期）判斷，不用 `status()`：`status()` 對已過期而續期沒有完成的 session 回 `logged_in` 為假，以它分流會讓有保存登入的呼叫悄悄改成匿名定價。
     - 有保存的 session → `auth.with_session(lambda s: api.check_price(lines, s.token))`。到期或即將到期時 `with_session` 先續期：MISUMI 拒絕續期 → `NotLoggedIn`，回請重新 `login` 的錯誤（R2.3、R8.6）；續期沒有完成（連線失敗、逾時或回應無法辨識）→ `UpstreamError`，回可稍後再試的錯誤。session 被拒時續期並重試一次，仍被拒或續期被明確拒絕時 `with_session` raise `NotLoggedIn`，經 `error_response` 回請重新 `login` 的錯誤（R2.5）。這些情況都不改用匿名查價。
     - 沒有保存的 session → `api.check_price(lines, None)`，標 `list`。
     - 不用 `valid_session()` 或 `status()` 判斷：前者在續期被拒時回 `None`，後者在續期沒有完成時回未登入，都會讓有保存登入的呼叫被當成匿名。
  4. `lines` 是每個數量一筆 `PriceLine(part_number, qty, brand_code)`，在一次價格請求中送出，依 `quantities` 的順序。
- **`get_price` 的回應**：`{"part_number": "<輸入的型號>", "brand_code": "<送出的品牌代碼>", "price_basis": "customer" | "list", "currency": "TWD", "lines": [{"qty", "unit_price", "unit_price_incl_tax", "amount", "unit_price_before_discount", "discount_rate", "days_to_ship", "orderable_qty", "messages": [...]}]}`。
  - `price_basis` 取自 `PriceQuote.basis`，也就是依 MISUMI 回應是否帶 `customer` 區塊判斷（見 `MisumiApi`）。`currency` 取自 `PriceQuote.currency`。
  - `lines` 依 `quantities` 的順序，一個數量一筆。金額與比率（`unit_price`、`unit_price_incl_tax`、`amount`、`unit_price_before_discount`、`discount_rate`）是 JSON 字串形式的十進位數（`Decimal` 轉 `str`，例如 `"504"`、`"95.00"`），沒有值時為 `null`；`days_to_ship`、`orderable_qty` 是整數或 `null`；`messages` 是字串清單，沒有訊息時為 `[]`。`list` 的回應中 `discount_rate` 為 `null`。
  - `no_customer_pricing` 為真時標 `list`，並在回應加上 `message`：目前登入的帳號沒有客戶價，這是定價。其他情況回應不含 `message` 這個 key。
  - 價格請求成功時，某一筆的 MISUMI 提示只在該筆的 `messages`（R8.4），回應不含 `error`。
- **`get_price` 的錯誤**：都經 `error_response`。
  - 型號不存在（`ApiError("price_part_not_found")`，來自 `2737`／`CE7067` 或 `search_types` 為空）→ `{"error": ..., "code": "price_part_not_found"}`，訊息建議以 `resolve_part_number`（不知道系列時先 `search_parts`）確認完整型號（R8.5）。這個代碼與型錄的 `part_number_not_found` 分開，因為後者出自 `resolve_part_number` 本身，訊息不能再建議它。
  - `ambiguous_brand` → `{"error", "code": "ambiguous_brand", "brand_codes"}`。
  - `NotLoggedIn`、`AuthRejected`、`Blocked`、`RateLimited`、`UpstreamError` 依共用的對應。
- **`download_cad` 的回應**：
  - 成功（`Downloaded`）：`{"status": "downloaded", "provider": <provider.name>, "format": <CadFormat 的值>, "main_file": <str>, "files": [<str>, ...], "zip_path": <str>, "part_number": <str>}`。路徑都是絕對路徑字串，`files` 的順序與 `Downloaded.files` 相同（相對路徑 casefold 後排序，相同時比 code point）、不含 zip，`main_file` 是 `files` 之一。
  - 需要真人（`ManualResult`）：`{"status": "manual", "reason": <ManualReason 的值>, "message": <str>, "misumi_url": <str>, "vendor_url": <str 或 null>}`。
  - `format` 參數不是 `"solidworks"`／`"step_ap214"` 時由 FastMCP 的參數驗證拒絕（MCP 的工具錯誤），不送出任何請求。
  - **`TermsMissing` 的 `login_url`**：`download_cad` 攔下 `TermsMissing` 時，以 `login_page.ensure_started()` 取得 `login_url`；登入網頁無法啟動時 `login_url` 是 `null`，`error` 後面加上登入網頁無法啟動的說明。`error` 說明要請真人開啟 `login_url`、重新輸入帳密並勾選列出的條款。
- **錯誤對應**：所有工具共用一個 `error_response(exc) -> dict`，把 Error Handling 中的例外轉成 `{"error": 訊息, ...結構化欄位}`。預期內的例外不會傳到 MCP 層。`config` 的 `StateBusy` 也在這裡對應成情境 17 的訊息。
  - 結構化欄位：`Blocked` → `host`、`blocked_until`；`RateLimited` → `retry_at`；`UpstreamError` → `host`，有狀態碼時加 `status`；`ApiError` → `code`。時間一律是 ISO-8601 UTC。
  - CAD 的例外（定義見 `cad.models`）：
    | 例外 | 回應 |
    |---|---|
    | `TermsMissing` | `{"error", "missing_terms": [<TermId 的值>, ...]（排序）, "login_url": <str 或 null>}`；`error` 說明要請真人開啟登入網頁、重新輸入帳密並勾選列出的條款 |
    | `PartNotFound` | `{"error", "code": "part_not_found"}`；`error` 建議以 `search_parts`／`resolve_part_number` 確認型號 |
    | `PartIncomplete` | `{"error", "code": "part_incomplete", "series_code"}`；`error` 建議以 `resolve_part_number` 補齊規格（R9.6） |
    | `AmbiguousSeries` | `{"error", "code": "ambiguous_series", "series_candidates": [{"series_code", "series_name", "brand_code", "brand_name"}, ...]}`；`error` 請以 `series_code` 指定（R9.7） |
    | `PartMismatch` | `{"error", "requested", "observed": [...], "misumi_url"}` |
    | `ArchiveError` | `{"error", "misumi_url"}` |
    | `RuleEvaluationFailed`、`RulesFormatChanged` | `{"error", "misumi_url"}`；`error` 說明 CADENAS 規則無法計算，請真人用商品頁下載（不含規則值） |
    | `TargetInUse` | `{"error", "path": <str>}`；`error` 請真人關閉開著檔案的程式（例如 SolidWorks）後再呼叫 `download_cad` |
    | `DeadlineExceeded` | 共用的對應（`{"error"}`，說明可以稍後再試） |
    | `CadStepFailed` | `cause`（`Blocked` 或 `UpstreamError`）的共用對應，再加 `misumi_url` |
  - `AuthRejected` 對應成「登入已過期或被拒絕，請重新呼叫 `login`，並請真人在回傳的網址登入」。
  - `LoginPageUnavailable` 對應成「本機登入網頁無法啟動，請確認 `MISUMI_MCP_AUTH_BIND_PORT` 指定的埠沒有被占用，或不指定埠後重新啟動」（情境 18）。
  - 其他 `MisumiMcpError` 子類別至少回 `{"error": str(exc)}`；不是本專案例外的（程式錯誤）原樣再拋出，不偽裝成預期內的失敗。
- **Dependencies:** `MisumiApi`、`AuthSession`、`TermsStore`、`auth.LoginPage`（`login` 用；由 `main` 注入，tools 不 import `web`）、`CadService`。
- **測試時的組裝**：測試以 `Settings(host_overrides={"catalog": <FakeUpstream 基底網址>}, use_env_proxy=False, ...)` 建立 `SharedState`（`throttle_state_path`）、`Throttle`、`HttpClient(settings, throttle, state, clock)`、`MisumiApi(http, HostTable.from_settings(settings))`，再以 `register_search_tools(mcp, api)`／`register_series_tools(mcp, api, availability=...)` 註冊到一個新的 `FastMCP`，經 FastMCP 的工具呼叫取得回應 dict。型錄的請求都在 `catalog` 角色，所以一個假服務就夠；`availability` 可傳入回傳固定 `CadAvailability` 的 async 函式。
  - **價格工具**：以 `misumi_hosts(<FakeUpstream 基底網址>)` 把所有角色（含 `price` 與 `catalog`）導向同一個假服務，依正式的組裝順序建立 `MisumiApi` 與 `AuthSession`（`tests/fakes` 的 `make_auth_stack`），再 `register_price_tools(mcp, stack.api, stack.auth)`。
    - 已登入：先把 `auth_login_ok.json` 的 `sessionId`／`refreshTokenHash` 以 `seed_session` 寫入資料目錄（`expires_at` 在受控時鐘的一小時後，`user_code` 取自 `auth_check_ok.json`），或以 MISUMI 登入替身的帳密呼叫 `AuthSession.login`；`auth/login`、`auth/check`、續期與登出由現有的 MISUMI 登入替身回應，`rejected` 集合控制 `auth_check` 拒絕哪個 session。
    - 匿名：不寫入 session。
    - 價格假服務登記 `POST /price-delivery-calculation/v1/sales-price-delivery/check`，可依 `Authorization` header 選擇回應（例如舊 token 回 401 或沒有 `customer` 的回應，續期後的 token 回客戶價的 fixture），並以記錄下來的請求斷言 header 與 body。
    - `brand_code` 未給的路徑另登記 `GET /api/v1/type/search`（`type_search_*.json`）。
  - **CAD**：
    - `DownloadArea(settings, clock, max_total_bytes=..., max_files=...)` 用真的暫存資料目錄；上限縮小到 KB 級，讓上限的案例不需要大檔案。
    - `ProviderRegistry({<CadSiteType>: <測試用 provider>})`：測試用 provider 是測試中的類別，實作 `CadProvider` 的七個成員（`name`、`logs_download`、`assess`、`required_terms`、`generate`、`file_evidence`、`log_format_code`）；`generate` 把以測試輔助程式產生的 zip 放進 `job.work_dir` 並回 `GeneratedCad`，需要觀察「對 CAD 服務主機的請求」時（T-16、T-41、T-122），它以注入的 `HttpClient` 對另一個角色（例如 `site`）的假服務送請求。
    - `CadService(api, stack.auth, stack.terms, registry, area, stack.http, settings, clock)`，`stack` 是 `make_auth_stack` 的結果；已登入以 `seed_session`，條款以 `TermsStore.accept` 直接寫入（測試的準備步驟，不是工具）。`cad/preview`、`cad/download` 由 catalog 的假服務以 fixture 回應。
    - 工具：`register_cad_tools(mcp, cad_service, <LoginPage>)`（`make_auth_stack` 建立的 `AuthServer`，或 `ensure_started()` 回傳固定網址、可指定 raise `LoginPageUnavailable` 的替身）；`resolve_part_number` 的 `cad` 欄位以 `register_series_tools(mcp, api, availability=cad_service.availability)`。

### main
- **Interfaces:**
  ```python
  def build_app(settings: Settings) -> FastMCP: ...   # 建立所有元件、註冊工具，回傳帶 lifespan 的 app
  def run() -> None: ...   # console script misumi-mcp 的進入點；設定錯誤時以非零狀態結束
  ```
- **Dependencies:** `config`、`api`、`auth`、`cad`、`tools`（各 `register_<area>_tools`，依賴以參數注入）、`web`（`AuthServer`）、`mcp`（FastMCP）。
- **Purpose:** 組裝。
  - **啟動**：
    1. `load_settings` → `configure_logging`。
    2. 建立 `SharedState` 們、`Throttle`、`HttpClient`、`MisumiApi`、`AuthSession`、`TermsStore`、`AuthServer`、`DownloadArea`（`sweep_stale_work`）、`CadService`。
       - 每個狀態檔一個 `SharedState(path, settings.locks_dir / "<name>.lock", settings.state_lock_timeout_seconds)`：`throttle_state_path`／`throttle.lock`（`Throttle` 與 `HttpClient` 共用）、`session_path`／`session.lock`（`TokenStore`）、`terms_path`／`terms.lock`（`TermsStore`）。
       - auth 的組裝：`MisumiApi(http, HostTable.from_settings(settings))` → `TokenStore(session_state)`、`TermsStore(terms_state)` → `AuthSession(api, token_store, terms, http, settings, clock)` → `AuthServer(settings, auth_session, terms, clock)`。全部共用同一個 `SystemClock`。
       - `main`（`build_app`）擁有 `HttpClient`、所有 `SharedState` 與 `AuthServer`，由它在結束時關閉；其他元件只持有參照。
    3. 註冊工具，把 `AuthServer` 當成 `auth.LoginPage` 注入：`register_auth_tools(mcp, auth_session, terms, auth_server)`。
       - CAD 的組裝：`area = DownloadArea(settings, clock)` → `area.sweep_stale_work()` → `registry = ProviderRegistry(<對應表>)`（Phase 5 為空對應表，Phase 6–8 加入 provider）→ `cad_service = CadService(api, auth_session, terms, registry, area, http, settings, clock)`。
       - `register_series_tools(mcp, api, availability=cad_service.availability)`、`register_price_tools(mcp, api, auth_session)`、`register_cad_tools(mcp, cad_service, auth_server)`。
    4. `AuthSession.start_restore()`（背景，不阻塞）：在 FastMCP 的 lifespan 開始時呼叫，因為它需要執行中的 event loop。
    5. stdio 執行。`AuthServer` 在第一次需要網址時（`login`、需要 `login_url` 的 `get_login_status` 或 `download_cad`）才啟動。
  - **結束**：FastMCP 的 lifespan 結束時依序：`await AuthSession.close()`（等進行中的續期寫回）→ `await AuthServer.stop()` → `HttpClient.close()` → 所有 `SharedState.close()`（釋放 executor）。續期必須在 `HttpClient` 與狀態檔關閉之前做完。`run` 在建立 app 之前建立資料目錄，建立失敗時在 stderr 說明並以非零狀態結束。
  - 設定錯誤時以非零狀態結束，並在 stderr 說明哪些環境變數要一起設定。
  - console script `misumi-mcp` 指向 `main.run()`。

### Logging
- **輸出**：一律寫到 stderr；stdout 保留給 MCP 的 stdio 傳輸。由 `configure_logging` 設定，等級取自 `Settings.log_level`（預設 INFO，`MISUMI_MCP_LOG_LEVEL`）。
- **事件**：
  - 每個對外請求一則 DEBUG：主機、路徑、狀態、耗時，不含 query 與 body。
  - CAD 下載每一步一則 INFO：provider、步驟名稱（`cad_info`、`rules`、`validate`、`generate`、`poll`、`download`、`stage`、`verify`、`commit`）、型號、耗時、結果。
    - 這一則 log 一律經 `cad/steps.py` 的 `cad_step(clock, name, provider, part_number)` 產生（一個以 `Clock` 計時、結束時記錄結果的 context manager），`CadService` 與所有 provider 的步驟都用它，不各自寫步驟的 log。Phase 7–8 的 provider（CADENAS、SMC）也必須用它，讓步驟 log 的格式只有一處定義。
  - 封鎖、續期、manual 判定、型號不符各一則 WARNING／INFO。
- **永不記錄**：
  - 密碼，以及登入表單的任何內容（含帳號；只記結果類別）。
  - session token、refresh token hash、使用者代碼、客戶代碼。
  - `Authorization` header、cookie。
  - RapidDesign 的 `receptionCode`（含使用者代碼）與 `outPutPath`（完整網址與路徑部分；它是不需認證的檔案直接連結，任何人拿到都能下載）。
  - 完整的 query string 與 request body。
- **保護機制**：`configure_logging` 安裝一個 redaction filter。它把目前已知的 token、refresh hash、使用者代碼的值，在任何 log 訊息中替換成 `<redacted>`；`AuthSession` 每次取得新值時（登入、續期之後）更新它，`RapidDesignClient` 解析到 `receptionCode` 與 `outPutPath` 時登記它們（`outPutPath` 登記完整網址與路徑部分）。這樣即使有程式碼不小心把這些值格式化進訊息，也不會寫出去。遮蔽在建立 `LogRecord` 時就做，所以 stderr 與 pytest 的 `caplog` 看到的都是遮蔽後的內容。
- **測試如何擷取 log**：T-97 在測試內（`capsys` 生效之後）呼叫 `configure_logging(settings)`，handler 才會綁到被擷取的 stderr；以 `capsys.readouterr()` 取得 `err` 與 `out`。`configure_logging` 會移除 root logger 既有的 handler，所以測試結束時要還原 root 的 handler 與等級，並呼叫 `reset_redaction()`。

## Data Models

**型別放在哪裡**：`api` 方法的參數與回傳型別（型錄、價格、auth、CAD 資訊、CAD 服務 client 的型別）都在 `api.models`，因為 `api` 不能 import 上層，而上層都可以 import `api`；只在 CAD 流程內使用的型別（`CadFormat`、`CadJob`、`ManualVerdict`、`Downloaded` 等）在 `cad.models`；登入狀態的型別（`ValidSession`、`StoredSession`、`LoginStatus`、`LoginOutcome`）在 `auth`。

```python
# api.models：auth
SessionToken = NewType("SessionToken", str)                  # MISUMI 的 sessionId
@dataclass(frozen=True)
class LoginGrant:      session_id: SessionToken; refresh_token_hash: str
                       expires_in: int | None                      # 剩餘秒數（不是時間戳）；auth_refresh 成功時一定是 600–86400 的整數（回應的時間戳已依 Date 標頭或 now 換算成秒；沒有可用的效期時取 3600），auth_login 的回應沒有（None）

# api.models：型錄的查詢
@dataclass(frozen=True)
class SeriesQuery:     keyword: str | None; category_code: str | None
                       specs: Mapping[str, tuple[str, ...]]; page: int; page_size: int
@dataclass(frozen=True)
class PartNumberQuery: series_code: str; part_number: str | None
                       specs: Mapping[str, str]                    # specCode → 值代碼或數值字串
@dataclass(frozen=True)
class SeriesPage:      total_count: int; page: int; has_next_page: bool; series: tuple[SeriesSummary, ...]
                       spec_filters: tuple[SpecField, ...] = ()   # seriesSpecList 的 facet，沿用 SpecField 的形狀
@dataclass(frozen=True)
class Category:        category_code: str; category_name: str
                       children: tuple[Category, ...]; is_leaf: bool | None   # is_leaf 只對被查詢的節點有值
@dataclass(frozen=True)
class SeriesDetail:    summary: SeriesSummary; specification_html: str | None; has_3d_cad: bool

# api 解析後的型錄形狀（只列跨邊界欄位）
@dataclass(frozen=True)
class PartNumberHit:   part_number: str; series_code: str; brand_code: str; brand_name: str
@dataclass(frozen=True)
class SeriesSummary:   series_code: str; series_name: str; brand_code: str; brand_name: str
                       category_code: str; category_name: str
                       min_days_to_ship: int | None; max_days_to_ship: int | None; has_3d_cad: bool
                       # 9 個欄位，全部必填、依此順序。has_3d_cad：該系列項目自己的 cadTypeList 中有任一筆 cadType 為 "2"（3D）
@dataclass(frozen=True)
class SpecField:       spec_code: str; name: str; unit: str | None
                       values: tuple[SpecValue, ...]
                       numeric: NumericSpec | None
@dataclass(frozen=True)
class NumericSpec:     ranges: tuple[NumericRange, ...]           # 目前輸入下可接受的範圍（可多段）
                       echoed_value: str | None                   # MISUMI 回應中 echo 的已輸入值
@dataclass(frozen=True)
class NumericRange:    min: Decimal; max: Decimal; step: Decimal | None   # step 為 None 時不限增量
@dataclass(frozen=True)
class SpecValue:       value: str; label: str; hidden: bool; selected: bool   # label 是網站原文（子值只有子值自己的文字）
                       children: tuple[SpecValue, ...]
@dataclass(frozen=True)
class PartNumberPage:  total_count: int; complete: bool          # complete = completeFlag == "1"
                       guide_count: int; max_guide_count: int
                       parts: tuple[PartRow, ...]
                       specs: tuple[SpecField, ...]               # 取自 partNumberSpecList（含子值、selected、hidden）
                       alteration_specs: tuple[SpecField, ...]    # 取自 alterationSpecList
                       cad_ids: tuple[str, ...]
@dataclass(frozen=True)
class PartRow:         part_number: str; brand_code: str; has_3d: bool
                       # has_3d：該列自己的 cadTypeList（partNumberList[i].cadTypeList）中有任一筆 cadType 為 "2"（3D）；
                       # download_cad 與可用性判斷傳給 choose 的 has_3d = 該型號 partNumber/search 回應中任一 PartRow.has_3d

# 預期內的例外（建構參數依此順序；訊息文字不是契約）
# api/errors.py（MisumiMcpError 是共同基底）
class BlockKind(str, Enum):  AKAMAI = "akamai"; CLOUDFLARE = "cloudflare"
class Blocked(MisumiMcpError):        def __init__(self, host: str, kind: BlockKind | str, until: datetime)   # kind 轉成 BlockKind；until 為 aware datetime
class RateLimited(MisumiMcpError):    def __init__(self, retry_at: datetime)
class UpstreamError(MisumiMcpError):  def __init__(self, host: str, status: int | None, detail: str)
class DeadlineExceeded(MisumiMcpError): def __init__(self, message: str = "deadline exceeded")
class ApiError(MisumiMcpError):       def __init__(self, code: str, message: str)
class AuthRejected(MisumiMcpError):   def __init__(self, message: str = "session rejected by MISUMI")
class SpecInputError(MisumiMcpError): def __init__(self, problem: str, message: str, fields: Mapping[str, Any])
# auth/session.py（auth 套件也匯出）
class NotLoggedIn(MisumiMcpError):    def __init__(self, message: str = "not logged in")
class LoginPageUnavailable(MisumiMcpError): ...                # 一般 Exception 建構：LoginPageUnavailable(<說明>)
# config/locks.py（config 套件也匯出；不是 MisumiMcpError）
class StateBusy(RuntimeError): ...                             # StateBusy(<說明>)
# config/settings.py（不是 MisumiMcpError，不經 error_response）
class ConfigError(RuntimeError): ...                           # ConfigError(<說明>)
# tools/errors.py
class AmbiguousBrand(MisumiMcpError): def __init__(self, part_number: str, brand_codes: list[str])
# cad.models 的 CAD 例外見 cad — 型別與比對規則

# 價格
@dataclass(frozen=True)
class PriceLine:       part_number: str; qty: int; brand_code: str | None
class PriceBasis(str, Enum): CUSTOMER = "customer"; LIST = "list"
@dataclass(frozen=True)
class PriceQuote:      basis: PriceBasis; lines: tuple[PriceLineResult, ...]   # basis 取自回應，見 MisumiApi；lines 依輸入順序
                       currency: str                              # 頂層 ccyCode，例如 "TWD"
                       no_customer_pricing: bool                  # 帶了有效 session 但帳號沒有客戶價時為 True
@dataclass(frozen=True)
class PriceLineResult: qty: int; unit_price: Decimal | None; unit_price_incl_tax: Decimal | None
                       amount: Decimal | None; unit_price_before_discount: Decimal | None
                       discount_rate: Decimal | None; days_to_ship: int | None
                       orderable_qty: int | None; messages: tuple[str, ...]

# CAD
class CadSiteType(IntEnum): NONE = 0; CADENAS = 1; WEB2CAD = 2; MEX = 3; SINUS = 4
                            CADENAS_TCR = 5; CIMSOURCE = 6; RAPIDDESIGN = 7
@dataclass(frozen=True)
class CadRef:          part_number: str; series_code: str; brand_code: str; cad_id: str
@dataclass(frozen=True)
class CadInfo:         site_type: CadSiteType | None; prj: str | None; firm: str | None   # 欄位來源見 MisumiApi「CadInfo 的解析」
                       has_dynamic_3d: bool                       # 動態 3D 清單非空
                       vendor_url: str | None; parameter_map: Mapping[str, str]
                       format_versions: Mapping[str, tuple[FormatOption, ...]]   # fileTypeList[].formatList[] 的組 label → 選項
                       fixed_3d_files: tuple[str, ...]            # fixed3DCadList 的檔名；匿名 preview 時為空
@dataclass(frozen=True)
class FormatOption:    label: str; format: str                    # 例：("(Native) >=2015", "SOLIDWORKS")；format 是送給 CAD 服務的代碼
@dataclass(frozen=True)
class CadLogEntry:     ref: CadRef; fmt_code: str; provider: str
                       unit_price: Decimal | None; days_to_ship: int | None   # 取自 check_price（數量 1）

# api.models：CAD 服務 client
@dataclass(frozen=True)
class RdTicket:        reception_code: str; output_path: str | None           # outPutPath 有值時可直接下載
@dataclass(frozen=True)
class RdStatus:        processing_status: Literal["0", "1", "2"]; output_path: str | None   # 1 完成、0 失敗、其他處理中
@dataclass(frozen=True)
class StaticFile:      text: str; max_age_seconds: int | None                 # 取自 Cache-Control: max-age
@dataclass(frozen=True)
class CadenasValidation: prj_ok: bool; lina: str | None; tbl_vars: Mapping[str, str]   # tbl_vars 依回應順序，值已字串化
@dataclass(frozen=True)
class WebAssistantEndpoint: firm: str; entry_script: str; cname: str; server_type: str   # 一個製造商在 webassistant 上的請求參數

# api.download_xml（CADENAS 與 SMC 共用）
@dataclass(frozen=True)
class OrderPart:       nb: str | None; cad_format: str | None; file_names: tuple[str, ...]; root_file: str | None
@dataclass(frozen=True)
class CadOrder:        zip_url: str | None; message: str | None; parts: tuple[OrderPart, ...]
                       # message → 失敗；message 與 zip_url 都是 None → 尚未完成

# cad.models
@dataclass(frozen=True)
class Supported:       provider: str                               # assess 判定為支援時的結果
@dataclass(frozen=True)
class CadAvailability: auto: bool; provider: str | None; reason: ManualReason | None   # auto 時有 provider，否則有 reason
@dataclass(frozen=True)
class CadJob:          ref: CadRef; fmt: CadFormat; info: CadInfo; session: ValidSession; work_dir: Path
                       deadline: float                            # Clock.monotonic() 基準；整個 CAD 流程共用
@dataclass(frozen=True)
class PartEvidence:    source: str; part_number: str      # 例："test.vbs LINA"、"download.xml NB"、"main file"
@dataclass(frozen=True)
class StagedArchive:   part_number: str; fmt: CadFormat; work_dir: Path   # DownloadArea.stage 的結果；最終位置之外的暫存
                       zip_path: Path                             # 工作目錄中的原 zip
                       extract_dir: Path                          # 解出的檔案所在的目錄（在 work_dir 內）
                       main_file: Path; files: tuple[Path, ...]   # 絕對路徑；files 是全部解出的檔案（不含 zip），依相對路徑排序
@dataclass(frozen=True)
class GeneratedCad:    zip_path: Path; evidence: tuple[PartEvidence, ...]; root_hint: str | None
class ManualReason(str, Enum): CLOUDFLARE_PORTAL = "cloudflare_portal"; VENDOR_AUTH_REQUIRED = "vendor_auth_required"
                             UNSUPPORTED_VENDOR = "unsupported_vendor"; NO_RULE_FILE = "no_rule_file"
                             JS_ENGINE_UNAVAILABLE = "js_engine_unavailable"; NO_CAD = "no_cad"
                             FIXED_REFERENCE_ONLY = "fixed_reference_only"
                             UNSUPPORTED_SITE_TYPE = "unsupported_site_type"
@dataclass(frozen=True)
class ManualResult:    reason: ManualReason; message: str; misumi_url: str; vendor_url: str | None
@dataclass(frozen=True)
class Downloaded:      part_number: str; fmt: CadFormat; provider: str
                       main_file: Path; files: tuple[Path, ...]; zip_path: Path

# auth
@dataclass(frozen=True)
class ValidSession:    token: SessionToken; user_code: str; expires_at: datetime   # 只由 AuthSession 建立
@dataclass(frozen=True)
class StoredSession:   session_id: SessionToken; refresh_token_hash: str; expires_at: datetime; user_code: str
                       # session.json 的內容
class SessionTxn(Protocol):                                       # TokenStore.locked 的鎖內交易；包 StateTxn
                       current: StoredSession | None              # 進入時鎖內讀到的內容；檔案不存在或無法解析時為 None
                       async def save(self, s: StoredSession) -> None   # 即時寫入（StateTxn.write），current 隨之更新
                       async def delete(self) -> None             # 即時刪除 session.json，current 變為 None
class LoginState(str, Enum):                                      # AuthSession.status 的判斷結果（見「登入狀態（`status`）」）
                       LOGGED_IN = "logged_in"; LOGGED_OUT = "logged_out"
                       EXPIRED_UNCONFIRMED = "expired_unconfirmed"  # 已過期，續期沒有完成（連線失敗、逾時、限速或封鎖冷卻、回應無法辨識）；session.json 保留
@dataclass(frozen=True)
class LoginStatus:     state: LoginState; expires_at: datetime | None
                       accepted_terms: frozenset[TermId]; missing_terms: frozenset[TermId]
                       accepted_at: Mapping[TermId, datetime]     # 已同意條款的同意時間（登入網頁標示日期用）
                       logged_in: bool                            # property：state is LoginState.LOGGED_IN
@dataclass(frozen=True)
class LoggedIn:        user_code: str                             # login 成功；session 已寫入
@dataclass(frozen=True)
class InvalidCredentials: ...                                     # MISUMI 回應帳號或密碼錯誤；沒有寫入
@dataclass(frozen=True)
class Failed:          reason: str                                # 其他失敗（MISUMI 的其他錯誤、網路、限速、狀態鎖）；可直接顯示給真人；沒有寫入
LoginOutcome = LoggedIn | InvalidCredentials | Failed
```

`Downloaded | ManualResult` 是封閉的兩種結果。錯誤不是結果，而是例外（Error Handling），所以不會出現「成功但沒有檔案」或「需要真人但有檔案」的組合。

### 資料目錄中的檔案
```
<data_dir>/session.json   {"session_id": str, "refresh_token_hash": str, "expires_at": ISO-8601 UTC, "user_code": str}
<data_dir>/terms.json     {"<user_code>": {"misumi_cad": ISO-8601 UTC, "cadenas": ..., "smc_eula": ...}}
<data_dir>/throttle_state.json  {"last_slot": float(epoch), "recent": [float, ...], "blocked_until": {"<host>": ISO-8601 UTC}, "blocked_kind": {"<host>": "akamai"|"cloudflare"}}
<data_dir>/locks/         session.lock、terms.lock、throttle.lock、download-<part_dir_name>-<fmt>.lock
<data_dir>/downloads/<part_dir_name>/<solidworks|step_ap214>/   解出的檔案 + 原 zip
<data_dir>/downloads/.work/<pid>-<uuid>/                         工作目錄；超過 1 小時的才會在啟動時清除
<data_dir>/downloads/.orphaned/<pid>-<uuid>/                     commit 時被取代的舊目錄；有旁邊的 `.superseded` 標記才會被清除，換回失敗時保留的沒有標記
```
所有 JSON 狀態檔的讀與寫都在各自的跨行程鎖內；寫入是「寫暫存檔 → `os.replace`」（遇 `PermissionError` 有限重試，見 `SharedState`）；讀取時遇到無法解析的檔案視為空狀態並記一則 WARNING。

## Error Handling

### Error Scenarios
1. **未登入或 session 失效（`NotLoggedIn`）**
   - **Handling:** 需要登入的動作在發出任何 CAD 請求前就停止；本來就沒有登入時，價格查詢改為匿名（`price_basis: list`），不算錯誤。已登入但查價回應不是客戶價時，`auth_check` 確認 session 有效就回定價並說明帳號沒有客戶價，被拒才屬於情境 2。
   - **User Impact:** `{"error": "尚未登入 MISUMI。請呼叫 login() 並請真人在回傳的網址登入。"}`
2. **續期失敗或 MISUMI 拒絕 session（`AuthRejected`；包括帶 session 的查價回應沒有客戶資訊、且 `auth_check` 也拒絕該 session）**
   - **Handling:** `with_session` 續期一次並重試一次；MISUMI 明確拒絕續期時（400 `invalid_token`），`AuthSession` 在鎖內刪除 `session.json`，之後的處理同情境 1，`get_login_status` 與登入網頁也顯示尚未登入。網路錯誤與無法辨識的續期回應不刪除；這時已過期的 session 在 `get_login_status` 與登入網頁是「登入已過期，暫時無法確認」（`EXPIRED_UNCONFIRMED`）。
   - **User Impact:** 錯誤訊息說明登入已過期，請重新呼叫 `login()`。
3. **條款未同意（`TermsMissing(missing)`）**
   - **Handling:** 在對任何 CAD 服務發出請求之前停止。
   - **User Impact:** `{"error": "...請真人開啟登入網頁（login_url），重新輸入帳號與密碼並勾選以下條款...", "missing_terms": [...], "login_url": <登入網頁網址，網頁無法啟動時為 null>}`。
4. **bot 封鎖（`Blocked`）**
   - **Handling:** 不重試；該主機進入冷卻，冷卻期間對它的呼叫直接回同一個錯誤。
   - **User Impact:** 錯誤訊息請 agent 暫停到 `until` 之後再試。CAD 流程中、型號已解析之後（`download` 第 4–6 步）的封鎖經 `CadStepFailed` 附 `misumi_url` 讓真人手動下載；在那之前（型錄查詢）不附。
5. **達到每小時請求上限（`RateLimited`）**
   - **Handling:** 不送出請求。
   - **User Impact:** 錯誤訊息附 `retry_at`。
6. **MISUMI API 錯誤（`ApiError`）**：例如型號不存在（價格 API 的 `2737`／`CE7067`）、系列不存在。
   - **Handling:** 由 `MisumiApi` 解析 `errorList`；價格的每筆訊息屬於該數量的 `messages`，不是錯誤。
   - **User Impact:** 錯誤訊息包含 MISUMI 的訊息與建議（用 `search_parts`／`resolve_part_number` 確認）。
7. **型號問題（`PartNotFound`、`PartIncomplete`、`AmbiguousSeries`、規格值無效、子值文字對應到多個父值、數值超出範圍（含依賴其他輸入的範圍）或未被套用、規格組合沒有型號、分類不存在）**
   - **Handling:** 工具層回錯誤，不發後續請求。
   - **User Impact:** 錯誤附上可用的選擇（系列候選、可選值、允許範圍）。
8. **型號不符（`PartMismatch(requested, observed)`）**
   - **Handling:** 丟棄工作目錄，不保留任何模型；CADENAS 的 `LINA` 不符時不發出產生請求。
   - **User Impact:** `{"error": "CAD 服務產生的型號與要求不同...", "requested": ..., "observed": [...], "misumi_url": ...}`。
9. **CAD 服務回報失敗（`UpstreamError`）**：download.xml 有 `<MESSAGE>`、缺 zip、CADENAS 或 SMC 的 download.xml 或 zip 重試後仍是 404、RapidDesign `processing_status=0`、`test.vbs` 的 `prjOK != 1`、製造商找不到型號。
   - **Handling:** 視為失敗，即使 HTTP 狀態是 200；丟棄工作目錄。
   - **User Impact:** 錯誤附上服務的訊息、`host`（有狀態碼時加 `status`）與 `misumi_url`（經 `CadStepFailed`，見 `CadService`）。
10. **CAD 流程逾時（`DeadlineExceeded`）**
    - **Handling:** 整個 CAD 流程共用一個 `cad_timeout_seconds` 的期限；到期時不再送出請求、停止輪詢或下載，並丟棄工作目錄。
    - **User Impact:** 錯誤說明可以稍後再試。
11. **規則 JS 失敗**
    - **Handling:**
      - `RuleEngineUnavailable` → `ManualResult(js_engine_unavailable)`。
      - `RuleEvaluationFailed`（逾時、記憶體上限、JS 例外）與 `RulesFormatChanged` → 錯誤，訊息說明 CADENAS 規則無法計算，附 `misumi_url`。
      - 子行程一律被結束，server 繼續服務。
    - **User Impact:** manual 結果或可行動的錯誤。
12. **不安全或無法辨識的壓縮檔（`ArchiveError`）**：項目路徑逃逸、超過大小或項目數（檔案與目錄）上限、選不出唯一主檔。
    - **Handling:** 丟棄工作目錄。
    - **User Impact:** 錯誤附 `misumi_url`。
13. **網路錯誤（`UpstreamError`：連線失敗、連線或總時間逾時、非預期狀態碼）**
    - **Handling:** 不自動重試。啟動時的 restore 遇到網路錯誤時保留 session，不阻塞啟動。
    - **User Impact:** 錯誤說明哪個服務失敗，可以稍後再試。
14. **設定錯誤（`ConfigError`）**
    - **Handling:** 啟動時以非零狀態結束。
    - **User Impact:** stderr 說明哪個環境變數要一起設定。
15. **登入網頁的送出沒有成功（`AuthSession.login` 回 `InvalidCredentials` 或 `Failed`，或欄位不合格）**
    - **Handling:** 不是例外，是登入網頁上的結果：`session.json` 不變（送出前的登入狀態原樣保留），不記錄任何條款同意。帳密錯誤與其他失敗分開說明；欄位不合格時不呼叫 MISUMI。
    - **User Impact:** 頁面的 `login-result` 顯示失敗與原因、`terms-result` 說明沒有記錄條款，並再次提供表單（帳號保留、密碼空白）。agent 以 `get_login_status` 看到仍是原本的登入狀態。
16. **舊的下載檔案被其他程式鎖住（`TargetInUse`）**
    - **Handling:** 有限重試後放棄；舊目錄保持（或換回）原位，新內容丟棄。換回也失敗時，舊目錄保留在 `downloads/.orphaned/`，`path` 指向它。
    - **User Impact:** `{"error": "...的檔案正被其他程式（例如 SolidWorks）開啟，請關閉後再呼叫 download_cad。", "path": ...}`。
17. **本機狀態鎖逾時或狀態檔無法取代（`StateBusy`）**：另一個行程長時間持有資料目錄的鎖，或外部程式（例如防毒軟體）在有限重試期間一直開著狀態檔。
    - **Handling:** 不寫入狀態，原檔不變。
    - **User Impact:** 錯誤說明另一個 misumi-mcp 行程正在使用資料目錄，請稍後再試。
18. **本機網頁無法啟動（`LoginPageUnavailable`）**：例如 `MISUMI_MCP_AUTH_BIND_PORT` 指定的埠被其他程式占用。
    - **Handling:** `login` 回錯誤；`get_login_status` 照樣回傳狀態，`login_url` 是 `null` 並附 `message`；`download_cad` 的 `TermsMissing` 回應 `login_url` 是 `null`，`error` 加上說明。
    - **User Impact:** 訊息說明本機網頁無法啟動，請確認埠沒有被占用，或不指定埠後重新啟動。

所有 log 都不輸出密碼、token、refresh hash 與使用者代碼。

### `error_response` 的對應表
工具回應的錯誤一律經 `tools/errors.py` 的 `error_response(exc)`。下表是每個情境的例外與回應**必須**帶的鍵（每個回應都另有非空字串的 `error`）；訊息文字不是契約，鍵與值是。表中沒有的例外（包括 `ValueError` 等程式錯誤）原樣再 raise，不偽裝成預期內的失敗。
| 情境 | 例外 | 回應必須帶的鍵（值） |
|---|---|---|
| 1 | `NotLoggedIn` | 只有 `error`（說明要呼叫 `login()`） |
| 2 | `AuthRejected` | 只有 `error`（說明登入已過期，要重新 `login()`） |
| 3 | `TermsMissing(missing)` | `missing_terms`（`TermId` 值的排序後清單）、`login_url`（`error_response` 本身給 `None`；`download_cad` 補上網址） |
| 4 | `Blocked(host, kind, until)` | `host`、`blocked_until`（`until` 的 ISO-8601 UTC） |
| 5 | `RateLimited(retry_at)` | `retry_at`（ISO-8601 UTC） |
| 6 | `ApiError(code, message)` | `code`；`series_not_found`、`category_not_found`、`part_number_not_found`、`price_part_not_found` 的訊息指出下一步，其他代碼的訊息含 MISUMI 的訊息 |
| 7 | `PartNotFound` | `code: "part_not_found"` |
| 7 | `PartIncomplete` | `code: "part_incomplete"`、`series_code` |
| 7 | `AmbiguousSeries` | `code: "ambiguous_series"`、`series_candidates`（每筆 `series_code`、`series_name`、`brand_code`、`brand_name`） |
| 7 | `SpecInputError(problem, message, fields)` | `problem` 與 `fields` 的每個鍵（`error` 是 `message`） |
| 7 | `AmbiguousBrand`（`tools/errors.py`） | `code: "ambiguous_brand"`、`brand_codes` |
| 8 | `PartMismatch` | `requested`、`observed`（清單）、`misumi_url` |
| 9、13 | `UpstreamError(host, status, detail)` | `host`；`status` 不是 `None` 時另有 `status` |
| 4、9、13（型號確定之後） | `CadStepFailed(cause, misumi_url)` | `error_response(cause)` 的所有鍵，再加 `misumi_url` |
| 10 | `DeadlineExceeded` | 只有 `error`（說明可以稍後再試） |
| 11 | `RuleEvaluationFailed`、`RulesFormatChanged` | `misumi_url` |
| 12 | `ArchiveError` | `misumi_url` |
| 16 | `TargetInUse(path)` | `path`（字串） |
| 17 | `StateBusy` | 只有 `error` |
| 18 | `LoginPageUnavailable` | 只有 `error`（說明本機網頁無法啟動、埠可能被占用） |

不經 `error_response` 的情境：11 的 `RuleEngineUnavailable` 在 `CadenasProvider` 內轉成 `ManualResult(js_engine_unavailable)`，不會到工具層；14 的 `ConfigError` 在啟動時以非零狀態結束；15 是登入網頁上的結果，不是例外。所以 `error_response` 收到這三者時照「表中沒有」處理（原樣再 raise）。Phase 8 的 `Web2CadProvider` 只 raise 表中已有的例外（`UpstreamError`、`Blocked`、`DeadlineExceeded`、`PartMismatch`），不新增例外類別。

## Testing Strategy

### Test Cases

| ID | Anchor | Level | Behavior to verify |
|----|--------|-------|--------------------|
| T-1 | R1.1 | behavior | `login` 回傳登入頁網址與說明；工具沒有帳密參數，回應中沒有帳密 |
| T-2 | R1.2 | behavior | 以正確帳密送出登入表單後，MISUMI 恰好收到一次登入請求、狀態變為已登入；密碼不出現在資料目錄的任何檔案與 log 中 |
| T-3 | R1.3 | behavior | 帳密錯誤時頁面再次提供帳密表單，仍是未登入，沒有寫入 session 檔 |
| T-4 | R1.4 | behavior | 登入後 `get_login_status` 回傳登入、到期時間、已同意與未同意的條款 |
| T-5 | R1.5 | behavior | `logout` 後 MISUMI 收到登出請求、session 檔不存在，之後的 `get_price` 標示 `price_basis: list` |
| T-6 | R1.6 | behavior | 兩個 auth 環境變數都設定時，`login` 的網址以 base URL 為基底；只設定一個時 `load_settings` 失敗 |
| T-7 | R1.7 | behavior | 不帶或帶錯一次性識別的請求（頁面的 `GET`、帳密的 `POST`，帳密本身是正確的）都回 404：MISUMI 沒有收到任何登入請求，仍是未登入，沒有記錄任何同意 |
| T-8 | R1.8 | behavior | 資料目錄有有效 session 時，重新啟動後不需登入即為登入狀態 |
| T-9 | R2.1 | behavior | session 在 5 分鐘內到期時，需要登入的呼叫先完成續期，再以新 token 送出 |
| T-10 | R2.2 | behavior | 多個並行的需要登入的呼叫遇到即將到期的 session 時，MISUMI 只收到一次續期請求，且所有呼叫都成功 |
| T-11 | R2.3 | behavior | 續期失敗後 session 被清除，需要登入的工具回傳請重新呼叫 `login` 的錯誤 |
| T-12 | R2.4 | behavior | RapidDesign 的 `userId` 等於目前有效 session 經 `auth/check` 得到的使用者代碼；沒有有效 session 時不發出任何 CAD 請求 |
| T-13 | R3.1 | behavior | 登入表單為每份條款各提供一個勾選框，並顯示 `TERMS_CATALOG` 的標題、說明與官方原文連結；不勾任何條款也能登入 |
| T-14 | R3.2 | behavior | 勾選條款並以正確帳密送出時，記錄所勾的條款、送出時的日期與 `auth/check` 給的使用者代碼，重新啟動後仍在；結果頁分開顯示 `login-result` 與 `terms-result`；帳密錯誤時即使勾了條款也不記錄任何同意，兩個結果元素仍分開顯示 |
| T-15 | R3.3 | behavior | 已註冊的工具中沒有任何工具或參數能記錄條款同意；以各種參數呼叫所有工具後，條款紀錄不變 |
| T-16 | R3.4 | behavior | 缺少必要條款時 `download_cad` 回錯誤，列出缺少的條款並附 `login_url`（登入網頁的網址），`error` 請真人開啟 `login_url`、重新輸入帳密並勾選缺少的條款；CAD 服務主機沒有收到任何請求 |
| T-17 | R3.5 | behavior | 只同意 MISUMI 條款時 RapidDesign 型號可下載，CADENAS 型號要求 CADENAS 條款，SMC 型號要求 CADENAS 與 SMC 條款 |
| T-18 | R3.6 | behavior | 登出後同意紀錄仍在；以另一個帳號登入時，該帳號的條款為未同意 |
| T-20 | R4.1 | behavior | 以完整型號搜尋時，回傳結果包含該型號與它所屬的系列 |
| T-21 | R4.2 | behavior | 關鍵字沒有型號命中時，回傳系列清單（代碼、名稱、品牌、分類、出貨天數、有無 3D）與總筆數 |
| T-22 | R4.3 | behavior | 指定分類代碼時回傳該分類下的系列與 `spec_filters`；以第一次回應 `spec_filters` 中的代碼篩選時，回傳的系列都在未篩選的結果中，且依 fixture 為篩選後的那一組 |
| T-23 | R4.4 | behavior | 指定 `page` 時回傳該頁，並正確標示是否有下一頁 |
| T-24 | R4.5 | behavior | 沒有結果時回傳空結果與改用其他關鍵字或分類的建議 |
| T-25 | R5.1, R5.2, R5.3 | behavior | 不帶參數時回傳大分類與子分類；指定一個非最底層的分類（fixture 中它的子分類自己也還有子分類）時回傳直接子分類，並說明被指定的分類不是最底層，不把任何子分類說成最底層；指定最底層分類時說明它可直接用於搜尋；不存在的分類回錯誤並建議不帶參數瀏覽 |
| T-26 | R6.1, R6.2, R6.3 | behavior | `get_series` 回傳規格欄與可選值、有無 3D、純文字的規格摘要（不含 HTML 標籤）；不存在的系列回錯誤並建議 `search_parts` |
| T-27 | R7.1 | behavior | 規格值足以唯一決定型號時回傳完整型號 |
| T-28 | R7.2 | behavior | 結果不唯一時，agent 已選定的欄位出現在 selected specs 並附上選定的值，不出現在 open specs（即使該欄在回應中仍有多個可見值）；其餘仍有兩個以上可選值的欄位出現在 open specs，只剩一個值的欄位出現在 fixed specs；每個欄位只出現在其中一處 |
| T-29 | R7.3 | behavior | 剩 10 筆以內時列出候選型號；超過 10 筆時不列 |
| T-30 | R7.4 | behavior | 可選值超過 30 個的欄位只列 30 個，並附正確的未列出數量 |
| T-31 | R7.5 | behavior | 數值欄回傳最小值、最大值、間隔；超出範圍或不符間隔的值回錯誤並附範圍 |
| T-32 | R7.6 | behavior | 以顯示文字指定規格值得到與值代碼相同的結果；不在可選值中的值回錯誤並列出可選值 |
| T-33 | R7.7 | behavior | 完整型號的回應包含 CAD 可否自動下載與原因，且與同一型號 `download_cad` 走的服務一致 |
| T-34 | R7.8 | behavior | 提供不完整型號時回傳不完整與剩餘選擇；完整型號回傳完整 |
| T-35 | R8.1, R8.2, R8.3 | behavior | 多個數量各得一筆結果（單價、含稅、小計、出貨天數、可訂購數量）；登入時標 `customer` 並含折扣前單價，未登入時標 `list` |
| T-36 | R8.4 | behavior | 某個數量有 MISUMI 提示時，該筆附上訊息，其他數量的結果照常回傳 |
| T-37 | R8.5 | behavior | 不存在的型號回錯誤並建議 `resolve_part_number`，不論 MISUMI 以哪一種「無此型號」的回應表示 |
| T-38 | R9.1, R9.2 | behavior | 不指定格式時下載 SolidWorks。組合件回傳 `.sldasm` 為主檔，單一零件回傳 `.sldprt`，並列出所有檔案、zip 路徑與服務名稱。分別對 RapidDesign、CADENAS、SMC 的 fixture 驗證 |
| T-39 | R9.1 | behavior | 指定 STEP AP214 時主檔是 `.stp`，存放在 STEP 的格式目錄 |
| T-40 | R9.3, R9.4 | behavior | 檔案存放在依型號與格式區分的目錄；再次下載以新檔取代；下載中途失敗時，舊的完整目錄仍在或目錄不存在，不會出現不完整目錄 |
| T-41 | R9.5 | behavior | 未登入時 `download_cad` 回請先 `login` 的錯誤，CAD 服務主機與 `cad/download` 都沒有收到請求 |
| T-42 | R9.6 | behavior | 不完整型號的 `download_cad` 回錯誤並建議 `resolve_part_number` |
| T-43 | R9.7 | behavior | 型號屬於多個系列且沒有指定系列時，回錯誤並列出系列候選；指定系列後成功 |
| T-44 | R9.8 | behavior | RapidDesign 下載成功後送出下載歷史紀錄；紀錄請求失敗時下載結果仍是成功 |
| T-45 | R10.1, R10.2 | behavior | CADENAS 的 download.xml 型號是 `MGCLF12-10` 而要求是 `MGCLB12-10` 時回不符錯誤（列出兩者，附 `misumi_url`），資料目錄沒有留下任何模型；驗證回傳的型號（`LINA`）不符時回同樣的不符錯誤，CADENAS 主機沒有收到產生請求（`cgi2pview`） |
| T-46 | R10.2 | behavior | RapidDesign 的檔名型號不符、SMC 主檔型號（去掉括號字尾後）不符時，都回不符錯誤且不留下模型 |
| T-47 | R10.3 | behavior | CAD 服務以 HTTP 200 回傳失敗內容（download.xml 有錯誤訊息且沒有 zip、RapidDesign 處理失敗）時回錯誤，不回模型 |
| T-48 | R11.1, R11.2 | behavior | 以下情境都回 manual 結果與對應原因及 MISUMI 商品頁網址：THK／CHELIC 入口、Panasonic、未支援的製造商、CADENAS 規則檔不存在、JS 引擎無法載入、沒有 3D CAD、只有固定 3D 檔、SINUS／其他服務類型（「只有固定 3D 檔」包括：沒有動態 3D 資訊，而該型號任一 PartRow 的 cadTypeList 有 cadType "2"） |
| T-49 | R11.3 | behavior | manual 結果中的網址都不包含使用者代碼、`vonaid`、`LogID` 或 token |
| T-50 | R11.4 | behavior | 判定為 manual 後，不再對該製造商或 CAD 服務主機發出任何請求 |
| T-51 | R12.1 | behavior | 在受控時鐘下，對 MISUMI 主機的連續請求之間至少相隔最小間隔 |
| T-52 | R12.2 | behavior | 一小時內達到請求上限後，下一個呼叫回錯誤並附可再試時間，且沒有送出請求 |
| T-53 | R12.3 | behavior | 收到 Akamai 403 HTML 或 Cloudflare 挑戰回應時回暫停的錯誤，且該請求只送出一次 |
| T-54 | R12.4 | behavior | 某主機封鎖後的冷卻時間內，對它的呼叫直接回同一個錯誤且不送出請求；其他主機不受影響；冷卻結束後恢復 |
| T-55 | R12.5 | behavior | 兩次 CADENAS 下載在快取效期內時，第二次不再下載規則靜態檔 |
| T-56 | Settings / load_settings | interface | 沒有環境變數時使用平台預設資料目錄與常數（含連線、總時間、restore、鎖的逾時）；`MISUMI_MCP_*` 覆寫對應欄位；只設一個 auth 環境變數時 raise `ConfigError`；鎖的逾時不大於兩個請求的節流間隔加總時間上限時 raise `ConfigError` |
| T-57 | Throttle.acquire | interface | 依受控時鐘等待到保留的時段；並行呼叫拿到彼此相隔至少最小間隔的時段；滾動一小時達上限時 raise `RateLimited` 且不等待；舊請求滑出視窗後恢復 |
| T-58 | HttpClient.request | interface | 302 不被跟隨且 `location` 可讀；403 HTML 依 header 與內容分類為 `Blocked(akamai/cloudflare)`；超過連線或總時間上限時 raise `UpstreamError`；每個請求都帶固定 User-Agent 與 `Accept-Language` |
| T-59 | HttpClient.download | interface | 串流寫到目的檔；超過 `max_bytes` 時 raise 且不留下目的檔 |
| T-60 | MisumiApi（型錄方法） | interface | 以 fixture 驗證型錄方法解析成 Data Models（含被查詢分類的葉判斷、`partNumberSpecList` 的子值與 selected／hidden、`numericSpec` 範圍與 echo、`completeFlag`、`guideCount`／`maxGuideCount`）；`errorList` 轉成 `ApiError`；不存在的分類轉成 `ApiError` |
| T-61 | CadenasClient.download_xml | interface | 解析 zip、各 PART 的型號（`NB`）、格式、檔名與根檔（`ROOT="1"`）及錯誤訊息（`MESSAGE`）；zip 網址與 download.xml 在同一主機、同一目錄；有錯誤訊息時可辨識為失敗，沒有錯誤訊息也沒有 zip 時可辨識為尚未完成；`ZIPFILE` 不是單一檔名（含 `/`、`..`）、含 `<!DOCTYPE` 或不是合法 XML、非 200 時 raise `UpstreamError` |
| T-62 | TokenStore.snapshot / locked | interface | 鎖內存了再讀得到相同內容；寫入過程失敗時原檔不變；刪除後 `snapshot` 回 `None`；`locked` 內讀到的是其他行程最新寫入的內容 |
| T-63 | AuthSession.valid_session / require_session | interface | 未登入時 `valid_session` 回 `None`、`require_session` raise `NotLoggedIn`；登入後回傳的 `ValidSession` 的使用者代碼來自 `auth/check` |
| T-64 | TermsStore.accepted / accept | interface | `accept` 後 `accepted` 包含該條款；不同使用者代碼互不影響；重開檔案後仍在 |
| T-65 | AuthServer.ensure_started | interface | 重複呼叫回同一個網址；只綁定 `127.0.0.1`；未設定 base URL 時 `Host` 不符的請求被拒絕；回應帶 `no-store`、禁止嵌入（CSP 的 `frame-ancestors 'none'` 與 `X-Frame-Options: DENY`）、`X-Content-Type-Options: nosniff` 與 `Referrer-Policy: no-referrer` 的 header；base URL 不是 https 時記錄警告 |
| T-66 | ensure_same_part | interface | 所有證據相等時通過；任一筆不同時 raise 並帶出要求與實際值；證據為空時 raise |
| T-67 | part_dir_name / vendor_url_from / manual_result | interface | 目錄名可逆、在 Windows 合法，且只差大小寫的型號得到不同目錄名（含 `/`、`:`、結尾點或空白、保留名稱：`NUL` → `_NUL`，`nul` → `%6E%75%6C` 不加前綴）；`vendor_url` 只保留允許清單中的參數，任何其他參數（含 `vonaid`、`LogID`、未知參數）都被移除；`manual_result` 補上正確的商品頁網址 |
| T-68 | ProviderRegistry.assess / choose | interface | 以建構時注入的對應表，依服務類型 0／1／2／4／5／7 與未知值分派到登記的 provider 或 manual 原因；`choose` 取第一個支援的候選、全不支援時取第一個帶動態 3D 的判定、無動態資訊但有固定檔或 `has_3d` 時為 `fixed_reference_only`、空清單且無 3D 時為 `no_cad`（`has_3d` 是該型號任一 PartRow 自己的 cadTypeList 有 cadType "2"） |
| T-69 | ProviderRegistry.assess（加法擴充） | interface | 以 `firms=` 注入「`smc_jp` 一列加上另一個 firm（例如 `acme_jp`，同樣的 `vendor_host`）」的表建立 `Web2CadProvider` 並登記成 WEB2CAD：新 firm 的 `CadInfo`（`firm` 是新 firm、製造商網址在 `webassistants.partcommunity.com`）被判定為支援；`smc_jp`、THK、Panasonic 的判定與只用預設表時相同 |
| T-70 | RuleEvaluator.session | interface | 以三個樣本的規則檔 fixture，`find_type` 得到 `MGCLB`、`C-VUF`、`C-UH`，`lookup` 得到錄下的 LOOKUP 中該型別的 prj 與規則檔名，`run_rule` 算出 `MGCLB12-10`、`C-VUF5-15`、`C-UH4-5` 的 vars 與錄製時被 CADENAS 接受（`prjOK` 1、`LINA` 等於型號）的 vars 相同；型別不在 LOOKUP 中時 `lookup` 回 `None`；service 檔缺少 jQuery banner 標記，或不是以包著 `onPN();` 的 `if(window.HOSTNAME != undefined){…}` 保護區塊結束時 `load_service` raise `RulesFormatChanged` |
| T-71 | RuleEvaluator.session | interface | 規則程式碼看到的 `require`、`process`、`fetch`、`XMLHttpRequest` 都是 `undefined`；無窮迴圈在 `rules_eval_timeout_seconds` 加 2 秒的寬限內以 `RuleEvaluationFailed` 結束，記憶體無限增長以 `RuleEvaluationFailed` 結束，兩者 raise 時 `active_workers` 都已是 0；失敗後同一個 session 的呼叫 raise `RuleEvaluationFailed`；之後的新 session 照常運作；正常離開 session 後 `active_workers` 是 0 ；在 session 內、求值進行中取消呼叫者的 task 時，取消傳出之後 `active_workers` 是 0；父行程讀到超過 1 MiB 的回應行時 raise `RuleEvaluationFailed`（`protocol`）。父行程自己的等待時限（時限加 2 秒）只在子行程內的 V8 時限失效時才會觸發，公開介面無法造成這個情況，所以刻意不測；T-71 的逾時由子行程內的時限觸發 |
| T-72 | RuleEvaluator.session | interface | JS 引擎模組無法 import（`engine_module` 是不存在的模組名）時進入 `session()` raise `RuleEngineUnavailable`，且 `active_workers` 是 0 |
| T-73 | CadenasRuleCache.get | interface | `max-age` 內重複取不發請求；過期後重新取得；沒有 `max-age`（或 `no-store`）時不快取；404 回 `None` 且不快取；同一路徑的並行未命中只發一次請求 |
| T-74 | DownloadArea.stage | interface | 拒絕含 `..`、絕對路徑、磁碟代號、`:`、`\`、保留名稱、結尾點或空白、只差大小寫的項目，以及項目或第一層目錄與 zip 自己的檔名相同（不分大小寫）的 zip；解出的位元組恰好等於上限時成功、多一個位元組時 raise `ArchiveError`；標頭宣告的大小比實際內容小的 zip 在解壓時被 `zipfile` 視為損毀，raise `ArchiveError`；項目數（檔案與目錄）超過上限時拒絕；主檔依根檔提示、唯一 `.sldasm`、唯一 `.sldprt`／`.stp` 的順序選出；選不出唯一主檔時 raise `ArchiveError` |
| T-75 | DownloadArea.commit | interface | 對同一個目標從兩個行程並行 commit 時，最終目錄恰好是其中一次完整的下載；`discard` 不影響既有最終目錄 |
| T-76 | CadService.download | interface | 以 `cadIdList` 的順序選第一個支援的 CAD 資訊；全部不支援時回第一個 manual 結果；回傳是 `Downloaded` 或 `ManualResult` 之一；選擇期間 `cad/download` 拒絕 session 而續期時，provider 收到的 `job.session` 是續期後的 session（`job.session.token` 是新的 access token） |
| T-77 | CadService.availability | interface | 不需要登入；回傳 `auto(provider)` 或 `manual(reason)`，與同一型號在 `download` 中 `choose` 的結果相同（含只有固定 3D 檔的型號） |
| T-78 | RapidDesignProvider.generate | interface | 有 `outPutPath` 時直接下載；否則輪詢到完成；`processing_status=0` 是錯誤；超過逾時是錯誤 |
| T-79 | Web2CadProvider.generate | interface | `resolve_part` 回空 body（製造商找不到型號）時是 `UpstreamError`，webassistant 主機沒有收到產生請求；download.xml 前幾次沒有 `ZIPFILE` 也沒有 `MESSAGE` 時，以受控時鐘每 1 秒重抓一次，列出 zip 後下載並成功；一直沒有列出時在 `job.deadline` 之前以 `DeadlineExceeded` 結束、不下載 zip，最後一次等待不超過期限；重抓中出現 `MESSAGE` 時是 `UpstreamError` 且不再重抓、不下載 zip |
| T-80 | error_response（tools） | interface | Error Handling「`error_response` 的對應表」的每一列：例外轉成含非空 `error` 的 dict，且帶該列要求的鍵與值（例如 `Blocked` 的 `host`／`blocked_until`、`CadStepFailed` 保留 cause 的鍵並加 `misumi_url`、`UpstreamError` 的 `status` 只在有狀態碼時出現）；表中沒有的例外（`ConfigError`、`RuleEngineUnavailable`、`ValueError`）原樣再 raise |
| T-81 | HttpClient.request | interface | 連線失敗或逾時時 raise `UpstreamError`（帶出主機），請求只送出一次、不自動重試；經 `error_response` 後的訊息說明哪個服務失敗、可稍後再試 |
| T-87 | CadenasProvider.generate | interface | `find_type` 無結果、lookup 不存在（404）或沒有該型別、規則檔 404 時回 `no_rule_file`，CADENAS 主機沒有收到驗證與產生請求；lookup 的 prj 與 MISUMI 的 prj 不同時是 `UpstreamError`，且不發出規則檔、驗證與產生請求；`prjOK != 1` 是 `UpstreamError` 且不發出產生請求；`LINA` 不符時 raise `PartMismatch` 且不呼叫產生；送出的零件字串使用伺服器回傳的 `tblVars`（與送出的 vars 不同時也是），形狀是 `{$CADENAS_DATA/23d-libs/misumi/<prj>},{K=V},...`；download.xml 有 `MESSAGE` 或沒有 zip 時是 `UpstreamError` 且不下載 zip；證據是每個 PART 的 `NB`，根檔提示取自 `ROOT="1"` ；`find_type_service.js` 404 時是 `UpstreamError`，CADENAS 主機沒有收到 lookup、驗證與產生請求 |
| T-88 | R2.5 | behavior | MISUMI 拒絕一個本機認為有效的 session 時，系統續期一次並重試，動作成功；續期後仍被拒絕時回請重新 `login` 的錯誤 |
| T-89 | R2.6 | behavior | 兩個行程共用資料目錄，session 即將到期時同時呼叫需要登入的工具：MISUMI 只收到一次續期，兩個行程都成功，之後都使用新的 token |
| T-90 | R2.7 | behavior | 啟動時 MISUMI 無法連線：server 照常啟動，session 檔保留；之後連線恢復時不需重新登入 |
| T-91 | R3.8 | behavior | 一個行程記錄的同意在另一個行程立即生效；兩個行程同時記錄不同帳號或不同條款時，兩筆都保留 |
| T-92 | R7.9 | behavior | 各值都合法但組合沒有型號時，回「沒有符合的組合」錯誤並列出指定的規格與各欄可選值 |
| T-93 | R9.9 | behavior | 舊下載的檔案被其他程式鎖住時，重新下載回錯誤請真人關閉檔案，舊檔案完整保留；鎖住只是短暫時（在有限重試內解除）則下載成功 |
| T-94 | R12.6 | behavior | 兩個行程共用資料目錄時，合計的請求仍遵守最小間隔與一小時上限；一個行程遇到封鎖後，另一個行程在冷卻期內對該主機的呼叫也直接回錯誤且不送出請求 |
| T-95 | R12.7 | behavior | 對外服務在連線或回應上卡住時，工具在設定的時間上限內回可稍後再試的錯誤 |
| T-96 | R7.1 | behavior | 只剩一個型號但 MISUMI 判定仍有未決定的規格（例如加工選項缺值）時，回應為不完整並列出缺的欄位 |
| T-97 | configure_logging | interface | 在 DEBUG 等級下經過一次登入網頁的登入、續期、RapidDesign 下載（含輪詢）後，stderr 的 log 中不含密碼、任何一個 session token（續期前與續期後）、refresh hash、使用者代碼、`receptionCode` 與 `outPutPath` 的值（完整網址與路徑部分）；stdout 沒有任何 log |
| T-98 | RapidDesignClient.request_cad / inquire | interface | 送到 `site` 主機的 `POST /vona2/pc/system/api/cadDownload/`（body `brandCode`、`productCode`、`formatType`、`userId`）與 `POST /vona2/pc/system/api/cadSupplyInquiry/`（body `request_code`），都帶 `Origin: https://tw.misumi-ec.com` 與 `Referer: https://tw.misumi-ec.com/vona2/detail/<series_code>/`；解析 `outPutPath`（空字串為 `None`）與 `receptionCode`；`processing_status` 為 `"1"`、`"0"`、其他時分別是完成、失敗、處理中；`status != "1"` raise `UpstreamError` |
| T-153 | RapidDesignProvider | interface | `required_terms` 是 `{misumi_cad}`、`logs_download` 為真、`log_format_code` 對 SolidWorks 與 STEP AP214 回 `SW` 與 `STEP_AP214`（也是送出的 `formatType`）；`request_cad` 的 `userId` 是 `job.session.user_code`；證據包含 zip 檔名中的型號與主檔 stem，zip 檔名中的型號與要求不同時下載以型號不符的錯誤結束、最終目錄不變 |
| T-99 | CadenasClient.validate_vars / generate | interface | `validate_vars` 送出 `cadenas` 主機的 `GET /cgi-bin/vbshtmlcgi.cgi`，帶 `prj` 與每個 var 一個 `vars[<K>]`，不帶 `Authorization` 與 cookie；解析 `prjOK`（`1` 與 `"1"` 為真）、`LINA`、`tblVars`（依回應順序；整數值的數字不帶小數點，`null` 為空字串）；回應不是 JSON 物件時 raise `UpstreamError`；`generate` 送出 `GET /cgi-bin/cgi2pview.exe`，帶 `cgiaction=download`、`format`、`part`，從 302 的 `Location` 取出 `xmlfile` 的 download.xml 網址；非 302 或 `Location` 沒有 `xmlfile` 時 raise `UpstreamError` ；`prjOK` 為真而 `tblVars` 的某個值是陣列或物件時 raise `UpstreamError`；`Location` 的 `xmlfile` 是 scheme 或 host 與 CADENAS 主機不同的絕對網址時 raise `UpstreamError` |
| T-155 | CadenasClient.fetch_static | interface | 送出 `cadenas` 主機的 `GET <path>`；200 時回內容與 `Cache-Control` 的 `max-age` 秒數（`max-age=3600` → 3600；沒有 header、沒有 `max-age` 或有 `no-store` → `None`）；404 回 `None`；500 raise `UpstreamError` |
| T-156 | download_file_name | interface | 回傳網址路徑最後一段解碼一次的結果（`.../LHFRW4_SOLIDWORKS.zip` → `LHFRW4_SOLIDWORKS.zip`，`PARTserver%31.zip` → `PARTserver1.zip`）；最後一段是空的、`.`／`..`、解碼後含 `/`、`\`、控制字元或 `<>:"\|?*`、結尾是點或空白、或是 Windows 保留名稱（第一個 `.` 之前的部分去掉結尾空白與點後比較：`CON.zip`、`nul.zip`、`CON.tar.zip`、`CON .zip`）時 raise `UpstreamError` |
| T-100 | WebAssistantClient.resolve_part | interface | 送出 `webassistants` 主機的 `POST /cgi-bin/vbshtmlcgi.exe`，form 帶 `script`（entry script）、`cname`、`orderno`（型號原文），不帶 `Authorization` 與 cookie；從錄下的 SMC 回應 HTML 取出 `varset` 並 percent 解碼一次，結果以 `{$CADENAS_DATA/23d-libs/smc_jp/` 開頭；`value` 中的 `%257B` 解碼成 `%7B`（只解一次）；0 位元組的 body 回 `None`；非空但沒有 `varset` 的 HTML 與非 200 回應 raise `UpstreamError` |
| T-101 | main.run | interface | 只設定一個 auth 環境變數時，`misumi-mcp` 以非零狀態結束並在 stderr 說明兩個變數要一起設定 |
| T-102 | DownloadArea.sweep_stale_work | interface | 只刪除超過 1 小時的工作目錄，較新的（其他行程正在使用的）保留；刪除失敗時跳過不中斷啟動 |
| T-103 | AuthSession.with_session | interface | `op` 第一次 raise `AuthRejected` 時續期並重試一次；檔案中的 token 已被其他呼叫換新時不再續期；第二次仍被拒絕時 raise `NotLoggedIn` |
| T-104 | SharedState.locked | interface | 兩個行程對同一狀態檔做讀-改-寫時互斥，沒有更新遺失；寫入中途失敗時原檔不變；鎖逾時 raise `StateBusy` |
| T-105 | ProcessLock.held / SharedState.locked | interface | 在鎖內跨越多次 await（其間有其他 task 與執行緒工作在跑）後離開，另一個行程隨即能在逾時內取得同一把鎖；同一行程的兩個並行 task 不會同時在鎖內；取得途中被取消的呼叫之後，另一個行程仍取得得到鎖 |
| T-106 | SharedState.update / read | interface | 另一個行程反覆讀取同一狀態檔時，寫入都成功且讀到的永遠是完整內容；外部程式短暫開著狀態檔（在有限重試內關閉）時寫入成功；一直開著時 raise `StateBusy` 且原檔不變、沒有留下暫存檔 |
| T-107 | R8.2 | behavior | 已登入查價、MISUMI 回應沒有客戶資訊時：登入仍有效（帳號沒有客戶價）→ 標 `list` 並說明這個帳號沒有客戶價，不要求重新登入；登入被拒 → 續期並重試，重試得到客戶價時標 `customer`，仍被拒時回請重新 `login` 的錯誤；任何情況都不把沒有客戶資訊的回應標成 `customer` |
| T-108 | MisumiApi.check_price | interface | 回應的頂層或 `detailList` 任一筆有 `customer` 區塊時 basis 為 customer（兩個位置都要成立）；沒有帶 session 時 basis 為 list；價格 API 回 401 時 raise `AuthRejected`；帶 session 但回應沒有 `customer` 區塊時送出恰好一次 `auth_check`：通過時 basis 為 list 且 `no_customer_pricing` 為真，被拒時 raise `AuthRejected` |
| T-109 | CadService.download | interface | 在受控時鐘下，各步驟單獨都在 `cad_timeout_seconds` 內、合計超過時，回逾時錯誤；期限之後不再送出任何請求；工作目錄被丟棄，最終目錄不變 |
| T-110 | R7.6 | behavior | 子值可用「父值 / 子值」的顯示文字指定，或在該欄唯一時用子值自己的顯示文字指定，結果與用代碼相同；同一個子值文字出現在兩個父值下時回錯誤，列出這些子值的「父值 / 子值」 |
| T-111 | DownloadArea.commit / sweep_stale_work | interface | 新內容換名失敗、舊目錄也換不回原位時，錯誤附上的位置有完整的舊版本，且即使超過 1 小時後執行 `sweep_stale_work`，它仍然存在 |
| T-112 | R7.5 | behavior | 加工選項的數值在其他選項限制下超出範圍（SFJ6-100 加 FC10 後 A 指定 500，該情況下允許 2–90）時，回錯誤並附上該數值在這組輸入下的允許範圍，不回傳不完整、也不回傳型號 |
| T-113 | resolve_part_number | interface | 給定的數值輸入超過逐一排除的檢查上限、且回應不完整而離散欄位都已決定時，回傳不完整並附 `unaccepted_hint`，列出每個給定數值與其範圍；額外的型錄請求不超過上限 |
| T-114 | R2.6 | behavior | 續期進行中（MISUMI 已接受 refresh、尚未寫回）時呼叫者的 CAD 期限到期（呼叫者的 task 被取消，或受控時鐘推進到期限之後）：新的 session 仍被寫入資料目錄，同行程之後的呼叫與另一個共用資料目錄的行程都仍是登入狀態，使用新的 token。期限的語意依 `HttpClient.within`：時鐘推進到期限之後時，續期照常做完，呼叫者之後的下一個 CAD 請求在送出前就以逾時錯誤結束（MISUMI 與 CAD 服務主機沒有收到那個請求）；不要求已送出的請求在受控時鐘到期時被中止 |
| T-150 | CadService.download | interface | 型號解析之後，`cad/download` 或 provider 的請求遇到 bot 封鎖或上游錯誤時，`download_cad` 的錯誤除了 `host`（封鎖另有 `blocked_until`，上游錯誤有狀態碼時另有 `status`）之外附上該型號的 `misumi_url`；型號解析（`type/search`、`partNumber/search`）時遇到同樣的錯誤，回應不含 `misumi_url` |
| T-151 | resolve_part_number | interface | 完整型號的可用性判斷遇到對外失敗（例如 `cad/preview` 回 500 或被封鎖）時，仍回 `complete: true` 與型號，`cad` 為 `{"auto": null, "reason": "unknown", "message": ...}`，回應不含 `error` |
| T-152 | Settings / load_settings | interface | `MISUMI_MCP_CAD_TIMEOUT_SECONDS` 大於 1800 或不大於 0 時 raise `ConfigError`；1800 被接受 |
| T-148 | CadService.download | interface | 解析型號時，`partNumber/search` 回系列不存在或 `totalCount` 為 0 → `download_cad` 回 `code: "part_not_found"` 的錯誤，`cad/download` 與 CAD 服務主機沒有收到請求 |
| T-149 | CadService.download | interface | provider 要寫下載紀錄（`logs_download`）時：查價失敗 → 下載結果不變，下載紀錄仍送出、不含價格欄位（`unitPrice`、`daysToShip`）；`cadLog/add` 失敗 → 下載結果不變；兩者都只記 log，回應中沒有錯誤；`cadFormat` 是 provider 的 `log_format_code` 回傳值 |
| T-115 | R7.1 | behavior | SFJ6-100 只給 FC=10 時回應為不完整，並把 `[FC] A指定` 列為依賴其他輸入的選項，附上在這組輸入下的範圍 2–90 與它依賴的 FC |
| T-116 | HttpClient.within | interface | 兩個並行 task 各自的期限互不影響（一個到期不會讓另一個的請求失敗）；範圍外的請求不受期限限制；保留到的節流時段在期限之後時不等待並 raise `DeadlineExceeded`；節流等待結束時期限已到則不送出請求 |
| T-117 | DownloadArea.commit / sweep_stale_work | interface | 重新下載成功但舊目錄刪不掉時，之後的 `sweep_stale_work` 在舊目錄解除鎖定後刪除它；同一個 `.orphaned/` 中換回失敗時保留的目錄不被刪除 |
| T-118 | Web2CadProvider.assess | interface | `firm` 是 `smc_jp` 且製造商網址在 `webassistants.partcommunity.com` 時為支援；`thk-guest.partcommunity.com`、`chelic2.partcommunity.com`、`service.web2cad.co.jp` 為 `cloudflare_portal`；`www3.panasonic.biz`、`industry.panasonic.com` 為 `vendor_auth_required`；其他主機、沒有製造商網址、`firm` 不在表中而主機是 webassistant、`firm` 是 `smc_jp` 而主機不符，都是 `unsupported_vendor`；沒有動態 3D 為 `no_cad`；manual 判定的 `vendor_url` 不含 `vonaid`、`LogID`；判定不發出任何請求 |
| T-119 | MisumiApi（auth 方法） | interface | `auth_login` 回傳回應中的 session 與 refresh hash；`auth_check` 回傳使用者代碼，`errorList` 的 session 錯誤或缺少 `userCode` 時 raise `AuthRejected`；`auth_refresh` 回傳輪替後的 session 與 hash，400 `invalid_token` raise `AuthRejected`，網路錯誤 raise `UpstreamError`；`auth_logout` 收到 401 時正常返回 |
| T-120 | WebAssistantClient.download_xml | interface | 送出 `GET <url>`；解析 zip（與 download.xml 同主機同目錄的網址）、各 PART 的型號、根檔與錯誤訊息；zip 尚未列出時呼叫端可辨識為「尚未完成」（`zip_url` 與 `message` 都是 `None`）；有錯誤訊息時可辨識為失敗；非 200 或含 DOCTYPE 的文件 raise `UpstreamError` |
| T-157 | WebAssistantClient.generate | interface | 送出 `webassistants` 主機的 `POST /cgi-bin/cgi2pview.exe`，form 帶 `cgiaction=download`、`firm`、`server_type`、`format`、`part`（零件字串原文）；從 302 `Location` 的 `xml` 參數取出 download.xml 網址（`Location` 是相對網址時也可以）；`xml` 是 `/` 開頭的路徑時補成 webassistant 主機的絕對網址；`xml` 是 scheme 或 host 與 webassistant 主機不同的絕對網址、非 302（例如 401）、`Location` 沒有 `xml` 時 raise `UpstreamError` |
| T-158 | Web2CadProvider | interface | `name` 是 `smc`、`logs_download` 為假、`required_terms` 對 `smc_jp` 是 `{misumi_cad, cadenas, smc_eula}`；送出的 `format` 對 SolidWorks 與 STEP AP214 是 `SOLIDWORKS` 與 `STEP-2.14a`，`log_format_code` 回同樣的值；製造商網址的 `info` 與要求的型號不同時 raise `PartMismatch`，webassistant 主機沒有收到任何請求；`file_evidence` 是主檔 stem 去掉結尾一組括號字尾（`CXSL6-10(0_0_0).sldasm` → `CXSL6-10`，`KQ2L01-34AP.sldprt` → `KQ2L01-34AP`）；`generate` 的證據是每個 PART 的 `NB` 以同一個規則去掉結尾一組括號字尾的值（download.xml 沒有 `NB` 時為空）：`NB` 是 `CXSL6-10(0_0_0)` 而要求 `CXSL6-10` 時下載被接受，`NB` 是另一個型號加字尾（例如 `CXSL6-20(0_0_0)`）時是 `PartMismatch`、不留下模型；根檔提示取自 `ROOT="1"`；`assess` 不是支援的 `CadInfo` 直接呼叫 `generate` 時回同樣的 `ManualVerdict`，不發請求；製造商網址沒有 `info` 參數、以及 `info=` 為空字串時，都不做這一步的比對，請求照常送出，型號由 `NB` 與主檔 stem 確認（主檔 stem 不符時仍是 `PartMismatch`） |
| T-159 | resolve_redirect_target（api/parsing.py） | interface | 以 `Location` 的指定參數（例如 `xml`、`xmlfile`）決定目標：參數是設定主機上的絕對網址時照原樣回傳；`/` 開頭時補成設定主機的絕對網址；其他相對路徑（不以 `/` 開頭）、scheme 不同（`http` 對 `https`）、host 或埠不同、`//` 開頭的網路路徑、參數缺少、參數為空字串、`Location` 為 `None` 時都 raise `UpstreamError` |
| T-121 | R2.6 | behavior | 續期進行中（MISUMI 已接受 refresh、尚未寫回）時取消發起續期的呼叫：新的 session 仍被寫入資料目錄，同行程之後的呼叫與另一個共用資料目錄的行程都仍是登入狀態，使用新的 token |
| T-122 | R12.1 | behavior | 在受控時鐘下，CAD 下載流程對 CAD 服務主機的連續請求之間至少相隔最小間隔 |
| T-123 | R12.3 | behavior | 收到不是 HTML 的 403（例如 JSON 錯誤）時回一般的上游錯誤，不是封鎖；之後對同一主機的請求照常送出 |
| T-124 | R2.3 | behavior | 續期時 `auth_refresh` 連線失敗或逾時：呼叫回可稍後再試的上游錯誤，資料目錄中的 session 不變，網路恢復後的呼叫不需要重新登入 |
| T-125 | R2.6 | behavior | 續期時 MISUMI 已接受 refresh、但接著的 `auth_check` 連線失敗：資料目錄保存輪替後的 token 與 refresh hash（使用者代碼不變），這次呼叫回錯誤；之後的呼叫以新的 token 成功，不需要重新登入 |
| T-126 | R2.7 | behavior | 啟動時 MISUMI 對 restore 的確認沒有回應：需要登入的工具最多等到 `restore_timeout_seconds`（真實時間；測試用很小的值）後照常繼續，保存的 session 仍在 |
| T-127 | AuthServer.stop | interface | 啟動後 `stop` 釋放埠（同一個埠可以再綁定）；從未啟動時呼叫 `stop` 不出錯 |
| T-128 | AuthSession.close | interface | 續期進行中（MISUMI 已接受 refresh 的回應被暫停）時呼叫 `close`：`close` 尚未返回；放行後 `close` 返回，且資料目錄保存輪替後的 token 與 refresh hash（R2.6） |
| T-129 | get_login_status | interface | 登入網頁要用的埠被其他程式占用時，`get_login_status` 仍回傳完整的狀態欄位，`login_url` 是 `null`，並附說明埠被占用的 `message` |
| T-130 | HostTable.from_settings | interface | `host_overrides` 含未知的角色名稱，或值不是 `http://`／`https://` 開頭時 raise `ConfigError`；已知角色的覆寫取代預設網址，其餘角色維持正式網址 |
| T-131 | R7.8 | behavior | 給了型號、系列存在但沒有這個型號時，回 `code` 為 `part_number_not_found` 的錯誤；系列不存在時回 `series_not_found` |
| T-132 | R7.1 | behavior | 系列有清單選擇的加工選項時，回應的 `option_specs` 列出該選項與可選值；以 `specs` 指定其中一個值（代碼或顯示文字）會被套用並標為 `selected`；不在可選值中的值回 `invalid_value` 並列出可選值 |
| T-133 | R7.5 | behavior | 數值輸入在範圍內、但 MISUMI 的縮小回應沒有 echo 這個值（被靜默忽略）時，回 `not_applied` 錯誤並附回應中目前的範圍 |
| T-134 | R7.1 | behavior | 只給 `series_code` 與 `specs`（含加工選項代碼，不給 `part_number`）時：其他輸入決定出完整型號後，加工選項被套用，結果（型號、加工選項的套用與錯誤）與以該型號為 `part_number`、`specs` 只給這些加工選項呼叫時相同；加工選項的代碼不存在時回 `unknown_spec`；其他輸入還不完整時回應列出 `deferred_specs` |
| T-135 | R4.3 | behavior | 系列清單的回應附 `spec_filters`（代碼、名稱、可選值）；以其中的代碼篩選時結果被套用且該值標為 selected；不在 `spec_filters` 中的欄位代碼或值回 `unknown_spec`／`invalid_value`，不回傳未篩選的結果；回應沒有 facet（不支援篩選的上層分類）而給了篩選時，回 `unknown_spec` 且 `spec_codes` 為空；篩選結果 0 筆、不帶篩選的回應也沒有 facet 時同樣如此 |
| T-136 | R7.5 | behavior | 每個數值都在基礎範圍內、但組合為 0 筆，且其中一個數值在其他輸入下的範圍（非空）外時，回 `out_of_range` 並附該輸入在其他輸入下的範圍；拿掉該數值後的回應沒有範圍（範圍清單為空）或都在範圍內時回 `no_match` |
| T-137 | R7.5 | behavior | `specs` 的數值以 JSON 數字或帶多餘小數零的字串給（`100`、`100.0`、`"100.0"`）時，結果與給 `"100"` 相同 |
| T-138 | R7.1 | behavior | 型號沒有清單型的加工選項時，回應不含 `option_specs`；`numericSpec` 範圍為空而有可選值的加工選項列在 `option_specs`，有範圍的列在 `numeric_specs` |
| T-139 | R7.1 | behavior | 清單型加工選項的值沒有被 MISUMI 套用（回應中該值未被選、型號不含該選項）時，回 `not_applied` 並附該選項目前的可選值，不回傳未套用的型號；值被套用時型號含該選項（例如 SFJ6-100 加 LKC 得 `SFJ6-100-LKC`） |
| T-140 | R7.3 | behavior | 剩 10 筆以內且其中有範本列（型號含 `[min-max/step]`）時，`candidates` 只列具體型號，不含範本列 |
| T-141 | get_price | interface | 不給 `brand_code` 時：型號查得到所屬系列，就用該系列的品牌代碼查價，價格請求的那一筆帶這個 `brandCode`，回應的 `brand_code` 也是它，價格照常回傳；查不到所屬系列時回 `code: "price_part_not_found"` 的錯誤並建議 `resolve_part_number`，MISUMI 沒有收到價格請求；所屬系列有兩個以上不同的品牌代碼時回 `code: "ambiguous_brand"` 並列出 `brand_codes`，MISUMI 沒有收到價格請求 |
| T-142 | MisumiApi.check_price | interface | 送出的價格請求是 `price` 主機的 `POST /price-delivery-calculation/v1/sales-price-delivery/check`，帶 `X-Client-Program: TW_EC`、`X-Language-Code: CHI`；帶 session 時 `Authorization` 是 `Bearer <token>`，不帶時沒有 `Authorization` header；body 的 `detailList` 依輸入順序每筆有 `inputProductCode`、`qty`，`brand_code` 為 `None` 的那一筆沒有 `brandCode`；回應的各筆依 `lineNumber` 對回輸入順序，各欄依 design 的對應表解析，某筆的 `errorMessageList` 只出現在該筆的 `messages`（含代碼與訊息），`currency` 取自 `ccyCode` |
| T-144 | MisumiApi.check_price | interface | 頂層 `errorMessageList` 有不是「無此型號」（`2737`／`CE7067`）的項目、而 `detailList` 可解析時，那些項目附加到每一筆的 `messages`（含代碼與訊息），各筆的價格照常解析，不 raise |
| T-145 | get_price | interface | 輸入檢查：`quantities` 為空清單、含 `0`、含負數、含布林值（不會被當成 `1`），或 `part_number` 為空字串（或只有空白）時，回含 `error` 的 dict，MISUMI 沒有收到價格請求也沒有收到 `type/search` 請求 |
| T-146 | MisumiApi.cad_preview / cad_download_info | interface | `cad_preview` 送出不帶 `sessionId` 的 `GET /api/v1/cad/preview`（`seriesCode`、`partNumber`、`cadId`），`cad_download_info` 送出帶 `sessionId` 的 `GET /api/v1/cad/download`；回應依 design 的對應表解析成 `CadInfo`（`site_type`、`has_dynamic_3d`、`prj`、`firm`、`vendor_url`、`format_versions`、`fixed_3d_files`），未知的 `cadSiteType` 為 `None`，沒有動態清單時 `has_dynamic_3d` 為假且不 raise；sessionId 錯誤的 `errorList` raise `AuthRejected` |
| T-147 | download_cad | interface | 成功時回 `status: "downloaded"`，`main_file`、`files`、`zip_path` 都是存在的絕對路徑，`main_file` 在 `files` 中、`files` 不含 zip；manual 時回 `status: "manual"` 與 `reason`、`message`、`misumi_url`、`vendor_url`；`PartMismatch`、`ArchiveError`、`TargetInUse`、`AmbiguousSeries`、`PartIncomplete`、`PartNotFound` 各回 design 錯誤對應表中的欄位 |
| T-143 | MisumiApi.check_price | interface | 回應的頂層或任一筆 `errorMessageList` 出現代碼 `2737` 或 `CE7067` 時 raise `ApiError`，`code` 為 `price_part_not_found`（兩個代碼與兩個位置都要成立）；HTTP 500 時 raise `UpstreamError` |
| T-175 | MisumiApi.cad_preview / cad_download_info（製造商） | interface | 登入後的 WEB2CAD 形狀（`parameterMap` 有 `firmId` 與 `web2cadUrl`，沒有 `firm` 與 `prj`，頂層沒有 `web2cadUrl`）解析成 `firm` 為 `firmId` 的值、`vendor_url` 為 `web2cadUrl` 的原值；匿名 preview 的形狀（`firm` 與網址形狀的 `prj`）解析成 `firm` 與 `vendor_url` 為 `prj`；`firm` 與 `firmId` 都有時取 `firm`；`web2cadUrl` 只出現在 `parameterMap` 以外（回應頂層）時不採用 |
| T-176 | MisumiApi.cad_download_info（格式） | interface | `fileTypeList[].formatList[]` 解析成「組的 `label` → 依原順序的 `(label, format)` 選項」：`versionList` 中每個帶 `format` 的項目一個選項；`versionList` 為空而組本身帶 `format` 時是一個以組的 `label` 為名的選項；沒有 `label` 或沒有任何選項的組不列入；`otherFileTypeList` 不讀；`cad_preview` 為空 |
| T-177 | R9.1 | behavior | `cad/download` 是登入後的實際形狀（SMC：`parameterMap` 的 `firmId` 與 `web2cadUrl`，沒有 `firm` 與 `prj`）時，`CXSL6-10` 的 `download_cad` 下載 SolidWorks 成功，`provider` 是 `smc`，不是 `unsupported_vendor` 的 manual 結果 |
| T-178 | CadenasProvider | interface | `name` 是 `cadenas`、`required_terms` 是 `{misumi_cad, cadenas}`、`logs_download` 為假；沒有格式資訊時，送出的 `format` 與 `log_format_code` 對 SolidWorks 與 STEP AP214 是 `SOLIDWORKS-NATIVE` 與 `STEP-AP214`；`format_versions` 的 `SolidWorks®` 組有 `label` 含 `Native` 的選項 `SOLIDWORKS` 時送出 `SOLIDWORKS`；沒有這一組、組內沒有 Native 選項、或 Native 選項的 `format` 不是 SolidWorks 的代碼時送出 `SOLIDWORKS-NATIVE`；STEP AP214 一律送 `STEP-AP214`；`assess` 對有動態 3D 與 prj 的資訊為支援、沒有 prj 為 `no_rule_file`；JS 引擎無法載入時回 `js_engine_unavailable` 的 `ManualVerdict`，CADENAS 主機沒有收到任何請求；prj 去掉開頭 `/` 後少於三段時，`assess` 為 `no_rule_file`，`generate` 也回 `no_rule_file`（以這樣的 `CadInfo` 直接呼叫時），CADENAS 主機沒有收到請求 |
| T-179 | CadenasProvider.generate（404 重試） | interface | CADENAS 的 download.xml 與 zip 經共用的 404 重試：download.xml 第一次回 404、第二次 200 時，以受控時鐘等 1 秒後重抓並下載成功；zip 前兩次 404、第三次 200 時下載成功；download.xml 或 zip 連續 3 次 404 時 raise 帶狀態 404 的 `UpstreamError`，恰好送出 3 次請求；`job.deadline` 近到下一次等待會超過它時，不等待、不再送出，raise 404 的 `UpstreamError`，不是 `DeadlineExceeded`；HTML 的 403 是 `Blocked`、500 是 `UpstreamError`，兩者都只送出一次；每次重試記一則 WARNING，含路徑、不含 query |
| T-183 | R3.7, R1.9 | behavior | 已登入時開啟登入網頁：頁面顯示已登入與到期時間、沒有密碼欄位，並有一個 `id="relogin"` 的補同意條款控制；依這個控制開啟後才出現帳密表單與條款勾選；以錯誤密碼或不帶密碼送出（勾了條款）都不記錄任何同意；以正確帳密並勾選送出後才記錄 |
| T-184 | R1.9, R1.3 | behavior | 登入網頁的狀態：未登入時顯示帳密表單；正確帳密送出後 `login-result` 的 `data-outcome` 是 `ok`，頁面顯示已登入與到期時間、沒有密碼欄位；帳密錯誤時是 `invalid_credentials`，再次顯示表單（帳號保留剛才的值、密碼欄空白）；MISUMI 回其他錯誤或連線失敗時是 `failed` 並含原因，與帳密錯誤的訊息不同；原本已登入時送出失敗，保存的登入不變，失敗頁的狀態列仍顯示已登入與原本的到期時間（原本未登入時顯示尚未登入）；缺少帳號或密碼時是 `rejected_input`，任一欄位超過 128 字元時也是 `rejected_input` 並說明太長，兩者 MISUMI 都沒有收到登入請求；讀不到登入狀態（狀態檔被占住）時，頁面說明目前無法讀取登入狀態並顯示帳密表單 |
| T-185 | R1.9 | behavior | 每個有帳密表單的頁面都有 `id="password-notice"` 的說明，說明密碼只轉送給 MISUMI 一次、不保存不記錄、本機只保存 MISUMI 的登入 token；`MISUMI_MCP_AUTH_BASE_URL` 是主機不是 `127.0.0.1` 的 `http://` 網址時頁面另有 `id="plain-http-warning"`；是 `https://`、是 `http://127.0.0.1:<port>`，或沒有設定時都沒有 |
| T-186 | R1.10 | behavior | 登入成功（沒有勾選條款，或勾選的條款記錄成功）的結果頁顯示「可以關閉此頁」並帶 `data-auto-close-ms`（2000 到 3000 之間）；以瀏覽器 fetch 會送出的 header（`Origin` 是本頁的 origin、`Sec-Fetch-Mode: cors`）送出同樣的 urlencoded 本文到同一個 `login` 路由時，回應的狀態、`data-state` 與結果標記和一般表單送出相同，MISUMI 恰好收到一次登入請求；頁面載入的腳本是同一個一次性識別路徑下的 `page.js`，它以 JavaScript 的 content type 回應並帶與頁面相同的安全 header，帶錯一次性識別時是 404；開啟沒有結尾 `/` 的 `/<nonce>`（可帶 query）時回 302，`Location` 是相對的 `<nonce>/` 並保留 query，依它前往後得到登入網頁；`POST /<nonce>` 是固定的 404，錯誤識別不加結尾 `/` 時也是固定的 404，未設定 base URL 而 `Host` 不符時是 403；帶錯或不帶一次性識別的 404 本文說明網址已失效、請 AI agent 重新呼叫 `login` 取得新網址，本文不含正確的或送出的識別值，兩個不同的錯誤識別得到相同的本文；缺少帳號或密碼的送出（一般表單與 fetch 的 header 都是）回 400，content type 是 `text/html`，且是完整的結果頁：`<body data-state="login-failed">`、`login-result` 的 `data-outcome` 是 `rejected_input`，並再次有帳密表單；所有頁面都沒有 inline 的 `<script>` 內容、inline 事件處理器或外部網址的資源 |
| T-187 | R3.2, R1.10 | behavior | 以正確帳密並勾選條款送出、而條款紀錄寫入失敗（條款狀態檔的鎖被另一個行程占住到逾時）時：`login-result` 是 `ok`、已登入，狀態列顯示「已登入」而沒有到期時間，`terms-result` 說明沒有記錄成功並指向補同意條款；結果頁**沒有** `data-auto-close-ms`，且有 `id="relogin"` 的控制；條款紀錄沒有任何同意 |
| T-188 | Web2CadProvider.generate（404 重試） | interface | SMC 的 download.xml（第一次與輪詢中的重抓）與 zip 經共用的 404 重試：download.xml 第一次 404、之後列出 zip 時，以受控時鐘等 1 秒後下載成功；zip 前兩次 404、第三次 200 時下載成功；連續 3 次 404 時 raise 帶狀態 404 的 `UpstreamError`，恰好送出 3 次；`job.deadline` 近到下一次等待會超過它時，404 之後不等待、不再送出，raise 404 的 `UpstreamError`；200 而尚未列出 zip 仍是輪詢（不算 404 重試的次數） |
| T-189 | retry_not_found | interface | `retry_not_found` 只重試 `status == 404` 的 `UpstreamError`，最多 3 次、每次之前以受控時鐘等 1 秒；`deadline` 使下一次等待會超過它時不等待、立即 raise 這次的 404，`fetch` 不再被呼叫；`deadline=None` 時只受次數限制；其他例外原樣傳出且只呼叫一次；每次重試一則 WARNING，含主機與路徑、不含 query |
| T-190 | R1.4 | behavior | 保存的登入已經到期（或在 5 分鐘內到期）時呼叫 `get_login_status`：MISUMI 接受續期時回已登入與延後的到期時間；MISUMI 拒絕續期時回尚未登入並附 `login_url`，之後需要登入的工具回請重新呼叫 `login` 的錯誤 |
| T-191 | R1.4, R2.3 | behavior | 保存的登入已經到期、續期因連線失敗或逾時沒有完成：`get_login_status` 回 `logged_in` 為假、`reason` 為 `expired_unconfirmed`，附 `login_url` 與說明，資料目錄中的 session 不變；網路恢復後再呼叫 `get_login_status`，回已登入與續期後的到期時間，不需要重新登入 |
| T-192 | R1.9 | behavior | 保存的登入已經到期時開啟登入網頁：續期被接受時顯示已登入與續期後的到期時間、沒有密碼欄位；續期被拒絕時顯示尚未登入與帳密表單；續期連線失敗時 `data-state` 是 `expired-unconfirmed`，說明登入已過期、暫時無法確認，並顯示帳密表單 |
| T-193 | R2.1, R1.4 | behavior | 保存的登入即將到期或已經到期，MISUMI 以實際觀察到的續期回應形狀（facts §5.6.1 的 snake_case 鍵）接受續期：登入沒有被清除，`get_login_status` 回已登入與延後的到期時間，之後需要登入的工具以續期後的 token 送出請求；續期後的登入再次到期時，第二次續期送出的是上一次續期輪替後的 refresh hash（MISUMI 已不再接受舊的 hash），第二次續期同樣成功 |
| T-194 | AuthSession.status | interface | 距離到期 300 秒以上時回 `LOGGED_IN`，MISUMI 沒有收到任何請求；已到期時與一個需要登入的呼叫同時發生，MISUMI 只收到一次續期請求；續期遇到網路錯誤時不 raise：已過期回 `EXPIRED_UNCONFIRMED`、保存的到期時間還沒到回 `LOGGED_IN` 與原本的到期時間，`auth_refresh` 成功而接著的 `auth_check` 連線失敗時回 `LOGGED_IN` 與續期後的到期時間，並記 WARNING `Session renewed but not confirmed; the rotated session was saved unconfirmed`（log 中沒有輪替後的 token 或 hash 的值）；續期回應是無法辨識的 200（沒有 session 欄）時不 raise，`session.json` 保留，已過期回 `EXPIRED_UNCONFIRMED`；續期被拒絕時回 `LOGGED_OUT`；狀態檔被占住時 raise `StateBusy`；`logged_in` 只在 `LOGGED_IN` 時為真 |
| T-195 | MisumiApi.auth_refresh | interface | 200 本文是 snake_case 形狀時回傳以 `access_token_key` 為 session、`refresh_token_hash` 為 refresh hash、`expires_in` 為效期來源的 `LoginGrant`；camelCase 形狀（`accessTokenKey`、`refreshTokenHash`、`expiresIn`）同樣被接受；兩種 session 欄都沒有時 raise `UpstreamError` 並記一則 WARNING，內容含回應頂層的鍵名稱、不含任何值；session 欄存在但值是空字串或不是字串時視同沒有，同樣 raise `UpstreamError` 並記同樣的 WARNING；有 session 欄而兩種 refresh hash 欄都沒有時同樣 raise `UpstreamError` 並記同樣只含頂層鍵名稱的 WARNING；session 與 refresh hash 都有而兩種效期欄都沒有、或效期不能用（例如布林值、非數字字串、`0` 或負數）時，回傳效期 3600 秒的 `LoginGrant` 並記一則只含頂層鍵名稱的 WARNING；效期超過 86400 秒（例如 `90000`）或不到 600 秒（例如 `599`、`1`）時同樣取 3600 秒並記同樣的 WARNING；效期 `600` 與 `86400` 照原值接受、不記 WARNING；效期是只含數字的字串（例如 `"3600"`）時以秒解讀；效期是 Unix 時間戳（秒，整數或只含數字的字串）而回應沒有 `Date` 標頭時以傳入的 `now` 換算：`now` 加 3600 秒的時間戳回傳效期 3600 秒、不記 WARNING，已經過去的時間戳、離 `now` 不到 600 秒的時間戳（例如加 300 秒）與超過 `now` 加 86400 秒的時間戳都取 3600 秒並記同樣只含頂層鍵名稱的 WARNING；回應帶 `Date` 標頭時以它換算而不是 `now`：傳入的 `now` 與 `Date` 差了例如 1800 秒（本機時鐘偏差）、時間戳是 `Date` 加 3600 秒時，回傳效期 3600 秒、不記 WARNING；`Date` 標頭無法解析時退回以 `now` 換算；成功回傳的 `LoginGrant.expires_in` 一定是整數；400 `invalid_token` 仍 raise `AuthRejected` |
| T-196 | R8.6, R2.3 | behavior | 有保存的登入但已經到期時呼叫 `get_price`：MISUMI 拒絕續期時回請重新呼叫 `login` 的錯誤；續期連線失敗時回可稍後再試的上游錯誤；兩種情況價格主機都沒有收到不帶 session 的（匿名）價格請求 |
| T-197 | get_login_status / login | interface | 保存的登入已經到期、續期因連線失敗沒有完成時：`login` 回應的 `logged_in` 為假；登入網頁要用的埠被其他程式占用時，`get_login_status` 回 `reason` 為 `expired_unconfirmed`、`login_url` 是 `null`，只有一個 `message`，其中先是登入已過期的說明、再是登入網頁無法啟動的說明 |
| T-198 | MisumiApi.auth_check | interface | HTTP 400 而本文沒有 `errorList`（或不是 JSON）時 raise `AuthRejected`；HTTP 400 帶 `errorList` 時也是 `AuthRejected`；HTTP 401 也是 `AuthRejected`；HTTP 500 與連線失敗是 `UpstreamError` |
| T-199 | R2.3 | behavior | MISUMI 接受續期、但以續期後的 token 確認登入時回 400：保存的登入被清除，資料目錄中沒有續期後的 token，`get_login_status` 回尚未登入，需要登入的工具回請重新呼叫 `login` 的錯誤 |
| T-82 | R7.1 | e2e | （live）以真實系列依規格值逐步呼叫 `resolve_part_number` 直到得到完整型號 |
| T-83 | R9.2, R10.1 | e2e | （live）已登入且已同意條款：`LHFRW3`（RapidDesign）下載 SolidWorks 與 STEP，主檔存在且型號正確 |
| T-84 | R9.2, R10.1 | e2e | （live）`MGCLB12-10`（組合件）與 `C-VUF5-15`（單一零件）經 CADENAS 下載 SolidWorks 與 STEP，主檔存在且型號正確 |
| T-85 | R9.2, R10.1 | e2e | （live）`CXSL6-10`（組合件）與 `KQ2L01-34AP` 經 SMC 下載 SolidWorks，`CDM2B32-100TZ` 下載 STEP，主檔存在且型號正確 |
| T-86 | R8.2, R8.3 | e2e | （live）同一型號登入與匿名各查一次價，分別標示 `customer` 與 `list`，登入回應含折扣前單價 |

### Test Approach

- **框架與位置**：pytest + pytest-asyncio，測試在 `tests/test_<module>.py`。每個案例以 `@pytest.mark.case("T-xx")` 標記。live 案例另標 `@pytest.mark.live`，需要以 `MISUMI_MCP_DATA_DIR` 指向一個已登入、已同意條款的資料目錄。
- **Fixture**：
  - 錄下的 MISUMI 與 CAD 服務回應（JSON、HTML、XML、小型 zip）放在 `tests/fixtures/`，使用者代碼、客戶代碼、token、公司與人名一律去識別化。
  - **衍生的 fixture**：沒有任何真實系列符合某個案例的前提時（例如 T-30 的超過 30 個值、T-110 的重複子值文字、T-133 的靜默忽略），可以從一個錄下的 fixture 修改出衍生版，檔名以 `_synthetic.json` 結尾，並在使用它的測試 docstring 寫明改了什麼。其餘 fixture 都是錄下的原始回應（可刪減）。
  - 型錄 fixture（Phase 3）以匿名 HTTP 對正式的型錄 API 實際呼叫錄下：不登入、不帶 `sessionId`，請求之間至少相隔 1 秒，只錄案例需要的回應。可以刪減與案例無關的陣列項目以縮小檔案，但保留回應的結構與用到的欄位原值。facts §3.3.2 的 SFJ6-100 匿名觀察（FC10、FC10-A500、FC10-A20 與只帶型號的回應）指出要錄哪些請求與預期的值，fixture 本身由實際呼叫錄下，不由 facts 的節錄拼湊。
  - **價格 fixture（Phase 4）**：
    - **匿名定價的回應以匿名 HTTP 對正式的價格 API 實際呼叫錄下**：不登入、不帶 `Authorization`，請求之間至少相隔 1.5 秒，整個 Phase 4 最多 4 個價格請求；收到 403、429 或 HTML 回應時立即停止，不重試，回報給主 agent。型號用 `SFJ6-100`（與現有的 `type_search_sfj6_100.json` 同一個型號，品牌代碼 `MSM1`）。建議的請求：
      1. `SFJ6-100`、`brandCode: MSM1`，數量 `1`、`10`、`1000` 三筆在同一個請求 → `price_check_sfj6_100_list.json`（多筆結果；`orderableQty` 約 500，所以 1000 那一筆預期帶 `errorMessageList`，可作為 T-36 的單筆訊息樣本）。
      2. 同一個型號、數量 `1`、**不帶** `brandCode` → `brandCode` 必要性的探測（見下）；回應存成 `price_check_sfj6_100_no_brand.json`。
      3. 不存在的型號（例如 `SFJ6-99999X`）、`brandCode: MSM1`、數量 `1` → `price_check_not_found.json`（實際錄到那一筆的 `CE7067`）。
      4. 保留一個請求給前三個之一結果不如預期時重錄。
      `brand_code` 未給、查不到所屬系列的情境需要一個「不存在的型號」的 `type/search` 回應：以匿名型錄請求錄下 `type_search_not_found.json`（型錄的錄製規則，1 個請求）。兩個以上品牌代碼的 `type/search` 回應沒有現成樣本，可用 `type_search_sfj6_100.json` 衍生 `type_search_two_brands_synthetic.json`。
    - **`brandCode` 必要性的探測**（任務 4.3 的錄製步驟負責）：比較上面第 1、2 個請求的數量 1 那一筆。第 2 個請求回同樣的價格 → 不必要；回錯誤或沒有價格 → 必要。結果（日期、送出的 body、觀察到的回應要點）寫進 `docs/misumi-site-facts.md` §4 新增的一條「`brandCode` 是否必要」，並更新 §10 第 24 項。`get_price` 不論結果都在未給 `brand_code` 時先查（見 `get_price` 的請求順序），所以測試不依賴探測結果。
    - **客戶價的回應需要登入，任何 subagent 都不錄製**：不登入、不使用真實的 session、不打需要登入的請求。客戶價 fixture 是 `*_synthetic.json`，由錄下的匿名定價回應衍生，形狀依 facts §5.6.3：加上頂層的 `customer: {"customerCode": "<customerCode>", "customerName": "<customerName>"}`；每筆加上 `discount: {"discountRate": "95.00", "discountAmount": "<差額>"}`；`salesUnitPrice` 等改為打折後的值，`salesUnitPriceBeforeDiscount` 保留原定價。數值是虛構的，不使用任何真實的客戶代碼、客戶名稱或客戶價。例如 `price_check_sfj6_100_customer_synthetic.json`。測試 docstring 寫明改了什麼；Phase 11 以真實登入重新錄製並取代（任務 11.3）。
    - 價格 API 的 401 與 500 回應以測試內的固定本文表示（不需要 fixture 檔）。
  - **續期回應的時間（T-193、T-195 等經 MISUMI 登入替身的續期）**：`FakeUpstream` 是真的 aiohttp 伺服器，aiohttp 會替沒有 `Date` 標頭的每個回應補上以真實時間產生的 `Date`，所以經替身的回應一定帶 `Date`，不能用來表示「沒有 `Date`」。替身因此在每個被接受的續期回應明確設定 `Date`，取自它所掛載的 `FakeUpstream` 的時鐘（明確設定的標頭 aiohttp 會保留），測試直接以 `route_fn` 回續期本文的地方也經同一個替身的輔助函式產生；`auth_refresh_ok.json` 的 `expires_in` 是替身依同一個時鐘換成的時間戳。「沒有 `Date`」的案例不經 HTTP：以 `MisumiApi(http, hosts)` 的 `http` 參數傳入只實作 `request` 的替身，回傳測試自己建構、`headers` 中沒有 `Date` 的 `HttpResponse`。「`Date` 無法解析」的案例仍經 MISUMI 登入替身，以明確設定的無效 `Date` 表示。
  - **CAD 資訊 fixture（Phase 5）**：
    - **`cad_preview` 以匿名 HTTP 錄下**：不登入、不帶 `sessionId`，請求之間至少相隔 1.5 秒，整個 Phase 5 最多 6 個請求（含下面為取得 `cadId` 的型錄請求）；收到 403、429 或 HTML 回應時立即停止，不重試，回報給主 agent。建議的請求：
      1. `LHFRW4`（系列 `110300027150`、`cadId` `D1`，取自 `part_number_search_lhfrw4_complete.json`）→ `cad_preview_lhfrw4_d1.json`（預期 `cadSiteType` 7）。
      2. `SFJ6-100`（系列 `110302634310`、`cadId` `D2`，取自 `part_number_search_sfj6_100.json`）→ `cad_preview_sfj6_100_d2.json`（預期 7）。
      3. CADENAS 的樣本 `MGCLB12-10`（系列 `110300364370`，facts §5.6.6）：先以 1 個匿名 `partNumber/search`（`seriesCode` + `partNumber`）取得 `cadIdList` 並錄成 `part_number_search_mgclb12_10.json`，再以第一個 `cadId` 錄 `cad_preview_mgclb12_10.json`（預期 1，`parameterMap` 帶 `prj`）。
      4. 保留其餘請求給結果不如預期時重錄。
    - **`cad_download_info` 與 `add_cad_log` 需要登入，任何 subagent 都不錄製**：不登入、不使用真實 session。它們的 fixture 是 `*_synthetic.json`，形狀依 facts §5.6.4（`fixed2DCadList`、`fixed3DCadList`、`cadSiteType`、`dynamic3DCadList[].parameterMap`、`fileTypeList`、`otherFileTypeList`），由對應的匿名 `cad_preview` 錄製值衍生（同樣的 `cadSiteType` 與 `parameterMap`），其餘值虛構；不含任何真實的使用者代碼、`vonaid`、token。需要的變化：一般（例如 `cad_download_lhfrw4_d1_synthetic.json`）、只有固定 3D 檔（`fixed3DCadList` 非空、動態清單為空）、沒有 CAD（`cadSiteType` `"0"`、動態清單為空）、WEB2CAD 的 `web2cadUrl` 帶 `vonaid=<虛構>` 與 `LogID=<虛構>`（T-49）。測試 docstring 寫明改了什麼；Phase 11 以真實登入重新錄製並取代（任務 11.3）。
    - session 被拒的 `cad/download` 回應直接用 facts §5.1 的 `API000100` 本文（HTTP 400），不另外送請求。
    - 其他服務類型（1、2、4、5、未知值）的 `ProviderRegistry` 案例以直接建構的 `CadInfo` 表示，不需要 fixture。
  - **壓縮檔 fixture 由測試輔助程式產生**：`tests/fakes/archives.py` 在測試時以 `zipfile` 於 `tmp_path` 建出 zip，不提交 `.zip` 檔、不需要真實的 CAD 檔（內容是幾個位元組的假資料，只有檔名與副檔名有意義）。它要能產生：
    - 不安全的項目名稱（以 `ZipInfo` 直接指定）：`../x.sldprt`、`/abs.sldprt`、`C:/x.sldprt`、`a\b.sldprt`、`a:b.sldprt`、`CON.sldprt`、`x.sldprt.`、`x.sldprt `、只差大小寫的 `A.sldprt` 與 `a.sldprt`，以及符號連結項目（`external_attr` 標為 symlink）。
    - 大小上限：實際內容恰好等於與多一個位元組超過縮小後的 `max_total_bytes` 的 zip（實際位元組上限由這一對決定）；標頭宣告的大小被改小（改寫 local header 與 central directory 的 size 欄位）的 zip，`zipfile` 解壓時視為損毀；項目數（檔案與目錄）超過 `max_files` 的 zip。
    - 主檔選擇：根檔提示對得上與對不上、唯一 `.sldasm` 加多個 `.sldprt`、只有一個 `.sldprt`、大寫副檔名、一個 `.stp`、一個 `.step`、兩個 `.sldasm`、沒有任何主檔副檔名。
  - **RapidDesign fixture（Phase 6）**：RapidDesign 的 `cadDownload`／`cadSupplyInquiry` 需要真實的 `userId`，所以 **Phase 6 不做任何 live 呼叫**，任何 subagent 都不登入。fixture 全部是 `rapiddesign_*_synthetic.json`，形狀依 facts §5.6.5，`userId`、`receptionCode`（`GC_TIW_<虛構代碼>_<數字>`）與路徑都是虛構的：
    - 快取命中：`status "1"`、`receptionCode`、`outPutPath` 為 zip 網址。
    - 快取未命中：`status "1"`、`receptionCode`、`outPutPath ""`；輪詢回應的處理中（`processing_status` 不是 `"0"`／`"1"`）、完成（`"1"` 加 `outPutPath`）、失敗（`"0"`）。
    - 缺 `userId` 的 `{"status": "5"}`（facts §5.4 記錄的回應本文）。
    - `outPutPath` 必須指向測試 server，所以 fixture 中以佔位字串 `__ZIP_URL__` 表示，由測試替換成假服務的網址（路徑仿照 `/prod/CadSupplyGC/MSM1/<n>/<虛構>/SW/LHFRW4_SOLIDWORKS.zip`，T-97 檢查完整網址與路徑部分都沒有進 log；`receptionCode` 含虛構的使用者代碼）。
    - zip 本身由 `tests/fakes/archives.py` 的 `write_zip` 在測試時產生（例如項目 `LHFRW4.SLDPRT`、`LHFRW4.stp`），不提交 `.zip` 檔。RapidDesign 的假服務路由放在 `tests/fakes/rapiddesign.py`（任務 6.4）。
  - **CADENAS fixture（Phase 7）**：
    - **可以匿名 live 錄製的只有 CADENAS 主機的規則靜態檔與 `test.vbs`**（任務 7.5 的錄製步驟負責，7.6 共用）：`https://misumi-configurator-jp.partcommunity.com` 上的 GET，不登入、不帶 cookie、不帶任何 MISUMI session 或 `userId`；整個 Phase 7 最多 15 個請求，請求之間至少相隔 1.5 秒；收到 403、429 或 HTML 挑戰頁時立即停止，不重試，回報給主 agent。建議的請求（共 11 個，其餘留給重錄）：
      1. `find_type_service.js?2`（1 個）。
      2. lookup `m.js`、`c.js`（2 個）。
      3. 三個樣本的規則檔（最多 3 個；路徑依 lookup 的 prj 與規則檔名，見 `CadenasProvider` 的路徑），以及 facts §5.6.6 記錄的一個沒有規則檔的 prj（`metric/33_pipe_fittings/mnpl.prj`）的規則檔路徑，確認 404 的形狀（1 個）。
      4. 三個樣本的 `test.vbs`，vars 用錄製者在第 5 點算出的值（3 個）→ `cadenas_validate_mgclb12_10.json`、`cadenas_validate_c_vuf5_15.json`、`cadenas_validate_c_uh4_5.json`（回應本文原樣）。三者都必須是 `prjOK` 1 且 `LINA` 等於型號，否則表示算法錯了，不能當成 fixture。
      5. `MGCLB12-10` 只帶 `vars[TB]=12` 的 `test.vbs`（1 個）→ `cadenas_validate_mgclb12_10_partial.json`，作為 `LINA` 不符的樣本（facts：vars 不完整時 CADENAS 以預設列產生另一個型號）。回應的 `LINA` 意外等於 `MGCLB12-10` 時，改由第 4 點的回應衍生 `cadenas_validate_lina_mismatch_synthetic.json`（`LINA` 改為 `MGCLF12-10`）。
      - `test.vbs` 以 aiohttp 送出（與 `HttpClient` 相同的參數編碼），這次錄製同時確認 CADENAS 接受編碼後的 `vars%5B…%5D`；結果寫回 facts §5.6.6。
    - **不做 live 呼叫的部分**：`cgi2pview`（產生）、download.xml 與 CAD zip 都不錄製，任何 subagent 都不對它們送請求。它們依 facts §5.6.6 的形狀以 synthetic 表示：
      - download.xml：`cadenas_download_mgclb12_10_solidworks_synthetic.xml`（一個 `PART`，`NB` 是 `MGCLB12-10`，`FILENAME ROOT="1"` 是 `MGCLB12-10.sldasm`，另有 `MGCLB12-10_b.sldprt`、`MGCLB12-10_s.sldprt`）、`cadenas_download_mgclb12_10_step_synthetic.xml`（`MGCLB12-10.stp`）、`cadenas_download_mgclf12_10_synthetic.xml`（`NB` 是 `MGCLF12-10`，T-45）、`cadenas_download_message_synthetic.xml`（`<MESSAGE>Invalid format X selected!</MESSAGE>`，沒有 `ZIPFILE`，T-47）。`ZIPFILE` 是 `PARTserver<虛構 orderNo>.zip`，download.xml 放在假服務的 `/partserver/preview/<orderNo>/download.xml`。
      - `cgi2pview` 的 302 由假服務直接回 `Location: https://tw.misumi-ec.com/vona2/cad-download/cadenas.html?xmlfile=<假服務上 download.xml 的絕對網址>`，不需要 fixture 檔。
      - zip 由 `tests/fakes/archives.py` 的 `write_zip` 在測試時產生（例如 `MGCLB12-10.sldasm`、`MGCLB12-10_b.sldprt`、`MGCLB12-10_s.sldprt`、`readme-and-terms-of-use-3d-cad-models.txt`；STEP 是 `MGCLB12-10.stp`），放在 download.xml 同一目錄的 `ZIPFILE` 路徑，不提交 `.zip` 檔。
      - `prjOK != 1`：`cadenas_validate_prj_rejected_synthetic.json`（由第 4 點的回應改 `prjOK` 為 `0`）。
      - 完整下載流程（T-45、T-47、T-55）需要的型錄與 CAD 資訊：`type_search_mgclb12_10_synthetic.json`（由 `type_search_sfj6_100.json` 衍生，系列 `110300364370`、型號 `MGCLB12-10`）、`cad_download_mgclb12_10_synthetic.json`（由 `cad_preview_mgclb12_10.json` 依 Phase 5 的規則衍生：同樣的 `cadSiteType` `"1"` 與 `parameterMap`，放在 `dynamic3DCadList`），以及已錄的 `part_number_search_mgclb12_10.json`。
    - **規則 JS 的存放**：錄下的靜態檔依伺服器路徑放在 `tests/fixtures/cadenas/vona/` 下（`find_type/find_type_service.js`、`lookup/m.js`、`lookup/c.js`、`rules/<兩段目錄>/<規則檔名>.js`），讓假服務以「`/23d-libs/misumi_schematic/vona/<其餘>` → `tests/fixtures/cadenas/vona/<其餘>`，不存在就 404」提供，並回 `Cache-Control: max-age=3600`（測試可改）。
      - 縮減只限兩處：lookup 只保留三個樣本需要的型別（保留 `var LOOKUP = {…};` 的外形）；`find_type_service.js` 的 jQuery 本體（banner 那一行之後、下一個 `/****` 之前）可以換成一行註解，banner 那一行、`/****` 標記與結尾的 `if(window.HOSTNAME != undefined){ onPN(); }` 保護區塊原樣保留（含 CRLF）。`findType`、`Rule`、`m.run`／`m.build` 與規則檔都不改。
      - `tests/fixtures/cadenas/expected_vars.json`：每個樣本一筆 `{"type", "prj", "rule_file", "vars"}`，`vars` 就是第 4 點送出並被接受的值，是 T-70 的預期值。錄製者以暫存目錄中的一次性腳本，依 facts §5.6.6 第 3 步在 mini-racer 中執行錄下的 JS 算出這些值（不註冊任何 Python 函式、帶時限）；腳本不提交，也不使用被測的 `RuleEvaluator`（被測程式碼不能產生自己的預期值）。伺服器以 `prjOK` 1 與 `LINA` 等於型號確認這些值是對的。
      - 這些檔案是 CADENAS 的原始程式碼（內含 jQuery，MIT 授權），不含任何使用者資料。
      - `C-VUF5-15`、`C-UH4-5` 沒有錄 `cad_preview`；需要它們的 `CadInfo` 時直接建構，prj 取自 `expected_vars.json`。
    - **規則 JS 只在沙盒中執行**：測試不在測試行程內求值任何規則 JS（不直接 import `py_mini_racer`、不用 node），provider 的測試也使用真的 `RuleEvaluator`。分支情境需要的 service、lookup 或規則（例如 `findType` 一律回空字串的 service、缺 banner 的 service、`typeof require` 的探測）在測試時由錄下的檔案衍生或以小段 JS 寫成，同樣經 `RuleEvaluator` 執行：
      - 缺 banner：把 `find_type_service.js` 中 `/*! jQuery v` 那一行刪掉；缺自動啟動：刪掉結尾的 `if(window.HOSTNAME != undefined){ onPN(); }` 保護區塊（或把區塊內的 `onPN();` 換成別的述句）。
      - T-71 的探測經 `lookup`（不需要 `load_service`）：例如 `var LOOKUP = {"T": [typeof require, [typeof process, typeof fetch, typeof XMLHttpRequest].join("|")]};` 以型別 `T` 查詢，預期 `("undefined", "undefined|undefined|undefined")`；無窮迴圈是 `while (true) {}`，記憶體無限增長是不斷往陣列加入大字串的迴圈（以 `MISUMI_MCP_RULES_MEMORY_LIMIT_MB` 設小的上限，例如 32）。這兩個案例以小的 `rules_eval_timeout_seconds`（例如 1–2 秒）建立 `Settings`，並以真實時間判斷「在時限加 2 秒寬限內結束」（另加幾秒的機器誤差）。
      - 子行程是否已結束以 `RuleEvaluator.active_workers` 判斷，不用 `os.kill`、行程清單或其他平台專屬的方法。
    - **平台**：測試在 Windows 與 Linux（遠端 harness）上都要通過：路徑一律以 `pathlib` 組，不假設路徑分隔字元或大小寫；子行程只經 `RuleEvaluator` 啟動。mini-racer 是宣告的相依（`mini-racer >= 0.12.4, < 0.15`，鎖定 0.14.1），兩個平台都有 wheel，所以需要引擎的測試**不**在引擎缺少時略過：引擎無法載入是環境錯誤，應該以測試失敗顯示，否則 CADENAS 在 harness 上不能用卻沒有人知道。T-72 以不存在的模組名模擬，不依賴引擎是否安裝。每個 session 會啟動一個子行程（約 0.2–1 秒），所以 provider 的測試數量以覆蓋案例為準，不逐一列舉組合。
  - **SMC（webassistant）fixture（Phase 8）**：
    - **可以匿名 live 錄製的只有 `resolve_part`（`entry.vbb`）的 HTML 回應**（任務 8.4 的錄製步驟負責，8.5 共用）：對 `https://webassistants.partcommunity.com/cgi-bin/vbshtmlcgi.exe` 的 `POST`，form 與 `WebAssistantClient.resolve_part` 相同（契約欄位加 `api.endpoints` 的固定欄位，以 aiohttp 送出，與 `HttpClient` 相同的編碼）；不登入、不帶 cookie、不帶任何 MISUMI session、`userId` 或 `vonaid`，回應的 `Set-Cookie` 不保存。整個 Phase 8 最多 6 個請求，請求之間至少相隔 1.5 秒；收到 403、429 或 HTML 挑戰頁時立即停止，不重試，回報給主 agent。建議的請求（共 4 個，其餘留給重錄）：
      1. `CXSL6-10`、`KQ2L01-34AP`、`CDM2B32-100TZ`（facts §5.6.7 的三個樣本）→ `webassistant_resolve_cxsl6_10.html`、`webassistant_resolve_kq2l01_34ap.html`、`webassistant_resolve_cdm2b32_100tz.html`（回應本文原樣）。三者的 `varset` 解碼一次後都必須以 `{$CADENAS_DATA/23d-libs/smc_jp/` 開頭，否則表示請求或解碼不對，不能當成 fixture。
      2. 一個不存在的型號（例如 `CXSL6-99999X`）→ `webassistant_resolve_not_found.html`（預期 0 位元組）。不是 0 位元組時照原樣保存並回報，facts 的「body 長度 0」要改寫。
      - 結果（日期、請求數、間隔、aiohttp 的編碼被接受與否、不存在型號的回應形狀）寫回 `docs/misumi-site-facts.md` §5.6.7。facts 沒有記錄 SMC 以外走 webassistant 的製造商，所以只錄 SMC；T-69 的第二個 firm 只用直接建構的 `CadInfo`，不需要它的回應。
    - **不做 live 呼叫的部分**：`cgi2pview`（產生）、download.xml 與 zip 都不錄製，任何 subagent 都不對它們送請求。對它們送請求等於代替真人走過 SMC 的 EULA 與產生流程，而條款必須由真人同意（R3）。它們依 facts §5.6.6–§5.6.7 的形狀以 synthetic 表示：
      - download.xml（放在假服務的 `/partserver/preview/<虛構 orderNo>/download.xml`，`ZIPFILE` 是 `PARTserver<虛構 orderNo>.zip`）：`webassistant_download_cxsl6_10_solidworks_synthetic.xml`（一個 `PART`，`NB` 是 `CXSL6-10(0_0_0)`（live 觀察到的形狀，facts §5.6.7），`FILENAME ROOT="1"` 是 `CXSL6-10(0_0_0).sldasm`，另有 `CXSL610-10(0_0)_BODY.sldprt`、`CXSL610-10(0_0)_ROD.sldprt`）、`webassistant_download_cxsl6_10_no_nb_synthetic.xml`（同上但沒有 `NB`）、`webassistant_download_kq2l01_34ap_solidworks_synthetic.xml`（`KQ2L01-34AP.sldprt`）、`webassistant_download_cdm2b32_100tz_step_synthetic.xml`（`CDM2B32-100TZ(0_0).stp`）、`webassistant_download_pending_synthetic.xml`（`ORDER` 中沒有 `ZIPFILE` 也沒有 `MESSAGE`，T-79 的「尚未完成」）、`webassistant_download_message_synthetic.xml`（`<MESSAGE>` 有文字、沒有 `ZIPFILE`）。
      - `cgi2pview` 的 302 由假服務直接回 `Location: /23d-libs/smc_jp_assistant/webassistant/evalxml.html?xml=<假服務上 download.xml 的絕對網址，URL 編碼>`，不需要 fixture 檔；T-157 的變化（`/` 開頭的路徑、其他主機、沒有 `xml`、401）以測試內的固定回應表示。
      - zip 由 `tests/fakes/archives.py` 的 `write_zip` 在測試時產生，放在 download.xml 同一目錄的 `ZIPFILE` 路徑，不提交 `.zip` 檔：`CXSL6-10` 的 SolidWorks 是 `SOLIDWORKS/CXSL6-10(0_0_0).sldasm`、`SOLIDWORKS/CXSL610-10(0_0)_BODY.sldprt`、`SOLIDWORKS/CXSL610-10(0_0)_ROD.sldprt`、`readme-and-terms-of-use-3d-cad-models.txt`；`KQ2L01-34AP` 是 `KQ2L01-34AP.sldprt`；`CDM2B32-100TZ` 的 STEP 是 `CDM2B32-100TZ(0_0).stp`。T-46 的主檔不符以主檔換成另一個型號（例如 `SOLIDWORKS/CXSL6-20(0_0_0).sldasm`）的 zip 表示。
      - 完整下載流程（T-17、T-38、T-46、T-48、T-50）需要的型錄與 CAD 資訊，比照 Phase 7 由已錄的 fixture 衍生，系列代碼與 `cadId` 是虛構的：`type_search_<型號>_synthetic.json`（由 `type_search_sfj6_100.json` 衍生）、`part_number_search_<型號>_synthetic.json`（由 `part_number_search_mgclb12_10.json` 衍生）、`cad_download_<型號>_synthetic.json`（由 `cad_download_web2cad_synthetic.json` 衍生：`cadSiteType` `"2"`、`firm` `smc_jp`，`prj` 與 `web2cadUrl` 的 `info=` 是該型號），`<型號>` 是 `cxsl6_10` 與 `kq2l01_34ap`。
    - **`cad/download` 的 SMC 形狀**：`cad_download_cxsl6_10_synthetic.json`、`cad_download_kq2l01_34ap_synthetic.json` 與 `smc_cad_body` 依登入後的實際形狀（facts §5.6.7）：`dynamic3DCadList[0].parameterMap` 帶 `firmId`（`smc_jp`）與 `web2cadUrl`，不帶 `firm` 與 `prj`，回應頂層沒有 `web2cadUrl`；身分參數（`vonaid`、`id`、`apiKey`）用虛構值。替換製造商網址或 firm 的測試輔助程式改寫 `parameterMap` 的 `web2cadUrl` 與 `firmId`。匿名的 `cad_preview` 形狀（`firm` 與網址形狀的 `prj`）只用在可用性判斷的案例。`cad_download_mgclb12_10_synthetic.json` 的 `fileTypeList` 依實際的形狀 `fileTypeList[{type, formatList: [{label, versionList: [{label, format}]}]}]`：`fileTypeList` 的每個元素是一種檔案類型（`type`），格式的組在它的 `formatList[]` 中，每組帶 `label` 與 `versionList`（與 `CadInfo` 的解析的 `format_versions` 列、facts §5.6.4 相同）。
    - **假服務**：`tests/fakes/webassistant.py` 是 `webassistants` 角色的假路由（`resolve_part` 依 form 的 `orderno` 回對應的 HTML fixture、未知型號回 0 位元組；`cgi2pview` 的 302；download.xml；zip），記錄所有請求，比照 `tests/fakes/cadenas.py`。T-50 的「不再發請求」以這個假服務與其他角色的假服務收到的請求數判斷。
    - **平台**：同 Phase 7，路徑以 `pathlib` 組；zip 項目名稱含 `(`、`)`，在 Windows 與 Linux 都是合法檔名。
- **假的對外服務**：預設測試以 aiohttp 的測試 server 扮演 MISUMI 與 CAD 服務主機，並記錄收到的請求。這樣「收到幾次請求」「沒有收到請求」都能觀察（T-7、T-10、T-16、T-41、T-50、T-53、T-54、T-55）。
- **不要 mock 的部分**：
  - `ensure_same_part`、`DownloadArea` 的解壓與換名（用真的暫存目錄）。
  - `RuleEvaluator` 的子行程與 mini-racer（T-70～T-72，以及 T-45、T-47、T-55、T-87、T-178 中經過規則計算的部分，都真的啟動子行程）。
  - `AuthSession` 的單一飛行續期（用真的並行 task）。
- **多行程**：T-75、T-89、T-91、T-94、T-104、T-105、T-106、T-114、T-121 以 `multiprocessing` 啟動第二個行程，共用同一個暫存資料目錄，並指向同一個測試 server。
- **可測試性的設計接點**：
  - `Clock` 注入到 `Throttle`、`AuthSession`、`CadenasRuleCache`、各 provider 的輪詢、download.xml／zip 的 404 重試的等待（`retry_not_found`）、`DownloadArea` 的重試與清理（T-9、T-51、T-52、T-57、T-73、T-78、T-79、T-93、T-102、T-109、T-111、T-116、T-117、T-179、T-188、T-189）。
  - 主機基底網址經注入的 `Settings.host_overrides` 欄位替換成測試 server（不是環境變數），key 是主機的角色名稱（見 `HttpClient` 的「主機基底網址」）；測試的 `Settings` 同時把 `use_env_proxy` 設為假。
  - `RuleEvaluator(settings, engine_module=...)` 的引擎模組名可替換：給不存在的模組名就模擬引擎無法載入（T-72、T-178，以及 Phase 8 T-48 的 `js_engine_unavailable`）。`CadenasProvider` 以建構參數接受 `RuleEvaluator`，所以 provider 與下載流程的測試以同樣方式注入。
  - `WEBASSISTANT_FIRMS` 與 `ProviderRegistry` 的對應表可在建構時注入（T-69）。
  - 登入網頁的網址（含一次性識別）由 `login` 工具或 `AuthServer.ensure_started()` 的回傳取得；測試以 aiohttp 的 client 扮演真人的瀏覽器，讀 HTML 中的 `data-state`、`login-result`／`terms-result`、`password-notice`、`plain-http-warning`、`relogin` 等標記。`auth/login`、`auth/check` 由 MISUMI 登入替身回應（測試帳號的正確與錯誤密碼）。
  - `page.js` 在真的瀏覽器中的行為（以 fetch 送出、替換 `<body>`、送出中停用按鈕、送出失敗時不重送、成功後嘗試 `window.close()`、無法關閉時改變說明、「補同意條款」以 `location.replace` 前往而不增加歷史紀錄）不在自動化測試中執行；歷史紀錄的筆數與 `window.close()` 是否被允許只有真的瀏覽器能判斷，伺服器端的案例（T-186 等）無法涵蓋，由 Phase 11 任務 11.1 的真人操作確認（從連結開啟 → 按「補同意條款」→ 登入 → 分頁自動關閉）；自動化測試只固定伺服器端的契約（同一個路由與本文、回應的標記，T-184、T-186、T-187），只在 Phase 11 由真人登入時以瀏覽器確認。
