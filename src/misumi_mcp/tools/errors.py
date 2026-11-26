"""所有工具共用的錯誤轉換。

預期內的例外在這裡變成 `{"error": 訊息, ...結構化欄位}`，不傳到 MCP 層；訊息告訴 agent
下一步該做什麼。
"""

from __future__ import annotations

from datetime import datetime, timezone

from misumi_mcp.api.errors import (
    ApiError,
    AuthRejected,
    Blocked,
    DeadlineExceeded,
    MisumiMcpError,
    RateLimited,
    SpecInputError,
    UpstreamError,
)
from misumi_mcp.auth import TERMS_CATALOG, LoginPageUnavailable, NotLoggedIn
from misumi_mcp.cad.models import (
    AmbiguousSeries,
    ArchiveError,
    CadStepFailed,
    DownloadDirUnwritable,
    PartIncomplete,
    PartMismatch,
    PartNotFound,
    RuleEvaluationFailed,
    RulesFormatChanged,
    TargetInUse,
    TermsMissing,
)
from misumi_mcp.config import StateBusy


class AmbiguousBrand(MisumiMcpError):
    """型號屬於不只一個品牌，價格查詢必須由呼叫端指定 `brand_code`。"""

    def __init__(self, part_number: str, brand_codes: list[str]):
        self.part_number = part_number
        self.brand_codes = list(brand_codes)
        super().__init__(f"{part_number} belongs to several brands: {', '.join(brand_codes)}")


def error_response(exc: BaseException) -> dict:
    """把預期內的例外轉成工具的錯誤回應。

    未對應的例外（包括還沒加入對應的 MisumiMcpError 子類別）原樣再拋出，
    不偽裝成預期內的失敗，這樣遺漏的對應會被發現。
    """
    if isinstance(exc, Blocked):
        return {
            "error": (
                f"{exc.host} 的 bot 防護（{exc.kind.value}）擋下了請求。請暫停，"
                f"{_iso(exc.until)} 之後再試；在那之前不要重試。"
            ),
            "host": exc.host,
            "blocked_until": _iso(exc.until),
        }
    if isinstance(exc, RateLimited):
        return {
            "error": f"已達每小時的請求上限，請在 {_iso(exc.retry_at)} 之後再試。",
            "retry_at": _iso(exc.retry_at),
        }
    if isinstance(exc, DeadlineExceeded):
        return {"error": "這次操作超過時間上限而中止，可以稍後再試。"}
    if isinstance(exc, UpstreamError):
        response: dict = {
            "error": f"{exc.host} 沒有正常回應（{exc.detail}），可以稍後再試。",
            "host": exc.host,
        }
        if exc.status is not None:
            response["status"] = exc.status
        return response
    if isinstance(exc, StateBusy):
        return {
            "error": ("另一個 misumi-mcp 行程正在使用資料目錄（或有程式開著狀態檔），請稍後再試。")
        }
    if isinstance(exc, SpecInputError):
        return {"error": exc.message, "problem": exc.problem, **exc.fields}
    if isinstance(exc, AmbiguousBrand):
        return {
            "error": (
                f"型號 {exc.part_number} 屬於多個品牌（{', '.join(exc.brand_codes)}）。"
                "請從這些品牌代碼中選一個，以 brand_code 參數指定後再呼叫 get_price。"
            ),
            "code": "ambiguous_brand",
            "brand_codes": exc.brand_codes,
        }
    if isinstance(exc, ApiError) and exc.code in _CATALOG_NOT_FOUND:
        return {"error": _CATALOG_NOT_FOUND[exc.code], "code": exc.code}
    if isinstance(exc, ApiError):
        return {
            "error": (
                f"MISUMI 回報錯誤 {exc.code}：{exc.message}。"
                "請用 search_parts 或 resolve_part_number 確認代碼與型號。"
            ),
            "code": exc.code,
        }
    cad_response = _cad_error_response(exc)
    if cad_response is not None:
        return cad_response
    if isinstance(exc, AuthRejected):
        return {
            "error": "MISUMI 的登入已過期或被拒絕。請重新呼叫 login()，並請真人在回傳的網址登入。"
        }
    if isinstance(exc, NotLoggedIn):
        return {"error": "尚未登入 MISUMI。請呼叫 login()，並請真人在回傳的網址登入。"}
    if isinstance(exc, LoginPageUnavailable):
        return {
            "error": (
                f"本機登入頁無法啟動（{exc}）。請確認 MISUMI_MCP_AUTH_BIND_PORT 指定的埠沒有被"
                "其他程式占用，或不指定埠後重新啟動。"
            )
        }
    raise exc


