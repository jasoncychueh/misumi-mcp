# Review Log — parts-catalog

> This document records the review/resolve process for this feature.
>
> **Formal docs** (requirements.md / design.md / tasks.md / production code) describe "what the world looks like after the decisions are made".
> **This log** describes "why this world, what was rejected along the way, and which principles were deliberately waived".
>
> **Isolation discipline**: this log is **physically isolated** from the formal docs — the formal docs contain no review-log reference / pointer / letter tag at all. If a Decision outcome needs to be reflected into design.md, take the **content** of the chosen option and integrate it into the Component description as **neutral design rationale** (technical / codebase conventions / adverse consequences), without revealing the reviewer / Decision number / Round source.
>
> For writing conventions see the spec-driven-development plugin's `references/review-log-guide.md` (bad/good comparison: `references/review-log-bad-examples.md`).

---

## 1. Audit Trail (cross-round issue overview)

The issues each reviewer round found + final status + a one-line resolution.

| Round | ID  | Severity | Status | Resolution |
|-------|-----|----------|--------|------------|
| D1 | Bug A | High | advisor-resolved | agent 可用交給它的登入頁網址自行 POST 條款同意 → 依 Decision T（Option 4）修 |
| D1 | Bug B | High | fixed | 多個行程共用資料目錄：續期輪替互相登出、啟動清空 `.work/`、terms.json 過期或遺失；節流與封鎖冷卻也只在單一行程成立（主 agent 補充）→ 跨行程檔案鎖、狀態落地 |
| D1 | Smell C | High | fixed | `tools → web` 違反 structure.md → 在 `auth` 定義登入頁 port，由 `main` 注入 |
| D1 | Bug D | High | fixed | Windows 上檔案被 SolidWorks／Defender 鎖住時重新下載的 rename 失敗 → 預期錯誤、移回舊檔、短暫有限重試 |
| D1 | Bug E | High | fixed | 沒有 HTTP connect／total 逾時；`restore()` 啟動時沒有上限 |
| D1 | Smell F | Medium | fixed | 伺服器拒絕的 token 沒有處理 → `api` 分類認證拒絕，單一飛行續期一次，失敗則 NotLoggedIn（fix-now，advisor 建議） |
| D1 | Bug G | Medium | fixed | CADENAS：find_type／lookup 未命中 → `no_rule_file`；lookup prj 與 CadInfo.prj 不一致 → 快速失敗（fix-now） |
| D1 | Bug H | Medium | fixed | 「一次呼叫只打一次 search」與 R7.5/R7.6 的驗證、顯示文字對應衝突（fix-now；先做規格參數探測） |
| D1 | Bug I | Medium | advisor-resolved | availability 與 download 選的 cadId 可能不同；空 cadIdList 未定義；只有固定 3D 檔的型號被報成沒有 CAD → 共用選擇規則、空清單 `no_cad`、新 manual reason `fixed_reference_only`（Decision U） |
| D1 | Bug J | Medium | fixed | `StrEnum` 需要 3.11，steering 是 ≥3.10（fix-now） |
| D1 | Bug K | Medium | fixed | zip 大小要邊解邊計；Windows 名稱風險（`:`、保留名、尾端點空白、反斜線、只差大小寫）（fix-now） |
| D1 | Bug L | Medium | fixed | `restore()` 只在確定無效時刪除 session，不阻塞啟動（fix-now） |
| D1 | Smell M | Medium | fixed | 規則快取、兩種輪詢、cad 逾時缺時鐘注入點（fix-now） |
| D1 | Smell N | Medium | fixed | 測試案例缺口：token/userCode 不入 log、三個 CAD client 的解析點、T-20/T-86/T-22 錨點、錯誤情境 14（fix-now） |
| D1 | Smell O | Medium | fixed | 缺 log 契約：只寫 stderr、CAD 每步事件、永不記錄清單（含 receptionCode）（fix-now） |
| D1 | Smell P | Medium | fixed | R5.2 分類往下展開依賴未觀察的參數，沒有探測或備案（fix-now；派 worker 匿名探測） |
| D1 | Smell Q | Low | fixed | 契約小缺口：assess 無法組 misumi_url、RapidDesign status≠1、登入時 expires_at 來源、Throttle 並行保留時段、`/vona2/pc/system/api/*` 的 Origin/Referer（fix-now） |
| D1 | Smell R | Low | fixed | vendor_url 用黑名單清理 → 改用匿名 preview 資料或白名單（fix-now） |
| D1 | Smell S | Low | fixed | mini-racer 沒有版本範圍（fix-now） |
| D1 | Smell U | Low | fixed | 遠端 base URL 應為 https（否則警告）；登入頁回應加 `no-store` 與 `frame-ancestors 'none'`（challenge 後新增，fix-now） |
| D2 | Smell V | High | fixed | filelock 在不同 to_thread 工作執行緒取得與釋放會讓鎖卡住 → 每把鎖用專屬單執行緒 executor 取得與釋放，前面加 asyncio.Lock；同步區段可用單次鎖定呼叫 |
| D2 | Bug X | High | fixed | browse_categories 把每個子分類標成最底層 → 只回報被查詢節點本身是否為最底層，移除子分類的 is_leaf；T-25 加非葉 fixture |
| D2 | Bug W | Medium | fixed | Windows 上另一行程讀檔或防毒掃描時 os.replace 失敗 → 讀取也走鎖定路徑，os.replace 遇 PermissionError 短暫有限重試 |
| D2 | Bug Y | Medium | fixed | 已選的規格欄仍出現在 open_specs → 另列已選欄位與選定值 |
| D2 | Bug Z | Medium | fixed | 依賴其他輸入的加工數值被拒時回成「不完整」→ 全部輸入都有回 echo 但 completeFlag 仍為 0 時回 R7.5 錯誤與目前範圍 |
| D2 | Bug AA | Medium | fixed | price_basis 只看 session → 依回應有沒有 customer 區塊判斷；帶 session 卻沒有 customer 視為 AuthRejected |
| D2 | Bug AB | Medium | fixed | 清理程序會刪掉 commit 保留的舊檔 → 保留的舊檔移到 downloads/.orphaned/，清理不碰 |
| D2 | Smell AC | Low | fixed | state_lock_timeout 要大於最長持鎖時間；download 第 4 步重複 choose 規則；子值顯示文字比對規則；鎖檔累積（明寫接受）；整個 CAD 流程用單一期限 |
| D3 | Bug AD | Medium | fixed | 登入但回應沒有 customer 區塊就當成 session 被拒，沒有事實根據 → 先用 auth_check 確認 token：有效則回 LIST 並說明此帳號沒有客戶價；被拒才走續期（fix-now） |
| D3 | Bug AE | Medium | fixed | 續期途中被取消或被 within 期限截斷會遺失輪替後的 hash、所有行程被登出 → 續期作為不受呼叫者取消影響的工作，用自己的逾時，不受 within 限制（fix-now） |
| D3 | Smell AF | Medium | fixed | 缺少依賴的加工選項時回「不完整」卻沒有可行動的資訊 → 範圍與基礎回應不同的選項列為可能必填（fix-now） |
| D3 | Smell AG | Low | fixed | within 範圍要以 task 為單位（ContextVar）；節流等待後再檢查期限；.orphaned 中被取代的舊檔加標記讓清理可刪（fix-now） |
| I1 | Bug A | High | fixed | 封鎖只在節流等待前檢查，已排隊的請求仍送往等待期間被封鎖的主機 → 送出前再檢查（含同行程並行與他行程寫入的封鎖） |
| I1 | Bug B | High | fixed | T-105 取消取得的測試期待立即返回，與設計相反，60 秒後失敗 → 改測試（程式正確，不改程式） |
| I1 | Bug C | High | fixed | T-57 並行取得測試在恢復時記錄時間，對正確程式也失敗 → 改測試（不改程式） |
| I1 | Bug D | Medium | fixed | 任何以 `<` 開頭的 403 都被當成 HTML 封鎖（S3 的 XML 403 會讓主機冷卻）→ 只認 HTML；非 HTML 的 403 為 UpstreamError、不冷卻 |
| I1 | Smell E | Medium | fixed | within 內 download 被 http_total_timeout 截斷 → download 以剩餘期限為上限 |
| I1 | Smell F | Medium | fixed | error_response 對未對應的子類別回通用訊息，會掩蓋遺漏 → 移除通用分支，未對應就 re-raise |
| I1 | Smell G | Medium | fixed | 測試用主機替換暴露為環境變數 → 只保留注入的 Settings.host_overrides，不讀環境變數；HostTable 建立時檢查名稱 |
| I1 | Smell H | Medium | fixed | design.md 與程式介面漂移（Throttle.reserve/wait_until、HttpClient 建構參數、HttpRequest 欄位、without_deadline、blocked_kind、log_level、download 超量為 UpstreamError、error_response 欄位等）→ 同步進 design |
| I1 | Smell I | Medium | fixed | 測試碼引用 spec 文件 → 改成中性說明、測試名稱描述行為 |
| I1 | Smell J | Medium | fixed | T-104/T-106 跨行程測試沒有讓兩個行程同時執行 → 用 ready/go 事件對齊 |
| I1 | Smell K | Medium | fixed | FakeClock.until_waiting 以迴圈次數為上限，負載高時誤判 → 改以牆鐘時間為上限 |
| I1 | Bug L | Low | fixed | 逾時依「期限是否限制了總時間」分類，而不是期限是否已過 → 依 monotonic 是否已過期限分類 |
| I1 | Smell M | Low | fixed | 失敗與 download 的請求沒有 log；清除 .part 時的 PermissionError 會蓋掉原錯誤 → 都記 log、清除失敗只記 log |
| I1 | Smell N | Low | fixed | config.py 約 600 行五種職責 → 拆成 config/ package，由 __init__ re-export 公開名稱 |
| I1 | Smell O | Low | fixed | T-58 連線逾時與 T-104 寫入中途失敗的覆蓋不足 |
| I2 | Smell Q | Medium | fixed | T-59 只走 Content-Length 提早拒絕的路徑，串流計數與 .part 清除沒有被測到 → 加不帶 Content-Length 的串流回應，斷言目的資料夾沒有任何檔案 |
| I2 | Smell R | Low | fixed | T-104「寫入中途失敗」的名稱與說明不實；T-58 連線逾時半邊仍無測試 → 修正名稱與說明，或記錄無法低成本重現 |
| I2 | Bug S | Low | fixed | 以 monotonic >= deadline 判定期限已過，計時器提早觸發時誤判為 UpstreamError → 請求上限來自剩餘期限時給小容差 |
| I2 | Smell T | Low | fixed | Windows 上 getproxies 會讀系統 proxy（登錄檔），SOCKS 不支援 → design 與 README 說明 |
| I3 | Bug U | Low | fixed | SOCKS proxy 的錯誤訊息沒有指出 proxy 類型與來源 → 在 detail 中寫明 scheme 與來自系統／環境設定 |
| I5 | Smell V | High | fixed | host_overrides 的 key：程式用角色名稱、測試用真實主機名稱，設計兩讀皆可 → design 定為角色名稱（catalog、mauth、price、site、cadenas、webassistants），註明回應中的絕對網址不受覆寫、覆寫到同一個 fake 的角色共用冷卻；測試改用角色名稱 |
| I5 | Bug W | Medium | fixed | 關閉時不等進行中的續期，可能遺失輪替後的 hash → AuthSession 提供 close/drain，lifespan 在關閉 http 與 state 前呼叫 |
| I5 | Bug X | Medium | fixed | 登入頁無法啟動時 get_login_status 整個回錯誤 → 照樣回狀態，login_url 為 null 並說明 |
| I5 | Smell Y | Medium | fixed | 缺「續期遇網路錯誤保留 session.json」與「refresh 成功、auth_check 失敗時保存新 token」的案例 → 新增案例 |
| I5 | Smell Z | Medium | fixed | 實作偏離未記入 design（accepted_at、LoginPageUnavailable、re-export、續期失敗時保存、login_url 條件、auth_check／logout／refresh 分類、start_restore 位置、登入頁 CSS 與標頭）；未驗證事實未列入 → 同步 design，未驗證事實列入 facts／Phase 9 |
| I5 | Smell AA | Low | fixed | refresh invalid_token 的例外型別未命名，測試只斷言不是 UpstreamError → design 命名 AuthRejected，測試斷言確切型別 |
| I5 | Smell AB | Low | fixed | restore_timeout 上限、AuthServer.stop、T-14 分開顯示結果沒有案例或標記契約 → design 決定是否加列或最小標記契約 |
| I5 | Smell AC | Low | fixed | README 沒有 proxy 段落 → 補系統 proxy、NO_PROXY、SOCKS、TLS 攔截說明 |
| I6 | Smell AD | Medium | fixed | close() 等待進行中續期寫回沒有案例 → 新增案例：續期卡在 gate 時 close 不返回，放行後返回且 session.json 為輪替後的值 |
| I6 | Smell AE | Low | fixed | restore 上限用真實時間，design 說 Clock 是唯一時間來源；T-126 放寬成兩者皆可 → design 定義網路等待上限（HTTP 逾時、restore 上限）用真實時間，其他用 Clock；T-126 收緊 |
| I6 | Smell AF | Low | fixed | get_login_status 在登入頁無法啟動時、HostTable 拒絕未知角色或非 http 值皆無案例 → 新增案例 |
| I6 | Smell AG | Low | fixed | close() 等待「有界」但最壞約 2–3 分鐘 → design 寫明最壞情況 |
| I7 | Smell AH | Low | fixed | design 未定義 Host，url 參數一處叫 Host 一處叫 role → 在 api 段定義 Host(str, Enum)，值為六個角色名稱，參數名稱統一 |
| I7 | Smell AI | Low | fixed | T-126 只斷言等待上限，跳過等待的實作也會通過 → 加下限斷言 |
| I8 | Bug AJ | High | fixed | 加工選項無法經 specs 指定：基礎回應不帶 partNumber 時 alterationSpecList 為空，FC 等代碼被判 unknown_spec；測試只走 part_number 路徑 → spec-author 定方案 |
| I8 | Smell AK | High | fixed | search_parts 的規格篩選無從取得代碼：series/search 的分類 facet 被丟棄，get_series 的代碼是另一套；MISUMI 忽略未知參數不報錯 → spec-author 決定回傳 facet 或放棄 R4.3 |
| I8 | Bug AL | Medium | fixed | 同時有離散值與數值範圍的欄位，給非列出值（L=123）時仍列在 open_specs → 已給的代碼或有 echo 的數值欄視為已選 |
| I8 | Smell AM | Medium | fixed | 範圍隨其他輸入變動的數值欄，通過基礎檢查但組合為 0 筆時回 no_match 而無範圍（R7.5）→ spec-author 決定是否逐一排除取範圍 |
| I8 | Smell AN | Medium | fixed | T-34 沒走 part_number 路徑（不完整型號前綴 → 不完整、完整型號 → 完整）→ 錄 LHFRW、LHFRW4 並補測試 |
| I8 | Smell AO | Medium | fixed | Phase 3 程式與測試又出現引用 spec 文件／章節／案例 ID 的註解 → 改寫成事實本身 |
| I8 | Smell AP | Low | fixed | depends_on 列出所有其他輸入（含離散值），design 說只列拿掉後範圍會變的 → 統一 |
| I8 | Smell AQ | Low | fixed | browse_categories 重算葉判斷而不用 Category.is_leaf；cad.reason 的 getattr 防衛 → 改用模型欄位與 .value |
| I8 | Smell AR | Low | fixed | T-25 未知分類只斷言有 error → 斷言 code category_not_found 與建議不帶參數瀏覽 |
| I8 | Bug AS | Low | fixed | specs 收 JSON 數字時 pydantic 原始錯誤；"100.0" 原樣送出而 MISUMI 比對字串 → 接受數字並送正規化字串 |
| I8 | Smell AT | Low | fixed | （tester 回報）option_specs：完整回應格式未列、numericSpec 空殼如何分類、只在帶 partNumber 時出現、沒有選項時不出現無案例；T-31 測試名稱與內容不符 → design 補齊、測試更名 |
| I9 | Bug AU | Medium | fixed | 回應沒有規格篩選欄（如父分類 specSearchFlag=0）時 search_parts 不驗證篩選，把未篩選結果當篩選結果回傳 → 有 specs 而回應無篩選欄時 unknown_spec |
| I9 | Smell AV | Medium | fixed | T-28 的 L=123 測試只斷言不在 open_specs，拿掉修正仍通過 → 斷言列在 selected_specs 且值為 "123" |
| I9 | Smell AW | Low | fixed | validate_filters 的「已標記選取」檢查、0 筆無篩選欄重查、加工選項額外請求三個分支無測試 → 補測試；第三項若實際不會發生由 spec-author 決定刪除 |
| I9 | Smell AX | Low | fixed | specs 路徑第二步仍把型號已固定的尺寸值算進逐一排除，多一次請求且超過上限時與 part_number 路徑結果不同 → 第二步只送型號加延後的加工選項 |
| I9 | OOS-1 | Low | fixed | Phase 1–2 殘留引用 design／phase 的註解（tests/test_auth_session.py:35、tests/fakes/__init__.py:127、src/misumi_mcp/api/endpoints.py:3）→ 順手改寫 |
| I10 | Smell AY | Medium | fixed | resolve_part_number 的請求規則沒有測試釘住（needs_elimination 的 guide 條件、無剩餘輸入時重用基礎回應、延後步驟只送型號＋選項），三個突變全數通過 → 斷言送出的請求數與參數 |
| I10 | Bug AZ | Medium | fixed | 清單型加工選項沒有「是否套用」檢查；MISUMI 對不接受的加工值會靜默忽略，可能回傳不含該選項的完整型號 → spec-author 定規則（selectedFlag 檢查、hidden 值是否預先拒絕），並做匿名探測 |
| I10 | Smell BA | Low | fixed | 三個分支未釘住：is_complete 的模板檢查、candidates 恰為 10 筆的邊界、離散值已給但未被標記的已選分支 → 各補一個測試 |
| I10 | Smell BB | Low | fixed | candidates 原樣列出模板列（如 PSFJ6-[15-900/1]），agent 回傳給 part_number 會失敗 → spec-author 決定排除、標記或在工具說明註明 |
| I11 | Smell BC | Low | fixed | 模板完整性測試在拿掉檢查時因 series_detail 404 回錯誤而照樣通過 → 斷言無 error、complete 為 False、candidates 不含模板列，並註冊 SFJ detail 路由 |
| I12 | Bug BD | Medium | fixed | discountRate 從 line 的 discount 讀，但錄到的回應 discount 在 salesPrice 底下；合成 fixture 與程式互相配合 → 兩處都讀，facts §10 item 25 加 discount 位置，測試補 salesPrice.discount 版本 |
| I12 | Smell BE | Medium | fixed | customer 在 detailList 那一筆的位置沒有測試，拿掉檢查仍全綠 → T-108 寫明兩個位置，參數化測試 |
| I12 | Smell BF | Low | fixed | 頂層 errorMessageList 附到每一筆 messages 沒有測試 → T-142 加變體 |
| I12 | Smell BG | Low | fixed | 非 no_customer_pricing 時不應有 message 欄位，沒有斷言 → T-35 斷言不存在 |
| I12 | Smell BH | Low | fixed | get_price 的輸入檢查（空 quantities、0、負數、空型號）沒有案例與測試 → 新增案例 |
| I14 | Smell BI | High | fixed | 兩個測試假設開著的檔案會擋住刪除／換名，只在 Windows 成立，Linux harness 會失敗（T-102 sweep、T-147 TargetInUse）→ 改用 os.replace／shutil.rmtree 接點，實檔版本加 Windows-only 標記 |
| I14 | Smell BJ | High | fixed | provider 條款檢查沒有測試，拿掉仍全綠 → T-16 加 misumi_cad 已同意、provider 條款缺少的測試 |
| I14 | Smell BK | Medium | fixed | 換入新內容失敗、舊目錄成功換回的路徑沒有測試 → 只讓 content 換名失敗，斷言舊檔回到原位、.orphaned 為空 |
| I14 | Smell BL | Medium | fixed | design 自相矛盾：錯誤情境要 Blocked／UpstreamError 帶 misumi_url，錯誤表沒有 → spec-author 定機制（CadService 解析系列後包裝），implementer 實作 |
| I14 | Smell BM | Medium | fixed | CAD 可用性預測失敗時整個 resolve_part_number 失敗 → spec-author 決定降級或維持並寫明 |
| I14 | Smell BN | Medium | fixed | Windows 保留名稱集合重複兩份 → 單一來源 |
| I14 | Smell BO | Low | fixed | T-74「標頭宣告很小」測試其實是 CRC 錯誤造成 → 誠實斷言或修改案例文字 |
| I14 | Smell BP | Low | fixed | generate 後的期限檢查、stage 的外部 zip 分支無設計依據也無測試 → 移除 |
| I14 | Smell BQ | Low | fixed | CadJob.session 可能持有續期前的 token → _choose 後重新取 session |
| I14 | Smell BR | Low | fixed | 壓縮檔名規則四個縫隙（casefold、目錄項目計數、保留名結尾空白、與 zip 同名的頂層目錄）→ 補齊 |
| I14 | OOS-1 | Low | fixed | CAD_TIMEOUT_SECONDS 沒有上限，但 sweep 假設 .work 超過 1 小時無人使用 → 設定檢查加上限 |
| I15 | Smell BS | Low | fixed | 與 zip 同名的項目、目錄項目計數兩條規則沒有被測試釘住（突變存活）→ 補 download.zip／DOWNLOAD.ZIP／download.zip/a 與「最後一項是目錄」的案例 |
| I15 | Smell BT | Low | fixed | provider 拿到續期後 session 的規則沒有測試 → 續期後下載成功，斷言 provider 收到新 token |
| I15 | Smell BU | Low | fixed | design 仍寫「檔案數超過 2000」，程式已改計所有項目 → 改為項目數（含目錄） |
| I16 | Smell BV | High | fixed | CAD 步驟 log 的 context manager 在 service 與 RapidDesign provider 各一份，Phase 7–8 會再複製 → 抽成 cad 套件內單一 helper |
| I16 | Bug BW | Medium | fixed | outPutPath 被拆成 host 與 path 記入 log（DEBUG 與下載失敗的 WARNING），只遮蔽完整網址無效；T-97 因假路徑含使用者代碼而沒抓到 → 路徑也登記遮蔽，假路徑改成真實形狀並把路徑加入 T-97 秘密清單；design 修正理由文字 |
| I16 | Smell BX | Medium | fixed | T-153 的型號不符測試其實是主檔 stem 觸發，zip 檔名證據沒被驗證 → zip 名稱不符但主檔相符仍須 PartMismatch |
| I16 | Smell BY | Low | fixed | 三條錯誤路徑無測試：等待不超過期限、inquire 完成但沒有 outPutPath、request_cad 沒有 receptionCode → 補測試 |
| I16 | Smell BZ | Low | fixed | 處理失敗的錯誤 host 取自預設主機表而非實際呼叫的主機；processing_status 型別應為 Literal → client 帶出實際 host、收緊型別 |
| I17 | Smell CA | Low | fixed | cad/steps.py 未出現在 design 與 structure.md；query 也被登記遮蔽但 design 只說兩個值 → design 寫明 cad_step 與 query；structure.md 加入（S6） |
| I18 | Smell CB | High | fixed | zip 檔名安全 helper 在 RapidDesign 與 CADENAS 各一份，且缺 archive.py 的 Windows 保留名稱規則；Phase 8 會有第三份 → 抽成單一 helper（與 archive 共用元件規則），單元測試一次 |
| I18 | Smell CC | Medium | fixed | 取消時回收子行程沒有測試（突變存活）→ T-71 加取消案例；父端逾時無法經公開 API 觸及，接受不測 |
| I18 | Smell CD | Medium | fixed | find_type_service.js 404 應為 UpstreamError 而非 no_rule_file，沒有測試 → T-87 加案例 |
| I18 | Smell CE | Low | fixed | MESSAGE 測試的 fixture 沒有 ZIPFILE，忽略 MESSAGE 也會通過 → 改用同時有 MESSAGE 與 ZIPFILE 的合成檔 |
| I18 | Smell CF | Low | fixed | tblVars 非純量、prj 少於三段、快取寫入時清除過期、1 MiB 行長上限四項無測試 → 補測試 |
| I18 | Smell CG | Low | fixed | RulesFormatChanged 訊息說「無法在這台機器上計算」，其實是 CADENAS 網站改版 → 修改訊息 |
| I18 | OOS-1 | Low | fixed | download.xml 的絕對網址不限主機 → 只接受實際呼叫的 CADENAS 主機（小幅加固，一併處理） |
| I19 | Smell CH | Low | fixed | T-156 列出 CON.tar.zip 但測試沒有，第一個點的規則沒被釘住（rsplit 突變存活）→ 主 agent 補上參數並以突變確認會被抓到 |
| I20 | Smell CJ | High | fixed | 同主機轉址規則與 download.xml 抓取在 CADENAS 與 webassistant 各一份，query 參數 helper 三份 → api 層單一 query_value、轉址解析、download.xml helper，轉址 helper 單元測試一次 |
| I20 | Bug CI | Medium | fixed | T-48 無 3D 測試只清掉 facet 與系列的 cadTypeList，型號列仍有 cadType 2，程式正確 → 清空每列 cadTypeList，修正 docstring |
| I20 | Smell CK | Medium | fixed | T-79 期限測試無法分辨是否用滿期限（提早放棄的突變存活）→ 斷言 raise 時 now+1 > deadline |
| I20 | Smell CL | Medium | fixed | T-157 缺 scheme 不同的變體（只比 netloc 的突變存活）→ 加同 netloc 的 https |
| I20 | Smell CM | Low | fixed | info= 參數不存在時略過預檢無測試；空值被當作有帶 → 定為空值視同不存在，T-158 加兩列 |
| I20 | Smell CN | Low | fixed | 主檔 stem 只去一組括號的規則無測試（貪婪突變存活）→ 加兩組括號的例子 |
| I22 | Bug CO | High | fixed | _format_versions 把 fileTypeList[] 當成格式組，真實形狀是 fileTypeList[].formatList[]，真實資料一律回 {}，CADENAS 永遠退回 SOLIDWORKS-NATIVE → 多走一層 formatList，測試不改 |
| I22 | Smell CP | Medium | fixed | design Testing Strategy（~1753）與 tasks 9.1／9.4 把 fileTypeList 的元素寫成格式組，與 CadInfo 表、T-176、facts 矛盾 → 全部改為 fileTypeList[].formatList[] |
| I22 | Smell CQ | Low | fixed | auth_server.py 未通過 ruff format → 格式化 |
| I22 | Smell CR | Low | fixed | terms.lock 被占用時登入要等兩次鎖逾時（預設約 180 秒）→ 條款寫入已 StateBusy 時不再為狀態列等同一把鎖 |
| I22 | Smell CS | Low | fixed | otherFileTypeList 不讀的測試送空 fileTypeList，對什麼都不讀的 parser 也會通過 → 兩邊各放一組，只列第一組 |
| I22 | Smell CT | Low | fixed | GET /<nonce>（無結尾斜線）頁面的相對網址全部落在 nonce 外，送出密碼後才看到網址失效 → nonce 與 Host 檢查通過後 GET/HEAD 302 到相對的 <nonce>/（保留 query），POST 仍 404（原 OOS-1，主 agent 併入本週期） |
| I23 | — | — | — | 0 issues（advisor 確認收斂） |
| I24 | Smell CU | Low | fixed | 三個測試檔未通過 ruff format → 格式化（accepted without challenge） |
| I24 | Smell CV | Low | fixed | login 的 logged_in 來自 status()、EXPIRED_UNCONFIRMED 且登入頁無法啟動時的合併訊息沒有案例 → T-191 加子案例並補測試 |
| I24 | OOS-1 | Low | false-positive | ProcessLock 行程內 asyncio lock 等待沒有逾時；符合 design（逾時只針對檔案鎖），目前行程內持有者都有界 → 不處理 |
| I25 | — | — | — | 0 issues（advisor 確認收斂）；Phase 10 實測修正（10.8–10.13）收斂 |
| I26 | Smell CW | Medium | fixed | 1 小時預設在 parsing.py 與 session.py 各一份，續期路徑的 fallback 已成死碼 → 單一常數放 api 層，續期直接用 grant.expires_in（accepted without challenge） |
| I26 | Smell CX | Low | fixed | status() docstring 未列「200 本文無法辨識」→ 補上 |
| I26 | Smell CY | Low | fixed | session.py 一行英文註解違反 steering（註解用繁中）→ 改繁中 |
| I26 | Smell CZ | Low | fixed | 三個測試檔未通過 ruff format → 格式化 |
| I26 | Gap DA | Low | fixed | T-195／T-198 案例列落後於 design 與測試（401、空值、效期邊界、無 hash 時的 WARNING）→ 補案例列，測試加 WARNING 斷言 |
| I26 | Gap DB | Low | fixed | fake 在輪替後仍接受舊 hash → 接受續期時移除舊 hash，加第二次續期用新 hash 的檢查 |
| I27 | Gap DC | Low | fixed | 數字字串效期測試用 "3600"，與預設值相同，忽略字串也會通過 → 改用 "1800" 並斷言沒有 WARNING（accepted without challenge） |
| I28 | — | — | — | 0 issues；Phase 10 續期回應形狀修正（10.7、10.8）收斂 |
| I29 | Smell DD | Medium | fixed | 無法解析的 Date 案例期望 3600，等於預設值，壞掉的 fallback 也會通過 → 改用 now+1800 斷言 1800（accepted without challenge） |
| I29 | Smell DE | Low | fixed | test_login_status.py 未通過 ruff format → 格式化 |
| I29 | Smell DF | Low | fixed | 測試 docstring 宣稱以 Date 而非 now 為基準，但該測試中兩者相同 → 改 docstring 或讓 now 與 Date 不同 |
| I30 | — | — | — | 0 issues；效期時間戳修正（10.9、10.10）收斂 |
| D4 | Smell AH | Medium | fixed | T-154 舊測試沒有 Phase 9 任務負責刪除，且 9.1 後無法編譯；fake 的 cadenas_info 仍是舊型別 → 7.6 標 [~]，9.5 明列刪除並改 fake 簽名 |
| D4 | Bug AI | Medium | fixed | 條款記錄失敗時 login-ok 頁仍自動關閉、又叫使用者在沒有表單的頁面重送 → 失敗時不自動關閉並顯示 relogin 連結，補案例 |
| D4 | Smell AJ | Medium | fixed | SMC 的 download.xml／zip 有同樣的「尚未放上」404 競態卻沒有重試，限定 CADENAS 的理由沒有證據 → 抽成 api 層單一有期限的 404 重試 helper，兩個 provider 共用 |
| D4 | Smell AK | Low | fixed | relogin 送出失敗時狀態列未定義 → login-failed 顯示與 GET 相同的登入狀態列 |
| D4 | Smell AL | Low | fixed | 明文警告條件與 R1.9 不同（127.0.0.1 的 http 基底也會警告）→ 條件改為非 https 且主機不是 127.0.0.1，T-185 加變體 |
| D4 | Smell AM | Low | fixed | Test Approach 的 Clock 注入清單漏 T-179 → 補上 |
| D4 | Decision AN | — | advisor-resolved | 登入成功後自動關閉在一般 POST 下幾乎不會成功 → Option 2：page.js 以 fetch 送出同一路由並替換頁面內容，無 JS 時退回一般 POST（見 §2 Decision AN） |
| D4 | OOS-1 | Low | fixed | 結果頁重新整理會重送密碼 → 腳本路徑隨 Decision AN 一併消除 |
| D5 | Bug AO | Medium | fixed | 腳本路徑把 400 rejected_input 變成泛用 submit-error，丟掉伺服器訊息且頁面卡住 → page.js 對 login 路由回的 text/html（200 與 400）一律換入，submit-error 只用於網路錯誤與其他狀態；帳密欄加 required（accepted without challenge） |
| D5 | Bug AQ | Medium | fixed | retry_not_found 從 HttpClient 讀期限，但 T-179／T-188 與 SMC 輪詢用 job.deadline，provider 測試不進 within → helper 改收明確的 deadline 參數，provider 傳 job.deadline，移除 current_deadline() |
| D5 | Smell AP | Low | fixed | 伺服器重啟後 nonce 失效，submit-error 卻叫使用者重新整理 → 404 時說明網址已失效、請 agent 重新呼叫 login；固定 404 頁同樣說明 |
| D5 | Smell AR | Low | fixed | 任務 9.3 明文警告條件前後不一 → 改為與 design、T-185 一致 |
| D6 | Smell AS | Low | fixed | CadService 期限段落未列 404 重試 → 補上 deadline=job.deadline（accepted without challenge） |
| D7 | — | — | — | 0 issues，/update-spec 設計收斂（D4–D6 共 12 項＋Decision AN 全數處理） |
| D8 | Bug AT | High | fixed | get_price 以 status().logged_in 決定是否用 session；status 改為會續期並回報過期後，過期 session 會悄悄拿匿名定價 → 改以「有無保存的 session」判斷，續期交給 with_session；補案例（挑戰後確認只影響 get_price） |
| D8 | Smell AU | Medium | fixed | status 步驟 3 的理由與事實不符（工具在該情況是 UpstreamError，不會用保存的 token）→ 改正說明 |
| D8 | Smell AV | Medium | fixed | Phase 10 檔案擁有與順序不完整（10.2 vs 10.8／10.9、10.5、10.1、10.6 vs 10.9）→ 補依賴與順序 |
| D8 | Smell AW | Low | fixed | refresh 成功、auth_check 失敗時新 token 已寫回，status 仍報已過期 → 失敗後以新的 snapshot 判斷 |
| D8 | Smell AX | Low | fixed | EXPIRED_UNCONFIRMED 文字只說網路，RateLimited／Blocked 也會進入 → 依原因或放寬措辭 |
| D8 | Smell AY | Low | fixed | 沒有任務去確認 200 無 token 回應的實際欄位（facts §10 #28）→ 10.2 加觀察步驟 |
| D8 | OOS-1 | Low | fixed | design 寫相對連結 ?relogin=1，程式是 ./?relogin=1（無 JS 結果頁需要）→ design 改為 ./?relogin=1（主 agent 併入） |
| D9 | Smell AZ | Low | fixed | 10.2 續期形狀觀察步驟只寫失敗分支，且無條件要求重做 10.1 → 補成功分支、閒置時間安排，僅在登入真的被清除時重做 10.1 |
| D10 | — | — | — | 0 issues，Phase 10 實測發現（SMC NB 字尾、登入狀態過期誤報、補同意條款破壞自動關閉）的設計收斂 |
| D11 | Bug BA | High | fixed | 欄位選錯時 auth_check 對錯誤值若回 400 而無 errorList 會成為 UpstreamError，「refresh 成功、check 失敗」的寫回會把錯的 token 存成新 session，狀態報已登入但工具全失敗 → auth_check 的 HTTP 400 視為 AuthRejected（facts 記載未登入回 400），10.2 失敗分支擴大並清理 live 資料目錄 |
| D11 | Smell BB | Medium | fixed | 任務 10.10／10.11 仍描述已撤回的規則與已刪除的 fixture → 改寫為現行規則 |
| D11 | Smell BC | Low | fixed | EXPIRED_UNCONFIRMED 對使用者的原因列表沒有「回應無法辨識」→ R1.4、頁面、工具訊息補上 |
| D12 | — | — | — | 0 issues；續期回應形狀修正的設計收斂（auth_check 400 → AuthRejected 不影響 restore／with_session 的其他行為） |
| D13 | Bug BD | High | fixed | 有 session 與 hash、但 expires_in 缺少或非數值的 200 被當成無法辨識而丟棄已輪替的 token，下次續期被拒而登出 → 接受 grant，效期預設 1 小時並 WARNING；只有缺 session 或 hash 才無法辨識 |
| D13 | Smell BE | Low | fixed | get_price 的「續期沒有完成」括號漏「回應無法辨識」→ 補上 |
| D14 | Smell BF | Low | fixed | 11.4 的成功判斷會把未確認的寫回當成確認、且沒有檢查效期單位 → 成功須無續期 WARNING、記錄效期分鐘數；parser 對 1–86400 秒以外的效期用預設並 WARNING |
| D15 | — | — | — | 0 issues |
| D16 | — | — | — | 0 issues；續期回應形狀修正（含驗證步驟與未確認寫回的 WARNING）設計收斂 |
| D17 | Smell BG | Medium | fixed | 效期以本機時間換算，時鐘偏差會讓續期點偏移，快 55–60 分鐘時每次工具呼叫都續期 → 以回應的 Date header 為伺服器時間換算（缺少時用 now），有效範圍下限提高到大於續期提前量（accepted without challenge） |
| D17 | Smell BH | Low | fixed | 「expires_at 就是那個時間戳」不精確（捨去小數）→ 改寫，測試由同一定義推導期望值 |
| D17 | Smell BI | Low | fixed | fake 的時鐘只從 conftest 接上，test_login_status 直接建構 fake → fake 用所掛 upstream 的時鐘 |
| D17 | Smell BJ | Low | fixed | 11.4 說明仍以秒解讀 → 改為換算後的效期，並註明 10.9 後重跑 11.4 即為 live 驗證 |
| D18 | Bug BK | High | fixed | aiohttp 的 FakeUpstream 一定補上牆鐘 Date，「無 Date」案例無法經由 fake 產生，兄弟案例會因錯的理由通過 → 10.10 明寫此事、無 Date 案例改用回傳自建 HttpResponse 的 client stub、fake 每次接受的續期都明確設 Date、更正 test_cad_service 的說明（主 agent 以 aiohttp 原始碼確認） |
| D18 | Smell BL | Low | fixed | 續期步驟 4 宣稱效期不晚於 MISUMI，與無 Date 慢時鐘的情況矛盾 → 限定範圍 |
| D19 | Smell BM | Medium | fixed | T-193 第二次續期的本文沿用固定時間戳，續期走預設效期而仍通過 → 由 REFRESH_OK 衍生的 refresh_body 在送出時以時鐘重算 expires_in（accepted without challenge） |
| D19 | Smell BN | Low | fixed | FakeUpstream 沒有公開的時鐘存取 → 10.10 加入 upstream.py 並加一個小的公開存取 |
| D19 | Smell BO | Low | fixed | 續期步驟 4 對 Date 形式仍寫絕對「不會晚於」→ 補上 Date 秒級精度的但書 |
| D20 | Smell BP | Low | fixed | 「捨去小數」可讀成作用在基準時刻，與步驟 4 的承諾矛盾 → 改為「差值捨去小數」（主 agent 直接修正一個詞） |
| D21 | — | — | — | 0 issues（D20 審查者表示 BP 修正後無其他發現；BP 為單一措辭修正，主 agent 驗證後關閉）；效期時間戳修正設計收斂 |

