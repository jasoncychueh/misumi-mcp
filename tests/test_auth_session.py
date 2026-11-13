"""AuthSession：登入狀態的唯一擁有者，涵蓋續期（單一飛行、拒絕與網路錯誤的處理）、with_session 的重試，以及跨行程與取消的情況。"""

from __future__ import annotations

import asyncio
import contextlib
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from fakes import closed_loopback_base, make_auth_stack, seed_session, settings_for
from fakes.auth_children import session_child
from fakes.clock import RealClock, settle_until
from fakes.misumi_auth import (
    ACCOUNT_A_ID,
    ACCOUNT_A_PASSWORD,
    CHECK_A,
    CHECK_B,
    CHECK_PATH,
    LOGIN_A,
    LOGIN_PATH,
    REFRESH_OK,
    REFRESH_PATH,
    misumi_hosts,
)
from fakes.processes import Child, new_event, wait_for_event
from fakes.upstream import Reply
from misumi_mcp.api.errors import AuthRejected, UpstreamError
from misumi_mcp.auth.session import LoggedIn, NotLoggedIn

WAIT = 10  # 單一呼叫的牆鐘上限（秒）；只用來避免測試卡住，不是被測的行為。
OTHER_PROCESS_SESSION = "FIXTURE-SESSION-OTHER-PROCESS"
RESTORE_TIMEOUT = (
    1  # restore_timeout_seconds 的測試值（真實時間，秒）；網路等待的上限以真實時間計，不經受控時鐘
)
RESTORE_SLACK = 4  # 牆鐘判斷的寬限，避免排程抖動造成誤判；它不是被測的行為
RESTORE_TOLERANCE = 0.2  # 下限的容差（秒）：計時器可能比設定值早幾毫秒結束


def _stack(
    built: Any,
    data_dir: Any,
    base: str,
    clock: Any,
    *,
    roles: dict[str, str] | None = None,
    **overrides: object,
) -> Any:
    """組出一組登入元件。roles 可為個別主機角色指定另一個基底網址（例如讓 mauth 指向關閉的埠）。"""
    hosts = misumi_hosts(base, **(roles or {}))
    return make_auth_stack(built, settings_for(data_dir, host_overrides=hosts, **overrides), clock)


def _stored_fields(stored: Any) -> tuple[Any, ...]:
    return (stored.session_id, stored.refresh_token_hash, stored.expires_at, stored.user_code)


async def _bounded(awaitable: Any) -> Any:
    return await asyncio.wait_for(awaitable, WAIT)


async def _logged_in(built: Any, data_dir: Any, upstream: Any, clock: Any) -> Any:
    stack = _stack(built, data_dir, upstream.url(""), clock)
    outcome = await _bounded(stack.auth.login(ACCOUNT_A_ID, ACCOUNT_A_PASSWORD))
    assert isinstance(outcome, LoggedIn), f"fixture login did not succeed: {outcome!r}"
    return stack


async def _echo_token(session: Any) -> str:
    return session.token


def _checking(api: Any) -> Any:
    """回傳一個 with_session 的 op：以這次使用的 token 向 MISUMI 做一次 auth/check。"""

    async def op(session: Any) -> str:
        return await api.auth_check(session.token)

    return op


async def yield_to_loop(times: int = 50) -> None:
    """讓出事件迴圈數次，讓其他已排程的 task 有機會執行到它們的等待點。"""
    for _ in range(times):
        await asyncio.sleep(0)


@pytest.mark.case("T-63")
@pytest.mark.asyncio
async def test_without_a_session_valid_session_is_none_and_require_raises(
    built, data_dir, upstream, clock
):
    stack = _stack(built, data_dir, upstream.url(""), clock)

    assert await _bounded(stack.auth.valid_session()) is None
    with pytest.raises(NotLoggedIn):
        await _bounded(stack.auth.require_session())


