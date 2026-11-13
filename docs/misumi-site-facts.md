# MISUMI 台灣（tw.misumi-ec.com）前端後端 API 研究報告

調查日期：2026-11-11 / 11-12。方法：REA `capture_browser_scenario`（launch 模式，Edge 157，headful）、對 JS chunk 做靜態讀碼、以 curl 重播「前端本來就會匿名呼叫」的 API。未登入、未建帳號、未下單、未送出表單（搜尋除外）。

## 0. 證據標記與限制

- 「觀察到」：REA 擷取到的請求／回應，附 Evidence ID。
- 「curl 重播」：用 curl 對同一個 URL 重送，結果沒有 REA Evidence ID（REA 的 request action 只能打 start origin，打不到 api.tw 網域）。
- 「觀察到（CDP 錄製，2026-11-12）」：登入後以 CDP 腳本錄下的請求／回應（不是 REA Evidence，沒有 Evidence ID），或在同一天以 curl 重播。內容已去識別化：使用者代碼、客戶代碼、公司與人名、token 都以 `<userCode>`、`<customerCode>` 等代號表示。見 §5.6。
- 「觀察到（匿名 HTTP，2026-11-12）」：不登入、不用瀏覽器，以 curl／python／node 直接送出的請求與回應（§5.6.6、§5.6.7）。請求間隔 >= 1 秒。
- 「觀察到（live 診斷，2026-11-13）」：以 misumi-mcp 已保存的登入（真人登入後的資料目錄）送出的 `cad/download` 與下載流程，回應原文經去識別化後保存在本機（使用者代碼、`vonaid`、`apiKey`、`id` 等身分值換成 `REDACTED`），只在本文件節錄形狀。
- 「推論」：只由 JS 靜態讀碼得出，未實測。
- 「未知」：沒有證據。
- JS 靜態分析是用 curl 把 chunk 抓到本機（`misumi/js/`）後 grep／格式化閱讀。沒有使用 `analyze_web_bundle`／`export_web_scripts`（scenario 沒保留 script 回應本體）。
- REA Evidence（都是 `capture_browser_scenario`，結果在 REA session 內，已匯出為 `misumi/bundle1.json`、`misumi/bundle2.json`）：
  - E1 `ev_6d12420a93e52093691a1ce55ef2a793148183984e6c14ed76ce5bc8de93f0c8`：headless Edge 開首頁，被擋 403。
  - E2 `ev_cf94c264ead326c0d0d1970fdc622d1e46657f707bdbbf3115a9cef4574d70d3`：headful 開首頁，450 個網路事件。
  - E3 `ev_fcdb72aad8ff24a703c494e815a5899f2834157cd7045cf9adff6c4814dd9796`：搜尋頁 `/vona2/result/?Keyword=LHFRW`，含回應本體。
  - E4 `ev_857c8d6c30ce148331727c52b3758e28215f31d92ddb3c2026662abf6d61b346`：系列頁 `/vona2/detail/110300027150/`（無回應本體，含 accessibility）。
  - E5 `ev_75c172da05407fb99106dc6870bc2eca11f9fc64bb49fdd9f3f11765a95e0028`：完整型號頁 `?ProductCode=LHFRW3&HissuCode=LHFRW3`，點「下載CAD檔案」。
  - E6 `ev_d24966490376f1a8a825e4a0ee6b5cee5c1cb8b5c22b38bdb80834e29d875c89`：同頁點「3D預覽」。
  - E7 `ev_ce3734b76b073b3863509a759d10bc84cc07550c2d81f53c73e562c2fe901ca7`：直接開 `/vona2/3dpreview/?...`（顯示 Error 500）。
- 沒有開 binary session，所以沒有 `close_binary` 可呼叫。REA 開的 Edge 由 REA 結束（`browser.cleanup = terminated-owned-process`，E1／E2）。
- 原始回應範例檔：`misumi/api/*.json`、`misumi/s_lhfrw/*`、`misumi/price_anon.json`、`misumi/cadformat.json`。
- 沒有發現網頁內容夾帶要我執行的指令。

## 1. 架構總覽（觀察到）

前端是 Next.js（路徑前綴 `/vona2/pc/system/_next/`）。runtime 設定在 HTML 的 `__NEXT_DATA__.runtimeConfig.config`（curl 抓 `https://tw.misumi-ec.com/vona2/detail/110300027150/` 即可讀到）。重點：

| 名稱 | 值 |
|---|---|
| `applicationId`（公開、固定、不是密鑰） | `ea307357-5e68-4e20-bd01-8a3139ce03f0` |
| 型錄 API（ect／my） | `https://api.tw.misumi-ec.com`，路徑 `/api/v1/...` |
| 微服務 API（價格等） | `https://api-tw.misumi-ec.com`（注意是減號，不是點） |
| 認證 | `https://tw.mauth.misumi-ec.com` |
| SINUS CAD | `https://mex.misumi-ec.com` |
| RapidDesign CAD API | `https://rd-jp-cadapi.misumi-ec.com`（伺服器端用，前端不直連） |
| 3D viewer | `https://rd-jp-preview.misumi-ec.com` |
| 幣別／子公司 | TWD ／ `TIW` |
| 預設分頁大小 | 系列列表 45、型號列表 60 |

- 型錄 API 共用參數：`applicationId=<上表>&lang=CHI`，登入後前端另加 `sessionId=<access token>`。
- 沒有 API key header。型錄 API 靠 query 的 `applicationId`；價格微服務靠 `X-Client-Program: TW_EC`、`X-Language-Code: CHI`，登入後加 `Authorization: Bearer`（推論，見 §5）。
- bundle 裡另有 Datadog RUM clientToken（`pube41bb...`），只用於前端監控，與資料 API 無關。

## 2. 關鍵字／型號搜尋（Q1）

E3（搜尋 `LHFRW`）觀察到的呼叫，全部 GET，全部匿名可用（curl 重播確認，無 cookie）：

| 用途 | endpoint（base = `https://api.tw.misumi-ec.com`） | 主要參數 |
|---|---|---|
| 型號建議（autocomplete） | `/api/v1/partNumber/suggest` | `keyword`、`count`（頁面用 50，搜尋框用預設） |
| 關鍵字建議 | `/api/v1/keyword/suggest` | `keyword`、`field=@default` |
| 關鍵字候選 | `/api/v1/keyword/search` | `keyword`、`count` |
| 同義詞 | `/api/v1/paraphraseKeyword/search` | `keyword` |
| 型號對應系列（精確型號） | `/api/v1/type/search` | `partNumber` |
| 關鍵字系列搜尋 | `/api/v1/series/search` | `keyword`、`sort=9`、`discontinuedProductFlag=0`、`page`、`pageSize`、`trigger=searchBox`、`brandModeFlag=0`、`field=@search,seriesList.templateType,seriesList.seriesInfoText` |
| 分類命中 | `/api/v1/category/search` | `keyword`、`page`、`pageSize`、`brandModeFlag=0` |
| 品牌命中 | `/api/v1/brand/search` | `keyword`、`sort=2`、`page`、`pageSize` |
| 全文／技術文件 | `/api/v1/fullText/search`、`/api/v1/fullText/searchTech` | `keyword` |
| 型號預覽（POST，同源 `tw.misumi-ec.com`） | `/api/v1/partNumberPreview/search?applicationId=..&lang=CHI` | body：`{"partNumberList":[{"seriesCode","completeType","partNumber"}]}` |
| 搜尋輸入欄位進頁後的型號展開 | `/api/v1/partNumber/search` | `seriesCode`、`partNumber`、`field=@search` |

curl 範例（型號搜尋，已驗證）：

```bash
curl -s -G "https://api.tw.misumi-ec.com/api/v1/partNumber/suggest" \
  --data-urlencode "applicationId=ea307357-5e68-4e20-bd01-8a3139ce03f0" \
  --data-urlencode "lang=CHI" --data-urlencode "keyword=SFJ6-100" --data-urlencode "count=5"
```
```json
{"partNumberList":[{"partNumberType":"1","partNumber":"SFJ6-100","brandCode":"MSM1","brandName":"MISUMI",
 "seriesCode":"110302634310","innerCode":"MDM00000529280","completeType":"4",
 "normalizedKeyword":"SFJ6-100","searchedKeyword":"SFJ6-100","unitCodeList":[]}],
 "comboFlag":"0","normalizeFlag":"0","convertFlag":"0"}
```

`completeType`：`4` 與 `2` 都出現過，意義不明（`SFJ6-100` 是完整型號，回 `4`；`LHFRW` 這種型號前綴回 `2`）。實測 `partNumber/search` 的 `completeFlag` 才是「這個型號完整」的明確旗標（`SFJ6-100` → `"1"`）。（推論）

`type/search?partNumber=SFJ6-100` 回應（節錄）：

```json
{"totalCount":1,"seriesList":[{"departmentCode":"mech","categoryCode":"M0101000000","categoryName":"線性導桿",
 "seriesCode":"110302634310","seriesName":"導桿　直柱型","brandCode":"MSM1","brandUrlCode":"misumi","brandName":"MISUMI",
 "productImageList":[{"type":"1","url":"//tw.misumi-ec.com/linked/material/mech/MSM1/PHOTO/10302634310.jpg"}],
 "minStandardDaysToShip":4,"maxStandardDaysToShip":99,"cadTypeList":[{"cadType":"1","cadTypeDisp":"2D"},{"cadType":"2","cadTypeDisp":"3D"}],
 "partNumber":"SFJ6-100","completeType":"4","stockItemFlag":"..."}],"currencyCode":"TWD"}
```

`series/search?keyword=線性軸承`（curl）：`totalCount` 上限 1000，帶回 `seriesList`（系列名、`seriesCode`、`brandName`、`categoryName`、`minStandardDaysToShip`、`stockItemFlag`、`productImageList`、`catchCopy`、`cadTypeList`）與 facet（`categoryList` 211 項含 `seriesCount`、`brandList`、`cadTypeList`、`daysToShipList`、`stockItem`）。排序／相關度對「線性軸承」不佳（MISUMI 用語是「線性襯套」），首筆是無關的樹脂蓋板。Agent 端要自己做關鍵字改寫或用分類。

- 搜尋結果頁的 URL 參數：`/vona2/result/?Keyword=...`。前端先打 `partNumber/suggest`，若有型號命中就走 `type/search`／`partNumberPreview/search`，若沒有才 `series/search`。（觀察到：E3 中 `series/search?keyword=LHFRW` 回 `totalCount:0`，頁面改用 `seriesCode=110300027150,110300025930&field=@detail` 載入系列，E3 request-93）
- 圖片 URL：`//tw.misumi-ec.com/linked/material/mech/MSM1/PHOTO/<id>.jpg` 或 `//content.misumi-ec.com/image/upload/...`（Cloudinary，需補 `https:`）。
- 價格、交期不在這些搜尋回應裡：搜尋只回標準出貨天數（`minStandardDaysToShip`／`maxStandardDaysToShip`）與 `stockItemFlag`。單價見 §4。

## 3. 分類瀏覽與系列頁（Q2、Q3）

### 3.1 分類樹（觀察到 E2/E3，curl 重播確認）

```bash
curl -s -G "https://api.tw.misumi-ec.com/api/v1/category/search" \
  --data-urlencode "applicationId=ea307357-5e68-4e20-bd01-8a3139ce03f0" --data-urlencode "lang=CHI" \
  --data-urlencode "ancesterType=1" --data-urlencode "categoryLevel=2" --data-urlencode "filterType=1" \
  --data-urlencode "page=1" --data-urlencode "pageSize=30" --data-urlencode "brandModeFlag=0"
```
回傳 83 KB 巢狀樹：`categoryList[]`（`categoryCode` 如 `mech`）下有 `childCategoryList[]`（如 `M0100000000` 直動零件，`categoryName`、`categoryImageUrl`、`specSearchFlag`、`templateTypeList`、`displayOrder`）。`pageSize` 沒有效果（一次回完）。`totalCount` 是 9 個大分類。
`category/search?categoryCode=M0100000000` 只回該節點本身（`childCategoryList` 為空）；**往下展開要同時帶 `categoryLevel`**，詳見 §3.1.1（本段原先「`categoryLevel=3`（推論，未測）」的猜測已被實測修正：`categoryLevel` 是回傳樹的深度上限，不是「要第幾層」）。實測：`M0104000000`（線性襯套）是葉節點層級的分類碼，可直接當 `series/search` 的 `categoryCode`。

#### 3.1.1 分類往下展開與葉節點判斷（觀察到（匿名 HTTP，2026-11-12））

以下皆為匿名 GET，共用參數 `applicationId`、`lang=CHI`，再加 `brandModeFlag=0`（前端固定帶；省略未測）。

**結論一：`categoryCode=<父分類碼>&categoryLevel=N` 回傳「該節點為根、深 N 層」的巢狀子樹**（`categoryLevel=1` 只有節點本身，`2` 含直接子分類，依此類推；`0` 表示不限深度）。觀察到：

```text
GET category/search?categoryCode=M0107000000&categoryLevel=2&brandModeFlag=0
-> {"totalCount":1,"categoryList":[{"categoryCode":"M0107000000","categoryName":"無給油襯套･墊片",
    "departmentCode":"mech","parentCategoryCodeList":["mech","M0100000000"],"specSearchFlag":"0",
    "childCategoryList":[{"categoryCode":"M0107080000","categoryName":"無給油襯套","specSearchFlag":"1",
       "parentCategoryCodeList":["mech","M0100000000","M0107000000"],"childCategoryList":[], ...}, {"M0107090000"...}, {"M0107070000"...}]}],
   "menuGroupList":[],"specialNarrowingType":"1"}
```

