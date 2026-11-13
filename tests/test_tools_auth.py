"""登入工具：login、logout、get_login_status 的回應形狀，工具沒有帳密參數，以及登入網址與 auth 環境變數的關係。"""

from __future__ import annotations

import asyncio
import json
import socket
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import aiohttp
import pytest

from fakes import call_tool, make_auth_mcp, make_auth_stack, settings_for
from fakes.misumi_auth import (
    ACCOUNT_A_ID,
    ACCOUNT_A_PASSWORD,
    ACCOUNT_B_ID,
    ACCOUNT_B_PASSWORD,
    CHECK_A,
    LOGOUT_PATH,
    misumi_hosts,
)
from misumi_mcp.auth.terms import TERMS_CATALOG, TermId
from misumi_mcp.config import ConfigError, load_settings

WAIT = 10  # 單一呼叫的牆鐘上限（秒）；只用來避免測試卡住，不是被測的行為。


def _stack(built: Any, data_dir: Any, upstream: Any, clock: Any, **overrides: object) -> Any:
    settings = settings_for(data_dir, host_overrides=misumi_hosts(upstream.url("")), **overrides)
    return make_auth_stack(built, settings, clock)


async def _bounded(awaitable: Any) -> Any:
    return await asyncio.wait_for(awaitable, WAIT)


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _free_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.mark.case("T-1")
@pytest.mark.asyncio
async def test_login_tool_returns_the_login_page_address_and_takes_no_credentials(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream, clock)
    mcp = make_auth_mcp(stack)

    tools = {tool.name: tool for tool in await _bounded(mcp.list_tools())}
    parameters = set((tools["login"].inputSchema.get("properties") or {}).keys())
    assert not parameters, f"the login tool takes parameters: {sorted(parameters)}"

    result = await _bounded(call_tool(mcp, "login"))

    assert isinstance(result["url"], str) and result["url"].startswith("http://127.0.0.1:"), (
        "the login tool did not return a local login page address"
    )
    assert isinstance(result["message"], str) and result["message"].strip(), (
        "the login tool returned no explanation for the human"
    )
    assert ACCOUNT_A_PASSWORD not in json.dumps(result), "a password appeared in the login response"


@pytest.mark.case("T-4")
@pytest.mark.asyncio
async def test_status_tool_reports_logged_in_expiry_accepted_and_missing_terms(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream, clock)
    await _bounded(stack.auth.login(ACCOUNT_A_ID, ACCOUNT_A_PASSWORD))
    await _bounded(stack.terms.accept(CHECK_A["userCode"], {TermId.MISUMI_CAD}, clock.now()))
    mcp = make_auth_mcp(stack)

    status = await _bounded(call_tool(mcp, "get_login_status"))

    assert status["logged_in"] is True
    assert _parse_iso(status["expires_at"]) == clock.now() + timedelta(hours=1), (
        "the reported expiry is not one hour after the login"
    )
    assert set(status["accepted_terms"]) == {TermId.MISUMI_CAD.value}
    assert set(status["missing_terms"]) == {TermId.CADENAS.value, TermId.SMC_EULA.value}


@pytest.mark.case("T-6")
@pytest.mark.asyncio
async def test_login_address_is_based_on_the_base_url_and_the_bind_port_is_honored(
    built, data_dir, upstream, misumi_auth, clock
):
    port = _free_port()
    base = "https://relay.example.test"
    stack = _stack(built, data_dir, upstream, clock, auth_bind_port=port, auth_base_url=base)
    mcp = make_auth_mcp(stack)

    result = await _bounded(call_tool(mcp, "login"))

    assert result["url"].startswith(base + "/"), "the login address is not based on the base URL"
    path = urlsplit(result["url"]).path
    async with aiohttp.ClientSession(trust_env=False) as session:
        async with session.get(f"http://127.0.0.1:{port}{path}") as response:
            assert response.status == 200, (
                "the login page is not served on the configured bind port"
            )


@pytest.mark.case("T-6")
@pytest.mark.parametrize(
    "variable_set",
    [
        {"MISUMI_MCP_AUTH_BIND_PORT": "18080"},
        {"MISUMI_MCP_AUTH_BASE_URL": "https://relay.example.test"},
    ],
    ids=["only-bind-port", "only-base-url"],
)
def test_setting_only_one_auth_variable_fails_to_load(tmp_path, variable_set):
    env = {"MISUMI_MCP_DATA_DIR": str(tmp_path), **variable_set}

    with pytest.raises(ConfigError):
        load_settings(env)


@pytest.mark.case("T-18")
@pytest.mark.asyncio
async def test_logout_keeps_consent_and_another_account_starts_without_it(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream, clock)
    await _bounded(stack.auth.login(ACCOUNT_A_ID, ACCOUNT_A_PASSWORD))
    await _bounded(stack.terms.accept(CHECK_A["userCode"], set(TERMS_CATALOG), clock.now()))
    mcp = make_auth_mcp(stack)

    assert (await _bounded(call_tool(mcp, "logout")))["logged_out"] is True
    assert upstream.count(LOGOUT_PATH) == 1, "logout did not notify MISUMI"
    assert await stack.terms.accepted(CHECK_A["userCode"]) == frozenset(TERMS_CATALOG), (
        "logging out removed the recorded consent"
    )

    await _bounded(stack.auth.login(ACCOUNT_B_ID, ACCOUNT_B_PASSWORD))
    status = await _bounded(call_tool(mcp, "get_login_status"))

    assert status["logged_in"] is True
    assert set(status["accepted_terms"]) == set(), (
        "another account inherited the consent recorded for the first account"
    )
    assert set(status["missing_terms"]) == {term.value for term in TERMS_CATALOG}


@pytest.mark.case("T-129")
@pytest.mark.asyncio
async def test_status_tool_still_answers_with_no_login_address_when_the_login_port_is_taken(
    built, data_dir, upstream, misumi_auth, clock
):
    # 另一個程式占用了登入頁要用的埠（並且正在監聽）。
    occupant = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        occupant.bind(("127.0.0.1", 0))
        occupant.listen(1)
        port = occupant.getsockname()[1]
        stack = _stack(
            built,
            data_dir,
            upstream,
            clock,
            auth_bind_port=port,
            auth_base_url="https://relay.example.test",
        )
        mcp = make_auth_mcp(stack)

        status = await _bounded(call_tool(mcp, "get_login_status"))
    finally:
        occupant.close()

    assert status["logged_in"] is False, "a user who never logged in is reported as logged in"
    assert {"expires_at", "accepted_terms", "missing_terms", "login_url"} <= set(status), (
        "the status fields were not all returned when the login page could not start"
    )
    assert status["login_url"] is None, (
        "a login address was returned although the login page did not start"
    )
    assert isinstance(status.get("message"), str) and status["message"].strip(), (
        "the status gives no explanation that the login page could not start"
    )