@pytest.mark.case("T-63")
@pytest.mark.asyncio
async def test_user_code_of_a_valid_session_comes_from_auth_check(
    built, data_dir, upstream, misumi_auth, clock
):
    # 登入回應帶的使用者代碼（A）與 auth/check 回報的（B）刻意不同；有效 session 必須採用 auth/check 的值。
    misumi_auth.session_users[LOGIN_A["sessionId"]] = "auth_check_ok_user_b.json"
    stack = _stack(built, data_dir, upstream.url(""), clock)

    outcome = await _bounded(stack.auth.login(ACCOUNT_A_ID, ACCOUNT_A_PASSWORD))
    session = await _bounded(stack.auth.require_session())

    assert outcome.user_code == CHECK_B["userCode"]
    assert session.user_code == CHECK_B["userCode"], (
        "the user code was taken from the login response instead of auth/check"
    )
    assert session.token == LOGIN_A["sessionId"]


@pytest.mark.case("T-8")
@pytest.mark.asyncio
async def test_stored_session_keeps_the_user_logged_in_after_restart(
    built, data_dir, upstream, misumi_auth, clock
):
    await _logged_in(built, data_dir, upstream, clock)

    # 重新啟動等同於以同一個資料目錄重新建立所有元件。
    restarted = _stack(built, data_dir, upstream.url(""), clock)
    restarted.auth.start_restore()
    session = await _bounded(restarted.auth.require_session())

    assert session.user_code == CHECK_A["userCode"]
    assert upstream.count(LOGIN_PATH) == 1, "the restarted server asked the user to log in again"


@pytest.mark.case("T-9")
@pytest.mark.parametrize(
    ("seconds_left", "expect_renewal"),
    [(299, True), (600, False)],
    ids=["inside-five-minutes", "more-than-five-minutes"],
)
@pytest.mark.asyncio
async def test_session_near_expiry_is_renewed_before_the_call_uses_it(
    built, data_dir, upstream, misumi_auth, clock, seconds_left, expect_renewal
):
    stack = await _logged_in(built, data_dir, upstream, clock)
    clock.advance(3600 - seconds_left)

    token_used = await _bounded(stack.auth.with_session(_echo_token))

    if expect_renewal:
        assert token_used == REFRESH_OK["access_token_key"], "the call used the expiring token"
        assert upstream.count(REFRESH_PATH) == 1
    else:
        assert token_used == LOGIN_A["sessionId"], "a session with time left was renewed anyway"
        assert upstream.count(REFRESH_PATH) == 0