D1 challenge：主 agent 提出 Decision T 的第 4 個方案、遠端 harness 的漏洞與 FixedFile provider 三個問題；reviewer 同意 Option 4、新增 Smell U、反對 v1 做 FixedFile provider（無法完整性驗證）。Medium/Low 全部 fix-now（advisor 建議，方向明確，文件階段修正成本最低）。
D2 challenge：主 agent 提議所有鎖都用單次 to_thread 呼叫完成；reviewer 指出續期與 commit 需在持鎖期間 await，改為每把鎖專屬單執行緒 executor；Bug X 選擇只回報被查詢節點。無降級。
D3：全部為 Medium/Low、方向明確，主 agent 讀過並同意，accepted without challenge；依使用者偏好全部 fix-now。
D4：0 issues。收斂 challenge（跨文件一致性、新基礎設施案例錨點）確認 0 issues，設計審查收斂 (advisor concurred, 2026-11-12)。
I1 challenge：主 agent 詢問 G 的解法（只保留注入接口）與 P 的預設（使用環境 proxy 但不讀 .netrc）；reviewer 同意，補充 NO_PROXY、測試隔離、TLS 攔截說明四點限制。無降級。
I2：全部為 Medium/Low、方向明確，主 agent 同意，accepted without challenge；全部 fix-now。
I3：1 個 Low（Bug U），fix-now。I4：0 issues，實作審查收斂 (advisor concurred, 2026-11-12)。
I5（第 2 階段，新 reviewer）challenge：主 agent 提議 V 採角色名稱；reviewer 同意並補兩點設計說明。無降級。
第 2 階段收斂：I5（9 項）→ I6（4 項，皆 Medium/Low、無程式 bug）→ I7（2 項 Low）全數修正。最終全套測試 116 passed、ruff 乾淨。
第 3 階段收斂：I8（11 項）→ I9（5 項）→ I10（4 項，換新 reviewer）→ I11（1 項 Low）全數修正；BC 修正以突變（拿掉模板完整性檢查）確認會被抓到。全套測試 193 passed、ruff 乾淨。共錄製匿名 fixture 約 60 次請求，無 403／429。
第 4 階段收斂：I12（5 項：2 Medium、3 Low）→ I13（0 項；上輪存活的突變全數被抓到）。匿名錄製 3 次查價、1 次型錄請求，無 403／429；客戶價 fixture 皆為合成。全套測試 234 passed。
第 5 階段收斂：I14（10 項＋OOS-1，含 2 High：Linux 上會失敗的 handle 測試、provider 條款檢查無測試）→ I15（3 項 Low）全數修正；最後由主 agent 以突變確認 BS（zip 同名、目錄計數）與 BT（續期後 session）皆被抓到。全套測試 379 passed。
第 6 階段收斂：I16（5 項，含 High：步驟 log 重複）→ I17（1 項 Low，design 與 steering 補上 cad_step）。上輪存活的突變全數被抓到。本階段全為合成 fixture，無網路請求。全套測試 406 passed。
第 7 階段收斂：I18（6 項＋OOS-1，含 High：zip 檔名 helper 重複且缺保留名稱規則）→ I19（1 項 Low）全數修正。匿名錄製 CADENAS 靜態檔與 test.vbs 共 11 次，無 403／429；cgi2pview、download.xml、zip 一律合成。實錄發現規則檔結尾是包住 onPN() 的條件區塊（已寫入 facts §5.6.6）。全套測試 519 passed。
第 8 階段收斂：I20（6 項，含 High：同主機轉址與 download.xml 抓取重複）→ I21（0 項）。匿名錄製 SMC resolve_part 4 次，無 403／429；generate、download.xml、zip 一律合成。全套測試 659 passed。
第 9 階段收斂：I22（6 項，含 High：格式清單少讀 formatList 一層，被盲寫測試抓到；CT 由範圍外發現併入）→ I23（0 項）。Medium／Low 皆屬明確修正，直接修，未另行批次詢問。全套測試 729 passed。
第 10 階段收斂：實測修正（10.1–10.6）I24（2 項 Low）→ I25（0 項）；續期回應形狀（10.7、10.8）I26（1 Medium、5 Low）→ I27（1 Low）→ I28（0 項）。Medium／Low 皆屬明確修正，直接修。全套測試 785 passed。
第 10 階段（續）收斂：效期時間戳修正 D17–D21 → 10.9／10.10 → I29（1 Medium、2 Low，皆測試）→ I30（0 項）。全套測試 801 passed。
Phase 10 規格驗證（2026-11-13）：tasks-design 驗證 F1（11.8 在 Phase 11 調整既有測試）由主 agent 接受為第二個 live 依賴例外，理由同 11.7（需要 live 重錄的 fixture）；F2（11.4 失敗診斷引用 design 未定義的 log 字串）改為以結果判斷，log 只作參考；N1（11.7、11.8 加依賴行）不採用：spec-verifier 的規則是測試任務不帶依賴行，順序寫在 Phase 11 前言；N2（facts §10 #23）維持未決，不屬本週期。

