"""把 MISUMI 的回應轉成本專案的資料形狀，並把錯誤回應分類成共用的例外。"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from misumi_mcp.api.client import HttpResponse
from misumi_mcp.api.endpoints import Host, HostTable
from misumi_mcp.api.errors import ApiError, AuthRejected, UpstreamError
from misumi_mcp.api.models import (
    CadInfo,
    CadSiteType,
    Category,
    FormatOption,
    LoginGrant,
    NumericRange,
    NumericSpec,
    PartNumberHit,
    PartNumberPage,
    PartRow,
    PriceBasis,
    PriceLine,
    PriceLineResult,
    PriceQuote,
    SeriesDetail,
    SeriesPage,
    SeriesSummary,
    SessionToken,
    SpecField,
    SpecValue,
)

_log = logging.getLogger(__name__)

# MISUMI 前端的算法：登入時刻加 1 小時；登入回應沒有效期，續期回應沒有可用的效期時也用它。
# 換算後不在 MIN_REFRESH_SECONDS 到 MAX_REFRESH_SECONDS 之間的續期效期視為不能用：下限高於
# AuthSession 的續期提前量，剛續期的 session 才不會一寫回就又需要續期。
DEFAULT_SESSION_SECONDS = 3600
MIN_REFRESH_SECONDS = 600
MAX_REFRESH_SECONDS = 86400
# 效期欄的值大於或等於這個數時是到期時刻的 Unix 時間戳（秒），否則是剩餘秒數。
_TIMESTAMP_THRESHOLD = 1_000_000_000
_ONE_SECOND = timedelta(seconds=1)


def host_of(resp: HttpResponse) -> str:
    return urlsplit(resp.url).netloc.lower()


def query_value(url: str, name: str) -> str | None:
    """URL 的 query 中第一個 `name` 參數（解碼一次）；`url` 可以是相對網址。"""
    for key, value in parse_qsl(urlsplit(url).query, keep_blank_values=True):
        if key == name:
            return value
    return None


def resolve_redirect_target(location: str | None, param: str, hosts: HostTable, host: Host) -> str:
    """302 `Location` 的 `param` 參數指向的網址，一定在 `host` 的設定主機上。

    以單一 `/` 開頭的路徑接到設定的主機（`//` 開頭的網路路徑不接受）；絕對網址的 scheme 與主機（含埠）必須和設定的主機相同，伺服器的
    轉址不能把請求帶到別處。參數缺少、為空、不是這兩種形狀，或指向別的主機時 `UpstreamError`。
    """
    called = urlsplit(hosts.url(host, "/"))

    def refused(detail: str) -> UpstreamError:
        return UpstreamError(called.netloc.lower(), 302, detail)

    target = query_value(location, param) if location else None
    if not target:
        raise refused(f"redirect has no {param}")
    if target.startswith(("http://", "https://")):
        parsed = urlsplit(target)
        if (parsed.scheme.lower(), parsed.netloc.lower()) != (
            called.scheme.lower(),
            called.netloc.lower(),
        ):
            raise refused("redirect points to another host")
        return target
    if target.startswith("/") and not target.startswith("//"):
        return hosts.url(host, target)
    raise refused(f"redirect {param} is not a URL")


def json_object(resp: HttpResponse) -> dict[str, Any] | None:
    """回應本文是 JSON 物件時回傳它，否則 None。"""
    try:
        data = resp.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def api_json(resp: HttpResponse) -> dict[str, Any]:
    """成功回應的 JSON 物件；錯誤回應依分類 raise。

    - `errorList` 中有欄位指向 `sessionId` 的錯誤（例如 `API000100`）是 session 被拒絕：
      `AuthRejected`，不是一般的 `ApiError`。
    - 其他 `errorList` 取第一筆成 `ApiError(code, message)`。
    - 401 是 `AuthRejected`；其他非 2xx 與不是 JSON 物件的回應是 `UpstreamError`。
    """
    body = json_object(resp)
    errors = body.get("errorList") if body is not None else None
    if isinstance(errors, list) and errors:
        raise classify_errors(errors)
    if resp.status == 401:
        raise AuthRejected()
    if not 200 <= resp.status < 300:
        raise UpstreamError(host_of(resp), resp.status, "unexpected status")
    if body is None:
        raise UpstreamError(host_of(resp), resp.status, "response is not a JSON object")
    return body


def classify_errors(errors: list[Any]) -> ApiError | AuthRejected:
    """MISUMI `errorList` 的分類。"""
    entries = [e for e in errors if isinstance(e, dict)]
    for entry in entries:
        fields = entry.get("fieldList")
        if isinstance(fields, list) and "sessionId" in fields:
            return AuthRejected()
    first = entries[0] if entries else {}
    return ApiError(str(first.get("errorCode") or "unknown"), str(first.get("errorMessage") or ""))


def parse_login_grant(resp: HttpResponse, body: dict[str, Any]) -> LoginGrant:
    """登入回應：`sessionId` 與 `refreshTokenHash`；登入回應沒有效期。"""
    session_id, refresh_hash = _grant_tokens(
        resp, body, session_keys=("sessionId",), hash_keys=("refreshTokenHash",)
    )
    return LoginGrant(
        session_id=SessionToken(session_id), refresh_token_hash=refresh_hash, expires_in=None
    )


def parse_refresh_grant(resp: HttpResponse, body: dict[str, Any], now: datetime) -> LoginGrant:
    """續期回應：每一欄先讀實際的 snake_case 鍵，沒有時退回 camelCase。

    session 取 `access_token_key`（否則 `accessTokenKey`），refresh hash 取 `refresh_token_hash`
    （否則 `refreshTokenHash`），效期取 `expires_in`（否則 `expiresIn`）。session 或 refresh hash
    沒有可用的值時 `UpstreamError`。

    效期欄的值大於或等於 1,000,000,000 時是到期時刻的 Unix 時間戳（秒）：效期 = 值 − 基準時刻，
    差值捨去小數，基準時刻是回應的 `Date` 標頭（UTC），沒有或無法解析時是 `now`；否則值就是秒數。
    換算後的效期要在 600 到 86400 秒之間；沒有可用的效期欄或換算後不在範圍內時取
    `DEFAULT_SESSION_SECONDS` 並記 WARNING（只列頂層鍵名稱），所以成功時 `expires_in` 一定是剩餘
    秒數的整數。`now` 由呼叫者傳入，這個函式不讀時鐘。
    """
    session_id, refresh_hash = _grant_tokens(
        resp,
        body,
        session_keys=("access_token_key", "accessTokenKey"),
        hash_keys=("refresh_token_hash", "refreshTokenHash"),
    )
    base = _response_time(resp, now)
    expires_in = next(
        (
            s
            for key in ("expires_in", "expiresIn")
            if (s := _lifetime(body.get(key), base)) is not None
        ),
        None,
    )
    if expires_in is None:
        _log.warning(
            "Token refresh response has no usable expiry; using %d seconds; top-level keys: %s",
            DEFAULT_SESSION_SECONDS,
            sorted(str(key) for key in body),
        )
        expires_in = DEFAULT_SESSION_SECONDS
    return LoginGrant(
        session_id=SessionToken(session_id),
        refresh_token_hash=refresh_hash,
        expires_in=expires_in,
    )


def parse_user_code(body: dict[str, Any]) -> str:
    """`auth/check` 的 `userCode`；沒有 userCode 的回應不是登入中的 session。"""
    user_code = body.get("userCode")
    if not isinstance(user_code, str) or not user_code:
        raise AuthRejected()
    return user_code


def _grant_tokens(
    resp: HttpResponse,
    body: dict[str, Any],
    *,
    session_keys: tuple[str, ...],
    hash_keys: tuple[str, ...],
) -> tuple[str, str]:
    """session 值與 refresh hash：各取 `*_keys` 中第一個非空字串；缺少時 `UpstreamError`。"""
    session_id = _first_text(body, session_keys)
    if session_id is None:
        raise UpstreamError(host_of(resp), resp.status, f"response has no {session_keys[0]}")
    refresh_hash = _first_text(body, hash_keys)
    if refresh_hash is None:
        raise UpstreamError(host_of(resp), resp.status, f"response has no {hash_keys[0]}")
    return session_id, refresh_hash


def _first_text(body: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = body.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _response_time(resp: HttpResponse, now: datetime) -> datetime:
    """時間戳換算的基準時刻：回應的 `Date` 標頭（UTC），沒有或無法解析時是 `now`。"""
    raw = next((v for k, v in resp.headers.items() if k.lower() == "date"), None)
    if raw:
        try:
            parsed = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            parsed = None
        if parsed is not None:
            return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    return now if now.tzinfo is not None else now.replace(tzinfo=UTC)


def _lifetime(value: Any, base: datetime) -> int | None:
    """續期的效期秒數：整數或只含數字的字串（布林值不算）；不能用時 None。

    值大於或等於 1,000,000,000 時是到期時刻的 Unix 時間戳，效期是它與 `base` 的差（捨去小數）；
    否則值就是秒數。換算後要在 `MIN_REFRESH_SECONDS` 到 `MAX_REFRESH_SECONDS` 之間。
    """
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, str) and value.isascii() and value.isdigit():
            value = int(value)
        if not isinstance(value, int):
            return None
        if value >= _TIMESTAMP_THRESHOLD:
            seconds = (datetime.fromtimestamp(value, UTC) - base) // _ONE_SECOND
        else:
            seconds = value
    except (ValueError, OverflowError, OSError):
        return None
    return seconds if MIN_REFRESH_SECONDS <= seconds <= MAX_REFRESH_SECONDS else None


# -- 型錄 -----------------------------------------------------------------------


def parse_part_number_hits(body: dict[str, Any]) -> list[PartNumberHit]:
    """`partNumber/suggest` 的型號建議。"""
    hits = []
    for item in _dicts(body.get("partNumberList")):
        part_number = _text(item.get("partNumber"))
        series_code = _text(item.get("seriesCode"))
        if not part_number or not series_code:
            continue
        hits.append(
            PartNumberHit(
                part_number=part_number,
                series_code=series_code,
                brand_code=_text(item.get("brandCode")),
                brand_name=_text(item.get("brandName")),
            )
        )
    return hits


def parse_series_summary(item: dict[str, Any]) -> SeriesSummary:
    return SeriesSummary(
        series_code=_text(item.get("seriesCode")),
        series_name=_text(item.get("seriesName")),
        brand_code=_text(item.get("brandCode")),
        brand_name=_text(item.get("brandName")),
        category_code=_text(item.get("categoryCode")),
        category_name=_text(item.get("categoryName")),
        min_days_to_ship=_opt_int(item.get("minStandardDaysToShip")),
        max_days_to_ship=_opt_int(item.get("maxStandardDaysToShip")),
        has_3d_cad=any(_text(c.get("cadType")) == "2" for c in _dicts(item.get("cadTypeList"))),
        image_url=next(
            (u for u in (_text(i.get("url")) for i in _dicts(item.get("productImageList"))) if u),
            "",
        ),
    )


def parse_series_list(body: dict[str, Any]) -> list[SeriesSummary]:
    return [parse_series_summary(item) for item in _dicts(body.get("seriesList"))]


def parse_series_page(body: dict[str, Any], *, page: int, page_size: int) -> SeriesPage:
    total = _int(body.get("totalCount"))
    return SeriesPage(
        total_count=total,
        page=page,
        has_next_page=page * page_size < total,
        series=tuple(parse_series_list(body)),
        spec_filters=tuple(_spec_field(i) for i in _dicts(body.get("seriesSpecList"))),
    )


def parse_series_detail(body: dict[str, Any], series_code: str) -> SeriesDetail:
    """`series/search?field=@detail`；沒有這個系列時 raise `ApiError("series_not_found")`。"""
    items = _dicts(body.get("seriesList"))
    if not items:  # 詳情回應沒有 totalCount，以 seriesList 是否有內容判斷
        raise series_not_found(series_code)
    item = items[0]
    summary = parse_series_summary(item)
    html = (
        _text(item.get("specificationsHtml"))
        or _text(item.get("productDescriptionHtml"))
        or _text(body.get("specificationsHtml"))
        or _text(body.get("productDescriptionHtml"))
    )
    return SeriesDetail(
        summary=summary, specification_html=html or None, has_3d_cad=summary.has_3d_cad
    )


def parse_categories(body: dict[str, Any], category_code: str | None) -> list[Category]:
    """分類樹。指定代碼時回傳的根節點就是被查詢的節點，只有它們標 `is_leaf`。

    不存在的代碼是 HTTP 200 加 `totalCount:0`：`ApiError("category_not_found")`。
    """
    roots = _dicts(body.get("categoryList"))
    if category_code and not roots:
        raise ApiError("category_not_found", f"category {category_code} does not exist")
    return [_category(node, queried=bool(category_code)) for node in roots]


def _category(node: dict[str, Any], *, queried: bool) -> Category:
    children = tuple(_category(c, queried=False) for c in _dicts(node.get("childCategoryList")))
    return Category(
        category_code=_text(node.get("categoryCode")),
        category_name=_text(node.get("categoryName")),
        children=children,
        is_leaf=(not children) if queried else None,
    )


def parse_part_number_page(body: dict[str, Any]) -> PartNumberPage:
    top_brand = _text(body.get("brandCode"))
    parts = []
    for item in _dicts(body.get("partNumberList")):
        part_number = _text(item.get("partNumber"))
        if not part_number:
            continue
        parts.append(
            PartRow(
                part_number=part_number,
                brand_code=_text(item.get("brandCode")) or top_brand,
                has_3d=any(_text(c.get("cadType")) == "2" for c in _dicts(item.get("cadTypeList"))),
            )
        )
    cad_ids = body.get("cadIdList")
    return PartNumberPage(
        total_count=_int(body.get("totalCount")),
        complete=_text(body.get("completeFlag")) == "1",
        guide_count=_int(body.get("guideCount")),
        max_guide_count=_int(body.get("maxGuideCount")),
        parts=tuple(parts),
        specs=tuple(_spec_field(i) for i in _dicts(body.get("partNumberSpecList"))),
        alteration_specs=tuple(_spec_field(i) for i in _dicts(body.get("alterationSpecList"))),
        cad_ids=tuple(_text(c) for c in cad_ids if _text(c)) if isinstance(cad_ids, list) else (),
    )


def series_not_found(series_code: str) -> ApiError:
    return ApiError("series_not_found", f"series {series_code} does not exist")


def _spec_field(item: dict[str, Any]) -> SpecField:
    return SpecField(
        spec_code=_text(item.get("specCode")),
        name=_text(item.get("specName")) or _text(item.get("specCodeDisp")),
        unit=_text(item.get("specUnit")) or None,
        values=tuple(_spec_value(v) for v in _dicts(item.get("specValueList"))),
        numeric=_numeric_spec(item.get("numericSpec")),
    )


def _spec_value(item: dict[str, Any]) -> SpecValue:
    return SpecValue(
        value=_text(item.get("specValue")),
        label=_text(item.get("specValueDisp")),
        hidden=_text(item.get("hiddenFlag")) == "1",
        selected=_text(item.get("selectedFlag")) == "1",
        children=tuple(_spec_value(c) for c in _dicts(item.get("childSpecValueList"))),
    )


def _numeric_spec(raw: Any) -> NumericSpec | None:
    if not isinstance(raw, dict):
        return None
    ranges = []
    for item in _dicts(raw.get("specValueRangeList")):
        low, high = _decimal(item.get("minValue")), _decimal(item.get("maxValue"))
        if low is None or high is None:
            continue
        step = _decimal(item.get("stepValue"))
        ranges.append(NumericRange(min=low, max=high, step=step if step else None))
    echoed = _text(raw.get("specValue"))
    return NumericSpec(ranges=tuple(ranges), echoed_value=echoed or None)


# -- 價格 -----------------------------------------------------------------------

# 「無此型號規格」：價格 API 在 `errorMessageList` 中的代碼；匿名查不存在的型號實測是 CE7067，2737 也接受。
PRICE_PART_NOT_FOUND_CODES = frozenset({"2737", "CE7067"})


def price_json(resp: HttpResponse) -> dict[str, Any]:
    """價格回應的 JSON 物件。

    價格 API 的錯誤放在 `errorMessageList`，HTTP 狀態仍是 200，由 `parse_price_quote` 判讀。
    401 是 `AuthRejected`（帶不帶 session 都一樣）；其他非 2xx 與不是 JSON 物件的回應是
    `UpstreamError`。
    """
    if resp.status == 401:
        raise AuthRejected()
    if not 200 <= resp.status < 300:
        raise UpstreamError(host_of(resp), resp.status, "unexpected status")
    body = json_object(resp)
    if body is None:
        raise UpstreamError(host_of(resp), resp.status, "response is not a JSON object")
    return body


def parse_price_quote(
    resp: HttpResponse, body: dict[str, Any], lines: list[PriceLine]
) -> PriceQuote:
    """價格回應轉成 `PriceQuote`。

    `basis` 只依回應有沒有 `customer` 區塊（頂層或任一筆）：有是 `CUSTOMER`，沒有是 `LIST`。
    session 有沒有被接受由呼叫端另外確認，所以 `no_customer_pricing` 這裡一律是 False。
    """
    top_messages = _price_messages(body.get("errorMessageList"))
    details = _dicts(body.get("detailList"))
    _raise_if_part_not_found(body.get("errorMessageList"))
    for detail in details:
        _raise_if_part_not_found(detail.get("errorMessageList"))

    if not details:
        first = next((m for m in _dicts(body.get("errorMessageList"))), None)
        if first is not None:
            raise ApiError(_text(first.get("code")) or "unknown", _text(first.get("message")))
        raise UpstreamError(host_of(resp), resp.status, "response has no detailList")

    by_line: dict[int, dict[str, Any]] = {}
    for position, detail in enumerate(details, start=1):
        # lineNumber 從 1 起算，對應請求的第幾筆；缺少時以回應中的位置代替。
        by_line.setdefault(_opt_int(detail.get("lineNumber")) or position, detail)
    results = []
    for number, line in enumerate(lines, start=1):
        detail = by_line.get(number)
        if detail is None:
            raise UpstreamError(host_of(resp), resp.status, f"response has no line {number}")
        results.append(_price_line_result(detail, line, top_messages))

    has_customer = bool(_non_empty_dict(body.get("customer"))) or any(
        _non_empty_dict(d.get("customer")) for d in details
    )
    return PriceQuote(
        basis=PriceBasis.CUSTOMER if has_customer else PriceBasis.LIST,
        lines=tuple(results),
        currency=_text(body.get("ccyCode")),
        no_customer_pricing=False,
    )


def _price_line_result(
    detail: dict[str, Any], line: PriceLine, top_messages: tuple[str, ...]
) -> PriceLineResult:
    sales = _object(detail.get("salesPrice"))
    return PriceLineResult(
        qty=_opt_int(detail.get("qty")) or line.qty,
        unit_price=_decimal(sales.get("salesUnitPrice")),
        unit_price_incl_tax=_decimal(sales.get("salesUnitPriceIncludingTax")),
        amount=_decimal(sales.get("salesAmount")),
        unit_price_before_discount=_decimal(sales.get("salesUnitPriceBeforeDiscount")),
        discount_rate=_discount_rate(sales, detail),
        days_to_ship=_opt_int(_object(detail.get("leadTime")).get("actualShippingDays")),
        orderable_qty=_opt_int(_object(detail.get("trade")).get("orderableQty")),
        messages=_price_messages(detail.get("errorMessageList")) + top_messages,
        inner_code=_text(_object(detail.get("product")).get("ginnerCode")),
    )


def _discount_rate(sales: dict[str, Any], detail: dict[str, Any]) -> Decimal | None:
    """`discountRate`：錄到的回應把 `discount` 放在 `salesPrice` 下，也接受放在該筆本身。"""
    for holder in (sales, detail):
        rate = _decimal(_object(holder.get("discount")).get("discountRate"))
        if rate is not None:
            return rate
    return None


def _price_messages(value: Any) -> tuple[str, ...]:
    """`errorMessageList` 的每一項一個字串，含代碼與訊息原文，例如 `0523 超過可訂購數量`。"""
    messages = []
    for item in _dicts(value):
        text = f"{_text(item.get('code'))} {_text(item.get('message'))}".strip()
        if text:
            messages.append(text)
    return tuple(messages)


def _raise_if_part_not_found(error_messages: Any) -> None:
    for item in _dicts(error_messages):
        if _text(item.get("code")) in PRICE_PART_NOT_FOUND_CODES:
            raise ApiError("price_part_not_found", _text(item.get("message")))


# -- CAD 資訊 --------------------------------------------------------------------


def parse_cad_preview(body: dict[str, Any]) -> CadInfo:
    """匿名 `cad/preview`：沒有格式清單與固定 3D 檔，所以這兩個欄位為空。"""
    return _cad_info(body, dynamic_key="dynamic3DCadPreviewList", download=False)


def parse_cad_download(body: dict[str, Any]) -> CadInfo:
    """登入後的 `cad/download`。"""
    return _cad_info(body, dynamic_key="dynamic3DCadList", download=True)


def _cad_info(body: dict[str, Any], *, dynamic_key: str, download: bool) -> CadInfo:
    dynamic = _dicts(body.get(dynamic_key))
    first = dynamic[0] if dynamic else {}
    parameters = {
        str(key): str(value)
        for key, value in _object(first.get("parameterMap")).items()
        if value is not None and not isinstance(value, (dict, list))
    }
    prj = parameters.get("prj")
    return CadInfo(
        site_type=_site_type(body.get("cadSiteType")),
        prj=prj,
        firm=parameters.get("firm") or parameters.get("firmId") or None,
        has_dynamic_3d=bool(dynamic),
        vendor_url=_vendor_url(parameters, prj),
        parameter_map=parameters,
        format_versions=_format_versions(body) if download else {},
        fixed_3d_files=_fixed_3d_files(body) if download else (),
    )


def _site_type(value: Any) -> CadSiteType | None:
    """`cadSiteType` 是字串（例如 `"7"`）；缺少、空字串、不是整數或不是已知值時為 None。"""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    try:
        return CadSiteType(int(str(value).strip()))
    except ValueError:
        return None


def _vendor_url(parameters: dict[str, str], prj: str | None) -> str | None:
    """製造商網址的原值：`parameterMap.web2cadUrl` 優先，其次是網址形狀的 `prj`。"""
    url = parameters.get("web2cadUrl", "").strip()
    if url:
        return url
    if prj and prj.lower().startswith(("http://", "https://")):
        return prj
    return None


def _format_versions(body: dict[str, Any]) -> dict[str, tuple[FormatOption, ...]]:
    """`fileTypeList[].formatList[]` 的每一組：組的 `label` 到該組的選項。

    選項取自 `versionList` 中帶非空 `format` 的物件；`versionList` 沒有選項而組自己帶非空 `format`
    時，是一個以組 `label` 為名的選項。沒有 `label` 或沒有選項的組不列入；不讀 `otherFileTypeList`。
    """
    result: dict[str, tuple[FormatOption, ...]] = {}
    for file_type in _dicts(body.get("fileTypeList")):
        for group in _dicts(file_type.get("formatList")):
            group_label = _text(group.get("label"))
            if not group_label:
                continue
            options = [
                FormatOption(_text(item.get("label")), fmt)
                for item in _dicts(group.get("versionList"))
                if (fmt := _text(item.get("format")))
            ]
            group_format = _text(group.get("format"))
            if not options and group_format:
                options.append(FormatOption(group_label, group_format))
            if options:
                result[group_label] = tuple(options)
    return result


def _fixed_3d_files(body: dict[str, Any]) -> tuple[str, ...]:
    names = (_text(item.get("fileName")) for item in _dicts(body.get("fixed3DCadList")))
    return tuple(name for name in names if name)


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _non_empty_dict(value: Any) -> bool:
    return isinstance(value, dict) and bool(value)


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _text(value: Any) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    return str(value)


def _int(value: Any) -> int:
    return _opt_int(value) or 0


def _opt_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None