@pytest.mark.case("T-10")
@pytest.mark.asyncio
async def test_concurrent_calls_near_expiry_share_a_single_renewal(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = await _logged_in(built, data_dir, upstream, clock)
    clock.advance(3600 - 200)
    # 續期請求停在閘門上，讓其他呼叫有機會在續期進行中到達。
    gate = asyncio.Event()
    misumi_auth.refresh_gate = gate

    calls = [asyncio.create_task(_bounded(stack.auth.with_session(_echo_token))) for _ in range(5)]
    await settle_until(lambda: upstream.count(REFRESH_PATH) == 1)
    await yield_to_loop()
    gate.set()
    results = await asyncio.gather(*calls)

    assert results == [REFRESH_OK["access_token_key"]] * 5, (
        "a concurrent call did not get the renewed session"
    )
    assert upstream.count(REFRESH_PATH) == 1, "more than one renewal reached MISUMI"


@pytest.mark.case("T-11")
@pytest.mark.asyncio
async def test_renewal_refused_by_misumi_clears_the_session_and_requires_login(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = await _logged_in(built, data_dir, upstream, clock)
    clock.advance(3600 - 200)
    misumi_auth.refresh_grants.clear()  # MISUMI 不接受任何 refresh hash

    with pytest.raises(NotLoggedIn):
        await _bounded(stack.auth.with_session(_echo_token))

    assert await stack.store.snapshot() is None, "the refused session was kept on disk"
    assert await _bounded(stack.auth.valid_session()) is None
    with pytest.raises(NotLoggedIn):
        await _bounded(stack.auth.require_session())


@pytest.mark.case("T-88")
@pytest.mark.asyncio
async def test_rejected_session_is_renewed_once_and_the_call_succeeds(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = await _logged_in(built, data_dir, upstream, clock)
    misumi_auth.rejected.add(LOGIN_A["sessionId"])

    result = await _bounded(stack.auth.with_session(_checking(stack.api)))

    assert result == CHECK_A["userCode"]
    assert upstream.count(REFRESH_PATH) == 1, "the rejected session was not renewed exactly once"


@pytest.mark.case("T-88")
@pytest.mark.asyncio
async def test_renewed_session_still_rejected_raises_not_logged_in(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = await _logged_in(built, data_dir, upstream, clock)
    misumi_auth.rejected.update({LOGIN_A["sessionId"], REFRESH_OK["access_token_key"]})

    with pytest.raises(NotLoggedIn):
        await _bounded(stack.auth.with_session(_checking(stack.api)))

    assert upstream.count(REFRESH_PATH) == 1, "the renewal was attempted more than once"


@pytest.mark.case("T-103")
@pytest.mark.asyncio
async def test_op_rejected_once_renews_and_retries_with_the_new_token(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = await _logged_in(built, data_dir, upstream, clock)
    attempts: list[str] = []

    async def op(session: Any) -> str:
        attempts.append(session.token)
        if len(attempts) == 1:
            raise AuthRejected()
        return session.token

    result = await _bounded(stack.auth.with_session(op))

    assert result == REFRESH_OK["access_token_key"]
    assert attempts == [LOGIN_A["sessionId"], REFRESH_OK["access_token_key"]], (
        "the op was not retried exactly once with the renewed token"
    )
    assert upstream.count(REFRESH_PATH) == 1


@pytest.mark.case("T-103")
@pytest.mark.asyncio
async def test_renewal_is_skipped_when_the_stored_token_was_already_replaced(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = await _logged_in(built, data_dir, upstream, clock)
    misumi_auth.rejected.add(LOGIN_A["sessionId"])
    checking = _checking(stack.api)
    attempts: list[str] = []

    async def op(session: Any) -> str:
        attempts.append(session.token)
        if len(attempts) == 1:
            # 另一個呼叫在這次拒絕之前已經把資料目錄中的 session 換成新的。
            await seed_session(
                stack.store,
                session_id=OTHER_PROCESS_SESSION,
                refresh_token_hash="FIXTURE-REFRESH-OTHER-PROCESS",
                expires_at=clock.now() + timedelta(hours=1),
                user_code=CHECK_A["userCode"],
            )
        return await checking(session)

    result = await _bounded(stack.auth.with_session(op))

    assert result == CHECK_A["userCode"]
    assert attempts == [LOGIN_A["sessionId"], OTHER_PROCESS_SESSION]
    assert upstream.count(REFRESH_PATH) == 0, (
        "a renewal was sent although the stored token had changed"
    )


@pytest.mark.case("T-103")
@pytest.mark.asyncio
async def test_second_rejection_after_renewal_raises_not_logged_in(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = await _logged_in(built, data_dir, upstream, clock)
    attempts: list[str] = []

    async def op(session: Any) -> str:
        attempts.append(session.token)
        raise AuthRejected()

    with pytest.raises(NotLoggedIn):
        await _bounded(stack.auth.with_session(op))

    assert attempts == [LOGIN_A["sessionId"], REFRESH_OK["access_token_key"]], (
        "the op was not retried exactly once after the renewal"
    )
    assert upstream.count(REFRESH_PATH) == 1


@pytest.mark.case("T-90")
@pytest.mark.asyncio
async def test_unreachable_misumi_at_startup_keeps_the_stored_session(
    built, data_dir, upstream, misumi_auth, clock
):
    from fakes import closed_loopback_base

    await _logged_in(built, data_dir, upstream, clock)

    # 啟動時 MISUMI 無法連線：restore 不能阻止啟動，session 檔也不能因此被移除。
    offline = _stack(built, data_dir, closed_loopback_base(), clock)
    offline.auth.start_restore()
    with pytest.raises(UpstreamError):
        await _bounded(offline.auth.with_session(_checking(offline.api)))
    assert await offline.store.snapshot() is not None, (
        "the stored session was removed while MISUMI was unreachable"
    )

    # 連線恢復後，不需要重新登入就能使用。
    online = _stack(built, data_dir, upstream.url(""), clock)
    online.auth.start_restore()
    assert await _bounded(online.auth.with_session(_checking(online.api))) == CHECK_A["userCode"]
    assert upstream.count(LOGIN_PATH) == 1, (
        "the user had to log in again after connectivity returned"
    )


@pytest.mark.case("T-124")
@pytest.mark.asyncio
async def test_refresh_connection_refused_keeps_the_stored_session_and_recovers_without_login(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = await _logged_in(built, data_dir, upstream, clock)
    clock.advance(3600 - 200)  # 距離到期不到 5 分鐘，下一次呼叫會續期
    before = _stored_fields(await _bounded(stack.store.snapshot()))

    offline = _stack(
        built, data_dir, upstream.url(""), clock, roles={"mauth": closed_loopback_base()}
    )
    with pytest.raises(UpstreamError):
        await _bounded(offline.auth.with_session(_echo_token))
    assert _stored_fields(await _bounded(offline.store.snapshot())) == before, (
        "the stored session changed although the renewal never reached MISUMI"
    )

    back_online = _stack(built, data_dir, upstream.url(""), clock)
    token = await _bounded(back_online.auth.with_session(_echo_token))

    assert token == REFRESH_OK["access_token_key"], (
        "the call after reconnecting did not renew the session"
    )
    assert upstream.count(LOGIN_PATH) == 1, (
        "the user had to log in again after the connection returned"
    )


@pytest.mark.case("T-124")
@pytest.mark.asyncio
async def test_refresh_timeout_keeps_the_stored_session_and_recovers_without_login(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = await _logged_in(built, data_dir, upstream, clock)
    clock.advance(3600 - 200)
    before = _stored_fields(await _bounded(stack.store.snapshot()))
    refresh_stalled = {"on": True}
    # MISUMI 收到續期請求但永不回應，直到測試關閉停頓。
    upstream.route(
        "POST",
        REFRESH_PATH,
        Reply(stall=True),
        when=lambda _record: refresh_stalled["on"],
    )

    slow = _stack(built, data_dir, upstream.url(""), clock, http_total_timeout_seconds=0.5)
    with pytest.raises(UpstreamError):
        await _bounded(slow.auth.with_session(_echo_token))
    assert _stored_fields(await _bounded(slow.store.snapshot())) == before, (
        "the stored session changed after the renewal timed out"
    )

    refresh_stalled["on"] = False
    back_online = _stack(built, data_dir, upstream.url(""), clock)
    token = await _bounded(back_online.auth.with_session(_echo_token))

    assert token == REFRESH_OK["access_token_key"], (
        "the call after recovery did not renew the session"
    )
    assert upstream.count(LOGIN_PATH) == 1, "the user had to log in again after the timeout"


@pytest.mark.case("T-125")
@pytest.mark.asyncio
async def test_check_failing_after_rotation_still_saves_the_rotated_session(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = await _logged_in(built, data_dir, upstream, clock)
    clock.advance(3600 - 200)
    # refresh 會送到替身（MISUMI 接受並輪替），接著的 auth/check 連到已關閉的埠。
    broken = _stack(
        built, data_dir, upstream.url(""), clock, roles={"catalog": closed_loopback_base()}
    )

    with pytest.raises(UpstreamError):
        await _bounded(broken.auth.with_session(_echo_token))

    saved = await _bounded(stack.store.snapshot())
    assert saved is not None, "the rotated session was not written to the data directory"
    assert saved.session_id == REFRESH_OK["access_token_key"], "the rotated token was not saved"
    assert saved.refresh_token_hash == REFRESH_OK["refresh_token_hash"], (
        "the rotated hash was not saved"
    )
    assert saved.user_code == CHECK_A["userCode"], "the user code changed while saving the rotation"

    back_online = _stack(built, data_dir, upstream.url(""), clock)
    token = await _bounded(back_online.auth.with_session(_echo_token))

    assert token == REFRESH_OK["access_token_key"], (
        "the call after the failed check did not use the rotated token"
    )
    assert upstream.count(LOGIN_PATH) == 1, "the user had to log in again after the failed check"
    assert upstream.count(REFRESH_PATH) == 1, (
        "the rotated session was renewed again although it was valid"
    )


@pytest.mark.case("T-126")
@pytest.mark.asyncio
async def test_unanswered_restore_check_lets_tools_continue_after_restore_timeout_and_keeps_session(
    built, data_dir, upstream, misumi_auth, clock
):
    await _logged_in(built, data_dir, upstream, clock)
    # 啟動時 MISUMI 對 restore 的 auth/check 沒有回應。這個路由在登入之後登記，所以只影響 restore。
    upstream.route("GET", CHECK_PATH, Reply(stall=True))
    restarted = _stack(
        built, data_dir, upstream.url(""), clock, restore_timeout_seconds=RESTORE_TIMEOUT
    )
    call = None
    try:
        started = time.monotonic()
        restarted.auth.start_restore()
        call = asyncio.create_task(_bounded(restarted.auth.with_session(_echo_token)))
        # restore 的 auth/check 已送到替身（第一次是登入時的 auth/check），而且沒有回應。
        await settle_until(lambda: upstream.count(CHECK_PATH) == 2)
        token = await call
        waited = time.monotonic() - started
    finally:
        if call is not None and not call.done():
            call.cancel()
        await _bounded(restarted.auth.close())

    assert waited <= RESTORE_TIMEOUT + RESTORE_SLACK, (
        f"the tool waited {waited:.2f}s for an unanswered restore; restore_timeout_seconds is {RESTORE_TIMEOUT}s"
    )
    assert waited >= RESTORE_TIMEOUT - RESTORE_TOLERANCE, (
        f"the tool returned after {waited:.2f}s without waiting for the unanswered restore "
        f"(restore_timeout_seconds is {RESTORE_TIMEOUT}s)"
    )
    assert token == LOGIN_A["sessionId"], "the tool did not continue with the stored session"
    stored = await _bounded(restarted.store.snapshot())
    assert stored is not None and stored.session_id == LOGIN_A["sessionId"], (
        "the stored session was removed while MISUMI did not answer the restore check"
    )
    assert upstream.count(LOGIN_PATH) == 1, "the user had to log in again"


@pytest.mark.case("T-128")
@pytest.mark.asyncio
async def test_close_waits_for_an_in_flight_renewal_and_saves_the_rotated_session(
    built, data_dir, upstream, misumi_auth, clock
):
    stack = await _logged_in(built, data_dir, upstream, clock)
    clock.advance(3600 - 200)
    # MISUMI 接受 refresh 後，回應被暫停：續期已送出、尚未寫回。
    gate = asyncio.Event()
    misumi_auth.refresh_gate = gate
    caller = asyncio.create_task(_bounded(stack.auth.with_session(_echo_token)))
    await settle_until(lambda: upstream.count(REFRESH_PATH) == 1)

    closing = asyncio.create_task(_bounded(stack.auth.close()))
    await yield_to_loop()
    assert not closing.done(), "close returned while the renewal had not been written back"

    gate.set()
    await closing
    stored = await _bounded(stack.store.snapshot())
    assert stored is not None, "the session was removed while closing"
    assert stored.session_id == REFRESH_OK["access_token_key"], (
        "the rotated token was not saved by the time close returned"
    )
    assert stored.refresh_token_hash == REFRESH_OK["refresh_token_hash"], (
        "the rotated refresh hash was not saved by the time close returned"
    )
    assert await caller == REFRESH_OK["access_token_key"]


@pytest.mark.case("T-89")
@pytest.mark.asyncio
async def test_two_processes_near_expiry_share_a_single_renewal(
    built, data_dir, wall_upstream, wall_misumi_auth
):
    hosts = misumi_hosts(wall_upstream.url(""))
    parent = make_auth_stack(built, settings_for(data_dir, host_overrides=hosts), RealClock())
    # 跨行程的案例只能用系統時鐘：子行程的時鐘是系統時鐘，session 的到期時間也要用同一個基準。
    await seed_session(
        parent.store,
        session_id=LOGIN_A["sessionId"],
        refresh_token_hash=LOGIN_A["refreshTokenHash"],
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=100),
        user_code=CHECK_A["userCode"],
    )
    gate = asyncio.Event()
    wall_misumi_auth.refresh_gate = gate

    ready_a, ready_b, go = new_event(), new_event(), new_event()
    workers = [
        Child(session_child, data_dir, hosts, ready_a, go).start(),
        Child(session_child, data_dir, hosts, ready_b, go).start(),
    ]
    await wait_for_event(ready_a)
    await wait_for_event(ready_b)
    go.set()
    await settle_until(lambda: wall_upstream.count(REFRESH_PATH) == 1)
    gate.set()
    results = [await worker.result() for worker in workers]

    assert wall_upstream.count(REFRESH_PATH) == 1, "both processes renewed the same session"
    expected = (REFRESH_OK["access_token_key"], CHECK_A["userCode"])
    assert results == [expected, expected], "a process did not succeed with the renewed session"
    assert await _bounded(parent.auth.with_session(_echo_token)) == REFRESH_OK["access_token_key"]
    assert wall_upstream.count(REFRESH_PATH) == 1


@pytest.mark.case("T-121")
@pytest.mark.asyncio
async def test_cancelled_renewal_still_persists_the_new_session_for_every_reader(
    built, data_dir, wall_upstream, wall_misumi_auth
):
    hosts = misumi_hosts(wall_upstream.url(""))
    parent = make_auth_stack(built, settings_for(data_dir, host_overrides=hosts), RealClock())
    await seed_session(
        parent.store,
        session_id=LOGIN_A["sessionId"],
        refresh_token_hash=LOGIN_A["refreshTokenHash"],
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=100),
        user_code=CHECK_A["userCode"],
    )
    gate = asyncio.Event()
    wall_misumi_auth.refresh_gate = gate

    caller = asyncio.create_task(_bounded(parent.auth.with_session(_echo_token)))
    await settle_until(lambda: wall_upstream.count(REFRESH_PATH) == 1)
    # 續期已送到 MISUMI、尚未寫回時，取消發起續期的呼叫。
    caller.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await caller
    gate.set()

    other = Child(session_child, data_dir, hosts).start()
    expected = (REFRESH_OK["access_token_key"], CHECK_A["userCode"])
    assert await other.result() == expected, (
        "another process did not see the renewed session after the caller was cancelled"
    )
    assert (
        await _bounded(parent.auth.with_session(_echo_token)) == REFRESH_OK["access_token_key"]
    ), "this process did not use the renewed session after the caller was cancelled"
    stored = await parent.store.snapshot()
    assert stored is not None, "the renewed session was not written to the data directory"
    assert stored.session_id == REFRESH_OK["access_token_key"]
    assert stored.refresh_token_hash == REFRESH_OK["refresh_token_hash"]
    assert wall_upstream.count(REFRESH_PATH) == 1