- `categoryCode` 可逗號多值（`M0100000000,M0107000000` -> `totalCount:2`，兩個根各自成樹）。頂層碼（`mech`）也可用（`categoryCode=mech&categoryLevel=2` 回 `mech` 含 23 個子分類）。
- 不存在的碼不報錯：HTTP 200、`{"totalCount":0,"categoryList":[]}`（例：`M0107010000`）。
- 無 `categoryCode`：回 9 個頂層分類（`mech`、`mech_screw`、`mech_material`、`el_wire`、`el_control`、`fs_health`、`press`、`mold`、`injection`），再依 `categoryLevel` 帶出巢狀子層。整棵樹（`categoryLevel>=6`，6/8/10/99 結果相同）= 1827 個節點，深度 6，回應約 1.9 MB：各深度節點數 1:9、2:92、3:516、4:1017、5:191、6:2。`categoryLevel=1/2/3/4/5` 的回應約 5 KB／84 KB／548 KB／1.66 MB／1.90 MB。`categoryCode=mech&categoryLevel=0` 回 881 個節點（`mech` 整棵子樹）。
- `parentCategoryCodeList` 是祖先路徑（由頂層往下，不含自己；頂層為 `[]`），前端用它組分類頁網址 `/vona2/mech/M0100000000/M0107000000/`。
- `parentCategoryCode`（`parentCategoryCode=M0100000000`）**不是有效篩選**：被忽略，回的是 9 個頂層分類（`childCategoryList` 為空）。
- `ancesterType` 只接受 `1`／`2`／`3`，其他值（含 `0`）回 HTTP 400 `{"errorList":[{"errorCode":"API000101","errorMessage":"ancesterType的數值不正確","errorParameterList":["ancesterType",["1","2","3"]]}]}`。前端列舉：`1`=NO_GET、`2`=GET_FROM_DIRECT_TOP_CATEGORY、`3`=GET_FROM_ALL_TOP_CATEGORY。`2` 時回傳的是「目標節點所屬頂層分類」的樹（`categoryCode=M0107000000&ancesterType=2&categoryLevel=2` 回 `mech`，內含 45 個節點，目標在深度 3）；`3` 回 9 個頂層分類，只有 `mech` 帶著含目標的子樹。僅要子分類時用 `1`（或省略）即可。
- 前端分類頁（`/vona2/[...categoryCode]` chunk，靜態讀碼）送的是：`categoryCode=<網址最後一段>`、網址只有一段時 `categoryLevel=0`＋`ancesterType=1`，否則 `categoryLevel=2`＋`ancesterType=2`。首頁選單則是 `ancesterType=1&categoryLevel=2&filterType=1&page=1&pageSize=30`。

**結論二：節點形狀**（觀察到）：`categoryCode`、`categoryName`、`departmentCode`、`parentCategoryCodeList`、`categoryImageUrl`、`categoryGroupImageUrl`（僅頂層／二層）、`specSearchFlag`（`"0"`／`"1"`）、`specSearchDispType`、`templateTypeList`、`childCategoryList`（遞迴，同形狀）、`displayOrder`、`promptDeliveryFlag`、`metaTagList`。外層另有 `totalCount`（根節點數）、`menuGroupList`、`specialNarrowingType`。

**結論三：最底層（葉）分類的判斷**（觀察到，對整棵 1827 節點樹統計）：
- 以「要求的深度已涵蓋到底」為前提，`childCategoryList` 為空即葉。要判斷某節點是否為葉，請求該節點時帶 `categoryLevel=2`（或 `0`）：若 `childCategoryList` 仍為空就是葉（`categoryLevel=1` 一定為空，不能用來判斷）。
- 全部 1437 個葉節點的 `specSearchFlag` 都是 `"1"`；`specSearchFlag="0"` 的 361 個節點一定不是葉；另有 29 個非葉節點的 `specSearchFlag` 也是 `"1"`（例：`M0112000000` 電纜線保護鏈架，子節點 `M0112010000`、`M0112020000`）。所以「`specSearchFlag="1"`」不等於葉。
- `series/search?categoryCode=<非葉>` 可用：會彙總所有子孫分類的系列（`M0107000000` -> `totalCount:122`，子分類 `M0107080000` 104 + `M0107090000` 14 + `M0107070000` 4），回應的 `categoryList` 是「子分類 facet」（`categoryCode`、`categoryName`、`seriesCount`），可當往下鑽的提示。`specList`／`seriesSpecList` 只在 `specSearchFlag="1"` 的節點出現（`M0107000000`（0）-> `specList` 為空；葉 `M0107080000` -> 19 個規格欄；`M0112000000`（非葉但 flag=1）-> 6 個規格欄）。`M0100000000` 彙總 `totalCount:1140`。

### 3.2 分類下的系列清單與 spec facet（curl 重播）

```bash
curl -s -G "https://api.tw.misumi-ec.com/api/v1/series/search" \
  --data-urlencode "applicationId=ea307357-5e68-4e20-bd01-8a3139ce03f0" --data-urlencode "lang=CHI" \
  --data-urlencode "categoryCode=M0104000000" --data-urlencode "page=1" --data-urlencode "pageSize=3" \
  --data-urlencode "brandModeFlag=0" --data-urlencode "sort=9" --data-urlencode "discontinuedProductFlag=0" \
  --data-urlencode "field=@search"
```
回應：`totalCount:117`，`seriesList[]`，`specList[]`（17 個規格欄，`specCode`、`specName`、`specType`）、`seriesSpecList[]`（每個規格的可選值：`specValue`、`specValueDisp`、`hiddenFlag`、`selectedFlag`、`displayOrder`）、`brandList[]`、`categoryList[]`、`cadTypeList[]`、`daysToShipList[]`、`stockItem`。

篩選：前端把網址的 `CategorySpec`（格式 `specCode::值1,值2` 用 Tab 分隔，`T.Pp` 函式，靜態讀碼）轉成「`<specCode>=<值1,值2>`」的 query 參數，另有 `brandCode`、`cadType`（1=2D、2=3D）、`daysToShip`、`cValueFlag`、`allSpecFlag=1`、`page`、`pageSize`。實測：加上 `00000285454=b&cadType=2&daysToShip=3` 後 `totalCount` 由 117 降為 38（curl）。

### 3.3 系列頁與型號展開（觀察到 E4/E5，curl 重播）

系列頁 URL：`/vona2/detail/<seriesCode>/`；完整型號：`?ProductCode=<型號>&HissuCode=<型號>`。前端呼叫：

| 用途 | 呼叫 |
|---|---|
| 系列詳情（規格 HTML、注意事項、CAD 旗標） | `GET api.tw/api/v1/series/search?seriesCode=<code>&pageSize=1&discontinuedProductFlag=0&brandModeFlag=0&field=@detail` |
| 型號列表＋規格欄（型號展開） | `GET api.tw/api/v1/partNumber/search?seriesCode=<code>&pageSize=60&specSortFlag=0&allSpecFlag=1&field=@search`，指定型號時加 `partNumber=<型號>`，縮小規格時加規格參數 |
| 同系列替代品／評論／FAQ／推薦 | `relatedPartNumber/search`、`relatedSeries/search`、`review/search`、`faq/search`、`categoryRecommend/search`、`purchaseRecommend/search`、`interestRecommend/search`、`unitLibrary/search`、`banner/search`（皆 GET，匿名可用） |
| 靜態檔（S3） | `https://s3.ap-northeast-2.amazonaws.com/tw.misumi-ec.com/PRD/cluster/common/substitute/all_user/seriescode/<seriesCode>/series.json` 與 `product.json`（替代品資料） |

`partNumber/search` 回應結構（觀察到 E3 request-161；`seriesCode=110300027150`）：

```json
{"totalCount":60,"completeFlag":"0","currencyCode":"TWD",
 "specList":[{"specCode":"00000285454","specCodeDisp":"C13","specName":"類型","specType":"1"}],
 "partNumberList":[{"partNumber":"LHFRW3","internalPartNumber":"LHFRW3","productCode":"LHFRW3","typeCode":"LHFRW",
   "innerCode":"MDM00000545243","innerName":"線性襯套","simpleFlag":"1","fixedType":"4",
   "minStandardDaysToShip":3,"maxStandardDaysToShip":99,"stockItemFlag":"0","volumeDiscountFlag":"0",
   "discontinuedProductFlag":"0","rohsFlag":"2",
   "cadTypeList":[{"cadType":"1","cadTypeDisp":"2D"},{"cadType":"2","cadTypeDisp":"3D"}],
   "specValueList":[{"specCode":"00000004087","specValue":"mig00000000018183","specValueDisp":"3"}, "..."]}],
 "partNumberSpecList":[{"specCode":"00000004087","specName":"内接圓徑 dr","specUnit":"φ","specValueList":[{"specValue":"...","specValueDisp":"...","hiddenFlag":"0","selectedFlag":"0"}]}],
 "cadIdList":["D1"],"daysToShipList":[...],"stockItem":{...}}
```

- 型號確定（configurator）：每選一個規格值就用新的 query 重呼 `partNumber/search`；規格值參數的形式、`completeFlag`、數值輸入欄已於 2026-11-12 實測，見 §3.3.1（原「**未知**：只靠規格值產生完整型號的最小參數集」已解答）。
- 非「simple」型號（`simpleFlag` 為 0、可變尺寸如 SFJ 的 `L` 尺寸）的數值輸入：`numericSpec`（在 `partNumberSpecList[]` 或 `alterationSpecList[]` 的項目內）帶 min／max／step，見 §3.3.1。
- 規格表也有 HTML 形式：`series/search ...@detail` 回應的 `specificationsHtml`、`productDescriptionHtml`（含 `<table>`），可直接當規格表文字來源。
- 上面 JSON 範例的 `"totalCount":60` 是當時頁面（pageSize=60）的觀察；今天以 `seriesCode=110300027150&pageSize=60&allSpecFlag=1&field=@search` 重播，`totalCount` 是 **1035**（符合條件的總型號數），`partNumberList` 只放前 60 筆（`pageSize` 上限）。`totalCount` 才是縮小範圍時要看的數字。

### 3.3.1 用規格值縮小範圍（觀察到（匿名 HTTP，2026-11-12））

以下全部以 base query `partNumber/search?applicationId=…&lang=CHI&seriesCode=110300027150&pageSize=60&allSpecFlag=1&field=@search` 為基礎，再附加參數。

**(a) 參數形式：`<specCode>=<specValue>`**（specCode、specValue 來自回應 `partNumberSpecList[].specCode`／`.specValueList[].specValue`；不是 `specList`，`specList` 只有欄位 metadata，沒有可選值）。

| 請求附加 | `totalCount` | 備註 |
|---|---|---|
| （無） | 1035 | `completeFlag:"0"` |
| `00000004087=mig00000000017876`（內接圓徑 dr=4） | 24 | 該值 `selectedFlag:"1"` |
| `00000004087=mig00000000017876,mig00000000017229`（dr=4 或 5） | 48 | 逗號 = 同欄位 OR；兩個值都 `selectedFlag:"1"` |
| `00000144101=a` / `00000144101=b` | 819 / 216 | 819+216=1035 |
| `00000145925=b&00000145925=a`（同名參數重複） | 1035 | 重複同名參數也是 OR（等同逗號） |
| `00000004087=…17876&typeCode=LHFRW` | 4 | 不同欄位之間 AND；回 LHFRW4／LHFRW4G／LHFRW4H／LHFRW4L |
| 上列再加 `jp000048431=mig00000000000679`（封入潤滑油=無） | 1 | `completeFlag:"1"`，型號 LHFRW4 |
| `typeCode=LHFRW` | 60 | `typeCode` 是虛擬規格欄：在 `partNumberSpecList` 內 `specCode:"typeCode"`，`specValue` 就是型式前綴（`LHFRW`、`LHFRWF`…，共 27 個） |
| `99999999=abc`（不存在的 specCode） | 1035 | 被忽略，不報錯 |

- **子值（`childSpecValueList`）**：父值可帶子值，例如 `00000145925` 的 `b`（有表面處理）底下 `00000145925.b!00008`（鍍低溫黑色鉻）。傳 `00000145925=00000145925.b!00008` -> 108 筆；傳父值 `00000144101=a` 時 `selectedFlag:"1"` 標在「葉」（子值 `00000144101.a!00010`），父值本身的 `selectedFlag` 仍是 `"0"`。沒有子值的值直接標在自己身上。
- **值要用代碼，不能用顯示文字**：`00000144101=鐵`（URL 編碼）-> 0 筆；`jp000006627=附密封` -> 0 筆；`jp000006627=mig00000000000671` -> 1008 筆。**例外**：`specViewType:"9"`（數值型欄位，如 `00000004087` dr）也接受「與 `specValueDisp` 完全相同的字串」，`00000004087=4` 等同 `=mig00000000017876`（24 筆，回應位元組數也相同）；`=04`、`=4.0`、`=3.5` 都是 0 筆。實作建議：一律用 `specValue` 代碼，顯示文字 -> 代碼用基礎回應（未縮小）的 `specValueList` 對照表自己轉換。
- **值不合法時沒有「列出可選值」的錯誤回應**：`00000004087=ZZZ` -> HTTP 200、`totalCount:0`、`partNumberList:[]`、沒有 `errorList`、任何值都沒有 `selectedFlag:"1"`；`partNumberSpecList` 仍完整列出所有欄位與所有值（`00000004087` 全部 15 個值 `hiddenFlag:"0"`，其他欄位的值全部 `hiddenFlag:"1"`）。所以「不合法」與「組合無零件」在 API 層無法區分，只能：先用未縮小的基礎回應建立「欄位 -> {顯示文字, 代碼}」表自行驗證，要列可選值時回傳基礎表（或縮小到前一步的 `hiddenFlag:"0"` 值）。
- **縮小後的回應仍列出被縮小欄位的全部可選值**：`specValueList` 長度不變（dr 一直是 15 個；`partNumberSpecList` 順序會把剛縮小的欄位移到最後）。每個值靠 `hiddenFlag` 表示「在其他已選條件下是否還有零件」：`hiddenFlag:"1"` 的值沒被移除，只是標記。被縮小欄位自己的 `hiddenFlag` 是「排除自己這個條件、只看其他欄位的條件」算出來的：`00000004088=mig00000000017877`（D=8）單選時，dr 只剩 `4` 可見（其他 14 個 hidden）、D 自己 15 個全可見；再加 `00000004087=…17876`（dr=4）後，D 自己只剩 `8` 可見。其他欄位的可選值確實跟著變：dr=4 後 `00000004089`（全長 L）14 個 hidden、只剩 23；`typeCode` 27 個中 21 個 hidden。
- `partNumber=<型號>` 也可縮小（`partNumber=LHFRW4` -> 1 筆、`completeFlag:"1"`；`partNumber=LHFRW` 前綴 -> 60 筆、`completeFlag:"0"`），但這種路徑**不會**把各欄位的值標成 `selectedFlag:"1"`（SFJ6-100 只有數值欄 L 的列表值被標記）。

