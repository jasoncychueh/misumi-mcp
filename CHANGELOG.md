# Changelog

## 0.1.1

- 新增環境變數 `MISUMI_MCP_DOWNLOADS_DIR`：下載的 CAD 檔可以放在資料目錄以外，例如 agent 讀得到的工作目錄，登入狀態（`session.json` 等）仍留在 `MISUMI_MCP_DATA_DIR`。沒有設定時行為不變（`<資料目錄>/downloads`）。
  - 目錄不存在時自動建立；無法建立或寫入時，`download_cad` 回錯誤並附上 `path`。
  - `download_cad` 回傳的 `main_file`、`files`、`zip_path` 仍是絕對路徑，位在下載目錄之下。
  - 下載目錄中會有 `.work/`（下載中的暫存）與 `.orphaned/`（被取代的舊版本）兩個隱藏資料夾，由 server 自行清理。
- README：補齊 9 個工具的說明與使用順序，修正登入頁行為的描述。

## 0.1.0

- 第一個版本：搜尋零件、瀏覽分類、讀取系列規格、組出完整型號、查價（登入時為客戶價）、下載 3D CAD（RapidDesign、CADENAS、SMC），本機登入頁與 CAD 條款同意。
