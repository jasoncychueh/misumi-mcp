# misumi-mcp

[![PyPI](https://img.shields.io/pypi/v/misumi-mcp)](https://pypi.org/project/misumi-mcp/)
[![Python](https://img.shields.io/pypi/pyversions/misumi-mcp)](https://pypi.org/project/misumi-mcp/)
[![License: MIT](https://img.shields.io/github/license/jasoncychueh/misumi-mcp)](LICENSE)
[![GitHub](https://img.shields.io/github/stars/jasoncychueh/misumi-mcp?style=social)](https://github.com/jasoncychueh/misumi-mcp)

讓 AI agent 使用 MISUMI 台灣型錄（tw.misumi-ec.com）的 MCP server。密碼只在本機登入頁由真人輸入，不經過 LLM。

執行時只用一般 HTTP 呼叫 MISUMI 網站本來就在用的 JSON API，不使用瀏覽器自動化。內建用戶端節流，被網站的 bot 防護擋下時會停止並告訴 agent 暫停一段時間。

## 安裝

1. 安裝 [uv](https://docs.astral.sh/uv/)。

   Windows（PowerShell）：

   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```

   macOS／Linux：

   ```sh
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

2. 加到 MCP client。server 以 stdio 傳輸執行，`uvx` 會自動從 PyPI 下載並執行最新版，不需要另外 clone 或安裝。以 Claude Code 為例：

   ```
   claude mcp add misumi -- uvx misumi-mcp
   ```

   其他 MCP client 的設定檔格式不同，但欄位相同：command 是 `uvx`，args 是 `["misumi-mcp"]`。要覆寫預設值時，用該 MCP client 設定環境變數的方式帶入下方的 `MISUMI_MCP_*` 變數。

3. 重新啟動 MCP client，請 agent 呼叫 `login`，在它給的網址輸入 MISUMI 帳號密碼。

### 從原始碼執行（開發用）

```
claude mcp add misumi-dev -- uv run --project <本專案的路徑> misumi-mcp
```

## 登入

登入分三步，真人只需要在第二步輸入一次帳密：

1. agent 呼叫 `login`。工具不接受帳號或密碼，只回傳本機登入頁的網址。
2. 請真人在瀏覽器開啟該網址，輸入 MISUMI 的帳號與密碼。頁面上同時列出三份 CAD 資料使用條款（MISUMI、CADENAS、SMC），每份附官方原文連結與各自的勾選框；下載 CAD 前需要勾選對應的條款，不勾選也可以登入。登入成功後頁面顯示結果，並嘗試自動關閉分頁（瀏覽器不允許時請手動關閉）。
3. agent 呼叫 `get_login_status` 確認已登入，以及哪些條款已同意、哪些還缺。

要點：

- 登入頁只綁定 `127.0.0.1`，網址含每次啟動隨機產生的識別，沒有識別的請求一律回 404。
- 帳密只會轉送給 MISUMI 一次，不存檔、不寫入 log、不出現在工具回應中。
- 條款同意只能在登入頁上、帳密被 MISUMI 接受的同一次送出時記錄。agent 沒有任何工具或參數可以代替真人同意。
- 同意記錄綁定帳號，登出後仍然保留；換另一個帳號登入時，該帳號需要自己同意。已登入時開啟登入頁只會顯示目前狀態；要補同意條款，請按頁面上的「補同意條款」，重新輸入帳密並勾選缺少的條款。
- 登入狀態保存在資料目錄，重新啟動 server 後不需要重新登入。access token 約一小時到期，到期前會自動續期；續期被 MISUMI 明確拒絕時才會清除登入，這時請重新呼叫 `login`。
- 多個 server 行程（例如同時開了兩個 Claude Code session）可以共用同一個資料目錄，登入與條款同意互相可見。
- 呼叫 `logout` 會通知 MISUMI 並刪除本機保存的登入，同意記錄保留。

### 真人和 server 不在同一台機器

遠端 harness 的情況下，同時設定 `MISUMI_MCP_AUTH_BIND_PORT` 與 `MISUMI_MCP_AUTH_BASE_URL`：server 綁定 `127.0.0.1:<port>`，`login` 回傳以 `MISUMI_MCP_AUTH_BASE_URL` 為基底的網址，由 harness 負責把這個對外網址接到該埠。兩個變數只設定一個時，server 會在啟動時失敗並說明原因。對外網址應該是 `https://`，否則帳密會以明文經過 harness 的轉接，啟動時會在 log 寫出警告。

## 目前提供的工具

| 工具 | 說明 | 需要登入 |
|---|---|---|
| `search_parts` | 以關鍵字、型號或分類代碼搜尋零件系列，可依規格篩選；輸入剛好是完整型號時直接回傳型號與所屬系列 | 否 |
| `browse_categories` | 瀏覽 MISUMI 的分類樹，取得 `search_parts` 用的分類代碼 | 否 |
| `get_series` | 讀取一個系列的規格欄、可選值與數值範圍，以及是否有 3D CAD | 否 |
| `resolve_part_number` | 依規格值逐步縮小系列，直到組出完整型號；完整時附上 CAD 能否自動下載 | 否 |
| `get_price` | 查詢完整型號在各數量下的單價、含稅價、金額、出貨天數與可訂購數量；登入時是客戶價，未登入是定價 | 否（登入才有客戶價） |
| `download_cad` | 下載完整型號的 3D CAD（SolidWorks 或 STEP AP214）到本機，並寫入 MISUMI 的下載歷史；無法自動下載時回傳給真人手動下載的網址 | 是，且要同意 CAD 條款 |
| `login` | 回傳本機登入頁網址，請真人開啟並輸入帳號密碼、勾選 CAD 條款 | — |
| `logout` | 登出 MISUMI 並刪除本機保存的登入；已同意的條款保留 | — |
| `get_login_status` | 是否已登入、到期時間、已同意與尚未同意的條款；快到期時會先續期 | — |

一般的使用順序：`search_parts`（或 `browse_categories` 找分類）→ `get_series` 看規格 → `resolve_part_number` 組出完整型號 → `get_price` 查價、`download_cad` 下載 CAD。

## 環境變數

所有變數都是選用的，未設定時使用預設值。

| 變數 | 預設值 | 說明 |
|---|---|---|
| `MISUMI_MCP_DATA_DIR` | Windows：`%LOCALAPPDATA%\misumi-mcp`；其他平台依該平台的使用者資料目錄慣例 | 資料目錄：登入狀態、條款同意記錄、節流狀態；沒有設定 `MISUMI_MCP_DOWNLOADS_DIR` 時也放下載的 CAD 檔 |
| `MISUMI_MCP_DOWNLOADS_DIR` | （未設定，使用 `<資料目錄>/downloads`） | 下載的 CAD 檔放在這裡，不存在時自動建立；登入狀態等仍留在資料目錄。用於讓 agent 讀得到下載的檔案，同時不讓它讀到資料目錄裡的登入狀態。無法建立或寫入時，`download_cad` 回錯誤並附上路徑 |
| `MISUMI_MCP_AUTH_BIND_PORT` | （未設定，使用臨時埠） | 登入頁綁定的埠；必須和 `MISUMI_MCP_AUTH_BASE_URL` 一起設定 |
| `MISUMI_MCP_AUTH_BASE_URL` | （未設定） | `login` 回傳的網址基底；必須和 `MISUMI_MCP_AUTH_BIND_PORT` 一起設定 |
| `MISUMI_MCP_MIN_REQUEST_INTERVAL_SECONDS` | `1.0` | 兩個對外請求之間的最小間隔（所有主機、所有行程合計） |
| `MISUMI_MCP_HOURLY_REQUEST_CAP` | `300` | 滾動一小時內的請求數上限 |
| `MISUMI_MCP_BLOCK_COOLDOWN_SECONDS` | `900` | 被 bot 防護擋下後，對該主機停止請求的秒數 |
| `MISUMI_MCP_CAD_TIMEOUT_SECONDS` | `60` | 整個 CAD 下載流程的期限 |
| `MISUMI_MCP_RULES_EVAL_TIMEOUT_SECONDS` | `10` | CADENAS 規則 JS 單次求值的時限 |
| `MISUMI_MCP_RULES_MEMORY_LIMIT_MB` | `256` | CADENAS 規則 JS 的記憶體上限 |
| `MISUMI_MCP_HTTP_CONNECT_TIMEOUT_SECONDS` | `10` | 單一請求的連線時間上限 |
| `MISUMI_MCP_HTTP_TOTAL_TIMEOUT_SECONDS` | `30` | 單一請求的總時間上限 |
| `MISUMI_MCP_RESTORE_TIMEOUT_SECONDS` | `15` | 啟動時確認保存的登入的時間上限（在背景進行，不阻塞啟動） |
| `MISUMI_MCP_STATE_LOCK_TIMEOUT_SECONDS` | `90` | 取得資料目錄中狀態檔的鎖的等待上限；必須大於 `2 × (HTTP_TOTAL_TIMEOUT_SECONDS + MIN_REQUEST_INTERVAL_SECONDS)` |
| `MISUMI_MCP_LOG_LEVEL` | `INFO` | log 等級（`DEBUG`、`INFO`、`WARNING`、`ERROR`、`CRITICAL`）；log 只寫到 stderr |

## Proxy

- 對外請求自動使用系統的 proxy 設定：`HTTP_PROXY`、`HTTPS_PROXY` 等環境變數；Windows 上沒有設定這些環境變數時，也會使用系統（Internet Settings）的 proxy。
- 符合 `NO_PROXY` 的主機不經過 proxy。
- 永遠不會讀取 `.netrc`，所以不會意外附加帳密。
- 只支援 HTTP proxy。選到 SOCKS proxy（`socks4`、`socks5` 等）時，請求不會送出，會立即回錯誤並寫明不支援的 scheme。
- 透過 proxy 的 HTTPS 以 CONNECT 轉送，proxy 看不到 token。TLS 攔截式的 proxy 會換掉伺服器憑證，需要系統信任該 proxy 的根憑證，否則連線會失敗。

## 開發

```
uv run pytest          # 不連 MISUMI；live 測試需用 -m live 明確選取
uv run ruff check .
```

CADENAS 的規則 JS 是第三方程式碼，不放在 repo 裡。第一次跑測試時會從 CADENAS 的公開路徑下載到 `tests/.cadenas-cache/`，之後重複使用；下載不到時，相關測試會略過。

## 發布

推送 `v*` tag（例如 `v0.1.0`）時，GitHub Actions 打包並以 PyPI Trusted Publishing 發布，不需要 token。打 tag 前先在本機跑完整測試，並把 `pyproject.toml` 的 `version` 改成同一個版本。

## 授權

MIT，見 [LICENSE](LICENSE)。
