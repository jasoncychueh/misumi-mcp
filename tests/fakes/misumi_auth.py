"""MISUMI 登入端點的替身：依測試設定的帳號、session 與 refresh 狀態回應。

替身只模擬 MISUMI 對外的行為：帳密正確才發 session；session 可被標為拒絕；refresh 只接受登記過的
refresh hash，其餘回 invalid_token。被接受的續期會登記它回傳的 token 與 hash（讀 snake_case 的
access_token_key 與 refresh_token_hash，沒有時讀 camelCase），之後的續期可以再用新的 hash。
回應本文一律取自 tests/fixtures/ 的去識別化檔案。帳密與 token 都是明顯的假值，不對應任何真實帳號。
"""

from __future__ import annotations

import asyncio
import email.utils
import json
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs

from fakes import closed_loopback_base
from fakes.upstream import FakeUpstream, RecordedRequest, Reply, read_fixture

LOGIN_PATH = "/api/v1/auth/login"
CHECK_PATH = "/api/v1/auth/check"
LOGOUT_PATH = "/api/v1/auth/logout"
REFRESH_PATH = "/api-auth-v2/auth/api/token/refresh"

# 續期 200 的本文形狀。REFRESH_OK_FIXTURE 是 MISUMI 實際觀察到的形狀（snake_case，值是虛構的）；
# 其餘三個是測試用的變體，都是 *_synthetic。
REFRESH_OK_FIXTURE = "auth_refresh_ok.json"
REFRESH_CAMEL_FIXTURE = "auth_refresh_ok_camel_synthetic.json"  # 舊的 camelCase 三個鍵（虛構）
REFRESH_UNKNOWN_SHAPE_FIXTURE = (
    "auth_refresh_unknown_shape_synthetic.json"  # 沒有 session 欄（虛構）
)
REFRESH_NO_EXPIRY_FIXTURE = "auth_refresh_no_expiry_synthetic.json"  # 沒有任何效期欄（虛構）

# 主機的邏輯角色名稱（與 Settings.host_overrides 的 key 相同）。測試以 host_overrides 把全部角色導向替身伺服器，
# 所以任何測試都不會有請求落到正式主機。
MISUMI_ROLES = ("catalog", "mauth", "price", "site", "cadenas", "webassistants")

JSON_HEADERS = {"Content-Type": "application/json; charset=utf-8"}

ACCOUNT_A_ID = "fixture-login-a"
ACCOUNT_A_PASSWORD = "fixture-password-A-7f3a9c"
ACCOUNT_B_ID = "fixture-login-b"
ACCOUNT_B_PASSWORD = "fixture-password-B-2e81d4"
WRONG_PASSWORD = "fixture-wrong-password-5b09"


def fixture_json(name: str) -> dict[str, Any]:
    """讀取 tests/fixtures/ 下的 JSON 檔，回傳解析後的物件。"""
    return json.loads(read_fixture(name))


LOGIN_A = fixture_json("auth_login_ok.json")
LOGIN_B = fixture_json("auth_login_ok_user_b.json")
CHECK_A = fixture_json("auth_check_ok.json")
CHECK_B = fixture_json("auth_check_ok_user_b.json")
REFRESH_OK = fixture_json(REFRESH_OK_FIXTURE)

# 續期成功時 MISUMI 給的效期是「送出當下的時刻加 1 小時」的 Unix 時間戳（秒），與實際回應同形。
RENEWAL_LIFETIME_SECONDS = 3600


def http_date(when: datetime) -> str:
    """HTTP 的 Date 標頭（RFC 7231，GMT 格式）。when 必須是 UTC（帶 timezone.utc 的 datetime）。"""
    return email.utils.format_datetime(when, usegmt=True)


def renewal_expiry(now: datetime) -> int:
    """續期回應的 expires_in：送出當下的 now 加 1 小時，取 Unix 時間戳（整數秒），與 MISUMI 相同。"""
    return int(now.timestamp()) + RENEWAL_LIFETIME_SECONDS


def renewal_body(now: datetime, **changes: Any) -> bytes:
    """以 REFRESH_OK 的實際形狀產生續期 200 的本文，expires_in 取 now 加 1 小時的時間戳。

    changes 覆寫其餘的鍵（只換 token 或 hash 時不必指定 expires_in）。傳入 expires_in 時原樣送出，
    用來刻意指定效期（例如超過一天、不能用的值）。給 refresh_body 用時，now 應是送出當下的時鐘。
    """
    return json.dumps({**REFRESH_OK, "expires_in": renewal_expiry(now), **changes}).encode()


