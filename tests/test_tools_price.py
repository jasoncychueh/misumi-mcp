"""get_price 工具：查價的回應形狀、計價基礎、型號不存在、登出後的匿名查價、已登入但回應沒有客戶價時的處理，
以及沒有給品牌代碼時由型錄取得品牌代碼。

定價回應是匿名錄製的 price_check_*.json。客戶價回應是 price_check_sfj6_100_customer_synthetic.json：
由錄製的定價回應衍生，頂層加上虛構的 customer 區塊，每筆加上 discountRate 95.00 的 discount 區塊，
單價改為定價的 95%（含稅為 5%），折扣前單價保留錄製的定價；客代碼與客戶名稱都是虛構的。
多品牌的型錄回應是 type_search_two_brands_synthetic.json：由 type_search_sfj6_100.json 衍生，
多加一個虛構品牌（SYN2）的系列。
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from fakes import call_tool
from fakes.catalog import TYPE_SEARCH_PATH
from fakes.misumi_auth import CHECK_PATH, LOGIN_A, LOGOUT_PATH, REFRESH_OK, REFRESH_PATH
from fakes.price import (
    CUSTOMER_FIXTURE,
    LIST_FIXTURE,
    NOT_FOUND_FIXTURE,
    PriceFake,
    make_price_mcp,
    make_price_stack,
    ok,
    price_requests,
    route_type_search,
    seed_logged_in,
)

QUANTITIES = [1, 10, 1000]
TOKEN = LOGIN_A["sessionId"]


def _get_price_args(part_number, quantities, brand_code=None):
    args = {"part_number": part_number, "quantities": quantities}
    if brand_code is not None:
        args["brand_code"] = brand_code
    return args


@pytest.mark.case("T-35")
@pytest.mark.asyncio
async def test_anonymous_quote_has_one_line_per_quantity_with_list_basis(
    built, data_dir, upstream, clock
):
    PriceFake(upstream, anonymous=ok(LIST_FIXTURE))
    mcp = make_price_mcp(make_price_stack(built, data_dir, upstream, clock))

    result = await call_tool(mcp, "get_price", _get_price_args("SFJ6-100", QUANTITIES, "MSM1"))

    assert "error" not in result, result
    assert result["part_number"] == "SFJ6-100"
    assert result["brand_code"] == "MSM1"
    assert result["price_basis"] == "list"
    assert result["currency"] == "TWD"
    assert "message" not in result, "an anonymous quote carried a customer-pricing note"
    lines = result["lines"]
    assert [line["qty"] for line in lines] == [1, 10, 1000]
    first, second, third = lines
    assert Decimal(first["unit_price"]) == Decimal("73")
    assert Decimal(first["unit_price_incl_tax"]) == Decimal("77")
    assert Decimal(first["amount"]) == Decimal("73")
    assert first["days_to_ship"] == 4
    assert first["orderable_qty"] == 500
    assert Decimal(second["unit_price"]) == Decimal("65")
    assert Decimal(second["unit_price_incl_tax"]) == Decimal("68")
    assert Decimal(second["amount"]) == Decimal("650")
    assert second["days_to_ship"] == 4
    assert second["orderable_qty"] == 500
    assert Decimal(third["unit_price"]) == Decimal("62")
    assert Decimal(third["unit_price_incl_tax"]) == Decimal("65")
    assert Decimal(third["amount"]) == Decimal("62000")
    assert third["days_to_ship"] is None
    assert third["orderable_qty"] == 500


@pytest.mark.case("T-35")
@pytest.mark.asyncio
async def test_logged_in_quote_is_customer_basis_with_price_before_discount(
    built, data_dir, upstream, clock
):
    price = PriceFake(upstream, anonymous=ok(LIST_FIXTURE))
    price.by_token[TOKEN] = ok(CUSTOMER_FIXTURE)
    stack = make_price_stack(built, data_dir, upstream, clock)
    await seed_logged_in(stack, clock)
    mcp = make_price_mcp(stack)

    result = await call_tool(mcp, "get_price", _get_price_args("SFJ6-100", QUANTITIES, "MSM1"))

    assert "error" not in result, result
    assert result["price_basis"] == "customer"
    assert "message" not in result, "a customer-basis quote carried a customer-pricing note"
    first = result["lines"][0]
    assert Decimal(first["unit_price"]) == Decimal("69")
    assert Decimal(first["unit_price_before_discount"]) == Decimal("73")
    assert Decimal(first["discount_rate"]) == Decimal("95.00")
    sent = price_requests(upstream)
    assert sent[-1].headers.get("authorization") == f"Bearer {TOKEN}"


@pytest.mark.case("T-36")
@pytest.mark.asyncio
async def test_quantity_with_a_misumi_notice_carries_it_and_other_quantities_are_returned(
    built, data_dir, upstream, clock
):
    PriceFake(upstream, anonymous=ok(LIST_FIXTURE))
    mcp = make_price_mcp(make_price_stack(built, data_dir, upstream, clock))

    result = await call_tool(mcp, "get_price", _get_price_args("SFJ6-100", QUANTITIES, "MSM1"))

    assert "error" not in result, result
    lines = result["lines"]
    assert lines[0]["messages"] == []
    assert lines[1]["messages"] == []
    assert len(lines[2]["messages"]) == 1
    assert "0523" in lines[2]["messages"][0]
    assert "超過可訂購數量" in lines[2]["messages"][0]
    assert Decimal(lines[0]["unit_price"]) == Decimal("73")
    assert Decimal(lines[1]["unit_price"]) == Decimal("65")


@pytest.mark.case("T-37")
@pytest.mark.asyncio
async def test_unknown_part_number_is_an_error_suggesting_resolve_part_number(
    built, data_dir, upstream, clock
):
    PriceFake(upstream, anonymous=ok(NOT_FOUND_FIXTURE))
    mcp = make_price_mcp(make_price_stack(built, data_dir, upstream, clock))

    result = await call_tool(mcp, "get_price", _get_price_args("SFJ6-99999X", [1], "MSM1"))

    assert result.get("code") == "price_part_not_found", result
    assert "error" in result
    assert "resolve_part_number" in result["error"]


@pytest.mark.case("T-5")
@pytest.mark.asyncio
async def test_after_logout_price_is_anonymous_with_list_basis(
    built, data_dir, upstream, misumi_auth, clock
):
    price = PriceFake(upstream, anonymous=ok(LIST_FIXTURE))
    price.by_token[TOKEN] = ok(CUSTOMER_FIXTURE)
    stack = make_price_stack(built, data_dir, upstream, clock)
    await seed_logged_in(stack, clock)
    mcp = make_price_mcp(stack)

    await call_tool(mcp, "logout", {})

    assert len(upstream.requests(path=LOGOUT_PATH, method="POST")) == 1, (
        "MISUMI did not receive the logout request"
    )
    assert await stack.store.snapshot() is None, "the session file survived logout"
    result = await call_tool(mcp, "get_price", _get_price_args("SFJ6-100", [1], "MSM1"))
    assert "error" not in result, result
    assert result["price_basis"] == "list"
    assert "authorization" not in price_requests(upstream)[-1].headers


@pytest.mark.case("T-107")
@pytest.mark.asyncio
async def test_valid_session_without_customer_pricing_is_list_with_a_note_and_stays_logged_in(
    built, data_dir, upstream, misumi_auth, clock
):
    price = PriceFake(upstream, anonymous=ok(LIST_FIXTURE))
    price.by_token[TOKEN] = ok(LIST_FIXTURE)
    stack = make_price_stack(built, data_dir, upstream, clock)
    await seed_logged_in(stack, clock)
    mcp = make_price_mcp(stack)

    result = await call_tool(mcp, "get_price", _get_price_args("SFJ6-100", QUANTITIES, "MSM1"))

    assert "error" not in result, result
    assert result["price_basis"] == "list"
    assert isinstance(result.get("message"), str) and result["message"], (
        "the response did not explain that this account has no customer price"
    )
    status = await stack.auth.status()
    assert status.logged_in is True, "a valid session was dropped for a list-price response"
    assert len(upstream.requests(path=CHECK_PATH)) == 1


@pytest.mark.case("T-107")
@pytest.mark.asyncio
async def test_rejected_session_is_renewed_and_the_retry_returns_customer_pricing(
    built, data_dir, upstream, misumi_auth, clock
):
    price = PriceFake(upstream, anonymous=ok(LIST_FIXTURE))
    price.by_token[TOKEN] = ok(LIST_FIXTURE)
    price.fallback = ok(CUSTOMER_FIXTURE)
    misumi_auth.rejected.add(TOKEN)
    stack = make_price_stack(built, data_dir, upstream, clock)
    await seed_logged_in(stack, clock)
    mcp = make_price_mcp(stack)

    result = await call_tool(mcp, "get_price", _get_price_args("SFJ6-100", QUANTITIES, "MSM1"))

    assert "error" not in result, result
    assert result["price_basis"] == "customer"
    assert Decimal(result["lines"][0]["unit_price"]) == Decimal("69")
    assert len(upstream.requests(path=REFRESH_PATH)) == 1, "the session was not renewed once"
    assert price_requests(upstream)[-1].headers.get("authorization") != f"Bearer {TOKEN}", (
        "the retry used the rejected token"
    )


@pytest.mark.case("T-107")
@pytest.mark.asyncio
async def test_session_still_rejected_after_renewal_asks_for_login_and_is_never_customer(
    built, data_dir, upstream, misumi_auth, clock
):
    price = PriceFake(upstream, anonymous=ok(LIST_FIXTURE))
    price.by_token[TOKEN] = ok(LIST_FIXTURE)
    price.fallback = ok(LIST_FIXTURE)
    misumi_auth.rejected.update({TOKEN, REFRESH_OK["access_token_key"]})
    stack = make_price_stack(built, data_dir, upstream, clock)
    await seed_logged_in(stack, clock)
    mcp = make_price_mcp(stack)

    result = await call_tool(mcp, "get_price", _get_price_args("SFJ6-100", QUANTITIES, "MSM1"))

    assert "error" in result, result
    assert "login" in result["error"], "the error does not ask for a new login"
    assert result.get("price_basis") != "customer"


@pytest.mark.case("T-141")
@pytest.mark.asyncio
async def test_brand_code_is_taken_from_the_series_when_it_is_omitted(
    built, data_dir, upstream, clock
):
    route_type_search(upstream, "SFJ6-100", "type_search_sfj6_100.json")
    PriceFake(upstream, anonymous=ok(LIST_FIXTURE))
    mcp = make_price_mcp(make_price_stack(built, data_dir, upstream, clock))

    result = await call_tool(mcp, "get_price", _get_price_args("SFJ6-100", QUANTITIES))

    assert "error" not in result, result
    assert result["brand_code"] == "MSM1"
    assert [line["qty"] for line in result["lines"]] == [1, 10, 1000]
    assert Decimal(result["lines"][0]["unit_price"]) == Decimal("73")
    searches = upstream.requests(path=TYPE_SEARCH_PATH)
    assert len(searches) == 1
    assert searches[0].query.get("partNumber") == "SFJ6-100"
    sent = price_requests(upstream)
    assert len(sent) == 1
    detail = json.loads(sent[0].body)["detailList"]
    assert [item["brandCode"] for item in detail] == ["MSM1", "MSM1", "MSM1"]


@pytest.mark.case("T-141")
@pytest.mark.asyncio
async def test_part_with_no_series_is_price_part_not_found_without_a_price_request(
    built, data_dir, upstream, clock
):
    route_type_search(upstream, "SFJ6-99999X", "type_search_not_found.json")
    PriceFake(upstream, anonymous=ok(NOT_FOUND_FIXTURE))
    mcp = make_price_mcp(make_price_stack(built, data_dir, upstream, clock))

    result = await call_tool(mcp, "get_price", _get_price_args("SFJ6-99999X", [1]))

    assert result.get("code") == "price_part_not_found", result
    assert "resolve_part_number" in result["error"]
    assert price_requests(upstream) == [], "a price request was sent for a part with no series"


@pytest.mark.case("T-141")
@pytest.mark.asyncio
async def test_series_with_two_brand_codes_is_ambiguous_brand_listing_both_codes(
    built, data_dir, upstream, clock
):
    route_type_search(upstream, "SFJ6-100", "type_search_two_brands_synthetic.json")
    PriceFake(upstream, anonymous=ok(LIST_FIXTURE))
    mcp = make_price_mcp(make_price_stack(built, data_dir, upstream, clock))

    result = await call_tool(mcp, "get_price", _get_price_args("SFJ6-100", [1]))

    assert result.get("code") == "ambiguous_brand", result
    assert set(result["brand_codes"]) == {"MSM1", "SYN2"}
    assert price_requests(upstream) == [], "a price request was sent with an ambiguous brand"


INVALID_ARGUMENTS = [
    pytest.param("SFJ6-100", [], id="empty-quantities"),
    pytest.param("SFJ6-100", [0], id="zero-quantity"),
    pytest.param("SFJ6-100", [-1], id="negative-quantity"),
    pytest.param("SFJ6-100", [True], id="bool-quantity"),
    pytest.param("", [1], id="empty-part-number"),
    pytest.param("   ", [1], id="whitespace-part-number"),
]


@pytest.mark.case("T-145")
@pytest.mark.parametrize("part_number,quantities", INVALID_ARGUMENTS)
@pytest.mark.asyncio
async def test_invalid_arguments_return_an_error_and_send_no_request(
    part_number, quantities, built, data_dir, upstream, clock
):
    """Invalid quantities or part numbers return an error and reach neither price nor catalog search."""
    PriceFake(upstream, anonymous=ok(LIST_FIXTURE))
    mcp = make_price_mcp(make_price_stack(built, data_dir, upstream, clock))

    result = await call_tool(
        mcp, "get_price", {"part_number": part_number, "quantities": quantities}
    )

    assert isinstance(result, dict) and isinstance(result.get("error"), str), result
    assert price_requests(upstream) == [], "a price request was sent for invalid arguments"
    assert upstream.requests(path=TYPE_SEARCH_PATH) == [], (
        "a catalog search was sent for invalid arguments"
    )