**(b) 前端怎麼組（靜態讀碼，推論；與上面的行為一致）**：`_app` chunk 的 selector 把「目前回應」轉成下一次請求的參數：`partNumberSpecList` 每個欄位 -> `{<specCode>: [所有 selectedFlag==="1" 的 specValue（含子值）]}`；`alterationSpecList` 同理；有 `numericSpec.specValue` 的欄位（兩個清單都看）-> `{<specCode>: <數值字串>}`；另加 `cadType`（選中的 cadType 陣列）、`daysToShip`、`fixedInfo`（取自 `partNumberList`，`parametricUnit` 範本會刪掉；匿名實測**不帶也能得到完整型號**，目的未明）。請求序列化函式 `serializeParams`：陣列 -> `key=v1,v2`（每個值各自 `encodeURIComponent`，以字面逗號相接），所以逗號多值就是前端用的形式。`numericSpec` 欄位在分類頁篩選（`series/search`，見 §3.2）時用的是 `specValueDisp`（`S()` 函式中 `specViewType===SELECT_LIST && numericSpec` 時取顯示值），與上面「`specViewType:"9"` 接受顯示字串」一致。

### 3.3.2 數值輸入欄（alteration／可變尺寸）（觀察到（匿名 HTTP，2026-11-12））

**欄位位置**：`numericSpec` 物件在 `partNumberSpecList[]`（可變尺寸型號，如 L 長度）或 `alterationSpecList[]`（加工選項）的項目裡：

```json
{"specCode":"jp000000574","specName":"全長 L","specViewType":"9","specValueList":[],
 "numericSpec":{"hiddenFlag":"0","specValueRangeList":[{"minValue":50,"maxValue":200,"stepValue":1}]}}
```

- 輸入後回應在 `numericSpec` 多一個 `specValue`（字串，echo 輸入值）：`"numericSpec":{"hiddenFlag":"0","specValue":"100","specValueRangeList":[…]}`。
- `specValueRangeList` 是陣列，可有多筆（「二處平面」`SP100480190` 有兩筆範圍，推測一個輸入位置一筆；未驗證）。
- `specViewType:"9"` 是數值輸入欄；可同時有離散值 `specValueList`（SFJ 的 L 有 100／200／300…）或為空（SENAS 的 L）。

**請求形式：`<specCode>=<數值>`**（與離散規格同一種 query 參數）。

1. 系列 `110302032470`（SENAS3，`type/search?partNumber=SENAS3` 得；`completeType:"3"`）：base 回 `partNumberList[0].partNumber:"SENAS3-[50-200/1]"`、`simpleFlag:"0"`。
   - `jp000000574=100` -> `totalCount:3`，型號變成 `SENAS3-100`（`SENBS3-100`、`SENCS3-100`），`numericSpec.specValue:"100"`，`completeFlag:"0"`（還要選 `typeCode`）。
   - `jp000000574=100&typeCode=SENAS` -> `totalCount:1`、`completeFlag:"1"`、`SENAS3-100`（`simpleFlag:"0"`、`fixedType:"4"`、`minStandardDaysToShip:4`）。
   - 範圍邊界：`=50` 成功；`=30`（低於 min）、`=100.5`（不符 step）、`=abc` 都是 HTTP 200、`totalCount:0`、無 `errorList`，`numericSpec` 無 `specValue`。-> 客戶端要自己依 `specValueRangeList` 做 min／max／step 檢查。
   - `partNumber=SENAS3-100` 直接帶完整型號也行：`totalCount:1`、`completeFlag:"1"`、`numericSpec.specValue:"100"`。
2. 系列 `110302634310`（SFJ，`type/search?partNumber=SFJ6-100`）：`00000004019`（長度 L）同時有離散值與 `numericSpec`（10–1500/1）。`00000004019=100` -> 離散值 `mig00000000028431`（顯示 100）被標 `selectedFlag:"1"`，`numericSpec.specValue:"100"`，`totalCount:180`；`00000004019=123&typeCode=SFJ` -> 17 筆（`SFJ3-123`…`SFJ6-123`…），`completeFlag:"0"`（還沒選軸徑 D，`guideCount` 6／`maxGuideCount` 7）。
3. `alterationSpecList`：未確定完整型號時是 `[]`；帶 `partNumber=SFJ6-100`（完整）後出現 18 項（「追加1處平面 [FC]」、「[FC] A指定」、「變更L尺寸公差」…），每項有 `specCode`、`specName`、`specViewType`（`"4"` 列表／`"9"` 數值）、`specUnit`、`numericSpec`、`specValueList`、`selectedFlag`、`hiddenFlag`。
   - `partNumber=SFJ6-100&00000327985=10`（FC，範圍 2–30/1）-> `totalCount:1`，型號變 **`SFJ6-100-FC10`**，該項 `selectedFlag:"1"`、`numericSpec.specValue:"10"`，但 `completeFlag:"0"`（還缺 `[FC] A指定`）。
   - 再加 `00000327984=20`（A 指定，此時範圍變成 2–90/1，原本是 2–898/1）-> **`SFJ6-100-FC10-A20`**，`completeFlag:"1"`。範圍會隨其他輸入改變，每輸入一個值要重讀範圍。
   - A=500（超過 2–90）：伺服器仍組出 `SFJ6-100-FC10-A500`、`totalCount:1`，但 `completeFlag:"0"`，範圍顯示 2–898。-> 這裡**不能只看 `totalCount`，要看 `completeFlag`**。
   - **「缺依賴選項」與「依賴值被拒」在單一回應中無法區分**（觀察到（匿名 HTTP，2026-11-12），`partNumber=SFJ6-100` 為基礎）：

     | 附加 | 型號 | `completeFlag` | `guideCount`／`maxGuideCount` | `[FC] A指定`（`00000327984`） |
     |---|---|---|---|---|
     | `00000327985=10` | `SFJ6-100-FC10` | `"0"` | 7／7 | `selectedFlag:"0"`、無 `specValue`、範圍 2–90/1 |
     | 上列加 `00000327984=500` | `SFJ6-100-FC10-A500` | `"0"` | 7／7 | `selectedFlag:"1"`、`specValue:"500"`、範圍顯示 2–898/1 |
     | 上列改 `00000327984=20` | `SFJ6-100-FC10-A20` | `"1"` | 7／7 | `selectedFlag:"1"`、`specValue:"20"`、範圍 2–90/1 |

     三者都沒有 `errorList`；FC 都是 `selectedFlag:"1"`、`specValue:"10"`、範圍 2–30/1。其他 16 個加工選項在三者中都沒有值，`partNumberSpecList` 的 7 個欄位也都沒有 `selectedFlag:"1"`（`partNumber=` 路徑不標記，見 §3.3.1）；沒有任何欄位標示「必填」。A500 與 A20 的形狀相同，只差 `completeFlag` 與 A 顯示的範圍。被拒的依賴值所顯示的範圍（2–898）是不受 FC 限制的範圍，所以拿縮小回應的範圍檢查攔不到；拿掉該值、保留其他輸入的回應（第一列）才顯示真正的範圍 2–90。
   - 低於 min（`00000327985=1`，min 2）：被靜默忽略，型號維持 `SFJ6-100`、`completeFlag:"1"`、無 `specValue`。注意這和第 1 點（`partNumberSpecList` 內的數值欄越界 -> `totalCount:0`）行為不同，客戶端同樣要自行檢查範圍並比對回應型號是否真的含輸入。
   - 清單型加工選項（`specValueList` 有值、`numericSpec.specValueRangeList` 為空，例如 `00000328000` 變更L尺寸公差，唯一的值 `mig00000009001444`／LKC）（匿名 HTTP，2026-11-12，帶 `partNumber=SFJ6-100`）：
     | 附加 | 型號 | `completeFlag` | LKC 值的 `selectedFlag` | 選項本身的 `selectedFlag` |
     |---|---|---|---|---|
     | `00000328000=mig00000009001444` | `SFJ6-100-LKC` | `"1"` | `"1"` | `"1"` |
     | `00000328000=mig00000000000000`（不存在的代碼） | `SFJ6-100` | `"1"` | `"0"` | `"0"` |
     | `00000328000=LKC`（顯示文字） | `SFJ6-100` | `"1"` | `"0"` | `"0"` |
     | 第一列再加 `00000327985=10` | `SFJ6-100-LKC-FC10` | `"0"` | `"1"` | `"1"` |

     不接受的值被靜默忽略（沒有 `errorList`、型號不變），套用時值與選項都標 `selectedFlag:"1"` 且型號加上選項字尾。這次沒有觀察到 `hiddenFlag:"1"` 的清單型加工值。

### 3.3.3 `completeFlag` 何時為 `"1"`（觀察到（匿名 HTTP，2026-11-12）；定義為推論）

- 觀察：`completeFlag:"1"` 時 `guideCount == maxGuideCount`（全部欄位都已決定）。LHFRW：`dr=4&typeCode=LHFRW` -> 4 筆、`guideCount` 12／`maxGuideCount` 13、`completeFlag:"0"`；再選 `jp000048431=無` -> 1 筆、13／13、`"1"`。`partNumber=LHFRW4`、`partNumber=SENAS3-100`、`partNumber=SFJ6-100` 也都是 `"1"`。
- 推論：`maxGuideCount` = `partNumberSpecList` 項目數減 1（`typeCode` 不算）：LHFRW 14->13、SENAS 4->3、SFJ 8->7、C-MLG7 9->8（皆吻合）；`guideCount` = 已決定（選中，或在其他條件下只剩一個可見值）的欄位數（`dr=4` 的 24 筆時算出 9，與回應吻合）。base（沒選）時 `guideCount` 為 0。
- **`totalCount:1` 不等於完整**：`partNumber=SFJ6-100&00000327985=10` -> `totalCount:1` 但 `completeFlag:"0"`（alteration 還缺值）；`…&00000327984=500`（越界）同樣 `"0"`。`guideCount == maxGuideCount` 也不等於完整：上列兩種情況都是 7／7（觀察到，2026-11-12，見 §3.3.2 的表），`guideCount` 只計 `partNumberSpecList` 的欄位，不反映加工選項。要判斷「這是可下單的完整型號」請以 `completeFlag:"1"` 為準，並確認 `partNumberList[0].partNumber` 不含 `[min-max/step]` 範本字樣。

## 4. 單一型號價格、數量折扣、出貨天數（Q3）

**觀察到（E4/E5）：** 未登入時網頁表格的單價顯示 `- ( - )`，E4／E5 中也沒有任何價格 API 請求。前端對「未登入」不發價格請求。

**curl 重播（無 REA Evidence ID）：** 價格微服務本身不要求登入。

```bash
curl -s -X POST "https://api-tw.misumi-ec.com/price-delivery-calculation/v1/sales-price-delivery/check" \
  -H "Content-Type: application/json" -H "X-Client-Program: TW_EC" -H "X-Language-Code: CHI" \
  -d '{"detailList":[{"inputProductCode":"LHFRW3","qty":1,"brandCode":"MSM1"}]}'
```
回應（節錄，HTTP 200，匿名，無 cookie、無 token）：

```json
{"ccyCode":"TWD","errorMessageList":[],"detailList":[{"lineNumber":1,"qty":1,
 "product":{"inputProductCode":"LHFRW3","brandCode":"MSM1","seriesCode":"110300027150","productName":"線性襯套",
            "soUnitQty":1,"minSoQty":1,"stockFlag":"0","unitWeight":"8","weightUnit":"g"},
 "salesPrice":{"salesUnitPrice":"504","salesUnitPriceIncludingTax":"529","salesAmount":"504","taxRate":"5.00",
               "salesUnitPriceBeforeDiscount":"504"},
 "leadTime":{"actualShippingDays":3,"earliestShippingDays":3,"catalogDays":3,"vsd":"2026-11-16","crd":"2026-11-17"},
 "trade":{"orderableQty":43,"immediateShippableQty":0,"sameDayShippableQty":0,"shippingPlantCode":"00T2"},
 "errorMessageList":[]}]}
```
- 多筆／多數量：`detailList` 可放多筆。實測同一型號 `qty=10` → 單價 504；`qty=100` → 單價 413（數量折扣），但同時回 `errorMessageList`：`0552 調整庫存數`、`0523 超過可訂購數量`，且 `leadTime` 為空。所以數量折扣階梯要用多個 qty 探測；沒有單獨的「階梯價」API 被觀察到。
- 無效型號：回 `errorMessageList: [{"code":"2737","message":"無此型號規格。"}]`，整體仍 HTTP 200（curl 重播，未記錄在頂層還是那一筆）。
- 無效型號（觀察到（匿名 HTTP，2026-11-12），`SFJ6-99999X`、`brandCode: MSM1`、`qty 1`）：那一筆的 `errorMessageList` 是代碼 `CE7067`、訊息「無此型號規格。」、origin `ps`；頂層 `errorMessageList` 為空；沒有 `2737`。所以「無此型號」至少有 `2737` 與 `CE7067` 兩個代碼。
- `SFJ6-100`（`qty=1`）：單價 73（含稅 77）、`actualShippingDays` 4、`orderableQty` 500。
- 回應的 `Set-Cookie` 含 Akamai `_abck`、`bm_sz`（見 §7），但沒有擋下請求。
- 匿名價格是**定價（標準價）**，不是客戶價：登入後同一個 API 對同一型號回客戶價與折扣（觀察到（CDP 錄製，2026-11-12），見 §5.6.3）。前端不對匿名者顯示它，使用上要注意這是「網站未對匿名公開」的資料（條款見 §8）。

標準出貨天數（不需價格 API）：`series/search`／`partNumber/search`／`type/search` 回應的 `minStandardDaysToShip`／`maxStandardDaysToShip`／`stockItemFlag`。

其他價格相關微服務路徑（靜態讀碼，推論，未呼叫）：`/price-delivery-calculation/v1/partial-delivery/check`、`/lead-time-product-inquiry/v1/lead-time-product-inquiry/count|request`、`/master-management/v1/calendar/search`、`/customer/v1/customerinfo/get`、`/billing/v1/customerbillto/get`。