**Round naming**: `D{N}` = design review round N; `I{N}` = implementation review round N
**Status values**: `pending` / `fixed` / `waived` / `backlogged` / `decision-resolved` / `advisor-resolved` / `false-positive`

---

## 2. Architecture Decisions

Each choice escalated for resolution. The reviewer does not resolve on the user's behalf; the main agent routes it through the advisor gate. A Decision the **user** answers via `AskUserQuestion` is written here on the spot; a Decision the **advisor** settles is written here tagged `[advisor-resolved · user-confirmed 2026-11-14]` with `Rationale (advisor, YYYY-MM-DD)`, then surfaced at the briefing for the user to confirm or override (see the plugin's `references/advisor-gate-guide.md`).

### Decision T：登入頁如何證明條款是真人同意的 `[advisor-resolved · user-confirmed 2026-11-14]`

- 來源：D1 Bug A
- 選項：(1) 綁定登入那個瀏覽器的 HttpOnly cookie；(2) 每次送出條款都再輸入密碼；(3) 只靠網址識別碼，放寬 R3.3；(4) 不設獨立的條款端點，條款勾選只在帳密表單上，只有在同一次請求 MISUMI 接受帳密時才記錄同意。
- 選擇：**Option 4**。同意綁定同一次請求 `auth_check` 回的 `user_code`；不勾任何條款也能登入；登入結果與條款寫入結果分開回報；已登入者開啟登入頁仍提供帳密表單，`TermsMissing` 訊息寫明「請重新輸入 MISUMI 帳密並勾選條款」。R3.7（已登入時不需再輸入帳密即可同意）刪除。
- Rationale (advisor, 2026-11-12)：agent 沒有密碼，無法產生會記錄同意的請求，不需要新增狀態；條款很少變動且以帳號為單位，補同意時再輸入一次帳密的成本低。R3.7 是 spec 撰寫時加入的，不是使用者的要求。

