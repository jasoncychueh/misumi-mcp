"""本機登入頁：讓真人輸入 MISUMI 帳密並同意 CAD 條款。

帳密由這個頁面直接轉交給 `AuthSession.login`，不經過 agent；條款同意只在帳密被 MISUMI
接受的同一次請求中記錄，沒有獨立的條款端點，所以 agent 即使拿到登入頁網址也無法替真人同意。
"""

from __future__ import annotations

import asyncio
import hmac
import html
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

from aiohttp import web

from misumi_mcp.auth import (
    TERMS_CATALOG,
    AuthSession,
    Failed,
    InvalidCredentials,
    LoggedIn,
    LoginPageUnavailable,
    LoginState,
    LoginStatus,
    TermId,
    TermsStore,
)
from misumi_mcp.config import Clock, Settings, StateBusy
from misumi_mcp.web.assets import NOT_FOUND_MESSAGE, PAGE_JS, STYLE_CSS

_log = logging.getLogger(__name__)

_LOOPBACK = "127.0.0.1"
# MISUMI 登入欄位的長度上限。
_MAX_FIELD_LENGTH = 128
# 表單只有兩個短欄位與三個勾選框。
_MAX_BODY_BYTES = 16 * 1024
# 登入成功的結果頁請瀏覽器在這段時間後嘗試關閉分頁。
AUTO_CLOSE_DELAY_MS = 2500

_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "frame-ancestors 'none'; default-src 'self'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    # 官方原文連結不能帶出含一次性識別的網址。
    "Referrer-Policy": "no-referrer",
}

_PAGE_TITLE = "登入 MISUMI"

# 密碼說明的內容就是 session.json 與 terms.json 實際保存的欄位；兩者改變時這段文字一起改。
_PASSWORD_NOTICE = (
    "密碼只在你按下『登入』時，由 misumi-mcp 經 HTTPS 轉送給 MISUMI 一次，不會存檔、"
    "不會寫入記錄，也不會經過 AI。本機只保存 MISUMI 核發的登入 token（含續期用的 token）"
    "與到期時間、你的 MISUMI 使用者代碼，以及條款同意的日期，存在 misumi-mcp 的資料目錄；"
    "帳號與密碼都不保存。登出會刪除保存的 token。"
)
_PLAIN_HTTP_WARNING = (
    "這個登入網頁的網址不是 https：帳號與密碼會以明文經過遠端的轉接才到達 misumi-mcp。"
)

# 固定的 404 本文：不含請求的路徑、送出的識別值或正確的一次性識別。
_NOT_FOUND_BODY = (
    '<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">'
    f"<title>{_PAGE_TITLE}</title></head><body>"
    f"<h1>{_PAGE_TITLE}</h1><p>{html.escape(NOT_FOUND_MESSAGE)}</p></body></html>"
)


