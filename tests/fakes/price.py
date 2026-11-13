"""價格端點的替身與組裝，供價格相關的測試共用。

價格端點（POST，主機角色 price）的回應依 Authorization header 選擇：沒有 header 時回 `anonymous`；
帶 `Bearer <token>` 時依 `by_token` 查表；表中沒有的 token 使用 `fallback`，未設定時回 401。
回應本文取自 tests/fixtures/ 的錄製檔或標示為 synthetic 的衍生檔。型錄的 type/search 路由由
route_type_search 登記。組裝只使用公開介面，正式模組一律在函式內匯入。
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from fakes import make_auth_mcp, make_auth_stack, make_http_client, seed_session, settings_for
from fakes.catalog import TYPE_SEARCH_PATH, query_is, serve
from fakes.misumi_auth import CHECK_A, JSON_HEADERS, LOGIN_A, misumi_hosts
from fakes.upstream import FakeUpstream, RecordedRequest, Reply, read_fixture

PRICE_PATH = "/price-delivery-calculation/v1/sales-price-delivery/check"

LIST_FIXTURE = "price_check_sfj6_100_list.json"
NO_BRAND_FIXTURE = "price_check_sfj6_100_no_brand.json"
NOT_FOUND_FIXTURE = "price_check_not_found.json"
CUSTOMER_FIXTURE = "price_check_sfj6_100_customer_synthetic.json"
CUSTOMER_LINE_FIXTURE = "price_check_sfj6_100_customer_line_synthetic.json"
CUSTOMER_SALESPRICE_DISCOUNT_FIXTURE = (
    "price_check_sfj6_100_customer_salesprice_discount_synthetic.json"
)

UNAUTHORIZED = Reply(
    status=401,
    body=b'{"errorList":[{"errorCode":"FIXTURE-UNAUTHORIZED","errorMessage":"fixture"}]}',
    headers=JSON_HEADERS,
)


def ok(fixture: str) -> Reply:
    """回傳 200 與 tests/fixtures/ 下指定檔案的本文。"""
    return Reply(status=200, body=read_fixture(fixture), headers=JSON_HEADERS)


class PriceFake:
    """價格端點的替身。測試可修改 anonymous、by_token 與 fallback 來決定回應。"""

    def __init__(self, upstream: FakeUpstream, anonymous: Reply) -> None:
        self.anonymous = anonymous
        self.by_token: dict[str, Reply] = {}
        self.fallback: Reply | None = None
        upstream.route_fn("POST", PRICE_PATH, self._reply)

    def _reply(self, record: RecordedRequest) -> Reply:
        authorization = record.headers.get("authorization")
        if authorization is None:
            return self.anonymous
        token = authorization.removeprefix("Bearer ")
        if token in self.by_token:
            return self.by_token[token]
        if self.fallback is not None:
            return self.fallback
        return UNAUTHORIZED


def price_requests(upstream: FakeUpstream) -> list[RecordedRequest]:
    """替身收到的所有價格請求，依抵達順序。"""
    return upstream.requests(path=PRICE_PATH, method="POST")


def price_body(record: RecordedRequest) -> Any:
    """解析價格請求的 JSON 本文。"""
    return json.loads(record.body)


def route_type_search(upstream: FakeUpstream, part_number: str, fixture: str) -> None:
    """登記型錄 type/search 對指定型號的回應。"""
    serve(upstream, TYPE_SEARCH_PATH, fixture, when=query_is("partNumber", part_number))


def make_price_api(built: Any, data_dir: Any, upstream: FakeUpstream, clock: Any) -> Any:
    """以替身伺服器作為所有 MISUMI 角色的 MisumiApi（價格與型錄都指向同一個替身）。"""
    from misumi_mcp.api.endpoints import HostTable
    from misumi_mcp.api.misumi import MisumiApi

    settings = settings_for(data_dir, host_overrides=misumi_hosts(upstream.url("")))
    http = built.adopt(make_http_client(settings, clock))
    return MisumiApi(http=http, hosts=HostTable.from_settings(settings))


def make_price_stack(built: Any, data_dir: Any, upstream: FakeUpstream, clock: Any) -> Any:
    """依正式的組裝順序建立登入與價格相關元件，所有 MISUMI 角色指向同一個替身。"""
    settings = settings_for(data_dir, host_overrides=misumi_hosts(upstream.url("")))
    return make_auth_stack(built, settings, clock)


def make_price_mcp(stack: Any) -> Any:
    """以正式的 register_auth_tools 與 register_price_tools 註冊到一個新的 FastMCP 實例。"""
    from misumi_mcp.tools.price import register_price_tools

    mcp = make_auth_mcp(stack)
    register_price_tools(mcp, stack.api, stack.auth)
    return mcp


async def seed_logged_in(stack: Any, clock: Any) -> None:
    """把登入替身回傳的 session 寫進資料目錄，到期時間在受控時鐘的一小時後。"""
    await seed_session(
        stack.store,
        session_id=LOGIN_A["sessionId"],
        refresh_token_hash=LOGIN_A["refreshTokenHash"],
        expires_at=clock.now() + timedelta(hours=1),
        user_code=CHECK_A["userCode"],
    )