### Decision U：只有固定 3D 檔的型號怎麼處理 `[advisor-resolved · user-confirmed 2026-11-14]`

- 來源：D1 Bug I（challenge 時主 agent 提議做 FixedFile provider，reviewer 反對）
- 選項：(1) v1 新增 FixedFile provider 直接下載 `fixed3DCadList` 的檔案；(2) 回傳新的 manual reason `fixed_reference_only`，請真人從 MISUMI 頁面下載。
- 選擇：**Option 2**，並在 backlog 記錄「觀察固定 3D 檔是否逐型號、是什麼格式」。
- Rationale (advisor, 2026-11-12)：固定檔可能是系列層級的代表模型，檔名不含型號，完整性檢查無法通過；為了通過而放寬，會削弱「絕不回傳錯的模型」這個核心保證。抽樣只有 1/30。

### Decision P：對外 HTTP 是否使用系統 proxy 設定 `[advisor-resolved · user-confirmed 2026-11-14]`

- 來源：I1 Decision P
- 選項：(1) 使用環境的 proxy 設定；(2) 只認專屬的 `MISUMI_MCP_HTTPS_PROXY`；(3) 不支援 proxy。
- 選擇：**Option 1 的變體**：維持 aiohttp `trust_env=False`，自己以 `urllib.request.getproxies()` 取得 proxy、每個請求帶 `proxy=`，以 `proxy_bypass` 遵守 `NO_PROXY`，不讀 `.netrc`；Settings 欄位可關閉（測試用）；README 說明 TLS 攔截式 proxy 需要系統信任其根憑證。
- Rationale (advisor, 2026-11-12)：沒有 proxy 的機器行為不變，需要 proxy 的 harness 不必額外設定；proxy 經 CONNECT 轉送 HTTPS，看不到 token；不讀 `.netrc` 避免意外附加帳密。