class AuthServer:
    """本機登入頁，實作 `auth.LoginPage`。"""

    def __init__(self, settings: Settings, auth: AuthSession, terms: TermsStore, clock: Clock):
        self._bind_port = settings.auth_bind_port
        self._base_url = settings.auth_base_url
        self._plain_http_warning = _is_plain_http_relay(settings.auth_base_url)
        self._auth = auth
        self._terms = terms
        self._clock = clock
        self._start_lock = asyncio.Lock()
        self._runner: web.AppRunner | None = None
        self._nonce = ""
        self._port = 0
        self._url: str | None = None

    async def ensure_started(self) -> str:
        """回傳登入頁網址；第一次呼叫時才啟動，之後回同一個網址。"""
        async with self._start_lock:
            if self._url is None:
                await self._start()
            assert self._url is not None
            return self._url

    async def stop(self) -> None:
        """關閉 server 並釋放埠；未啟動時不做事。"""
        runner, self._runner = self._runner, None
        self._url = None
        if runner is not None:
            await runner.cleanup()

    # -- 啟動 -----------------------------------------------------------------------

    async def _start(self) -> None:
        app = web.Application(middlewares=[_security_headers], client_max_size=_MAX_BODY_BYTES)
        app.router.add_route("*", "/{tail:.*}", self._handle)
        # 不啟用 access log：請求路徑含一次性識別。
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        try:
            await web.TCPSite(runner, _LOOPBACK, self._bind_port or 0).start()
        except OSError as exc:
            await runner.cleanup()
            where = f"埠 {self._bind_port}" if self._bind_port else "臨時埠"
            raise LoginPageUnavailable(
                f"無法在 {_LOOPBACK} 的{where}啟動本機登入頁：{exc}"
            ) from exc
        self._runner = runner
        self._port = runner.addresses[0][1]
        self._nonce = secrets.token_urlsafe(18)
        if self._base_url is None:
            base = f"http://{_LOOPBACK}:{self._port}"
        else:
            base = self._base_url.rstrip("/")
            if not base.lower().startswith("https://"):
                _log.warning(
                    "The login page base URL is not https; credentials will cross the "
                    "harness relay in clear text"
                )
        self._url = f"{base}/{self._nonce}/"
        _log.info("Login page listening on %s:%d", _LOOPBACK, self._port)

    # -- 路由 -----------------------------------------------------------------------

    async def _handle(self, request: web.Request) -> web.Response:
        _empty, segment, rest = (request.path.split("/", 2) + ["", ""])[:3]
        if not hmac.compare_digest(segment.encode("utf-8"), self._nonce.encode("utf-8")):
            return _not_found()
        # 遠端 harness 由 harness 自己負責轉接；沒有設定 base URL 時擋下 DNS rebinding。
        if self._base_url is None and request.headers.get("Host") != f"{_LOOPBACK}:{self._port}":
            return _text(403, "Forbidden")
        if request.method in ("GET", "HEAD") and request.path == f"/{segment}":
            # 沒有結尾的 `/`：頁面的相對網址（style.css、page.js、login）會落在 nonce 之外。
            # Location 用相對網址，保留 query（例如 `?relogin=1`）。
            location = f"{self._nonce}/"
            query = request.rel_url.raw_query_string
            if query:
                location += f"?{query}"
            return web.Response(status=302, headers={"Location": location})
        if request.method in ("GET", "HEAD") and rest == "":
            return await self._get_page(relogin=request.query.get("relogin") == "1")
        if request.method in ("GET", "HEAD") and rest == "style.css":
            return web.Response(text=STYLE_CSS, content_type="text/css")
        if request.method in ("GET", "HEAD") and rest == "page.js":
            return web.Response(text=PAGE_JS, content_type="application/javascript")
        if request.method == "POST" and rest == "login":
            return await self._login(request)
        return _not_found()

    async def _get_page(self, *, relogin: bool) -> web.Response:
        status = await self._read_status()
        if status is not None and status.state is LoginState.EXPIRED_UNCONFIRMED:
            state = "expired-unconfirmed"  # 有沒有 relogin=1 都一樣：本來就顯示帳密表單
        elif status is None or not status.logged_in:
            state = "logged-out"
        elif relogin:
            state = "relogin"
        else:
            state = "logged-in"
        return self._render(200, state, status)

    async def _login(self, request: web.Request) -> web.Response:
        form = await request.post()
        login_id = str(form.get("login_id", "")).strip()
        password = str(form.get("password", ""))
        selected = _selected_terms(form.getall("terms", []))
        if not login_id or not password:
            _log.info("Login form rejected: missing field")
            return await self._failed_page(
                400, _LoginResult("rejected_input", "請輸入帳號與密碼。"), None, login_id
            )
        if len(login_id) > _MAX_FIELD_LENGTH or len(password) > _MAX_FIELD_LENGTH:
            _log.info("Login form rejected: field too long")
            return await self._failed_page(
                400, _LoginResult("rejected_input", "帳號或密碼太長。"), None, ""
            )

        outcome = await self._auth.login(login_id, password)
        password = ""  # 密碼只用在上面這一次轉送
        if isinstance(outcome, LoggedIn):
            terms_result = await self._record_terms(outcome.user_code, selected)
            _log.info("Login form: logged in; terms selected=%d", len(selected))
            # 條款寫入已經因為 terms.lock 被占用而失敗；狀態列再讀一次會在同一把鎖上再等一次逾時。
            # 登入已經成功，所以直接顯示「已登入」（不含到期時間）。
            status = None if terms_result.failed else await self._read_status()
            return self._render(
                200,
                "login-ok",
                status,
                login=_LoginResult("ok", "登入成功。"),
                terms=terms_result,
            )

        if isinstance(outcome, InvalidCredentials):
            login_result = _LoginResult("invalid_credentials", "帳號或密碼不正確，請再試一次。")
            _log.info("Login form: invalid credentials")
        else:
            assert isinstance(outcome, Failed)
            login_result = _LoginResult("failed", f"登入沒有完成：{outcome.reason}")
            _log.info("Login form: login failed")
        terms_result = _TermsResult("info", "登入沒有成功，沒有記錄任何條款。")
        return await self._failed_page(200, login_result, terms_result, login_id)

    async def _record_terms(self, user_code: str, selected: list[TermId]) -> _TermsResult:
        """登入成功後記錄所勾選的條款。"""
        if not selected:
            return _TermsResult("info", "沒有勾選任何條款，沒有記錄同意。")
        try:
            await self._terms.accept(user_code, selected, self._clock.now())
        except (StateBusy, OSError) as exc:
            _log.warning("Recording the terms failed: %s", type(exc).__name__)
            return _TermsResult(
                "error",
                "登入成功，但條款同意沒有記錄成功。請按下方的「補同意條款」，重新輸入帳號與密碼"
                "再送出一次。",
                failed=True,
            )
        names = "、".join(TERMS_CATALOG[t].title for t in selected)
        return _TermsResult("ok", f"已記錄同意：{names}。")

    # -- 頁面 -----------------------------------------------------------------------

    async def _read_status(self) -> LoginStatus | None:
        """目前的登入狀態；讀不到（狀態檔被占用或無法讀取）時回 None。"""
        try:
            return await self._auth.status()
        except (StateBusy, OSError):
            return None

    async def _failed_page(
        self, http_status: int, login: _LoginResult, terms: _TermsResult | None, login_id: str
    ) -> web.Response:
        # 狀態列反映送出之後實際保存的登入，不是這次送出的結果。
        status = await self._read_status()
        return self._render(
            http_status, "login-failed", status, login=login, terms=terms, login_id=login_id
        )

    def _render(
        self,
        http_status: int,
        state: str,
        status: LoginStatus | None,
        *,
        login: _LoginResult | None = None,
        terms: _TermsResult | None = None,
        login_id: str = "",
    ) -> web.Response:
        body = _render_page(
            state,
            status,
            login=login,
            terms=terms,
            login_id=login_id,
            plain_http_warning=self._plain_http_warning,
        )
        return web.Response(status=http_status, text=body, content_type="text/html")