**`brandCode` 是否必要（觀察到（匿名 HTTP，2026-11-12））：** 同一天以匿名 HTTP 送出兩個價格請求，比較數量 1 那一筆（只探測 `SFJ6-100` 一個型號）。
- 請求 A：`SFJ6-100` 帶 `brandCode: MSM1`，數量 1、10、1000 三筆（錄為 `price_check_sfj6_100_list.json`）。
- 請求 B：`SFJ6-100` **不帶** `brandCode`，數量 1 一筆（錄為 `price_check_sfj6_100_no_brand.json`）。
- 結果：請求 B 的數量 1 那一筆與請求 A 的數量 1 那一筆逐欄相同（`salesPrice` 單價 73、含稅單價 77、小計 73、折扣前單價 73；`leadTime.actualShippingDays` 4；`trade.orderableQty` 500；`errorMessageList` 皆為空）。兩次回應的 `product.brandCode` 都是 `MSM1`，頂層除時間戳外相同。
- 結論：對這個型號，不帶 `brandCode` 時 MISUMI 由型號推得品牌，價格與帶 `brandCode` 時相同。只觀察了一個型號、一次比較；其他型號與其他品牌是否相同未確認。網站的價格請求一律帶 `brandCode`；本專案的探測結果不改變「呼叫端沒給品牌時先以型錄取得 `brandCode`」的行為。

## 5. CAD 下載流程（重點）

### 5.1 觀察到：哪一步被擋（E5）

在完整型號頁（`?ProductCode=LHFRW3&HissuCode=LHFRW3`）點「下載CAD檔案」按鈕：**沒有任何 HTTP 請求**，前端直接跳出「登入/註冊新會員」對話框，文字「下載CAD檔案，詢價，訂購等服務須註冊會員。」（E5 最後一步 accessibility）。也就是說被擋的位置是**前端的登入檢查**（`U.CP(dispatch)()` 後 `U.Mb(state)` 為 false → 回傳 `UNAUTHENTICATED` → 開登入視窗，靜態讀碼 chunk `300.*.js`）。

這個登入檢查的底層是 `GET api.tw/api/v1/auth/check`；未登入時回 **HTTP 400**（E2 首頁就會打）。

直接 curl 打 CAD 資訊 API（匿名，唯讀）：

```bash
curl -s -G "https://api.tw.misumi-ec.com/api/v1/cad/download" \
  --data-urlencode "applicationId=ea307357-5e68-4e20-bd01-8a3139ce03f0" --data-urlencode "lang=CHI" \
  --data-urlencode "seriesCode=110300027150" --data-urlencode "partNumber=LHFRW3" --data-urlencode "cadId=D1"
# HTTP 400
{"errorList":[{"errorCode":"API000100","errorMessage":"須符合sessionId","errorParameterList":["sessionId"],"fieldList":["sessionId"]}]}
```
所以伺服器端也擋：缺 `sessionId` 回 400 `API000100`。

### 5.2 靜態讀碼（推論）：登入後的下載流程

> 本節是登入前的靜態讀碼結果。實測的結果見 §5.6；兩者不同時以 §5.6 為準（RapidDesign、CADENAS、SMC 的 WEB2CAD 已端到端驗證；SINUS 未驗證）。

下載按鈕流程（chunk `300.14528d3b095c48db.js`、`5656-*.js`，函式 `eM`）：

1. 檢查登入（`/api/v1/auth/check`）。
2. 價格檢查：`POST api-tw/price-delivery-calculation/v1/sales-price-delivery/check`（結果會連同 CAD 一起放進下載表單）。
3. 取 CAD 資訊：`GET api.tw/api/v1/cad/download?seriesCode=&partNumber=&cadId=`（`cadId` 來自 `partNumber/search` 的 `cadIdList`，如 `D1`、`D2`）。回應有 `cadSiteType` 與格式清單（`fileTypeList`、`otherFileTypeList`）、`dynamic3DCadList[].parameterMap`（SINUS 用）、Cadenas 的 `cadenasResolveUrl`／`cadenasCgi2PviewUrl`／`cadenasPloggerUrl`。`cadSiteType` 列舉：`0` NONE、`1` CADENAS、`2` WEB2CAD、`3` MEX、`4` SINUS、`5` CADENAS_TCR、`6` CIMSOURCE、`7` RAPIDDESIGN。
4. 依 `cadSiteType` 分三條：
   - **SINUS（4）**：`POST https://mex.misumi-ec.com/sinus/api/v1/cad/download`，body `{"partNumberList":[{"customer_cd","language","partNumber","seriesCode","brdCode","typeCode","SYCD","domain","environment","dl_format","specValueList","alterationSpecList"}]}`；回 `{status:"201", path}`，`path` 是下載路徑。再由前端 POST 表單到 `https://tw.misumi-ec.com/vona2/pdf_generate/product_info/<型號>/`（欄位 `productInfoParam`，含價格結果、`cadDownloadUrl`、`cadType`、`cadVersion`）。
   - **CADENAS（1、5）**：用隱藏 iframe 打 `cadenasResolveUrl`（query：`pn`、`ec_loc`、`gc_wos`、`ge_sdm`、`language`、`location`、`ge_location`、`prj`、`url`），取得 `mident` 後打 `cadenasCgi2PviewUrl`（query：`cgiaction`、`downloadflags`、`firm=misumi`、`language`、`format`、`part`、`ok_url`），完成後回呼 `...cadenasDownloadCallbackPath?xmlfile=...`。第三方是 CADENAS PARTcommunity（`https://misumi-configurator.partcommunity.com`，3D 預覽 iframe 的 postMessage origin）。
   - **RAPIDDESIGN（7）**（本次兩個測試型號 `LHFRW3`、`SFJ6-100` 都是這種，`cad/preview` 回 `"cadSiteType":"7"`）：`POST https://tw.misumi-ec.com/vona2/pc/system/api/cadFormatList/`（取格式清單）→ `POST .../cadDownload/` `{"brandCode","productCode","formatType","userId"}` → 回 `{"outPutPath"}`（快取命中）或 `{"receptionCode"}` → 輪詢 `POST .../cadSupplyInquiry/` `{"request_code":"<receptionCode>"}`，首次等 5 秒、之後每 2 秒，回 `{"status":"1","processing_status":"1","outPutPath":"<下載 URL>"}` 即完成，`processing_status:"0"` 為失敗。這三個是 Next.js 同源 API 路由（回應 header `Server: Vercel`，`X-Matched-Path: /api/cadDownload`），再由伺服器端轉到 `rd-jp-cadapi.misumi-ec.com`。
5. 前端會寫 `POST api.tw/api/v1/cadLog/add`（下載紀錄）；下載歷史頁 `/mypage/cad`。

### 5.3 可選格式清單 API（curl 重播，**匿名可用**）

```bash
curl -s -X POST "https://tw.misumi-ec.com/vona2/pc/system/api/cadFormatList/" \
  -H "Content-Type: application/json" -H "Origin: https://tw.misumi-ec.com" \
  -H "Referer: https://tw.misumi-ec.com/vona2/detail/110300027150/" -A "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/157.0.0.0 Safari/537.36" \
  -d '{"brandCode":"MSM1","productCode":"LHFRW3"}'
```
```json
{"formatlist":[
 {"format":"SW","display":"SOLIDWORKS(>=2016)","type":"3D","order":"1"},
 {"format":"STEP_AP203","display":"STEP(AP203)","type":"3D","order":"2"},
 {"format":"STEP_AP214","display":"STEP(AP214)","type":"3D","order":"3"},
 {"format":"Parasolid_Binary_19.1","display":"Parasolid(x_b)","type":"3D","order":"4"},
 {"format":"Parasolid_Text_19.1","display":"Parasolid(x_t)","type":"3D","order":"5"},
 {"format":"ACIS","display":"ACIS","type":"3D","order":"6"},
 {"format":"IGES","display":"IGES","type":"3D","order":"7"},
 {"format":"Creo_Parametric","display":"ProE(>=20)/CREO Parametric(>=1)","type":"3D","order":"8"},
 {"format":"3DPDF","display":"PDF (3D View)","type":"3D","order":"9"},
 {"format":"CATIA","display":"CATIA V5","type":"3D","order":"10"},
 {"format":"Inventor","display":"Inventor","type":"3D","order":"11"},
 {"format":"NX","display":"NX","type":"3D","order":"12"},
 {"format":"SolidEdge","display":"SolidEdge","type":"3D","order":"13"},
 {"format":"DXF","display":"DXF","type":"2D","order":"14"},{"format":"DWG","display":"DWG","type":"2D","order":"15"}]}
```
也就是 `formatType` 候選值：`SW`（SOLIDWORKS 2016 以上）、`STEP_AP203`、`STEP_AP214`、`Parasolid_Binary_19.1` 等。格式名稱與前端 `cadDownload` 的 `formatType` 欄位相同（靜態讀碼，推論）。「版本」欄（`cadVersion`）只在 Cadenas／SINUS 路徑（`versionList`）出現；RapidDesign 路徑沒有版本欄。

### 5.4 匿名可走的路徑（結論）

- **格式清單**：匿名可取（§5.3）。
- **`GET api.tw/api/v1/cad/preview?seriesCode=&partNumber=&cadId=`**：匿名可用，回 `{"dynamic3DCadPreviewList":[{"parameterMap":{"cadGenerationTime":"5"}}],"cadSiteType":"7"}`（curl，LHFRW3 與 SFJ6-100 皆同）。可用來判斷某型號有沒有 3D CAD 與用哪種 CAD 服務。
- **3D 預覽頁**：完整型號頁按「3D預覽」會開新頁 `https://tw.misumi-ec.com/vona2/3dpreview/?brandCode=MSM1&seriesCode=..&partNumber=LHFRW3&cadId=D1&cadDownloadButtonType=1&completeFlag=1&moldExpressType=&brandName=..&seriesName=..&seriesImage=..&misumiOrVona=misumi&topCategoryCode=mech&userCode=`，匿名可開（E6，頁面載入 3dpreview chunk 與 blob 資源）。靜態讀碼顯示 RapidDesign 預覽會以 `formatType:"STL"` 呼叫 `cadDownload`，拿到 `outPutPath` 後用 `https://rd-jp-preview.misumi-ec.com/Web3DViewer/Web3DViewer.html?stlURL=<outPutPath>` 顯示。我用 curl 匿名打 `cadDownload`（`formatType:"STL"`，有／無 `userId` 欄位各一次）都回 `{"status":"5"}`，沒有 `outPutPath`／`receptionCode`。`status:"5"` 是缺少 `userId` 時的回應（觀察到（CDP 錄製，2026-11-12），見 §5.6.5）。直接開 3dpreview URL（少了 `seriesName` 等參數，E7）顯示 Error 500，所以我沒有觀察到預覽成功載入模型的完整網路序列。
- 我**沒有**嘗試用匿名請求呼叫 `cadDownload`／`cad/download` 去產生 STEP／SolidWorks 檔，因為 UI 與 API 都明確把它放在登入後，嘗試繞過不屬於「觀察到需要登入為止」。能否匿名下載 STEP：**未知**（UI 路徑：不行；`cad/download` API：不行，400 `API000100`）。

### 5.5 登入與 token（靜態讀碼，推論）

> 本節是登入前的靜態讀碼結果。登入 API、續期 API、token 的身分與效期已在 §5.6.1–5.6.2 實測確認。

- 登入：`POST https://api.tw.misumi-ec.com/api/v1/auth/login`，body `{loginId, password}`（欄位最大長度 128）。回應含 `sessionId`、`userCode`、`refreshTokenHash`、`createCookieUrlList`（跨網域 SSO cookie 設定用）。錯誤碼 `API000100`、`API001100` 為帳密錯誤。
- 前端把 `sessionId` 存成 cookie `GACCESSTOKENKEY`（domain `.misumi-ec.com`，365 天，但實際效期看下一行）、`refreshTokenHash` 存成 `GREFRESHTOKENHASH`、到期時間存成 `ACCESS_TOKEN_EXPIRATION`。到期時間 = 登入時刻 + **1 小時**（`moment().add(1,'hour')`）。
- 之後每個請求帶：型錄 API → query `sessionId=<access token>` 加 header `Authorization: Bearer <access token>`、`X-Client-Program: TW_EC`、`X-Language-Code: CHI`；微服務 API → 同樣 header。所以答案是「**Bearer token（同時也放 query 的 sessionId）**，token 存在 cookie 但請求不靠 cookie」。
- 續期：到期前 300 秒內，`POST https://tw.mauth.misumi-ec.com/api-auth-v2/auth/api/token/refresh`，`Content-Type: application/x-www-form-urlencoded`，body `refreshTokenHash=<hash>`；靜態讀碼記為回 `{refreshTokenHash, accessTokenKey, expiresIn}`，**這個鍵名已被實測取代**：實際回應的鍵是 snake_case，效期 `expires_in` 是到期時刻的 Unix 時間戳（秒），不是剩餘秒數（§5.6.1）。失敗且 HTTP 400 時清掉 cookie 代表登出。refresh token 本身的效期**未知**。
- `POST /api/v1/auth/logout`、`GET /api/v1/auth/check?sessionId=` 為其他認證端點。
- 沒有觀察到 CSRF token。（E2/E5 的請求 header 名稱列表中沒有 csrf 類欄位；cookie 值依 REA 規則不保留。）

### 5.6 登入後實測（觀察到（CDP 錄製，2026-11-12））

本節全部是 2026-11-12 登入狀態下以 CDP 腳本錄製，或同日以 curl 重播的結果。不是 REA Evidence。所有使用者識別值已換成代號。

#### 5.6.1 登入與續期 API 可用一般 HTTP 呼叫

- 登入：`POST https://api.tw.misumi-ec.com/api/v1/auth/login?applicationId=<applicationId>&lang=CHI`，JSON body `{"loginId":"...","password":"..."}`。用假帳號測試，帳密錯誤時回 HTTP 400：
  ```json
  {"errorList":[{"errorCode":"API001100","errorMessage":"輸入的ID及密碼不正確。"}]}
  ```
  沒有被 Akamai 擋下（回應是 JSON，不是 403 HTML）。