def _cad_error_response(exc: BaseException) -> dict | None:
    """CAD 流程的例外；不是 CAD 的例外回 None。"""
    if isinstance(exc, CadStepFailed):
        return {**error_response(exc.cause), "misumi_url": exc.misumi_url}
    if isinstance(exc, TermsMissing):
        titles = "、".join(TERMS_CATALOG[t].title for t in sorted(exc.missing))
        return {
            "error": (
                f"缺少必要的 CAD 條款同意：{titles}。請真人開啟登入頁（login_url）、重新輸入 "
                "MISUMI 的帳號與密碼，並勾選這些條款後，再呼叫 download_cad。"
            ),
            "missing_terms": sorted(t.value for t in exc.missing),
            # 這裡不能啟動登入頁，由 download_cad 補上網址。
            "login_url": None,
        }
    if isinstance(exc, PartNotFound):
        return {
            "error": (
                f"找不到型號 {exc.part_number}。請用 search_parts 或 resolve_part_number 確認型號。"
            ),
            "code": "part_not_found",
        }
    if isinstance(exc, PartIncomplete):
        return {
            "error": (
                f"{exc.part_number} 不是完整型號（系列 {exc.series_code} 還需要選規格）。"
                "請先用 resolve_part_number 補齊規格，取得完整型號後再呼叫 download_cad。"
            ),
            "code": "part_incomplete",
            "series_code": exc.series_code,
        }
    if isinstance(exc, AmbiguousSeries):
        return {
            "error": (
                f"型號 {exc.part_number} 屬於多個系列。請從 series_candidates 選一個，"
                "以 series_code 參數指定後再呼叫 download_cad。"
            ),
            "code": "ambiguous_series",
            "series_candidates": [
                {
                    "series_code": s.series_code,
                    "series_name": s.series_name,
                    "brand_code": s.brand_code,
                    "brand_name": s.brand_name,
                }
                for s in exc.candidates
            ],
        }
    if isinstance(exc, PartMismatch):
        observed = "、".join(exc.observed) if exc.observed else "（沒有可驗證的證據）"
        return {
            "error": (
                f"CAD 服務產生的型號與要求不同（要求 {exc.requested}，實際 {observed}），"
                "已丟棄產生的檔案。請真人從 misumi_url 的商品頁確認並手動下載。"
            ),
            "requested": exc.requested,
            "observed": list(exc.observed),
            "misumi_url": exc.misumi_url,
        }
    if isinstance(exc, ArchiveError):
        return {
            "error": f"{exc.message} 已丟棄下載的檔案。請真人從 misumi_url 的商品頁手動下載。",
            "misumi_url": exc.misumi_url,
        }
    if isinstance(exc, RuleEvaluationFailed):
        return {
            "error": (
                "CADENAS 規則的計算沒有完成（逾時、記憶體不足或規則執行出錯），沒有產生任何檔案。"
                "請真人從 misumi_url 的商品頁手動下載。"
            ),
            "misumi_url": exc.misumi_url,
        }
    if isinstance(exc, RulesFormatChanged):
        return {
            "error": (
                "CADENAS 網站提供的規則檔格式和預期不同（網站可能已改版），無法自動計算，"
                "沒有產生任何檔案。請真人從 misumi_url 的商品頁手動下載，並回報這個問題。"
            ),
            "misumi_url": exc.misumi_url,
        }
    if isinstance(exc, DownloadDirUnwritable):
        return {
            "error": (
                f"下載目錄 {exc.path} 無法建立或寫入（{exc.reason}），沒有下載任何檔案。"
                "這是 server 的設定問題（MISUMI_MCP_DOWNLOADS_DIR 或 MISUMI_MCP_DATA_DIR），"
                "請告訴管理 server 的人，不要重試。"
            ),
            "path": str(exc.path),
        }
    if isinstance(exc, TargetInUse):
        return {
            "error": (
                f"{exc.path} 的檔案正被其他程式（例如 SolidWorks）開啟，無法取代。"
                "請真人關閉開著檔案的程式後再呼叫 download_cad。"
            ),
            "path": str(exc.path),
        }
    return None


# 型錄與價格查不到的對象：訊息指出下一步，而不是 MISUMI 的原始訊息。
_CATALOG_NOT_FOUND = {
    "series_not_found": "找不到這個系列代碼。請先用 search_parts 找出正確的系列代碼。",
    "category_not_found": "找不到這個分類代碼。請不帶參數呼叫 browse_categories 重新瀏覽分類。",
    "part_number_not_found": (
        "這個系列中找不到該型號。請用 search_parts 確認型號與它所屬的系列代碼。"
    ),
    "price_part_not_found": (
        "MISUMI 查不到這個型號的價格（無此型號規格）。請用 resolve_part_number 確認完整型號；"
        "不知道系列代碼時先用 search_parts。"
    ),
}


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()
