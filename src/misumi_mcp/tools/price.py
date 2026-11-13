"""價格的 MCP 工具：get_price。"""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from pydantic import StrictInt, ValidatorFunctionWrapHandler, WrapValidator

from misumi_mcp.api.errors import ApiError, MisumiMcpError
from misumi_mcp.api.misumi import MisumiApi
from misumi_mcp.api.models import PriceLine, PriceLineResult, PriceQuote
from misumi_mcp.auth import AuthSession
from misumi_mcp.config import StateBusy
from misumi_mcp.tools.errors import AmbiguousBrand, error_response

NO_CUSTOMER_PRICING_MESSAGE = (
    "目前登入的帳號沒有客戶價，回應的價格是定價（標準價），不是這個帳號的專屬價格。"
)


def _strict_quantity(value: Any, handler: ValidatorFunctionWrapHandler) -> Any:
    """數量要是真正的整數：pydantic 會把 JSON 的 true 轉成 1，所以 bool 原樣交給工具，由工具回
    錯誤結果；其他型別（字串、小數）由 `StrictInt` 在邊界拒絕。"""
    return value if isinstance(value, bool) else handler(value)


Quantity = Annotated[StrictInt, WrapValidator(_strict_quantity)]


def _line_dict(line: PriceLineResult) -> dict:
    def money(value) -> str | None:
        return None if value is None else str(value)

    return {
        "qty": line.qty,
        "unit_price": money(line.unit_price),
        "unit_price_incl_tax": money(line.unit_price_incl_tax),
        "amount": money(line.amount),
        "unit_price_before_discount": money(line.unit_price_before_discount),
        "discount_rate": money(line.discount_rate),
        "days_to_ship": line.days_to_ship,
        "orderable_qty": line.orderable_qty,
        "messages": list(line.messages),
    }


def _response(part_number: str, brand_code: str | None, quote: PriceQuote) -> dict:
    response: dict = {
        "part_number": part_number,
        "brand_code": brand_code,
        "price_basis": quote.basis.value,
        "currency": quote.currency,
        "lines": [_line_dict(line) for line in quote.lines],
    }
    if quote.no_customer_pricing:
        response["message"] = NO_CUSTOMER_PRICING_MESSAGE
    return response


def register_price_tools(mcp: FastMCP, api: MisumiApi, auth: AuthSession) -> None:
    """註冊 get_price。"""

    async def brand_of(part_number: str) -> str | None:
        """型號所屬系列的品牌代碼；查不到型號或有多個品牌時 raise。"""
        series = await api.search_types(part_number)
        if not series:
            raise ApiError("price_part_not_found", f"no series found for {part_number}")
        brands = list(dict.fromkeys(s.brand_code for s in series if s.brand_code))
        if len(brands) > 1:
            raise AmbiguousBrand(part_number, brands)
        return brands[0] if brands else None

    @mcp.tool()
    async def get_price(
        part_number: str, quantities: list[Quantity], brand_code: str | None = None
    ) -> dict:
        """查詢完整型號在各個數量下的單價、含稅單價、金額、出貨天數與可訂購數量。

        part_number 是完整型號（用 resolve_part_number 取得）。quantities 是要查的數量清單
        （每個都是正整數），一次請求查完，數量折扣階梯用多個數量探測。brand_code 是品牌代碼
        （resolve_part_number、search_parts 的回應都有）；沒給時由型號查出，型號屬於多個品牌時
        回 ambiguous_brand 與 brand_codes，請指定其中一個。

        price_basis 說明價格的基礎：customer 是目前登入帳號的客戶價（可能含折扣，
        discount_rate 有值），list 是定價（標準價，沒有登入或帳號沒有客戶價時）。帳號沒有客戶價時
        回應另有 message 說明。金額與比率是十進位數的字串；每一筆的 messages 是 MISUMI 對那個
        數量的提示（例如超過可訂購數量）。有保存登入但登入過期時不會改用定價：MISUMI 拒絕續期
        回請重新 login 的錯誤，續期沒有完成（連線失敗、逾時）回可稍後再試的錯誤。
        """
        part_number = part_number.strip()
        if not part_number:
            return {"error": "part_number 不可以是空的。"}
        if not quantities:
            return {"error": "quantities 至少要有一個數量。"}
        if any(isinstance(q, bool) or q < 1 for q in quantities):
            return {"error": "quantities 的每個數量都必須是 1 以上的整數。"}
        brand = (brand_code or "").strip() or None

        try:
            if brand is None:
                brand = await brand_of(part_number)
            lines = [PriceLine(part_number, qty, brand) for qty in quantities]
            # 以本機的 session 檔判斷是否登入，不連線也不續期；有保存的 session 就一律經
            # with_session：到期、被拒時由它續期，續期失敗是錯誤，不退回匿名查價。
            if await auth.has_stored_session():
                quote = await auth.with_session(lambda s: api.check_price(lines, s.token))
            else:
                quote = await api.check_price(lines, None)
        except (MisumiMcpError, StateBusy) as exc:
            return error_response(exc)
        return _response(part_number, brand, quote)