- 續期：`POST https://tw.mauth.misumi-ec.com/api-auth-v2/auth/api/token/refresh`，form body `refreshTokenHash=<hash>`。用假 hash 測試回 HTTP 400 `{"error":"invalid_token"}`，可用一般 HTTP 呼叫。refresh token 本身的效期仍未知。
- 續期成功的回應形狀（觀察到（live，2026-11-13 約 06:49 UTC））：保存的 session 閒置約 1 小時、已在 06:41 到期後，`get_login_status` 觸發續期，回 **HTTP 200**，JSON 本文頂層的鍵是 `access_token`、`access_token_key`、`expires_in`、`refresh_token`、`refresh_token_hash`（只記鍵名稱，值沒有記錄）。也就是續期**成功**，鍵名是 snake_case，不是 §5.5 靜態讀碼的 camelCase。同一天稍早一次「200 而沒有 `accessTokenKey`」的 live 失敗是同一個誤讀：當時的程式只找 camelCase 的鍵。
- 續期回應各欄的意義（觀察到（live，2026-11-13 約 14:36 UTC，以 misumi-mcp 的續期路徑強制續期三次，三次都成功））：
  - `access_token_key` 是之後請求用的 session 值：續期後以它呼叫 `auth/check` 被接受。
  - `refresh_token_hash` 是下一次續期要送的 hash：以前一次續期回傳的這個值再續期，同樣成功。
  - `expires_in` 是 JSON 整數，意義是**到期時刻的 Unix 時間戳（秒）**，不是剩餘秒數：換算後等於續期當下加約 1 小時，與 §5.6.2 的 cookie `ACCESS_TOKEN_EXPIRATION`（unix 秒數，登入時刻 + 1 小時）一致。
  - 只記鍵名稱與判斷結果，token、hash 與時間戳的值都沒有記錄。
- 時間戳換算後的確認（觀察到（live，2026-11-14，以改為時間戳解讀後的 misumi-mcp 強制續期兩次，兩次都成功））：續期回應帶 `Date` 標頭；`expires_in` 以 `Date` 為基準換算的效期約 60 分鐘，兩次都沒有記「改用預設效期」的 WARNING，也沒有其他續期 WARNING。

#### 5.6.2 token 的身分與效期

- 型錄 API 的 query `sessionId`、cookie `GACCESSTOKENKEY`、價格 API 的 `Authorization: Bearer` 值，三者是**同一個值**（448 字元）。
- cookie `ACCESS_TOKEN_EXPIRATION` 是 unix 秒數，約等於登入時刻 + 1 小時。
- 其他 cookie：`GREFRESHTOKENHASH`（128 字元，refresh token）、`msm_usercd`（8 字元，等於 `userCode`）。
- `GET api.tw/api/v1/auth/check?sessionId=<sessionId>` 在登入狀態回：
  ```json
  {"sessionStatus":"3","userCode":"<userCode>","permissionList":[]}
  ```

#### 5.6.3 價格：登入 vs 匿名

同一個端點 `POST https://api-tw.misumi-ec.com/price-delivery-calculation/v1/sales-price-delivery/check`。登入時的 header：`Authorization: Bearer <sessionId>`、`X-Client-Program: TW_EC`、`X-Language-Code: CHI`。body：

```json
{"detailList":[{"inputProductCode":"LHFRW3","brandCode":"MSM1","qty":1}],"useSlideFlag":"1"}
```

登入時的回應（節錄，去識別化）：

- `customer`：`{customerCode: "<customerCode>", customerName: "<customerName>"}`，在**頂層**，與 `detailList` 同一層（每一筆裡沒有 `customer`）
- `salesPrice.salesUnitPrice` 479，`salesUnitPriceBeforeDiscount` 504
- `discount`：`discountRate "95.00"`、`discountAmount 25` 等，在每一筆的 `salesPrice.discount` 下

位置的確認（觀察到（瀏覽器開發者工具，2026-11-14，登入狀態，型號 `MGCLB12-10`，數量 1））：

- 頂層：`receiveDateTime`、`acceptDateTime`、`ccyCode "TWD"`、`customer {customerCode, customerName}`、`errorMessageList`、`warningMessageList`、`infoMessageList`、`detailList`。
- `detailList[0].salesPrice`：`salesAmount`、`salesAmountIncludingTax`、`salesUnitPrice`、`salesUnitPriceIncludingTax`、`salesUnitPriceBeforeDiscount`、`salesUnitPriceBeforeDiscountIncludingTax`、`taxRate "5.00"`、`taxAmount`、`specialFreight*`，以及 `discount {discountRate "95.00", discountAmount, discountAmountIncludingTax, couponApplicableFlag, productCustomerDiscountType}`。數值都是字串。該筆本身沒有 `discount`。
- `detailList[0].infoMessageList` 有 `{code: "NPC02G", message: "This item is available at a special discount for this company"}`，表示這一筆套用了公司的特別折扣；另有 `origin: "sub2"` 的規格訊息。
- `detailList[0].availableSlideList`：依數量區間的單價，例如 `{minQty 1, maxQty 4, ...}`、`{minQty 5, maxQty 20, ...}`，最後一段只有 `minQty`。
- `leadTime`：`actualShippingDays 3`、`earliestShippingDays`、`catalogDays`、`vsd`、`crd`
- `product`：`seriesCode`、`productName`、`stockFlag`、重量等

匿名呼叫同一型號回 504，等於登入回應的 `salesUnitPriceBeforeDiscount`。**結論：匿名價格是定價（標準價），登入價格是客戶價，可能含折扣。**

#### 5.6.4 CAD 下載的共同步驟（登入狀態，系列頁「下載CAD檔案」按鈕）

1. `GET api.tw/api/v1/cad/termsOfUse?...&seriesCode=&partNumber=&cadId=` → `{"termsOfUseTypeList":["1","7"]}`。之後 UI 顯示 MISUMI「CAD資料・簡易圖面資料使用規範」對話框，有「同意」「不同意」與「從下次開始不顯示」。
2. `GET api.tw/api/v1/cad/download?sessionId=&seriesCode=&partNumber=&cadId=` → `{fixed2DCadList:[{fileName,url}], fixed3DCadList:[], cadSiteType, dynamic3DCadList:[{parameterMap}], fileTypeList, otherFileTypeList}`。
   - **`fileTypeList` 的形狀**（觀察到（live 診斷，2026-11-13），CADENAS `MGCLB12-10`、`cadId` `D1`）：`[{"type": "2D"|"3D", "formatList": [<組>, ...]}]`。每一組是 `{"label": <格式名稱>, "versionList": [{"label": <版本說明>, "format": <送給 CAD 服務的代碼>}, ...]}`；只有一種代碼的格式是 `{"label", "format", "versionList": []}`（組本身帶 `format`）。版本項目是物件，沒有 `version` 欄位。3D 的節錄：
     | 組 `label` | 選項（`label` → `format`） |
     |---|---|
     | `SolidWorks®` | `(Macro) >=2001+` → `SW_MAC`；`(Native) >=2015` → `SOLIDWORKS` |
     | `STEP` | `AP203` → `STEP-2.03`；`AP214` → `STEP-2.14` |
     | `IGES` | 組本身 `format: "IGES"`，`versionList` 為空 |
     | `SAT V7` | 組本身 `format: "SAT-700"` |
     | `Parasolid` | `Binary V15` → `XB-90`；`Text V15` → `XT-90` |
     | `Catia®`、`NX®`、`Autodesk Inventor®`、`Solid Edge®`、`Creo Parametric` | 各版本一個代碼（例：`CATV5MAC`、`CATIAV5`、`UG3DNX2312`、`AIS2024`、`SE_3D_2024`、`CREO11`） |
     
     2D 有 `DWF`、`DWG`、`DXF` 各版本；`otherFileTypeList` 另有圖片等格式（例 `Animated GIF`）。所以 MISUMI 網站對 CADENAS 的「SolidWorks (Native)」送出的是 `SOLIDWORKS`（§5.6.6 已確認有效），STEP AP214 是 `STEP-2.14`（本專案目前送 `STEP-AP214`，§5.6.6 已確認有效；`STEP-2.14` 沒有對 cgi2pview 單獨驗證）。同一個型號的 `parameterMap` 帶 `prj`（`/metric/34_cylinders/mgclf_asmtab.prj`）、`cadName`、`loggedin: "1"`、`cadenasResolveUrl`、`cadenasCgi2PviewUrl` 等，與 §5.6.6 第 1 點一致。
3. `cadId` 來自 `partNumber/search`（帶 `partNumber=<完整型號>`）回應最上層的 `cadIdList`（例如 `"D1"`、`"D7"`、`"F1"`）。
4. 依 `cadSiteType` 分流（§5.6.5–5.6.8）。

#### 5.6.5 RapidDesign（`cadSiteType` 7）：端到端已驗證

- 格式選單的值：`DXF`、`DWG`、`SW`（SOLIDWORKS >= 2016）、`CATIA`、`Inventor`、`NX`、`SolidEdge`、`STEP_AP203`、`STEP_AP214`、`Parasolid_Binary_19.1`、`Parasolid_Text_19.1`、`ACIS`、`IGES`、`Creo_Parametric`、`3DPDF`。
- 按「資料產生」→ `POST https://tw.misumi-ec.com/vona2/pc/system/api/cadDownload/`：
  ```json
  {"brandCode":"MSM1","productCode":"LHFRW3","formatType":"SW","userId":"<userCode>"}
  ```
  - 快取命中：`{"status":"1","receptionCode":"GC_TIW_<userCode>_<ms>","outPutPath":"https://rd-jp-caddata.misumi-ec.com/prod/CadSupplyGC/MSM1/<n>/<base64 型號>/SW/LHFRW3_SOLIDWORKS.zip"}`
  - 快取未命中（例如 `STEP_AP214`）：`outPutPath` 為 `""`，接著輪詢 `POST .../cadSupplyInquiry/` `{"request_code":"<receptionCode>"}` → `{"status":"1","processing_status":"1","outPutPath":".../STEP/LHFRW3_STEP.zip"}`，數秒內完成。
- `outPutPath` 是 S3（回應 `Server: AmazonS3`），不需認證即可下載。SW 的 zip 內含 `LHFRW3.SLDPRT`（約 167 KB）。
- 不帶 cookie 的 curl 也能呼叫 `cadDownload`／`cadSupplyInquiry`：伺服器只看 `userId`；沒有 `userId` 時回 `{"status":"5"}`。
- 下載後頁面會 `POST api.tw/api/v1/cadLog/add`（下載歷史；body 含 `productId`、`partNumber`、價格、`cadFormat`、`fileName` 等）。
- **`cadLog/add` 的完整 body（觀察到（瀏覽器開發者工具，2026-11-14，登入狀態，CADENAS `MGCLB12-10`，SolidWorks (Macro)，數量 1；去識別化））**：網站在 **CADENAS** 下載後也會寫這筆紀錄。

  ```json
  {"prjPath": "/metric/34_cylinders/mgclf_asmtab.prj",
   "productId": "110300364370", "productType": "",
   "productPageUrl": "https://tw.misumi-ec.com/vona2/detail/110300364370/?ProductCode=MGCLB12-10",
   "productImgUrl": "//content.misumi-ec.com/image/upload/v1/p/jp/product/series/110300364370/110300364370_001.jpg",
   "productName": "附導桿氣壓缸", "partNumber": "MGCLB12-10", "innerCd": "<ginnerCode>",
   "amount": 1, "unitPrice": <數字>, "catalogPrice": <數字>, "totalPriceWithTaxes": <數字>,
   "stoke": "", "pack": "", "currencyCode": "TWD", "makerCd": "MSM1", "days": "5天",
   "makerName": "MISUMI", "campaignEndDate": "",
   "siteId": "ea307357-5e68-4e20-bd01-8a3139ce03f0",
   "cadFilename": "PARTserver2<yyyymmddhhmmss…><hex>.zip",
   "fileName": "MGCLB12-10_SolidWorks_(Macro)_=2001+_20261114.zip",
   "cadType": "3D", "cadFormat": "SW_MAC", "cadSection": "PT"}
  ```

  - 欄位來源（推論，依值比對）：`productId` 是系列代碼；`productName` 是系列名稱（不是價格回應的 `productName`「導桿氣壓缸」）；`innerCd` 是價格回應該筆的 `product.ginnerCode`；`unitPrice`／`catalogPrice`／`totalPriceWithTaxes` 是數量 1 的 `salesUnitPrice`／`salesUnitPriceBeforeDiscount`／`salesUnitPriceIncludingTax`，送**數字**；`days` 是 `"<actualShippingDays>天"`；`makerCd`／`makerName` 是品牌；`siteId` 是公開的 `applicationId`（§1）；`cadFormat` 是 `cad/download` 的 `fileTypeList` 選項代碼（§5.6.4）；`prjPath` 是 CADENAS 的專案路徑；`cadFilename` 是 CADENAS 產生的 zip 名稱，`fileName` 是網站給使用者的下載檔名。
  - `stoke`、`pack`、`productType`、`campaignEndDate` 在這次是空字串；`cadSection "PT"` 的意義未知。
  - 回應的內容、哪些欄位是必要的、伺服器是否接受較少欄位的 body，都未觀察。RapidDesign 與 SMC 下載後的 body 未觀察。

#### 5.6.6 CADENAS（`cadSiteType` 1）：端到端已驗證（觀察到（匿名 HTTP，2026-11-12））

以下全部不需登入、不需 cookie。主機一律是 `https://misumi-configurator-jp.partcommunity.com`（下稱 `PC`）。三個樣本 `MGCLB12-10`（系列 `110300364370`）、`C-VUF5-15`（`110310295199`）、`C-UH4-5`（`110310295289`）的 STEP 與 SolidWorks 都已下載並列出 zip 內容。

**沒有任何端點直接回零件字串。** `resolve.asp` 回的是固定 HTML 樣板：伺服器只把 query 原樣塞進 `var $_POST = '...'`，不做查詢；真正的邏輯在它載入的 JS。型號 → 零件字串的計算必須在用戶端用 CADENAS 的規則 JS 做，再由伺服器驗證。

流程：

