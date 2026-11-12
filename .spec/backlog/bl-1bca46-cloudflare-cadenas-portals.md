## Problem

THK（`service.web2cad.co.jp` → `thk-guest.partcommunity.com`）與 CHELIC（`chelic2.partcommunity.com`）的 CAD 入口在 Cloudflare 管理挑戰後面，一般 HTTP 請求收到 403。第一版只能回傳廠商 CAD 網頁網址，由人下載。

## Context

- 2026-11-12 研究（WEB2CAD 研究報告，結論已併入 `docs/misumi-site-facts.md`）：MISUMI 給的網址只有系列層級的 prj，沒有型號；THK 表格有 `MN=<型號>` 可對應，CHELIC 的列名（例如 `SM-5101-DC12-L`）和 MISUMI 型號（`SM-5101-L-12VDC`）不同，需要另外對應。
- THK 在瀏覽器裡按「Start generation」後等 100 秒仍未產生，原因未知。
- 不繞過 bot 保護是 steering 的 Non-goal。

## Suggested next step

查這些廠商有沒有官方、允許程式存取的 CAD API 或授權方式；沒有的話維持「回傳網址」。

## Why deferrable

第一版以回傳廠商 CAD 網頁網址處理，不影響其他 CAD 來源；要做到自動下載需要先找到不違反 bot 保護的合法路徑。