@web.middleware
async def _security_headers(request: web.Request, handler):
    try:
        response = await handler(request)
    except web.HTTPException as exc:
        response = exc
    except Exception as exc:
        _log.error("Login page request failed: %s", type(exc).__name__)
        response = _text(500, "Internal error")
    for name, value in _SECURITY_HEADERS.items():
        response.headers[name] = value
    return response


def _text(status: int, message: str) -> web.Response:
    return web.Response(status=status, text=message, content_type="text/plain")


def _not_found() -> web.Response:
    return web.Response(status=404, text=_NOT_FOUND_BODY, content_type="text/html")


def _selected_terms(values: list) -> list[TermId]:
    valid = {term.value: term for term in TermId}
    chosen = {valid[str(v)] for v in values if str(v) in valid}
    return [term for term in TermId if term in chosen]


def _is_plain_http_relay(base_url: str | None) -> bool:
    """網址不是 https、而且主機不是本機 loopback：帳密會明文經過遠端轉接。"""
    if base_url is None:
        return False
    try:
        parts = urlsplit(base_url)
        host = parts.hostname
    except ValueError:
        return True
    return parts.scheme.lower() != "https" and host != _LOOPBACK


@dataclass(frozen=True)
class _LoginResult:
    """`login-result`：`outcome` 是 ok、invalid_credentials、failed、rejected_input。"""

    outcome: str
    message: str


