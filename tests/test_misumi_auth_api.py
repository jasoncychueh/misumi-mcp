"""MisumiApi 的登入相關方法：登入、認證與續期的回應解析，以及拒絕與網路錯誤的分類。"""

from __future__ import annotations

import asyncio
import json
from urllib.parse import parse_qs

import pytest

from fakes import closed_loopback_base, make_auth_stack, settings_for
from fakes.misumi_auth import (
    ACCOUNT_A_ID,
    ACCOUNT_A_PASSWORD,
    CHECK_A,
    CHECK_PATH,
    JSON_HEADERS,
    LOGIN_A,
    LOGIN_PATH,
    LOGOUT_PATH,
    REFRESH_OK,
    REFRESH_PATH,
    misumi_hosts,
)
from fakes.upstream import Reply, read_fixture
from misumi_mcp.api.errors import AuthRejected, UpstreamError


def _stack(built, data_dir, base: str, clock):
    return make_auth_stack(built, settings_for(data_dir, host_overrides=misumi_hosts(base)), clock)


@pytest.mark.case("T-119")
@pytest.mark.asyncio
async def test_auth_login_returns_the_session_and_refresh_hash_from_the_response(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream.url(""), clock)

    grant = await stack.api.auth_login(ACCOUNT_A_ID, ACCOUNT_A_PASSWORD)

    assert grant.session_id == LOGIN_A["sessionId"], (
        "the session id was not taken from the response"
    )
    assert grant.refresh_token_hash == LOGIN_A["refreshTokenHash"], (
        "the refresh hash was not taken from the response"
    )
    assert grant.expires_in is None, "a login response without an expiry must not invent one"
    sent = json.loads(upstream.requests(LOGIN_PATH)[0].body)
    assert sent["loginId"] == ACCOUNT_A_ID and sent["password"] == ACCOUNT_A_PASSWORD, (
        "the credentials were not sent to MISUMI as the login request body"
    )


@pytest.mark.case("T-119")
@pytest.mark.asyncio
async def test_auth_check_returns_the_user_code_of_a_valid_session(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream.url(""), clock)

    user_code = await stack.api.auth_check(LOGIN_A["sessionId"])

    assert user_code == CHECK_A["userCode"]
    assert upstream.requests(CHECK_PATH)[-1].query.get("sessionId") == LOGIN_A["sessionId"], (
        "the session was not sent to MISUMI with the check request"
    )


@pytest.mark.case("T-119")
@pytest.mark.asyncio
async def test_session_error_in_error_list_is_classified_as_auth_rejected(
    built, data_dir, upstream, misumi_auth, clock
):
    misumi_auth.rejected.add("FIXTURE-SESSION-STALE")
    stack = _stack(built, data_dir, upstream.url(""), clock)

    with pytest.raises(AuthRejected):
        await stack.api.auth_check("FIXTURE-SESSION-STALE")


@pytest.mark.case("T-119")
@pytest.mark.asyncio
async def test_refresh_returns_the_rotated_session_and_hash(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream.url(""), clock)

    grant = await stack.api.auth_refresh(LOGIN_A["refreshTokenHash"], now=clock.now())

    assert grant.session_id == REFRESH_OK["access_token_key"], "the new session was not taken"
    assert grant.refresh_token_hash == REFRESH_OK["refresh_token_hash"], (
        "the rotated hash was not taken"
    )
    assert grant.expires_in == 3600, (
        "the timestamp expiry MISUMI sent (its Date plus one hour) was not read as one hour"
    )
    sent = parse_qs(upstream.requests(REFRESH_PATH)[0].body.decode("utf-8"))
    assert sent["refreshTokenHash"] == [LOGIN_A["refreshTokenHash"]], (
        "the refresh request did not carry the stored hash in its form body"
    )


@pytest.mark.case("T-119")
@pytest.mark.asyncio
async def test_refresh_refused_as_invalid_token_raises_auth_rejected(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream.url(""), clock)

    with pytest.raises(AuthRejected) as rejected:
        await stack.api.auth_refresh("FIXTURE-REFRESH-UNKNOWN", now=clock.now())

    assert type(rejected.value) is AuthRejected, (
        f"the invalid_token refusal was raised as {type(rejected.value).__name__}, not AuthRejected"
    )