1. **prj**：`GET api.tw/api/v1/cad/preview?seriesCode=&partNumber=&cadId=`（匿名）→ `cadSiteType:"1"`，`dynamic3DCadPreviewList[0].parameterMap.prj`，例如 `/metric/34_cylinders/mgclf_asmtab.prj`。登入後 `cad/download` 的 `parameterMap` 也有同一個 `prj`，另含 `cadenasResolveUrl`、`cadenasCgi2PviewUrl`、`partcommunityUrl`、`cadName`、`loggedin`。
2. **規則 JS（三個靜態檔，`Cache-Control: max-age=3600`）**：
   - `GET PC/23d-libs/misumi_schematic/vona/find_type/find_type_service.js?2`（約 1 MB，內含 `findType()` 約 1 萬行 if 規則、`Rule` 類別、`m.run`／`m.build`、jQuery 1.7.1 與自動啟動的 `onPN()`）。`findType(pn)` 把型號切成「型別」：`MGCLB12-10` → `MGCLB`、`C-VUF5-15` → `C-VUF`、`C-UH4-5` → `C-UH`。
   - `GET PC/23d-libs/misumi_schematic/vona/lookup/<型別首字母小寫>.js` → `var LOOKUP = {"<型別>": ["<prj 路徑>", "<規則檔名>"], ...}`（`m.js` 4894 筆、`c.js` 4728 筆）。
   - `GET PC/23d-libs/misumi_schematic/vona/rules/<prj 前兩段>/<規則檔名>.js`，例如 `rules/metric/34_cylinders/mgclf_asmtab.prj.js`（只取 prj 的前兩段目錄）→ `RULES = {'0': {type:'vulgaris', yellows:[...], value:'m.na[0]', ...}, ...}`。`value` 是**任意 JS 運算式**，原本由 `eval` 執行。觀察到的運算式：`m.na[0]`、`m.type`、`m.na[0].substr(0,2)`、`parseFloat(m.na[0]).toFixed(1)`、`m.pn.needleYesNo("-NC","-NC","")`、三元運算式、`m.rules[1].vars.<X>` 等；規則類型有 `vulgaris`、`simplealt`、`simplealtOnOff`、`assignValue`。
3. **算 vars**：在 JS 引擎中執行 `find_type_service.js`（去掉 jQuery 與結尾的 `onPN()` 自動啟動，提供 `window`、`location`、`console`、`$_POST` 這幾個全域）、lookup、規則檔，再執行 `m.run(pn, type)` 與 `m.build(prj)` → `{prj, vars}`。規則檔是外部來源的程式碼，必須在沒有檔案、網路、行程存取的沙盒中執行。三個樣本在 node `vm` 與 PyPI 的 `mini-racer`（V8）下算出的 vars 相同。
4. **伺服器驗證**：`GET PC/cgi-bin/vbshtmlcgi.cgi?script=$CADENAS_DATA/23d-libs/misumi_jp/service/v1/vbx/test.vbs&catalog=misumi&prj=<prj 去掉開頭 />&vars[<K>]=<V>&...`（curl 需加 `-g`，因為有 `[]`）→ JSON `{"prj","prjOK":1,"LINA":"<型號>","tblVars":{...},"tblVarsIsNumeric":{...}}`。`test.vbs` 只做「vars → 正規化 + LINA」，沒有反向；給它 `pn=`／`NB=`／`LINA=` 只回 vbshtmlcgi 錯誤。
5. **零件字串**：`{$CADENAS_DATA/23d-libs/misumi/<prj>}` 後面依序接 `,{<K>=<tblVars[K]>}`，值用伺服器回傳的 `tblVars`（數值欄位是 JSON 數字，以 JS 字串化，整數不帶小數點）。例：`{$CADENAS_DATA/23d-libs/misumi/metric/34_cylinders/mgclf_asmtab.prj},{TB=12},{TS=1},{TYS=2},{ALT1=},{ALT2=},{STROKE=10}`。
6. **產生（同步）**：`GET PC/cgi-bin/cgi2pview.exe?cgiaction=download&downloadflags=ZIP&firm=misumi&language=taiwanese&format=<格式代碼>&part=<零件字串>&ok_url=https://tw.misumi-ec.com/vona2/cad-download/cadenas.html?xmlfile=<%download_xml%>` → 約 0.8–1.0 秒回 **302**。不需跟隨，只取 `Location` 的 `xmlfile` 參數：`PC/partserver/preview/<orderNo>/download.xml`。不需輪詢。
7. **download.xml**：`<ORDER><ORDERNO/><ORDERTYPE>DOWNLOAD</ORDERTYPE><SECTION><ZIPFILE>PARTserver<orderNo>.zip</ZIPFILE><CONTENTS><PART><NB>型號</NB><CADFORMAT/><CADVERSION/><VIEW>3D</VIEW><FILENAME ROOT="1"?>...`。
8. **zip**：`GET PC/partserver/preview/<orderNo>/<ZIPFILE>` → 200 `application/x-zip`，302 回來後立即可取。
   - **偶發的 404**（觀察到（live 診斷，2026-11-13））：`MGCLB12-10` 的 SolidWorks 下載有一次在 302 之後以 HTTP 404 失敗（download.xml 或 zip 其中之一，沒有記錄是哪一個），之後重做兩次都成功（download.xml 200 約 0.2 秒、zip 107 KB）。無法重現。推論：302 剛回來時檔案偶爾還沒放上；保守的做法是對這兩個 GET 的 404 做短暫、有限次數的重試。

格式代碼（對 cgi2pview 直接探測；不合法的格式回 `<MESSAGE>Invalid format X selected!</MESSAGE>`，伺服器先轉大寫並去掉 `®`）：

| `format` | 結果 |
|---|---|
| `STEP-AP214` | 有效，`CADFORMAT=STEP`、`CADVERSION=AP214`，`.stp` |
| `STEP-AP203`、`STEP`、`IGES`、`SAT-700`、`m3d_sd_creo17` | 有效 |
| `SOLIDWORKS`、`SOLIDWORKS-<任意字尾>`（如 `SOLIDWORKS-NATIVE`、`-2015`） | 有效，`CADFORMAT=SOLIDWORKS`；字尾不被驗證，只成為 `CADVERSION` 與資料夾名。`SOLIDWORKS`、`-NATIVE`、`-2015` 產出的檔案大小相同 |
| `SolidWorks®`、`SW`、`SOLIDWORKS_NATIVE`、`PARASOLID`、`CATIA`、`INVENTOR`、`NX`、`SOLIDEDGE` | 無效 |
| `DXF`、`DWG`、`DWF` | XML 回空（未深入） |

zip 內容：一律含 `readme-and-terms-of-use-3d-cad-models.txt`（CC BY-ND 4.0，指向 `https://www.cadenas.de/terms-of-use-3d-cad-models`；STEP 標頭也有 `License CC BY-ND 4.0`、`CADENAS`）。STEP 是單一 `.stp`（組合件也是一個檔）。SolidWorks 對組合件型號是 `<型號>.sldasm`（download.xml 標 `ROOT="1"`）加多個 `.sldprt`（例 `MGCLB12-10_b.sldprt`、`_s.sldprt`），單一零件型號只有一個 `<型號>.sldprt`。

陷阱：

- **悄悄給錯型號**：vars 不完整時 CADENAS 不報錯，會用預設列產生**另一個型號**。例：`part={prj},{TB=12}` → download.xml 的 `<NB>` 是 `MGCLF12-10`，不是 `MGCLB12-10`。`{NB=<型號>}` 會被忽略；只給型號當 `part` 回 `Can't create part Unknown in the format STEP!`。所以要同時檢查 `test.vbs` 的 `prjOK==1` 與 `LINA==型號`，以及 download.xml 每個 `<NB>` 等於型號。
- **錯誤也是 HTTP 200**：格式錯誤等情況 download.xml 內有 `<MESSAGE>` 且**沒有** `<ZIPFILE>`，HTTP 狀態仍是 200，要檢查內容。
- **沒有規則檔的系列**：部分 prj 的規則檔回 404（抽樣：`metric/42_casters_leveling_pads/mcry_asmtab.prj`、`metric/33_pipe_fittings/mnpl.prj`）。MISUMI 前端在這種情況也拿不到零件字串，改走互動式設定器 `ps_conf_vona.asp`。這類型號用上面的方法無法下載。

推論／未知：

- MISUMI UI「SolidWorks® (Macro) >=2001+ / (Native) >=2015」實際送出的 `format` 字串未知（來自登入後 `cad/download` 的 `fileTypeList[].formatList[].versionList`，前端 JS 沒有寫死）。各字尾是否產出不同內容未知（檔案大小相同，位元組每次都有時間戳類差異）。
- 覆蓋率只驗證 3 個型號；LOOKUP 約 9600 筆，沒有逐一測。其他首字母的 lookup 檔沒抓。

**Phase 7 錄製（2026-11-13，匿名 HTTP，共 11 個 GET，請求間隔至少 1.6 秒；不登入、不送 cookie 與 `Authorization`，回應的 `Set-Cookie` 不保存）**

- 規則靜態檔都是 `200`、`application/javascript`、`Cache-Control: public, max-age=3600`：`find_type/find_type_service.js?2`（1,000,995 bytes）、`lookup/m.js`（354,570）、`lookup/c.js`（359,174）、`rules/metric/34_cylinders/mgclf_asmtab.prj.js`（1,202）、`rules/metric/29_springs/c_vur.prj.js`（490）、`rules/metric/29_springs/c_um.prj.js`（638）。
- 沒有規則檔的 prj（`rules/metric/33_pipe_fittings/mnpl.prj.js`）回 `404`，`Content-Type: text/html; charset=UTF-8`，`Cache-Control: no-cache, no-store, max-age=0`，本文 `<html><body><h1>404 Not Found</h1></body></html>`。這個 HTML 404 不是挑戰頁；判斷封鎖只看 403／429 與 HTML 挑戰。
- **lookup 不是 JSON**：`var LOOKUP = {` 之後是 JS 物件字面值，鍵加雙引號、值陣列用單引號（`"MGCLB":['metric/34_cylinders/mgclf_asmtab.prj','mgclf_asmtab.prj']`），CRLF 換行，檔尾有 `"dummy":['','']` 與一行註解。LOOKUP 裡的 prj **沒有開頭的 `/`**；`cad/preview` 的 `parameterMap.prj` 則有（`/metric/34_cylinders/mgclf_asmtab.prj`）。
- 型別對應的規則檔：`MGCLB` → `metric/34_cylinders/mgclf_asmtab.prj`（MGCLB 與 MGCLF 共用這一個規則檔）；`C-VUF` → `metric/29_springs/c_vur.prj`（規則檔名是 `c_vur`，不是型別名）；`C-UH` → `metric/29_springs/c_um.prj`。
- **find_type_service.js 的結構（以錄下的檔案為準）**：
  - 檔首第 5、14、24 行有 `//****` 註解行，所以 jQuery 的 `/****` 標記必須從 banner 之後開始找，不能從檔首找。
  - jQuery 的 banner 是單獨一行 `/*! jQuery v1.7.1 jquery.com | jquery.org/license */`（第 10687 行，CRLF）；之後是 jQuery 本體（第 10688–10692 行）；第 10693 行起是 `/*****…*/` 標記。
  - `findType` 是頂層的 `function findType(pn){`（第 3 行）。
  - **結尾的自動啟動不是裸的 `onPN()` 呼叫，而是一個 if 區塊**。檔案最後的位元組是：

    ```
    if(window.HOSTNAME != undefined){\r\n  onPN();\r\n}\r\n
    ```

    `onPN();` 只在這個區塊內出現一次（第 11422 行，`function onPN(){` 在第 11093 行）。`window.HOSTNAME` 在沙盒中未定義，所以即使求值這個區塊也是 no-op。與先前「結尾必須是 `onPN()` 呼叫」的描述不同：讀取時要移除的是整個 `if(window.HOSTNAME != undefined){ … }` 區塊，缺少它時才是自動啟動的格式改變。
- **驗證呼叫（`test.vbs`，`application/json`）**：送出的 URL 路徑與查詢為 `/cgi-bin/vbshtmlcgi.cgi?script=$CADENAS_DATA/23d-libs/misumi_jp/service/v1/vbx/test.vbs&catalog=misumi&prj=metric/34_cylinders/mgclf_asmtab.prj&vars%5BTB%5D=12&…`。CADENAS 接受 `vars%5B…%5D` 的編碼；`prj` 不帶開頭的 `/`；`$`、`/`、`.` 不需編碼。
  - MGCLB12-10，vars 為 `TB=12, TS=1, TYS=2, ALT1=, ALT2=, STROKE=10`：`prjOK` 1，`LINA` `MGCLB12-10`，`tblVars` `{"TB":"12","TS":"1","TYS":"2","ALT1":"","ALT2":"","STROKE":10}`（`STROKE` 是 JSON 數字）。
  - C-VUF5-15，vars 為 `D=5, TS=C-VUF, L=15`：`prjOK` 1，`LINA` `C-VUF5-15`，`tblVars` `{"D":"5","TS":"C-VUF","L":15}`。
  - C-UH4-5，vars 為 `D=4, TS=C-UH, L=5, ALT=`：`prjOK` 1，`LINA` `C-UH4-5`，`tblVars` `{"D":"4","TS":"C-UH","L":5,"ALT":""}`。
  - 只送 `vars%5BTB%5D=12`（vars 不完整）：`prjOK` 1 但 `LINA` 與 `NB` 都是 `MGCLF12-10`，`TYS` 變成 `"1"`。與「悄悄給錯型號」一致：`prjOK` 為真不代表型號正確，必須比對 `LINA`。
  - 回應還帶 `NB`、`fixed`、`fixedVal`、`tblVarsIsNumeric`、`tblVarsNum` 等欄位；這些不被讀取。
- 三個樣本的 vars 由一次性腳本在 mini-racer 中算出（沒有註冊 Python 函式，帶時限），結果保存在 `tests/fixtures/cadenas/expected_vars.json`，三個都被伺服器以 `prjOK` 1 與 `LINA` 等於型號接受。

#### 5.6.7 WEB2CAD（`cadSiteType` 2）：SMC 端到端已驗證，其他品牌不能用純 HTTP（觀察到（匿名 HTTP，2026-11-12））

