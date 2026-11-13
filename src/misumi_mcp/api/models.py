"""`api` 方法的參數與回傳型別。

`api` 不能 import 上層，而上層都可以 import `api`，所以跨邊界的型別定義在這裡。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, IntEnum
from typing import Literal, NewType

# MISUMI 的 sessionId；同時是型錄 API 的 query sessionId 與價格 API 的 Bearer token。
SessionToken = NewType("SessionToken", str)


@dataclass(frozen=True)
class LoginGrant:
    """登入或續期成功後取得的 token。"""

    session_id: SessionToken
    refresh_token_hash: str
    # 秒；登入回應沒有這個欄位，由 AuthSession 用 1 小時。
    expires_in: int | None


# -- 型錄：查詢 ---------------------------------------------------------------


@dataclass(frozen=True)
class SeriesQuery:
    """系列搜尋：`keyword` 或 `category_code`，再加規格篩選（同欄多值是 OR）。"""

    keyword: str | None
    category_code: str | None
    specs: Mapping[str, tuple[str, ...]]
    page: int
    page_size: int


@dataclass(frozen=True)
class PartNumberQuery:
    """型號展開：`specs` 是 specCode 到值代碼（離散欄）或數值字串（數值欄）。"""

    series_code: str
    part_number: str | None
    specs: Mapping[str, str]


# -- 型錄：解析後的形狀 -----------------------------------------------------------


@dataclass(frozen=True)
class PartNumberHit:
    part_number: str
    series_code: str
    brand_code: str
    brand_name: str


@dataclass(frozen=True)
class SeriesSummary:
    series_code: str
    series_name: str
    brand_code: str
    brand_name: str
    category_code: str
    category_name: str
    min_days_to_ship: int | None
    max_days_to_ship: int | None
    has_3d_cad: bool
    # `productImageList` 第一張圖的網址（原值，可能以 `//` 開頭）；沒有時為空字串。
    image_url: str = ""


@dataclass(frozen=True)
class SeriesPage:
    total_count: int
    page: int
    has_next_page: bool
    series: tuple[SeriesSummary, ...]
    # 回應的規格 facet（seriesSpecList）：系列搜尋可用的篩選代碼與值，與型號規格是不同的代碼。
    spec_filters: tuple[SpecField, ...] = ()


@dataclass(frozen=True)
class Category:
    category_code: str
    category_name: str
    children: tuple[Category, ...]
    # 只有被查詢的節點有值：`categoryLevel=2` 的回應只到直接子分類，子分類的下一層一定是空的。
    is_leaf: bool | None


@dataclass(frozen=True)
class SeriesDetail:
    summary: SeriesSummary
    specification_html: str | None
    has_3d_cad: bool


@dataclass(frozen=True)
class NumericRange:
    min: Decimal
    max: Decimal
    step: Decimal | None  # None 時不限增量


@dataclass(frozen=True)
class NumericSpec:
    ranges: tuple[NumericRange, ...]  # 目前輸入下可接受的範圍（可多段）
    echoed_value: str | None  # MISUMI 回應中 echo 的已輸入值


@dataclass(frozen=True)
class SpecValue:
    value: str  # 值代碼
    label: str  # 這個值自己的顯示文字；子值不含父值（「父值 / 子值」由使用端組成）
    hidden: bool
    selected: bool
    children: tuple[SpecValue, ...]


@dataclass(frozen=True)
class SpecField:
    spec_code: str
    name: str
    unit: str | None
    values: tuple[SpecValue, ...]
    numeric: NumericSpec | None


@dataclass(frozen=True)
class PartRow:
    part_number: str
    brand_code: str
    has_3d: bool


@dataclass(frozen=True)
class PartNumberPage:
    total_count: int
    complete: bool  # completeFlag == "1"
    guide_count: int
    max_guide_count: int
    parts: tuple[PartRow, ...]
    specs: tuple[SpecField, ...]  # partNumberSpecList（含子值、selected、hidden）
    alteration_specs: tuple[SpecField, ...]  # alterationSpecList
    cad_ids: tuple[str, ...]


# -- 價格 -----------------------------------------------------------------------


@dataclass(frozen=True)
class PriceLine:
    """一筆價格查詢：型號、數量與已知的品牌代碼（None 時請求不帶 `brandCode`）。"""

    part_number: str
    qty: int
    brand_code: str | None


class PriceBasis(str, Enum):
    """價格的基礎：客戶價，或網站的標準定價。"""

    CUSTOMER = "customer"
    LIST = "list"


@dataclass(frozen=True)
class PriceLineResult:
    """一筆價格結果；MISUMI 對這一筆的提示在 `messages`。"""

    qty: int
    unit_price: Decimal | None
    unit_price_incl_tax: Decimal | None
    amount: Decimal | None
    unit_price_before_discount: Decimal | None
    discount_rate: Decimal | None
    days_to_ship: int | None
    orderable_qty: int | None
    messages: tuple[str, ...]
    # MISUMI 的內部商品代碼（`product.ginnerCode`）；下載紀錄用，不對外。
    inner_code: str = ""


@dataclass(frozen=True)
class PriceQuote:
    """一次價格查詢的結果；`lines` 依輸入順序。"""

    basis: PriceBasis
    lines: tuple[PriceLineResult, ...]
    currency: str
    # 帶了有效 session 但這個帳號沒有客戶價（回應是定價）時為 True。
    no_customer_pricing: bool


# -- CAD ------------------------------------------------------------------------


@dataclass(frozen=True)
class CadRef:
    part_number: str
    series_code: str
    brand_code: str
    cad_id: str


class CadSiteType(IntEnum):
    """`cadSiteType`：MISUMI 以哪個服務提供這個型號的 CAD。"""

    NONE = 0
    CADENAS = 1
    WEB2CAD = 2
    MEX = 3
    SINUS = 4
    CADENAS_TCR = 5
    CIMSOURCE = 6
    RAPIDDESIGN = 7


@dataclass(frozen=True)
class FormatOption:
    """`fileTypeList` 一組格式中的一個選項；`format` 是送給 CAD 服務的代碼。"""

    label: str
    format: str


@dataclass(frozen=True)
class CadInfo:
    """`cad/preview` 與 `cad/download` 回應中，CAD 流程用得到的部分。"""

    # 缺少、空字串、不是整數或不是已知值時為 None。
    site_type: CadSiteType | None
    # CADENAS 是 prj 路徑，WEB2CAD 是製造商網址。
    prj: str | None
    firm: str | None
    # 動態 3D 清單非空。
    has_dynamic_3d: bool
    # 製造商網址的原值，未過濾：對外一律經 `cad.models.vendor_url_from` 重新組成。
    vendor_url: str | None
    parameter_map: Mapping[str, str]
    # 格式組的 label 到選項（依原順序）；匿名的 preview 沒有這些欄位，所以為空。
    format_versions: Mapping[str, tuple[FormatOption, ...]]
    # 固定 3D 檔的檔名；匿名的 preview 沒有這個欄位，所以為空。
    fixed_3d_files: tuple[str, ...]


@dataclass(frozen=True)
class CadLogEntry:
    """一筆 MISUMI 下載歷史，欄位對應網站前端送的 `cadLog/add` body（facts §5.6.5）。

    `price` 是數量 1 的查價結果，查不到時為 None（價格欄位送 null）。
    """

    ref: CadRef
    series_name: str
    brand_name: str
    image_url: str
    section: str  # 網站的 `cadSection`：CADENAS "PT"、RapidDesign "CPRO"、WEB2CAD "WEB2CAD"
    fmt_code: str
    prj_path: str
    file_name: str
    price: PriceLineResult | None
    currency: str


@dataclass(frozen=True)
class RdTicket:
    """RapidDesign `cadDownload` 的結果；`output_path` 為 None 表示快取未命中，要輪詢。"""

    reception_code: str
    output_path: str | None


@dataclass(frozen=True)
class RdStatus:
    """RapidDesign `cadSupplyInquiry` 的結果。

    `processing_status` 是 `"1"`（完成，`output_path` 非空）、`"0"`（失敗）或 `"2"`（處理中）。
    """

    processing_status: Literal["0", "1", "2"]
    output_path: str | None


@dataclass(frozen=True)
class StaticFile:
    """CADENAS 規則靜態檔；`max_age_seconds` 取自 `Cache-Control: max-age`，沒有時為 None。"""

    text: str
    max_age_seconds: int | None


@dataclass(frozen=True)
class CadenasValidation:
    """`test.vbs` 的回應：`tbl_vars` 依回應順序，值已字串化。"""

    prj_ok: bool
    lina: str | None
    tbl_vars: Mapping[str, str]


@dataclass(frozen=True)
class WebAssistantEndpoint:
    """一個製造商在 webassistant 上的請求參數（例如 SMC 的 `smc_jp`）。

    `api` 不 import `cad`，所以 client 收這個型別；`cad` 的製造商表持有它。
    """

    firm: str
    entry_script: str
    cname: str
    server_type: str