@dataclass(frozen=True)
class _TermsResult:
    """`terms-result`：`kind` 是 ok、error、info；`failed` 是登入成功但條款沒有記錄成功。"""

    kind: str
    message: str
    failed: bool = False


# 顯示帳密表單的頁面狀態。
_FORM_STATES = frozenset({"logged-out", "relogin", "login-failed", "expired-unconfirmed"})


def _render_page(
    state: str,
    status: LoginStatus | None,
    *,
    login: _LoginResult | None,
    terms: _TermsResult | None,
    login_id: str,
    plain_http_warning: bool,
) -> str:
    terms_failed = terms is not None and terms.failed
    # 條款記錄失敗的 login-ok 頁不自行關閉，真人要用「補同意條款」重送。
    auto_close = state == "login-ok" and not terms_failed
    attrs = f'data-state="{state}"'
    if auto_close:
        attrs += f' data-auto-close-ms="{AUTO_CLOSE_DELAY_MS}"'
    parts = [
        "<!doctype html>",
        '<html lang="zh-Hant"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_PAGE_TITLE}</title>",
        '<link rel="stylesheet" href="style.css">',
        '<script src="page.js" defer></script>',
        f"</head><body {attrs}>",
        f"<h1>{_PAGE_TITLE}</h1>",
        _status_box(status, assume_logged_in=state == "login-ok"),
    ]
    if state == "relogin":
        parts.append(
            '<div id="relogin-note" class="box notice">要補同意條款，請重新輸入 MISUMI 帳號與'
            "密碼並勾選條款；條款只會和一次成功的登入一起記錄。</div>"
        )
    if state == "expired-unconfirmed":
        parts.append(
            '<div id="expired-note" class="box warn">續期沒有完成（無法連到 MISUMI、逾時，或暫時'
            "被限速或封鎖），目前無法確認登入能否延續。可以在下方重新輸入帳號與密碼登入，或稍後"
            "重新整理此頁再確認。</div>"
        )
    if login is not None:
        parts.append(_login_result_box(login))
    if terms is not None:
        parts.append(_terms_result_box(terms))
    if state == "login-ok":
        parts.append('<p id="login-done" class="box ok">已登入，可以關閉此頁。</p>')
        if auto_close:
            parts.append('<p id="auto-close-note" class="note">此頁將嘗試在幾秒後自動關閉。</p>')
    if state == "logged-in":
        parts.append(_terms_status_box(status))
    if state == "logged-in" or terms_failed:
        parts.append(_relogin_link())
    if state in _FORM_STATES:
        parts.append(
            '<div id="password-notice" class="box notice"><strong>密碼如何處理：</strong>'
            f"{html.escape(_PASSWORD_NOTICE)}</div>"
        )
        if plain_http_warning:
            parts.append(
                f'<div id="plain-http-warning" class="box warn">{html.escape(_PLAIN_HTTP_WARNING)}'
                "</div>"
            )
        parts.append(_form(status, login_id))
    parts.append("</body></html>")
    return "\n".join(parts)


