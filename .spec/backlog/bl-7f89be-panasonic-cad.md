## Problem

Panasonic（MISUMI 品牌代碼 PAN1）的 3D CAD 在 Panasonic 自家下載中心 `industry.panasonic.com`。匿名的 `SearchCAD` API 能列出 STEP／IGES／Parasolid 檔案路徑（沒有 SolidWorks 原生檔），但實際下載要經過 email 認證（讀前端程式碼推論，未實測）。

## Context

2026-11-12 WEB2CAD 研究，樣本 NA1-5。第一版回傳廠商 CAD 網頁網址。

## Suggested next step

確認 email 認證的流程與條款，評估是否能讓真人在登入網頁上完成一次認證，之後由 MCP 下載。

## Why deferrable

需要另一套身分認證；第一版以回傳網址處理。