@pytest.mark.case("T-119")
@pytest.mark.asyncio
async def test_check_without_a_user_code_raises_auth_rejected(
    built, data_dir, upstream, misumi_auth, clock
):
    upstream.route(
        "GET",
        CHECK_PATH,
        Reply(
            status=200,
            body=read_fixture("auth_check_missing_user_code.json"),
            headers=JSON_HEADERS,
        ),
    )
    stack = _stack(built, data_dir, upstream.url(""), clock)

    with pytest.raises(AuthRejected):
        await stack.api.auth_check(LOGIN_A["sessionId"])


@pytest.mark.case("T-119")
@pytest.mark.asyncio
async def test_logout_answered_401_returns_normally_because_the_session_is_already_gone(
    built, data_dir, upstream, misumi_auth, clock
):
    upstream.route("POST", LOGOUT_PATH, Reply(status=401))
    stack = _stack(built, data_dir, upstream.url(""), clock)

    result = await stack.api.auth_logout(LOGIN_A["sessionId"])

    assert result is None
    assert upstream.count(LOGOUT_PATH) == 1, "the logout request was not sent exactly once"


@pytest.mark.case("T-119")
@pytest.mark.asyncio
async def test_refresh_network_failure_is_reported_as_upstream_error(built, data_dir, clock):
    stack = _stack(built, data_dir, closed_loopback_base(), clock)

    with pytest.raises(UpstreamError):
        await stack.api.auth_refresh(LOGIN_A["refreshTokenHash"], now=clock.now())


WAIT = 10  # 單一呼叫的牆鐘上限（秒）；只用來避免測試卡住，不是被測的行為。


@pytest.mark.case("T-198")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        pytest.param(
            Reply(status=400, body=b"{}", headers=JSON_HEADERS),
            id="400-without-error-list",
        ),
        pytest.param(
            Reply(
                status=400,
                body=read_fixture("auth_check_rejected.json"),
                headers=JSON_HEADERS,
            ),
            id="400-with-error-list",
        ),
        pytest.param(
            Reply(
                status=400,
                body=b"<html><body>Bad Request</body></html>",
                headers={"Content-Type": "text/html; charset=utf-8"},
            ),
            id="400-not-json",
        ),
    ],
)
async def test_auth_check_answered_400_is_auth_rejected_whatever_the_body(
    built, data_dir, upstream, clock, reply
):
    upstream.route("GET", CHECK_PATH, reply)
    stack = _stack(built, data_dir, upstream.url(""), clock)

    with pytest.raises(AuthRejected):
        await asyncio.wait_for(stack.api.auth_check(LOGIN_A["sessionId"]), WAIT)


@pytest.mark.case("T-198")
@pytest.mark.asyncio
async def test_auth_check_answered_500_is_an_upstream_error_and_not_a_refusal(
    built, data_dir, upstream, clock
):
    upstream.route("GET", CHECK_PATH, Reply(status=500, body=b"{}", headers=JSON_HEADERS))
    stack = _stack(built, data_dir, upstream.url(""), clock)

    with pytest.raises(UpstreamError) as caught:
        await asyncio.wait_for(stack.api.auth_check(LOGIN_A["sessionId"]), WAIT)

    assert not isinstance(caught.value, AuthRejected), (
        "a server error was read as MISUMI refusing the session"
    )


@pytest.mark.case("T-198")
@pytest.mark.asyncio
async def test_auth_check_connection_failure_is_an_upstream_error_and_not_a_refusal(
    built, data_dir, clock
):
    stack = _stack(built, data_dir, closed_loopback_base(), clock)

    with pytest.raises(UpstreamError) as caught:
        await asyncio.wait_for(stack.api.auth_check(LOGIN_A["sessionId"]), WAIT)

    assert not isinstance(caught.value, AuthRejected), (
        "a connection failure was read as MISUMI refusing the session"
    )


@pytest.mark.case("T-198")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        pytest.param(b"{}", id="empty-body"),
        pytest.param(read_fixture("auth_check_rejected.json"), id="with-error-list"),
    ],
)
async def test_auth_check_answered_401_is_auth_rejected(built, data_dir, upstream, clock, body):
    upstream.route("GET", CHECK_PATH, Reply(status=401, body=body, headers=JSON_HEADERS))
    stack = _stack(built, data_dir, upstream.url(""), clock)

    with pytest.raises(AuthRejected):
        await asyncio.wait_for(stack.api.auth_check(LOGIN_A["sessionId"]), WAIT)