`cad/preview`（匿名）的 `parameterMap` 有 `prj`（製造商 CAD 網站的 URL）與 `firm`。用 `prj` 的網域判斷是哪種系統。**登入後的 `cad/download` 形狀不同**（見下方「登入後的 `cad/download`」）：`parameterMap` 改帶 `firmId` 與 `web2cadUrl`，沒有 `firm` 與 `prj`。

| 樣本品牌 | `firm` | `prj` 網域 | 系統 | 純 HTTP |
|---|---|---|---|---|
| SMC | `smc_jp` | `webassistants.partcommunity.com/23d-libs/smc_jp_assistant/index.html?info=<完整型號>&...` | CADENAS webassistant | 可（下方流程） |
| THK | `thk` | `service.web2cad.co.jp/pcom/?Maker=THK&...&info=<系列 prj>` → 301 → `thk-guest.partcommunity.com` | PARTcommunity 新版入口（JSF） | 不可：Cloudflare 管理挑戰，curl 回 **403**（`Cf-Mitigated: challenge`，"Just a moment..."） |
| CHELIC | `chelic` | `chelic2.partcommunity.com/3d-cad-models/?info=<系列 prj>` | 同上 | 不可：同樣 403 challenge |
| Panasonic | 空字串 | `www3.panasonic.biz/...?series_cd=&part_no=` → 301 → `industry.panasonic.com/jp/ja/downloads/?...` | 製造商自家下載中心 | 不可：檔案清單 API 匿名可用（只有 STEP／IGES／Parasolid，沒有 SolidWorks），實際下載要 email 身分驗證 |

THK、CHELIC 的 URL 只帶系列層級的 prj，沒有型號，入口表格中的型號字串也可能與 MISUMI 型號不同（CHELIC：`SM-5101-DC12-L` vs MISUMI `SM-5101-L-12VDC`）。

**SMC 流程**（主機 `https://webassistants.partcommunity.com`，下稱 `WA`；不需 MISUMI 登入、cookie、`vonaid`、`apiKey`）：

1. **型號 → 零件字串（伺服器端查）**：`POST WA/cgi-bin/vbshtmlcgi.exe`，`application/x-www-form-urlencoded`：
   `script=$CADENAS_DATA/23d-libs/smc_jp_assistant/entry.vbb&cname=smc_jp&orderno=<型號>&language=english&shortcut=format&from=VONA_web&id=&treeStatus=`
   → HTML（自動送出的表單），取 `name="varset" value="..."` 並 URL 解碼一次，就是零件字串，例：`{$CADENAS_DATA/23d-libs/smc_jp/actuator/guide_cylinder/cxs/cxs_asmtab.prj},{BEAR=L},{BORE=6},{THREAD1=},{STROKE=10},...`。型號不存在時：HTTP 200、body 長度 0。
2. **產生**：`POST WA/cgi-bin/cgi2pview.exe`（不跟隨轉址）：
   `cgiaction=download&downloadflags=zip&firm=smc_jp&server_type=SUPPLIER_EXTERNAL_smc_jp&language=english&format=<格式代碼>&part=<零件字串>&ok_url=/23d-libs/smc_jp_assistant/webassistant/evalxml.html?xml=<%download_xml%>`
   → **302**，`Location` 含 `WA/partserver/preview/<orderNo>/download.xml`。缺 `server_type` 回 **401**；`userfirm`、`user`、`email`、`country`、`addview` 不是必要欄位。
3. `GET download.xml` → `<ZIPFILE>`；`GET WA/partserver/preview/<orderNo>/<ZIPFILE>` → `application/x-zip`。前端每秒輪詢 download.xml；實測 302 後即可取（推論：通常同步完成，保守做法是短暫輪詢直到出現 `<ZIPFILE>`）。

**錄製結果（2026-11-13，匿名 HTTP，任務 8.4）**：對 `resolve_part`（`POST WA/cgi-bin/vbshtmlcgi.exe`）送出 4 個匿名請求：`CXSL6-10`、`KQ2L01-34AP`、`CDM2B32-100TZ` 與不存在的 `CXSL6-99999X`。不帶 cookie、session、`userId` 或 `vonaid`（用戶端的 cookie jar 停用，四次回應都沒有 `Set-Cookie`），請求之間至少相隔 2 秒。前三個是 **200、`text/html`**，本文 1107–1270 位元組，含 `name="varset"`，解碼一次後以 `{$CADENAS_DATA/23d-libs/smc_jp/` 開頭（例：`CXSL6-10` 的零件字串是 `{$CADENAS_DATA/23d-libs/smc_jp/actuator/guide_cylinder/cxs/cxs_asmtab.prj},{BEAR=L},{BORE=6},…`）。不存在的型號是 **200、`text/plain`、本文 0 位元組**（與上面「型號不存在時 HTTP 200、body 長度 0」一致；content type 是新觀察）。aiohttp 送出的 form 編碼被接受。沒有遇到 403、429 或挑戰頁。沒有送出任何 `cgi2pview`、download.xml 或 zip 請求（EULA 由真人同意）。錄下的 HTML 只把表單中的一個聯絡信箱換成假值，其餘照原樣保留。

SMC 格式代碼（`format.vbb` 回傳頁的 radio 值）：SolidWorks 原生 `SOLIDWORKS`（「SolidWorks >=2015」）、STEP AP214 `STEP-2.14a`（檔頭 `FILE_DESCRIPTION('STEP AP214')`）。另有 `STEP-2.03`、`x_b`、`x_t`、`IGES`、`SAT-700`、`CATV5MAC`、`AIS2024`（Inventor）、`UG3DNX2312`（NX）等。**與 MISUMI 自家 CADENAS 的代碼不同**（MISUMI 的 STEP AP214 是 `STEP-AP214`）。

SMC zip 內容（三個樣本）：都含 `readme-and-terms-of-use-3d-cad-models.txt`（CC BY-ND 4.0）。組合件 `CXSL6-10` 的 SolidWorks：`SOLIDWORKS/CXSL6-10(0_0_0).sldasm` 加 `CXSL610-10(0_0)_BODY.sldprt`、`CXSL610-10(0_0)_ROD.sldprt`，檔名**不等於**型號（帶 `(0_0_0)` 之類的字尾，零件檔名甚至是另一個字串）。`KQ2L01-34AP`：單一 `KQ2L01-34AP.sldprt`。`CDM2B32-100TZ` 的 STEP：`CDM2B32-100TZ(0_0).stp`。

使用條款：SMC 的 EULA（Accept／Decline）與格式頁的「Accept license agreement」勾選都只是前端 cookie（`eula=ok|ng`、`accept_eula=true`）。伺服器端不記錄，`cgi2pview` 的 body 也沒有「已同意」欄位，HTTP 流程不要求。EULA 內容是「請自行確認尺寸與製造商型錄」之類的說明，並連到 CADENAS 條款。

推論／未知：

- SMC 以外是否有其他 `firm` 走 `webassistants.partcommunity.com/23d-libs/<firm>_assistant/`、`entry.vbb` 路徑是否同構、`server_type` 是否綁 firm：未知。
- ~~登入後 `cad/download` 的 `web2cadUrl` 的位置與內容~~：已觀察到，見下方「登入後的 `cad/download`」。`vonaid`、`id` 是否被 SMC 端驗證仍未知（推論：給製造商做紀錄）。
- ~~SMC 的 download.xml 有沒有 `<NB>` 可以拿來比對型號~~：已觀察到，見下方「download.xml 的 `NB`」。
- SMC 的 download.xml 或 zip 在 302 之後是否也會短暫回 404：沒有觀察到。推論：SMC 的路徑是同一套 PARTserver 的 `WA/partserver/preview/<orderNo>/`，與 §5.6.6 第 8 點的 CADENAS 相同，所以 misumi-mcp 對兩者的 download.xml 與 zip 採用同一個有限次數的 404 重試。

**download.xml 的 `NB`**（觀察到（live，登入後，2026-11-13），SMC `CXSL6-10`、SolidWorks）：產生成功，download.xml 的 `PART` 帶 `<NB>`，值是 `CXSL6-10(0_0_0)`，**不等於**型號：與主檔 stem（`CXSL6-10(0_0_0).sldasm`）一樣帶結尾一組括號字尾。去掉那一組字尾後等於型號。只觀察到這一個樣本；其他型號與 STEP 的 `NB` 是否同形狀未確認（推論：與同一次產生的主檔 stem 相同）。CADENAS 的 `NB` 是型號原文，沒有這種字尾（§5.6.6）。

**登入後的 `cad/download`**（觀察到（live 診斷，2026-11-13），SMC `CXSL6-10`、系列 `221006301342`、`cadId` `D7`；身分值已換成 `REDACTED`）：

```json
{"fixed2DCadList": [], "fixed3DCadList": [], "cadSiteType": "2",
 "dynamic3DCadList": [{"parameterMap": {
   "web2cadUrl": "https://webassistants.partcommunity.com/23d-libs/smc_jp_assistant/index.html?info=CXSL6-10&operation=cns_f&language=english&from=VONA_web&id=REDACTED",
   "firmId": "smc_jp", "vonaid": "REDACTED", "apiKey": "REDACTED",
   "partcommunityUrl": "//misumi-configurator-jp.partcommunity.com", "partserverUrl": "//www.partserver.de",
   "cadenasCgi2PviewUrl": "//misumi-configurator-jp.partcommunity.com/cgi-bin/cgi2pview.exe",
   "cadGenerationTime": "5", "language": "taiwanese", "cgiaction": "download", "downloadflags": "ZIP",
   "dxfsettings": "..."}}],
 "fileTypeList": [], "otherFileTypeList": []}
```

- 製造商代碼在 `parameterMap.firmId`（不是 `firm`），製造商網址在 `parameterMap.web2cadUrl`（不在回應頂層）；沒有 `prj`。`web2cadUrl` 的 query 帶 `id=<身分值>`，`info` 是完整型號。
- 同一型號匿名 `cad/preview` 的 `parameterMap` 是 `firm: "smc_jp"` 與 `prj`（同一個 webassistant 網址，也帶 `id`），另有 `apiKey`、`viewerOptions` 等。
- `fileTypeList` 為空：WEB2CAD 的格式清單不經 MISUMI，SMC 的格式代碼見上方。
- SMC `orderno` 對模糊、多筆命中、大小寫或括號變體型號的行為：未測。
- THK「Start generation」之後的請求、Panasonic 認證後的檔案 URL：未觀察到。

#### 5.6.8 SINUS（`cadSiteType` 4）與固定 3D 檔（`fixed3DCadList`）

抽樣中看到，沒有實際操作。

#### 5.6.9 CAD 服務類型抽樣

以 15 個關鍵字各取 2 個系列，共 30 個系列：

| CAD 服務 | 系列數 | 品牌 |
|---|---|---|
| RapidDesign（7） | 16 | 全部 MISUMI |
| WEB2CAD（2） | 5 | SMC、CLC、THK、PAN |
| CADENAS（1） | 3 | MISUMI |
| SINUS（4） | 1 | MISUMI |
| 只有固定 3D 檔 | 1 | — |
| 沒有 CAD | 4 | — |

## 6. 哪些需要登入（整理）

| 項目 | 匿名 | 證據 |
|---|---|---|
| 搜尋／建議／分類／系列／型號列表／規格 | 可 | E2、E3、E4、curl |
| 標準出貨天數、是否庫存品 | 可 | curl（`minStandardDaysToShip`、`stockItemFlag`） |
| 單價、數量折扣、庫存數、交期日期（`price-delivery-calculation`） | UI 不顯示，但 API 匿名可呼叫；匿名回定價，登入回客戶價（含折扣） | E4/E5（UI 顯示 `-`）、curl（200）、§5.6.3 |
| CAD 格式清單（`cadFormatList`） | 可 | curl |
| `cad/preview`（判斷有無 3D 與 CAD 服務） | 可 | curl |
| 3D 預覽頁 | 可開頁；模型載入網路序列未完整觀察 | E6、E7 |
| CAD 資訊（`cad/download`） | 不可：UI 跳登入視窗；API 缺 `sessionId` 回 400 `API000100` | E5、curl |
| RapidDesign 產生／下載（`cadDownload`、`cadSupplyInquiry`、`outPutPath`） | 伺服器只檢查 body 的 `userId`（不看 cookie）；缺 `userId` 回 `{"status":"5"}`；`outPutPath` 的 S3 檔不需認證 | §5.6.5 |
| CADENAS 規則檔、`test.vbs`、`cgi2pview`、download.xml、zip | 都不需登入或 cookie | §5.6.6 |
| SMC webassistant（`entry.vbb`、`cgi2pview`、zip） | 不需 MISUMI 登入；`cgi2pview` 需要 `server_type`；EULA 只是前端 cookie | §5.6.7 |
| THK／CHELIC（PARTcommunity 新版入口） | 一般 HTTP 被 Cloudflare 挑戰擋（403） | §5.6.7 |
| Panasonic CAD 檔 | 檔案清單匿名可查；下載要 email 身分驗證 | §5.6.7 |
| 加入購物車／詢價／訂購 | 不可（按鈕 disabled，跳登入視窗） | E4、E5 |

## 7. 反爬機制（觀察到）

- **Akamai Bot Manager**：頁面載入 `/akam/13/...`、`/xtQZMGywIM/...` 感測腳本，並設 `_abck`、`bm_sz`、`bm_s`、`bm_so` cookie；`akstat.io` 回報。回應 header 有 `Server-Timing: edge; origin`。
- **headless 被擋**：REA 預設 headless 開首頁回 **403 Access Denied**（內文為 Akamai 錯誤頁，`errors.edgesuite.net` 參考碼，E1）。改 `headless: false`（headful）就正常（E2）。
- **User-Agent 判斷**：curl 對 `https://tw.misumi-ec.com/` 用 `curl/8.4.0` UA → 200；用含 `HeadlessChrome` 的 UA → **403**；一般 Chrome UA → 200。所以擋的是 `HeadlessChrome` 這類特徵。（WebFetch 工具打 `/contents/terms/` 回 403，未知原因；curl 加 Chrome UA 正常。）
- **API 網域**：`api.tw.misumi-ec.com`（Apache，無 Akamai cookie）用預設 curl UA、無 cookie、無 Referer 也回 200。`api-tw.misumi-ec.com`（價格微服務）回應會 `Set-Cookie: _abck`，但匿名 curl 沒被擋。
- **Rate limit**：我只做了低頻（每請求間隔約 1–1.5 秒，總共不到 60 個 API 請求）測試，沒有遇到 429 或限速 header，**未知**實際門檻。回應沒有 `Retry-After`、`X-RateLimit-*`。
- 必要 header：型錄 API 只需 `applicationId`、`lang` query（`Accept`、`Referer` 非必要）；價格微服務需 `Content-Type: application/json`，`X-Client-Program: TW_EC`、`X-Language-Code: CHI` 我都有帶，沒有單獨測試省略後的行為（未知）；同源 Next API（`/vona2/pc/system/api/*`）我帶了 `Origin`、`Referer` 與 Chrome UA。
- CORS：`api.tw` 回 `Access-Control-Allow-Credentials: true`；價格微服務回 `Access-Control-Allow-Origin: *`。