### Decision Q：預設請求間隔 `[advisor-resolved · user-confirmed 2026-11-14]`

- 來源：第 1 階段收斂時檢查非功能需求（組型號、查價在預設節流下 10 秒內完成）
- 問題：預設最小間隔 2.0 秒時，`resolve_part_number` 最壞情況（基礎 + 縮小 + 最多 3 次逐一排除 + `cad/preview`，共 6 個請求）光等待就約 10 秒，超過 10 秒目標。
- 選擇：預設最小間隔改為 **1.0 秒**（仍可用環境變數調整；每小時上限不變）。
- Rationale (advisor, 2026-11-12)：研究時以 ≥1 秒間隔打約 60 次未遇到 429；網站本身載入一頁就並行發出數十個請求，1 秒仍然保守。

### Decision R：續期遇網路錯誤時是否清除登入狀態 `[main-agent-resolved · user-confirmed 2026-11-14]`

- 來源：I5 修正時，spec-author 發現 R2.3 字面（「續期失敗則清除登入狀態」）與設計（只有明確拒絕才清除）不一致
- 選擇：**只有 MISUMI 明確拒絕續期才清除**；網路錯誤或逾時保留已存的 session，回傳稍後重試的上游錯誤。R2.3 已改寫，與 R2.7（啟動時同規則）一致；T-124 驗證。
- Rationale：網路不穩不該讓使用者被登出、重新輸入密碼；保留的 token 若真的失效，下次呼叫會得到明確拒絕再清除。