def renewal_reply(now: datetime, *, gate: asyncio.Event | None = None, **changes: Any) -> Reply:
    """以給定的時鐘產生被接受的續期回應（Date 標頭與 expires_in 都取這個時刻），給測試自己的 route_fn 使用。"""
    return Reply(
        status=200,
        body=renewal_body(now, **changes),
        headers={**JSON_HEADERS, "Date": http_date(now)},
        gate=gate,
    )


def misumi_hosts(base: str, **roles: str) -> dict[str, str]:
    """把所有 MISUMI 主機角色導向同一個替身基底網址；roles 可為個別角色指定另一個基底網址。

    同一個替身伺服器上的角色共用一個封鎖冷卻（冷卻以實際的 host:port 為鍵）。
    需要驗證「某主機被封鎖不影響其他主機」時，請讓該角色指向另一個伺服器。
    """
    unknown = set(roles) - set(MISUMI_ROLES)
    if unknown:
        raise ValueError(f"unknown host role(s): {sorted(unknown)}")
    return {role: roles.get(role, base) for role in MISUMI_ROLES}


def unreachable_roles(*roles: str) -> dict[str, str]:
    """把指定的主機角色指向一個關閉的埠，讓它們的請求連線失敗（可作為 misumi_hosts 或 roles 的覆寫）。

    替身伺服器不能中斷連線，所以連線失敗以這個方式製造。auth/login、auth/check 在 catalog 角色，
    token 續期在 mauth 角色，兩者可以分開指定。
    """
    closed = closed_loopback_base()
    return {role: closed for role in roles}


