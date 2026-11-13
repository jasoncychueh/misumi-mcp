"""AuthServer：本機登入頁，涵蓋一次性識別、表單與條款列、帳密與條款記錄的分離，以及回應標頭與綁定位址。"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import logging
import socket
from datetime import datetime
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit

import aiohttp
import pytest

from fakes import make_auth_stack, settings_for
from fakes.misumi_auth import (
    ACCOUNT_A_ID,
    ACCOUNT_A_PASSWORD,
    CHECK_A,
    LOGIN_PATH,
    misumi_hosts,
)
from misumi_mcp.auth.terms import TERMS_CATALOG
from misumi_mcp.config import configure_logging

WAIT = 10  # 單一呼叫的牆鐘上限（秒）；只用來避免測試卡住，不是被測的行為。
WRONG_PASSWORD = "fixture-wrong-password-5b09"
NO_PASSWORD = None  # 表單沒有送出密碼欄位


class _FormParser(HTMLParser):
    """收集頁面上的表單 action 與所有 input，模擬瀏覽器看到的表單內容。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.actions: list[str] = []
        self.inputs: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if tag == "form":
            self.actions.append(values.get("action", ""))
        elif tag == "input":
            self.inputs.append(values)


@dataclasses.dataclass
class _Page:
    html: str
    action: str
    inputs: list[dict[str, str]]

    @property
    def checkboxes(self) -> list[dict[str, str]]:
        return [field for field in self.inputs if field.get("type", "").lower() == "checkbox"]

    @property
    def has_password_field(self) -> bool:
        return any(field.get("type", "").lower() == "password" for field in self.inputs)


def _parse(html: str) -> _Page:
    parser = _FormParser()
    parser.feed(html)
    return _Page(
        html=html, action=parser.actions[0] if parser.actions else "", inputs=parser.inputs
    )


_RESULT_IDS = ("login-result", "terms-result")
_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }
)


class _ResultParser(HTMLParser):
    """收集 id 為 login-result 與 terms-result 的元素的文字內容；巢狀標籤不影響元素的結束位置。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: dict[str, list[str]] = {}
        self._current: str | None = None
        self._depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._current is not None:
            if tag not in _VOID_TAGS:
                self._depth += 1
            return
        element_id = dict(attrs).get("id")
        if element_id in _RESULT_IDS and tag not in _VOID_TAGS:
            self._current = element_id
            self._depth = 0
            self._chunks = []

    def handle_endtag(self, tag: str) -> None:
        if self._current is None or tag in _VOID_TAGS:
            return
        if self._depth > 0:
            self._depth -= 1
            return
        self.found.setdefault(self._current, []).append(" ".join("".join(self._chunks).split()))
        self._current = None

    def handle_data(self, data: str) -> None:
        if self._current is not None:
            self._chunks.append(data)


def _results(html: str) -> dict[str, list[str]]:
    """頁面上每個結果元素的文字，依 id 分組。"""
    parser = _ResultParser()
    parser.feed(html)
    parser.close()
    return parser.found


def _one(results: dict[str, list[str]], element_id: str) -> str:
    """取得某個結果元素的文字；頁面上必須恰好有一個該 id 的元素。"""
    texts = results.get(element_id, [])
    assert len(texts) == 1, (
        f"expected exactly one element with id {element_id!r}, found {len(texts)}"
    )
    return texts[0]


def _account_field_name(page: _Page) -> str:
    for field in page.inputs:
        if field.get("type", "text").lower() in ("text", "email") and field.get("name"):
            return field["name"]
    raise AssertionError("the login page has no account field")


def _submission(
    page: _Page,
    login_id: str,
    password: str | None,
    *,
    tick_all_terms: bool,
) -> list[tuple[str, str]]:
    """依頁面上的表單組出送出內容：帳號與密碼由測試填入，隱藏欄位保留頁面的值，條款勾選全部或都不勾。"""
    account_name = _account_field_name(page)
    pairs: list[tuple[str, str]] = []
    for field in page.inputs:
        name = field.get("name")
        kind = field.get("type", "text").lower()
        if not name or kind in ("submit", "button"):
            continue
        if kind == "checkbox":
            if tick_all_terms:
                pairs.append((name, field.get("value") or "on"))
        elif kind == "password":
            if password is not None:
                pairs.append((name, password))
        elif name == account_name:
            pairs.append((name, login_id))
        else:
            pairs.append((name, field.get("value", "")))
    return pairs


def _catalog_strings(info: Any) -> list[str]:
    """條款目錄每一筆中的文字欄位（標題、說明、官方原文網址），不依賴欄位名稱。"""
    if dataclasses.is_dataclass(info):
        values = [getattr(info, field.name) for field in dataclasses.fields(info)]
    elif hasattr(info, "_asdict"):
        values = list(info._asdict().values())
    else:
        values = list(vars(info).values())
    return [value for value in values if isinstance(value, str) and value]


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _nonce_page(url: str) -> str:
    """回傳與 url 同一個一次性識別的登入頁網址（一定以 / 結尾）。"""
    return url if url.endswith("/") else url + "/"


def _wrong_nonce_page(url: str) -> str:
    return f"{_origin(url)}/not-the-login-nonce/"


def _read_terms(settings: Any) -> dict[str, Any]:
    if not settings.terms_path.exists():
        return {}
    return json.loads(settings.terms_path.read_text(encoding="utf-8"))


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _non_loopback_address() -> str | None:
    """本機的非迴路位址（只用 UDP connect 查詢出口位址，不送出任何封包）；查不到時回傳 None。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))
            address = probe.getsockname()[0]
    except OSError:
        return None
    if address.startswith("127.") or address == "0.0.0.0":
        return None
    return address