## 8. robots.txt 與使用條款（觀察到，curl 擷取）

`https://tw.misumi-ec.com/robots.txt`（完整內容，178 bytes）：

```
User-agent: *

Disallow: /eglib/
Disallow: /common/
Disallow: /vcommon/
Disallow: /mydesk2/
Disallow: /mypage/

Sitemap: https://tw.misumi-ec.com/sitemap/output/sitemap_index.xml
```
- 沒有 Crawl-delay、沒有針對特定 bot 的規定。`/vona2/`（系列頁、搜尋頁）不在禁止清單。`/api/` 與 `api.tw.misumi-ec.com`（`/robots.txt` 回 404）沒有 robots 規定。sitemap 有分類與 `sitemap_detail_*.xml`（系列頁清單）。
- 禁止清單內與 CAD 有關的路徑：`/vcommon/`（舊版 `/vcommon/detail/php/cad_download.php`）、`/mypage/`（下載歷史）。

網站使用規定（`https://tw.misumi-ec.com/contents/terms/website/`，我只摘要與自動化存取有關者；原文為繁體中文）：
- 第 2 條：網站所有內容（含資料、檔案、網站架構、網頁設計）的智慧財產權屬台灣三住或權利人。任何人不得逕自使用、修改、重製、公開播送、改作、散布、發行、公開發表、還原工程、解編或反向組譯。引用、轉載或連結須先取得書面同意。違反須賠償（含訴訟與律師費）。
- 第 3 條：台灣三住可不先預告而暫時取消、限制進入或終止服務；違反條款會終止瀏覽權利。「本網站除首頁之外，所提供之網頁禁止任何所有連結。」另規定：任何不正當、未經授權、重新生產、不實陳述、散播 MCAD 檔案、圖檔、使用說明或其他資訊的行為，公司可立即終止使用權利。MCAD 資訊僅供選型參考。
- 條款**沒有**明文出現「爬蟲」「機器人」「自動化」「API」等字眼，也沒有明文允許或禁止自動化存取。但「不得重製、散布、還原工程」與「未經授權重新生產／散播 CAD 檔案」的條文適用於抓取內容與 CAD；CAD 下載在條款下被定位為「註冊會員」功能。
- 其他規約頁：`/contents/terms/misumi_use.html`（MISUMI利用規約）、`/contents/terms/others.html`（其他規定）我抓到頁面但擷取到的文字只有導覽列，沒有條文本體（可能是內嵌／iframe／PDF），**未讀到**；`/contents/terms/rapiddesign/`（RAPiD Design 利用許可書）已讀：第 5 條禁止「使用軟體關聯提供的商品型號、CAD／圖紙資料及其他瀏覽資訊，向本集團以外的第三方詢價或下訂」等行為。這份許可書針對 RAPiD Design 軟體，對 Web 型錄 API 是否適用**未知**。
- 這些是摘要，不是法律意見。商用或大量使用前應由使用者／法務確認。

## 9. 對 MCP server 的建議（供主 agent 判斷，不是決定）

可用且匿名的（低頻使用）：`partNumber/suggest`、`type/search`、`series/search`（關鍵字／分類／spec 篩選）、`category/search`、`partNumber/search`（型號展開與規格）、`series/search ...@detail`（規格 HTML）、`cad/preview`（判斷 CAD 類型）、`cadFormatList`（格式）。

有選擇性的（匿名可呼叫但 UI 不提供）：`price-delivery-calculation/.../check`。這是「網站未對匿名者顯示」的資料，是否使用由使用者決定（條款、公平使用、被封鎖風險）。

3D CAD（STEP／SOLIDWORKS）：官方流程需會員登入。登入後實測見 §5.6。RapidDesign 路徑（抽樣中最多的 CAD 服務）已端到端驗證：`cad/download` 取 `cadSiteType` → `cadDownload`（`formatType: "SW"` 或 `"STEP_AP214"`，帶 `userId`）→ 快取未命中時輪詢 `cadSupplyInquiry` → 下載 `outPutPath`。CADENAS（有規則檔的型號）與 SMC 的 WEB2CAD 已用純 HTTP 端到端驗證（§5.6.6、§5.6.7）；THK／CHELIC（Cloudflare）、Panasonic（email 認證）不能用純 HTTP；SINUS 未操作。

## 10. 未解答問題

1. ~~登入後 `cadDownload`／`cadSupplyInquiry` 如何驗證身份~~：已解答，伺服器只看 body 的 `userId`（§5.6.5）。
2. ~~`cadDownload` 匿名回 `{"status":"5"}` 的意義~~：已解答，缺 `userId`（§5.6.5）。
3. `refreshTokenHash` 的實際效期仍未知。access token 效期已確認約 1 小時（§5.6.2）。
4. ~~匿名價格是否等於客戶價格~~：已解答，匿名是定價，登入是客戶價（§5.6.3）。是否有 IP／頻率限制或之後被收緊，仍未知。
5. 實際的 rate limit 門檻與 Akamai 的封鎖條件（我只做了低頻測試）。
6. ~~只靠規格值組出完整型號的最小 query 參數集；可變尺寸（alteration spec）型號的輸入格式~~：已解答（§3.3.1～§3.3.3）。`<specCode>=<specValue>`（逗號／重複參數為 OR，欄位間 AND，`typeCode` 是虛擬規格欄），數值欄 `<specCode>=<數值>`、範圍在 `numericSpec.specValueRangeList`，`completeFlag:"1"` 即 `guideCount==maxGuideCount`。仍未知：`guideCount` 的精確定義（目前是由 4 個系列的數字推得）、`specValueRangeList` 多筆範圍的語意、`fixedInfo` 的用途、數值欄越界時兩種行為（`totalCount:0` 與靜默忽略）的完整規則、`parametricUnit/partNumber/search`（`templateType` 為 PU 的系列）的參數是否相同（未測）。
7. ~~分類樹下鑽（`categoryLevel=3`）的確切參數~~：已解答（§3.1.1）。`categoryCode=<父碼>&categoryLevel=N`（N 是回傳樹的深度上限，`0` 不限），`ancesterType=1`；`parentCategoryCode` 無效；葉 = 深度涵蓋到底後 `childCategoryList` 為空。仍未知：`categoryLevel=0` 且不帶 `categoryCode` 時的行為（未測）、`filterType` 的作用、省略 `brandModeFlag` 的行為。
8. `MISUMI利用規約`（`/contents/terms/misumi_use.html`）與 `其他規定` 的條文本體沒有讀到。
9. 3D 預覽成功時的完整網路序列（E7 直開得 500，E6 的新分頁請求沒有看到 `cad/preview`／`cadDownload` 呼叫，可能因為新分頁事件未被完整擷取）。
10. `completeType`（2／4）的完整意義。
11. CADENAS：~~zip 的確切 URL、零件字串的算法~~ 已解答（§5.6.6）。仍未知：MISUMI UI「(Native) >=2015」實際送出的 `format` 字串（探測可用 `SOLIDWORKS`／`SOLIDWORKS-NATIVE`）；沒有規則檔的系列能否用 HTTP 取得零件字串；其他 CAD 格式（CATIA／NX／Inventor／Parasolid）的代碼；整體覆蓋率。
12. WEB2CAD：~~SMC 的下載流程~~ 已解答（§5.6.7）。仍未知：SMC 以外的 webassistant 品牌、THK／CHELIC 不經瀏覽器的路徑、Panasonic 認證後的檔案 URL。
13. SINUS（`cadSiteType` 4）的下載流程（§5.2 的靜態讀碼是唯一資料，§5.6.8）。
14. MISUMI「CAD資料・簡易圖面資料使用規範」的單獨網址未確認；目前條款連結退回使用條款總頁 `https://tw.misumi-ec.com/contents/terms/`。待以 live 確認（tasks Phase 11 任務 11.2）。
15. SMC 使用者授權條款（EULA）的網址是推測：目前用 webassistant 首頁 `https://webassistants.partcommunity.com/23d-libs/smc_jp_assistant/index.html`，未確認 EULA 本文的確切位置。
16. ~~續期回應的效期（`expires_in`，早期讀碼記為 `expiresIn`）的單位~~：已解答（live，2026-11-13，三次強制續期，§5.6.1）：是到期時刻的 Unix 時間戳（秒），換算後約為續期當下加 1 小時；不是剩餘秒數。
17. `auth/check` 對失效或錯誤 session 的確切回應形狀未錄到：目前假設為帶 `errorList` 的回應，或成功回應中沒有 `userCode`（目前只觀察到登入中的回應與未登入時的 HTTP 400）。misumi-mcp 把 HTTP 400（不論有沒有 `errorList`）也當成 session 被拒絕：未登入時觀察到的就是 400，而這個請求只帶 `sessionId` 與固定參數，沒有其他會造成 400 的輸入。
18. `auth/logout` 的成功與失敗回應形狀未錄到：目前假設 2xx 為成功、401 表示 session 已無效（視為已登出）。
19. `partNumber/search` 的 `partNumberList` 列是否帶 `brandCode`：匿名時已確認**不帶**（2026-11-12 匿名錄製，完整回應的型號列沒有 `brandCode`），所以以一次 `series/search?seriesCode=...&field=@detail` 取系列的品牌代碼。登入後是否帶仍未確認（Phase 11）。
20. 型錄請求的固定參數是依前端觀察的第一版猜測，未逐一驗證其必要性與效果：`series/search` 的 `sort=9`、`field`、`pageSize`；`partNumber/search` 的 `pageSize=60`、`allSpecFlag=1`、`specSortFlag=0`、`field=@search`。
21. 不存在時的回應形狀（匿名錄製，2026-11-12）：`series/search?...&field=@detail` 的回應沒有 `totalCount`（鍵為 `specList`、`seriesList`、`currencyCode`），系列不存在時 `seriesList` 為 `[]`；不存在系列的 `partNumber/search` 沒有 `totalCount` 與 `seriesList`，`partNumberList`、`partNumberSpecList`、`cadIdList` 為空（存在的系列帶 `totalCount`）；不存在的分類 `category/search` 回 `totalCount:0` 且 `categoryList:[]`。
22. `pageSize` 上限是 100：`pageSize=120` 回 HTTP 400、`errorList` 代碼 `API000105`（匿名錄製，2026-11-12）。
23. 清單型加工選項的值在什麼情況下會是 `hiddenFlag:"1"`，以及送出 hidden 值時的行為，未觀察到（§3.3.2 的探測只有一個可見值）。
24. ~~價格 API 的 `detailList` 每筆是否必須帶 `brandCode`~~：已解答（單一型號 `SFJ6-100`，匿名，2026-11-12）：不帶時數量 1 的價格與回應逐欄相同，見 §4「`brandCode` 是否必要」。仍未知：其他型號與其他品牌是否也不需要；登入後是否相同。
25. **已解答（2026-11-14，瀏覽器開發者工具，見 §5.6.3）**：`customer` 在頂層；`discount`（含 `discountRate`）在每一筆的 `salesPrice.discount` 下。仍未知的只剩無效型號 `2737` 的 `errorMessageList` 位置。原問題： 價格 API 登入回應中 `customer` 區塊的位置（頂層或 `detailList` 每筆）、`discount` 區塊的位置與完整欄位（匿名錄製的 `discount` 在 `salesPrice` 下，只有 `couponApplicableFlag`、`productCustomerDiscountType`；登入時 `discountRate` 是在 `salesPrice.discount` 還是該筆的 `discount` 未確認），以及無效型號 `2737` 的 `errorMessageList` 在頂層還是在那一筆：§5.6.3 的節錄沒有記錄位置。客戶價的部分需要登入，留到 Phase 11。無效型號已部分解答（§4）：Phase 4 的匿名錄製在那一筆觀察到 `CE7067`（頂層為空）；`2737` 只來自先前的 curl 重播，它的位置與何時出現 `2737` 而不是 `CE7067` 仍未知。
26. ~~登入後 `cad/download` 的 `fileTypeList[].formatList[].versionList` 項目形狀~~：已觀察到（2026-11-13 live 診斷，§5.6.4）：組是 `{label, versionList: [{label, format}]}` 或 `{label, format, versionList: []}`。仍未錄到：`cadLog/add` 的完整 body 欄位（§5.6.5 只有節錄），Phase 11 以真實登入確認。
27. 無頭瀏覽器開網站會被擋（觀察到，2026-11-13）：以 patchright 預設的無頭 Chromium（headless shell）載入 `https://tw.misumi-ec.com/` 一次，得到 HTTP 403、頁面標題「Access Denied」，只設下 cookie `AKA_A2`；依 bot 保護的規則沒有重試。與 §7 E1（headless Edge 被擋）一致。所以不以無頭瀏覽器登入網站，登入維持 `auth/login` 的一般 HTTP（§5.5、§5.6.1）。
28. ~~續期回 HTTP 200 時本文帶哪些鍵，以及哪一個是 session 值、哪一個是下一次的 refresh hash~~：已解答（§5.6.1）：鍵是 `access_token`、`access_token_key`、`expires_in`、`refresh_token`、`refresh_token_hash`；先前「200 而沒有 `accessTokenKey`」是以 camelCase 讀取的誤判。`access_token_key` 是 session 值、`refresh_token_hash` 是下一次續期要送的 hash，都由 2026-11-13 約 14:36 UTC 的三次 live 強制續期確認（續期後的 `auth/check` 接受、以輪替後的 hash 再續期成功；不記任何值）。