### Decision V：登入方式（串流真站登入 vs 本機帳密表單） `[user-decided]`

- 來源：使用者反映自製帳密頁像釣魚、登入後狀態不清，提議改用 104mcp 的串流真站登入。
- 實測（2026-11-13）：headless patchright Chromium 開 tw.misumi-ec.com 首頁一次即回 403「Access Denied」（只設 `AKA_A2`），依不繞過防爬規則未重試（facts §10 item 27）。
- 選擇（user, 2026-11-13）：**保留本機帳密表單**，但 UI 要清楚、明確說明不保存帳號密碼、登入成功自動關閉頁面。串流登入不做。

### Decision AN：登入成功後的自動關閉如何實現 `[advisor-resolved · user-confirmed 2026-11-14]`

- 來源：D4。一般表單 POST 會讓分頁有兩筆歷史紀錄，瀏覽器拒絕 `window.close()`，自動關閉幾乎不會發生。
- 選擇：**Option 2**——`page.js` 攔截送出，以 fetch POST 同一路由、同一 urlencoded body，解析回應並替換頁面；fetch 失敗或非 200 只顯示失敗，不自動退回一般送出（避免密碼送兩次）；無 JS 時仍是一般 POST。伺服器不區分送出方式。
- Rationale (advisor, 2026-11-13)：使用者明確要求自動關閉，Option 1 形式上滿足卻幾乎不生效，Option 3 放棄需求；fetch 路徑也順帶消除重新整理重送密碼的問題。代價是多一段需人工驗證的前端行為（Phase 10.1 以 Edge 從終端機連結開啟、以及貼到既有分頁兩種情境人工確認）。