class MisumiAuthFake:
    """登入相關端點的有狀態替身。測試可直接修改下列欄位來改變 MISUMI 的行為。

    credentials:      (loginId, password) → 登入成功時回傳的 fixture 檔名；不在表內的帳密回 400。
    session_users:    sessionId → auth/check 回傳的 fixture 檔名；不在表內的 session 視為有效、回 A 帳號。
    rejected:         MISUMI 拒絕的 sessionId 集合（auth/check 回 errorList）。
    refresh_grants:   可接受的 refreshTokenHash。續期被接受時，呈上的 hash 失效、回傳的新 hash 登記進來
                      （只有最新一次回傳的 hash 可用）。不在表內的 hash 回 invalid_token。
    refresh_fixture:  被接受的續期回傳的 fixture 檔名（預設 REFRESH_OK_FIXTURE，即實際的 snake_case 形狀）。
                      其他形狀改設 REFRESH_CAMEL_FIXTURE、REFRESH_UNKNOWN_SHAPE_FIXTURE 或 REFRESH_NO_EXPIRY_FIXTURE。
    refresh_body:     設定時，被接受的續期改回這段本文（測試內改寫 fixture 的值，例如 expires_in 超過一天）；
                      優先於 refresh_fixture。
    refresh_date:     設定時，被接受的續期回應的 Date 標頭改用這個字串（例如無法解析的值）；預設是替身時鐘的當下時間。
    refresh_gate:     設定時，被接受的續期請求會停住，直到測試設定這個 Event；用來製造「續期進行中」。
    refresh_stalled:  True 時續期請求收到後永不回應（製造續期逾時；測試應把 HTTP 總時限設得很短）。
    check_after_refresh_status: 設定為 400 或 401 時，續期成功之後以該續期後的 token 呼叫 auth/check，
                      回該狀態與沒有 errorList 的本文（MISUMI 接受續期、卻不接受續期後的 token）。
    連線失敗（續期或 auth/check）不是這裡的選項：以 unreachable_roles 把對應的主機角色指向關閉的埠。
    """

    def __init__(self, upstream: FakeUpstream) -> None:
        self.credentials: dict[tuple[str, str], str] = {
            (ACCOUNT_A_ID, ACCOUNT_A_PASSWORD): "auth_login_ok.json",
            (ACCOUNT_B_ID, ACCOUNT_B_PASSWORD): "auth_login_ok_user_b.json",
        }
        self.session_users: dict[str, str] = {
            LOGIN_A["sessionId"]: "auth_check_ok.json",
            LOGIN_B["sessionId"]: "auth_check_ok_user_b.json",
        }
        self.rejected: set[str] = set()
        self.refresh_grants: dict[str, str] = {LOGIN_A["refreshTokenHash"]: REFRESH_OK_FIXTURE}
        self.refresh_fixture: str = REFRESH_OK_FIXTURE
        self.refresh_body: bytes | None = None
        self.refresh_gate: asyncio.Event | None = None
        self.refresh_stalled: bool = False
        self.check_after_refresh_status: int | None = None
        self._issued_sessions: set[str] = set()
        self.refresh_date: str | None = None
        self._upstream = upstream
        upstream.route_fn("POST", LOGIN_PATH, self._login)
        upstream.route_fn("GET", CHECK_PATH, self._check)
        upstream.route_fn("POST", REFRESH_PATH, self._refresh)
        upstream.route("POST", LOGOUT_PATH, Reply(status=200, body=b"{}", headers=JSON_HEADERS))

    def _login(self, record: RecordedRequest) -> Reply:
        body = json.loads(record.body or b"{}")
        name = self.credentials.get((body.get("loginId"), body.get("password")))
        if name is None:
            return Reply(
                status=400,
                body=read_fixture("auth_login_bad_credentials.json"),
                headers=JSON_HEADERS,
            )
        return Reply(status=200, body=read_fixture(name), headers=JSON_HEADERS)

    def _check(self, record: RecordedRequest) -> Reply:
        session_id = record.query.get("sessionId", "")
        if session_id in self.rejected:
            return Reply(
                status=400,
                body=read_fixture("auth_check_rejected.json"),
                headers=JSON_HEADERS,
            )
        if self.check_after_refresh_status is not None and session_id in self._issued_sessions:
            return Reply(
                status=self.check_after_refresh_status,
                body=b"{}",
                headers=JSON_HEADERS,
            )
        name = self.session_users.get(session_id, "auth_check_ok.json")
        return Reply(status=200, body=read_fixture(name), headers=JSON_HEADERS)

    def _refresh(self, record: RecordedRequest) -> Reply:
        if self.refresh_stalled:
            return Reply(stall=True)
        form = parse_qs(record.body.decode("utf-8"))
        grant_hash = form.get("refreshTokenHash", [""])[0]
        if grant_hash not in self.refresh_grants:
            return Reply(
                status=400,
                body=read_fixture("auth_refresh_invalid_token.json"),
                headers=JSON_HEADERS,
            )
        now = self._upstream.utc_now()
        body = self.refresh_body if self.refresh_body is not None else self._fixture_body(now)
        self._accept_renewal(grant_hash, body)
        date = self.refresh_date if self.refresh_date is not None else http_date(now)
        return Reply(
            status=200,
            body=body,
            headers={**JSON_HEADERS, "Date": date},
            gate=self.refresh_gate,
        )

    def _fixture_body(self, now: datetime) -> bytes:
        """refresh_body 未設定時的續期本文。REFRESH_OK_FIXTURE 的 expires_in 換成送出當下的時間戳（與 MISUMI 相同）；
        其餘形狀的檔案照原樣送出，它們的效期欄是刻意的值。"""
        if self.refresh_fixture == REFRESH_OK_FIXTURE:
            return renewal_body(now)
        return read_fixture(self.refresh_fixture)

    def _accept_renewal(self, presented_hash: str, body: bytes) -> None:
        """續期被接受時，MISUMI 讓呈上的 hash 失效，只有回應中的新 hash 仍然有效。

        同時登記回傳的 token（auth/check 認得它），讀 snake_case 的 access_token_key 與 refresh_token_hash，
        沒有時讀 camelCase；本文不是可辨識的 JSON 物件時只失效呈上的 hash。
        """
        self.refresh_grants.pop(presented_hash, None)
        try:
            grant = json.loads(body)
        except ValueError:
            return
        if not isinstance(grant, dict):
            return
        token = grant.get("access_token_key", grant.get("accessTokenKey"))
        new_hash = grant.get("refresh_token_hash", grant.get("refreshTokenHash"))
        if isinstance(token, str) and token:
            self._issued_sessions.add(token)
            self.session_users[token] = "auth_check_ok.json"
        if isinstance(new_hash, str) and new_hash:
            self.refresh_grants[new_hash] = self.refresh_fixture