@contextlib.asynccontextmanager
async def _client():
    # trust_env=False：不讓開發機的 proxy 環境變數把請求送到別處。
    async with aiohttp.ClientSession(trust_env=False) as session:
        yield session


async def _fetch(
    session: aiohttp.ClientSession,
    method: str,
    url: str,
    pairs: list[tuple[str, str]] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any, str]:
    kwargs: dict[str, Any] = {"headers": dict(headers or {})}
    if pairs is not None:
        kwargs["data"] = urlencode(pairs)
        kwargs["headers"]["Content-Type"] = "application/x-www-form-urlencoded"
    async with session.request(method, url, **kwargs) as response:
        return response.status, response.headers, await response.text()


def _stack(built: Any, data_dir: Path, upstream: Any, clock: Any, **overrides: object) -> Any:
    settings = settings_for(data_dir, host_overrides=misumi_hosts(upstream.url("")), **overrides)
    return make_auth_stack(built, settings, clock)


def _free_port() -> int:
    """回傳目前沒有被占用的本機埠；auth_bind_port 與 auth_base_url 必須一起設定。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def _bounded(awaitable: Any) -> Any:
    return await asyncio.wait_for(awaitable, WAIT)


@pytest.mark.case("T-2")
@pytest.mark.asyncio
async def test_correct_submission_logs_in_once_and_the_password_never_reaches_disk_or_logs(
    built, data_dir, upstream, misumi_auth, clock, caplog, capsys
):
    caplog.set_level(logging.DEBUG)
    stack = _stack(built, data_dir, upstream, clock, log_level="DEBUG")
    configure_logging(stack.settings)
    page_url = await _bounded(stack.server.ensure_started())

    async with _client() as session:
        _, _, html = await _fetch(session, "GET", _nonce_page(page_url))
        page = _parse(html)
        await _fetch(
            session,
            "POST",
            urljoin(_nonce_page(page_url), page.action or "login"),
            _submission(page, ACCOUNT_A_ID, ACCOUNT_A_PASSWORD, tick_all_terms=False),
        )

    assert upstream.count(LOGIN_PATH) == 1, "MISUMI did not receive exactly one login request"
    assert (await _bounded(stack.auth.status())).logged_in is True

    password = ACCOUNT_A_PASSWORD.encode("utf-8")
    for path in stack.settings.data_dir.rglob("*"):
        if path.is_file():
            assert password not in path.read_bytes(), f"the password was written to {path.name}"
    captured = capsys.readouterr()
    assert ACCOUNT_A_PASSWORD not in captured.err, "the password appeared in the log output"
    assert ACCOUNT_A_PASSWORD not in caplog.text, "the password appeared in the captured log"


@pytest.mark.case("T-3")
@pytest.mark.asyncio
async def test_wrong_password_offers_the_form_again_and_keeps_the_user_logged_out(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream, clock)
    page_url = await _bounded(stack.server.ensure_started())

    async with _client() as session:
        _, _, html = await _fetch(session, "GET", _nonce_page(page_url))
        page = _parse(html)
        _, _, after = await _fetch(
            session,
            "POST",
            urljoin(_nonce_page(page_url), page.action or "login"),
            _submission(page, ACCOUNT_A_ID, WRONG_PASSWORD, tick_all_terms=False),
        )

    assert _parse(after).has_password_field, "the user was not offered the login form to retry"
    assert (await _bounded(stack.auth.status())).logged_in is False
    assert not stack.settings.session_path.exists(), "a session file was written for a failed login"


@pytest.mark.case("T-7")
@pytest.mark.asyncio
async def test_requests_without_the_one_time_identifier_are_refused_and_never_reach_misumi(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream, clock)
    page_url = await _bounded(stack.server.ensure_started())
    origin = _origin(page_url)
    # 帳密是正確的：被拒絕的原因只能是缺少或錯誤的一次性識別。
    credentials = [("loginId", ACCOUNT_A_ID), ("password", ACCOUNT_A_PASSWORD)]
    attempts: list[tuple[str, str, list[tuple[str, str]] | None]] = [
        ("GET", f"{origin}/", None),
        ("POST", f"{origin}/login", credentials),
        ("GET", _wrong_nonce_page(page_url), None),
        ("POST", f"{origin}/not-the-login-nonce/login", credentials),
    ]

    async with _client() as session:
        for method, url, pairs in attempts:
            status, _, _ = await _fetch(session, method, url, pairs)
            assert status == 404, f"{method} {url} was not refused"

    assert upstream.count(LOGIN_PATH) == 0, (
        "a request without the one-time identifier reached MISUMI"
    )
    assert (await _bounded(stack.auth.status())).logged_in is False


@pytest.mark.case("T-13")
@pytest.mark.asyncio
async def test_login_form_lists_every_term_with_its_source_and_login_works_without_ticking(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream, clock)
    page_url = await _bounded(stack.server.ensure_started())

    async with _client() as session:
        _, _, html = await _fetch(session, "GET", _nonce_page(page_url))
        page = _parse(html)

        assert len(page.checkboxes) == len(TERMS_CATALOG), (
            "the form does not give each term its own checkbox"
        )
        for info in TERMS_CATALOG.values():
            for text in _catalog_strings(info):
                assert text in html or escape(text) in html, (
                    f"the page does not show the catalog text {text!r}"
                )

        await _fetch(
            session,
            "POST",
            urljoin(_nonce_page(page_url), page.action or "login"),
            _submission(page, ACCOUNT_A_ID, ACCOUNT_A_PASSWORD, tick_all_terms=False),
        )

    assert (await _bounded(stack.auth.status())).logged_in is True, (
        "login failed when no term was ticked"
    )


@pytest.mark.case("T-14")
@pytest.mark.asyncio
async def test_ticked_terms_with_correct_password_are_recorded_and_survive_a_restart(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream, clock)
    page_url = await _bounded(stack.server.ensure_started())

    async with _client() as session:
        _, _, html = await _fetch(session, "GET", _nonce_page(page_url))
        page = _parse(html)
        _, _, posted = await _fetch(
            session,
            "POST",
            urljoin(_nonce_page(page_url), page.action or "login"),
            _submission(page, ACCOUNT_A_ID, ACCOUNT_A_PASSWORD, tick_all_terms=True),
        )

    results = _results(posted)
    login_text = _one(results, "login-result")
    terms_text = _one(results, "terms-result")
    assert login_text, "the login result element is empty after a successful login"
    for info in TERMS_CATALOG.values():
        assert any(text in terms_text for text in _catalog_strings(info)), (
            "the terms-result element does not name a term that was ticked"
        )

    all_terms = frozenset(TERMS_CATALOG)
    assert await stack.terms.accepted(CHECK_A["userCode"]) == all_terms, (
        "the ticked terms were not recorded for the account that logged in"
    )
    recorded = _read_terms(stack.settings)[CHECK_A["userCode"]]
    for term in all_terms:
        assert _parse_iso(recorded[term.value]) == clock.now(), (
            f"the consent date for {term.value} is not the time of the submission"
        )

    restarted = _stack(built, data_dir, upstream, clock)
    assert await restarted.terms.accepted(CHECK_A["userCode"]) == all_terms, (
        "the recorded consent did not survive a restart"
    )


@pytest.mark.case("T-14")
@pytest.mark.asyncio
async def test_wrong_password_with_ticked_terms_records_no_consent(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream, clock)
    page_url = await _bounded(stack.server.ensure_started())

    async with _client() as session:
        _, _, html = await _fetch(session, "GET", _nonce_page(page_url))
        page = _parse(html)
        _, _, posted = await _fetch(
            session,
            "POST",
            urljoin(_nonce_page(page_url), page.action or "login"),
            _submission(page, ACCOUNT_A_ID, WRONG_PASSWORD, tick_all_terms=True),
        )

    results = _results(posted)
    assert _one(results, "login-result"), "the failed login shows no login result"
    _one(results, "terms-result")  # 條款記錄結果是獨立的元素，即使登入失敗也要分開顯示
    assert _read_terms(stack.settings) == {}, "consent was recorded for a failed login"
    assert await stack.terms.accepted(CHECK_A["userCode"]) == frozenset()


@pytest.mark.case("T-65")
@pytest.mark.asyncio
async def test_repeated_start_returns_the_same_login_page_address(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream, clock)

    first = await _bounded(stack.server.ensure_started())
    second = await _bounded(stack.server.ensure_started())

    assert first == second, "a second start gave a different login page address"


@pytest.mark.case("T-65")
@pytest.mark.asyncio
async def test_login_page_listens_on_loopback_only(built, data_dir, upstream, misumi_auth, clock):
    stack = _stack(built, data_dir, upstream, clock)
    page_url = await _bounded(stack.server.ensure_started())
    parts = urlsplit(page_url)
    assert parts.hostname == "127.0.0.1", "the login page address is not on the loopback address"

    local = _non_loopback_address()
    if local is not None:
        with pytest.raises(OSError):
            socket.create_connection((local, parts.port), timeout=2)


@pytest.mark.case("T-65")
@pytest.mark.asyncio
async def test_without_a_base_url_a_foreign_host_header_is_refused(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream, clock)
    page_url = await _bounded(stack.server.ensure_started())

    async with _client() as session:
        status, _, body = await _fetch(
            session, "GET", _nonce_page(page_url), headers={"Host": "evil.example"}
        )
        assert status >= 400, "a request with a foreign Host header was served"
        assert not _parse(body).has_password_field, "the form was served to a foreign Host header"

        control_status, _, control_body = await _fetch(session, "GET", _nonce_page(page_url))
    assert control_status == 200
    assert _parse(control_body).has_password_field


@pytest.mark.case("T-65")
@pytest.mark.asyncio
async def test_every_response_carries_no_store_and_frame_denial_headers(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream, clock)
    page_url = await _bounded(stack.server.ensure_started())

    async with _client() as session:
        for url in (_nonce_page(page_url), _wrong_nonce_page(page_url)):
            _, headers, _ = await _fetch(session, "GET", url)
            assert "no-store" in headers.get("Cache-Control", ""), f"no-store missing for {url}"
            assert "frame-ancestors 'none'" in headers.get("Content-Security-Policy", ""), (
                f"framing is not denied for {url}"
            )
            assert headers.get("X-Frame-Options", "").upper() == "DENY", (
                f"X-Frame-Options missing for {url}"
            )
            assert headers.get("X-Content-Type-Options", "").lower() == "nosniff", (
                f"X-Content-Type-Options missing for {url}"
            )
            assert headers.get("Referrer-Policy", "").lower() == "no-referrer", (
                f"Referrer-Policy missing for {url}"
            )


@pytest.mark.case("T-65")
@pytest.mark.asyncio
async def test_plain_http_base_url_logs_a_warning(
    built, data_dir, upstream, misumi_auth, clock, caplog
):
    caplog.set_level(logging.WARNING)
    stack = _stack(
        built,
        data_dir,
        upstream,
        clock,
        auth_bind_port=_free_port(),
        auth_base_url="http://relay.example.test",
    )

    url = await _bounded(stack.server.ensure_started())

    assert url.startswith("http://relay.example.test/")
    assert any(record.levelno >= logging.WARNING for record in caplog.records), (
        "a non-https base URL produced no warning"
    )


@pytest.mark.case("T-65")
@pytest.mark.asyncio
async def test_https_base_url_produces_no_warning(
    built, data_dir, upstream, misumi_auth, clock, caplog
):
    caplog.set_level(logging.WARNING)
    stack = _stack(
        built,
        data_dir,
        upstream,
        clock,
        auth_bind_port=_free_port(),
        auth_base_url="https://relay.example.test",
    )

    url = await _bounded(stack.server.ensure_started())

    assert url.startswith("https://relay.example.test/")
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING], (
        "an https base URL was reported as a warning"
    )


@pytest.mark.case("T-127")
@pytest.mark.asyncio
async def test_stop_releases_the_login_port_so_it_can_be_bound_again(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream, clock)
    page_url = await _bounded(stack.server.ensure_started())
    port = urlsplit(page_url).port
    assert port is not None
    async with _client() as session:
        status, _, _ = await _fetch(session, "GET", _nonce_page(page_url))
    assert status == 200, "the login page was not served before stop"

    await _bounded(stack.server.stop())

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", port))
        probe.listen(1)
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=2).close()


@pytest.mark.case("T-127")
@pytest.mark.asyncio
async def test_stopping_a_server_that_never_started_does_nothing(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = _stack(built, data_dir, upstream, clock)

    await _bounded(stack.server.stop())
