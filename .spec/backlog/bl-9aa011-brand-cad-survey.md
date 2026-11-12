## Problem

使用者表示公司常買外部品牌（不只 SMC），但各廠商 CAD 系統都不同，需要逐家對接。目前不知道常買哪些品牌，也不知道各自用哪種 CAD 系統。

## Context

2026-11-12：第一版只自動下載 RapidDesign、MISUMI 的 CADENAS 與 SMC；其他 WEB2CAD 品牌回傳廠商 CAD 網頁網址。使用者暫時沒有提供品牌清單（「先這樣吧」）。

## Suggested next step

取得常買品牌清單（或從訂購紀錄統計），對每個品牌用匿名 `cad/preview` 查 `cadSiteType` 與 web2cadUrl 網域，排出對接順序，每個品牌一個 backlog 項目。

## Why deferrable

需要使用者提供品牌清單；第一版的「回傳網址」已能讓人手動完成。