### Decision R 的修訂：續期回 200 但沒有新 token `[user-decided · superseded]`

- 後續（user, 2026-11-13）：實測 200 本文是 snake_case（`access_token_key` 等），續期其實成功；本修訂撤回。現行規則：無法辨識的 200 → UpstreamError、保留 session；`auth_check` 的 400 → AuthRejected（避免選錯欄位時存下無效 token）。

- 來源：Phase 10 實測（2026-11-13）：access token 過期後續期回 HTTP 200，本文沒有 `accessTokenKey`；舊分類視為上游錯誤而保留 session，狀態一直顯示已登入。
- 選擇（user, 2026-11-13，於 Spec Briefing 確認）：這種回應視同明確拒絕，清除 session，請真人重新登入；WARNING 只記頂層欄位名稱。另確認：session 尚未到期而續期遇網路錯誤時，狀態仍報已登入與原到期時間。
- Rationale：沒有 token 的回應無論原因都無法使用，維持原分類會無限停在上游錯誤；誤判的代價是一次重新登入。實際回應形狀待 facts §10 #28 確認。

---

## 3. Waivers (deliberate waivers)

A structured record of "which principle is violated, why it is accepted, the trade-off". Written here when an issue's resolution is "keep it, do not fix".

### W1：跨階段的整合測試案例不拆分（tasks-design 驗證 F1 Tier B）