def _status_box(status: LoginStatus | None, *, assume_logged_in: bool) -> str:
    if status is not None and status.logged_in:
        expires = _format_moment(status.expires_at)
        return (
            '<div id="login-status" class="box ok">目前狀態：已登入（到期時間 '
            f"{html.escape(expires)}）。</div>"
        )
    if status is not None and status.state is LoginState.EXPIRED_UNCONFIRMED:
        expires = _format_moment(status.expires_at)
        return (
            '<div id="login-status" class="box warn">目前狀態：登入已過期，暫時無法確認'
            f"（保存的到期時間 {html.escape(expires)}）。</div>"
        )
    if assume_logged_in:
        # 剛登入成功，但保存的登入狀態讀不到：到期時間未知。
        return '<div id="login-status" class="box ok">目前狀態：已登入。</div>'
    if status is None:
        return '<div id="login-status" class="box">目前無法讀取登入狀態。</div>'
    return '<div id="login-status" class="box">目前狀態：尚未登入。</div>'


def _login_result_box(login: _LoginResult) -> str:
    css = "ok" if login.outcome == "ok" else "error"
    return (
        f'<div id="login-result" class="box {css}" data-outcome="{login.outcome}">'
        f"<strong>登入結果：</strong>{html.escape(login.message)}</div>"
    )


def _terms_result_box(terms: _TermsResult) -> str:
    css = terms.kind if terms.kind in ("ok", "error") else ""
    return (
        f'<div id="terms-result" class="box {css}"><strong>條款記錄結果：</strong>'
        f"{html.escape(terms.message)}</div>"
    )


def _relogin_link() -> str:
    # 相對於目前頁面所在的目錄：結果頁的網址是 .../login，`?relogin=1` 要回到 .../ 才有頁面。
    return '<p><a id="relogin" href="./?relogin=1">補同意條款（需重新輸入帳密）</a></p>'


def _terms_status_box(status: LoginStatus | None) -> str:
    accepted_terms = status.accepted_terms if status is not None else frozenset()
    accepted_at = status.accepted_at if status is not None else {}
    rows = []
    for term_id in TermId:
        title = html.escape(TERMS_CATALOG[term_id].title)
        if term_id in accepted_terms:
            moment = accepted_at.get(term_id)
            date = f"（{_format_date(moment)}）" if moment is not None else ""
            rows.append(f"<li>{title}：已同意{date}</li>")
        else:
            rows.append(f"<li>{title}：尚未同意</li>")
    return (
        '<div id="terms-status" class="box"><strong>CAD 資料使用條款：</strong><ul>'
        + "".join(rows)
        + "</ul></div>"
    )


def _form(status: LoginStatus | None, login_id: str) -> str:
    accepted_at = status.accepted_at if status is not None else {}
    rows = []
    for term_id in TermId:
        info = TERMS_CATALOG[term_id]
        accepted = accepted_at.get(term_id)
        date = (
            f' <span class="date">（已於 {_format_date(accepted)} 同意）</span>'
            if accepted is not None
            else ""
        )
        rows.append(
            '<div class="term">'
            f'<label><input type="checkbox" name="terms" value="{term_id.value}"> '
            f"{html.escape(info.title)}</label>{date}"
            f'<div class="desc">{html.escape(info.description)} '
            f'<a href="{html.escape(info.url, quote=True)}" target="_blank" '
            'rel="noopener noreferrer">官方原文</a></div>'
            "</div>"
        )
    return (
        '<form id="login-form" method="post" action="login" autocomplete="off">'
        '<label class="field" for="login_id">帳號</label>'
        '<input type="text" id="login_id" name="login_id" maxlength="128" '
        f'value="{html.escape(login_id, quote=True)}" required>'
        '<label class="field" for="password">密碼</label>'
        '<input type="password" id="password" name="password" maxlength="128" required>'
        "<fieldset><legend>CAD 資料使用條款（可以不勾選，之後下載 CAD 前再補）</legend>"
        + "".join(rows)
        + "</fieldset>"
        '<button type="submit">登入</button>'
        "</form>"
    )


def _format_date(moment: datetime) -> str:
    return f"{moment.astimezone(timezone.utc):%Y-%m-%d}"


def _format_moment(moment: datetime | None) -> str:
    if moment is None:
        return "未知"
    return f"{moment.astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC"
