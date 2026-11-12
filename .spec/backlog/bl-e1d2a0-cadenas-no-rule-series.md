## Problem

MISUMI 的 CADENAS 系列由 `find_type_service.js` → `lookup/<字母>.js` → `rules/<...>.js` 從型號算出 part 變數。部分 prj 沒有規則檔（2026-11-12 抽樣中 `mcry_asmtab.prj`、`mnpl.prj` 的規則回 404），這種型號拿不到 part 字串。MISUMI 自己在這種情況改走互動式設定器 `ps_conf_vona.asp`。

## Context

CADENAS 研究報告的結論已併入 `docs/misumi-site-facts.md`。第一版對這類型號回傳錯誤，說明原因並附 MISUMI 系列頁網址。

## Suggested next step

研究 `ps_conf_vona.asp` 背後的 HTTP 請求，看能不能用型號直接取得 part 字串。

## Why deferrable

抽樣中佔少數；第一版以可行動的錯誤處理，不影響其他型號。