- 違反的規則：測試任務與它覆蓋的實作在同一個階段。
- 範圍：T-5、T-6、T-15、T-17、T-33、T-38、T-46、T-47、T-48、T-50、T-80、T-97（行為橫跨多個階段的整合案例），以及 live e2e T-82–T-86。
- 為什麼接受：這些案例驗證的是「所有工具／所有 provider 合在一起」的行為（例如沒有任何工具能同意條款、錯誤對應涵蓋所有例外、log 不含祕密），在最後一個參與的階段才有完整意義；拆成每階段一個 ID 只增加案例數，不增加保護。live e2e 需要真人登入一次，集中在第 9 階段才不會讓真人在實作途中多次介入。
- 代價：較早階段的部分行為要到較晚階段才被這些案例驗證；各階段仍有自己的單元與介面案例。
- 決定者：主 agent（2026-11-12）；使用者確認（2026-11-14）。

### W2：T-58 的連線逾時沒有自動化測試

- 違反的規則：Test Cases 每一列都有對應的測試。
- 範圍：T-58 中「連線時間上限」的部分（`http_connect_timeout_seconds`）；總時間上限有測試。
- 為什麼接受：在 loopback 上無法穩定重現「連線建立卡住」，又不允許測試連外網；設計也沒有提供可注入的連線層。
- 代價：連線上限的設定錯誤要到實機使用時才會發現；它與總時間上限共用同一段程式路徑，風險低。
- 決定者：主 agent（2026-11-12，advisor 建議記錄）；使用者確認（2026-11-14）。

---

## 4. False Positives

Issues raised by a reviewer but judged false positives after discussion — recorded here to keep future reviewers from raising them again.

_(none)_

---

## 5. Steering Updates (promotion record)

Project-level principles discovered during development and, after user confirmation, written into steering. The source is given as an SC number (`D2 SC-1`), a Decision number (`Decision D`), or `implementer report`.

| #      | Date | Principle | Written to | Source |
|--------|------|------|----------|------|
| S1 | 2026-11-12 | 新增 `cad` 領域層與依賴方向（main→tools→cad→auth→api→config） | structure.md | plan 方向，使用者確認 |
| S2 | 2026-11-12 | 快取只限 CADENAS 規則靜態檔，行程內記憶體、遵守 max-age | tech.md Data Storage | plan 方向，使用者確認 |
| S3 | 2026-11-12 | 新增相依套件 mini-racer（子行程隔離） | tech.md Key Dependencies | plan 方向，使用者確認 |
| S4 | 2026-11-12 | 新增相依套件 filelock；mini-racer 版本範圍 `>=0.12.4,<0.15`；環境變數 `MISUMI_MCP_LOG_LEVEL` | tech.md | D1 Bug B / Smell S / Smell O 修正（使用者確認，2026-11-14） |
| S5 | 2026-11-12 | 同一使用者的多個行程可共用資料目錄，所有狀態檔都要跨行程安全 | tech.md Data Storage / Expected Load | D1 SC-1（使用者確認，2026-11-14） |
| S6 | 2026-11-13 | cad/ 樹加入 steps.py（CAD 各步驟共用的 INFO log） | structure.md Directory Organization | I17 Smell CA（使用者確認，2026-11-14） |

---

## 6. 收尾前的變更（2026-11-14，使用者要求不走 spec 流程）

- **下載紀錄改成網站的格式**：使用者在瀏覽器錄到網站的 `cadLog/add` body（facts §5.6.5），舊的猜測格式實測不會出現在下載歷史。改為照網站的 25 個欄位送出，RapidDesign（`CPRO`）、CADENAS（`PT`）、SMC（`WEB2CAD`）三種下載後都寫紀錄。live 驗證：三種各下載一次，使用者在網站下載歷史頁確認都出現。
- 使用者決定不回頭修改 requirements.md／design.md 的相關段落（design.md 的 `add_cad_log` body、`logs_download` 的說明與 T-149 仍是舊寫法），程式與測試為準。
- Phase 11 未完成的任務（11.1–11.3、11.5–11.9）留待之後。
