"""節流：最小間隔、一小時上限、跨行程合計與封鎖的共享。"""

from __future__ import annotations

import asyncio

import pytest

from fakes import attempt, http_get, make_http_client, make_throttle, settings_for
from fakes.clock import RealClock
from fakes.processes import Child, child_requests, new_event, wait_for_event
from fakes.upstream import HTML_HEADERS, Reply, read_fixture
from misumi_mcp.api.errors import RateLimited


@pytest.mark.case("T-57")
@pytest.mark.asyncio
async def test_acquire_waits_on_the_injected_clock_until_the_reserved_slot(data_dir, clock):
    throttle = make_throttle(data_dir, clock, min_interval=10, hourly_cap=100)
    await asyncio.wait_for(throttle.acquire(), 10)
    first_slot = clock.monotonic()

    second = asyncio.create_task(throttle.acquire())
    await clock.until_waiting()
    assert not second.done(), "second acquire returned before the minimum interval had passed"

    clock.advance(10)
    await asyncio.wait_for(second, 10)
    assert clock.monotonic() >= first_slot + 10


@pytest.mark.case("T-57")
@pytest.mark.asyncio
async def test_concurrent_acquires_get_slots_at_least_the_minimum_interval_apart(data_dir, clock):
    throttle = make_throttle(data_dir, clock, min_interval=10, hourly_cap=100)

    async def acquire_and_report() -> float:
        await throttle.acquire()
        return clock.monotonic()

    tasks = [asyncio.create_task(acquire_and_report()) for _ in range(3)]
    await clock.until_waiting(2)  # 第一個呼叫拿到現在的時段；其餘兩個各自保留了之後的時段

    # 每次推進時間之前，先等上一個返回的呼叫完成，讓它記錄的是自己保留的時段，
    # 而不是之後才被排程執行時的時鐘讀數。
    first_done, pending = await asyncio.wait(tasks, timeout=10, return_when=asyncio.FIRST_COMPLETED)
    assert len(first_done) == 1, "no acquire returned at the current slot"

    clock.advance(10)
    second_done, pending = await asyncio.wait(
        pending, timeout=10, return_when=asyncio.FIRST_COMPLETED
    )
    assert len(second_done) == 1, "the second reserved slot did not open when its time came"

    clock.advance(10)
    _, pending = await asyncio.wait(pending, timeout=10)
    assert not pending, "the third reserved slot did not open"

    slots = sorted(task.result() for task in tasks)
    assert slots[1] - slots[0] >= 10
    assert slots[2] - slots[1] >= 10


@pytest.mark.case("T-57")
@pytest.mark.asyncio
async def test_hourly_cap_raises_rate_limited_without_waiting(data_dir, clock):
    throttle = make_throttle(data_dir, clock, min_interval=0, hourly_cap=3)
    for _ in range(3):
        await asyncio.wait_for(throttle.acquire(), 10)

    # 超過上限時必須立即拒絕；若改為等待，這裡會逾時而不是 RateLimited。
    with pytest.raises(RateLimited) as info:
        await asyncio.wait_for(throttle.acquire(), 10)

    assert info.value.retry_at is not None


@pytest.mark.case("T-57")
@pytest.mark.asyncio
async def test_capacity_returns_once_the_oldest_requests_leave_the_rolling_hour(data_dir, clock):
    throttle = make_throttle(data_dir, clock, min_interval=0, hourly_cap=2)
    for _ in range(2):
        await asyncio.wait_for(throttle.acquire(), 10)

    clock.advance(3500)  # 仍在一小時之內
    with pytest.raises(RateLimited):
        await asyncio.wait_for(throttle.acquire(), 10)

    clock.advance(101)  # 超過一小時，最早的兩筆滑出視窗
    await asyncio.wait_for(throttle.acquire(), 10)


@pytest.mark.case("T-51")
@pytest.mark.asyncio
async def test_consecutive_requests_are_spaced_by_the_minimum_interval(
    make_client, upstream, clock
):
    http = make_client(min_request_interval_seconds=10)
    upstream.route("GET", "/ping", Reply(body=b"pong"))

    await asyncio.wait_for(http.request(http_get(upstream.url("/ping"))), 10)

    second = asyncio.create_task(http.request(http_get(upstream.url("/ping"))))
    await clock.until_waiting()
    assert not second.done(), "second request was sent before the minimum interval had passed"
    clock.advance(10)
    await asyncio.wait_for(second, 10)

    arrivals = [record.at for record in upstream.requests("/ping")]
    assert len(arrivals) == 2
    assert arrivals[1] - arrivals[0] >= 10


@pytest.mark.case("T-52")
@pytest.mark.asyncio
async def test_request_over_the_hourly_cap_fails_with_a_retry_time_and_sends_nothing(
    make_client, upstream
):
    http = make_client(hourly_request_cap=2)
    upstream.route("GET", "/ping", Reply(body=b"pong"))
    for _ in range(2):
        await asyncio.wait_for(http.request(http_get(upstream.url("/ping"))), 10)

    with pytest.raises(RateLimited) as info:
        await asyncio.wait_for(http.request(http_get(upstream.url("/ping"))), 10)

    assert info.value.retry_at is not None
    assert upstream.count("/ping") == 2, "the request over the cap reached the upstream"


@pytest.mark.case("T-94")
@pytest.mark.asyncio
async def test_spacing_and_hourly_cap_hold_across_two_processes(data_dir, wall_upstream):
    overrides = {"min_request_interval_seconds": 0.5, "hourly_request_cap": 4}
    settings = settings_for(data_dir, **overrides)
    wall_upstream.route("GET", "/ping", Reply(body=b"pong"))
    url = wall_upstream.url("/ping")

    # 兩個行程同時開始送出，確保節流真的要在它們之間協調。
    ready, go = new_event(), new_event()
    helper = Child(child_requests, data_dir, overrides, [url, url], ready, go).start()
    await wait_for_event(ready)

    parent = make_http_client(settings, RealClock())
    go.set()
    try:
        parent_outcomes = [await asyncio.wait_for(attempt(parent, url), 60) for _ in range(2)]
    finally:
        await parent.close()
    helper_outcomes = await helper.result()

    assert helper_outcomes == [("ok", None, 200), ("ok", None, 200)]
    assert parent_outcomes == [("ok", None, 200), ("ok", None, 200)]

    # 兩個行程合計的四個請求必須彼此相隔約 0.5 秒。
    # 容忍值取最小間隔的一半：獨立節流的兩個行程會讓間隔趨近於零，足以與正確行為區分；
    # 容忍值只吸收本機 socket 與排程的抖動。
    arrivals = sorted(record.at for record in wall_upstream.requests("/ping"))
    gaps = [later - earlier for earlier, later in zip(arrivals, arrivals[1:])]
    assert len(gaps) == 3
    assert min(gaps) >= 0.25, f"requests from two processes arrived {min(gaps):.3f}s apart"

    # 第五個請求來自第三個行程，也必須被合計的一小時上限擋下，且不送到替身伺服器。
    rejected = await Child(child_requests, data_dir, overrides, [url]).start().result()
    assert rejected == [("RateLimited", None, None)]
    assert wall_upstream.count("/ping") == 4


@pytest.mark.case("T-94")
@pytest.mark.asyncio
async def test_block_seen_by_one_process_refuses_calls_from_another(data_dir, wall_upstream):
    overrides = {"min_request_interval_seconds": 0, "hourly_request_cap": 100}
    settings = settings_for(data_dir, **overrides)
    wall_upstream.route(
        "GET",
        "/guarded",
        Reply(status=403, body=read_fixture("blocked_akamai.html"), headers=HTML_HEADERS),
    )
    wall_upstream.route("GET", "/ping", Reply(body=b"pong"))

    first = (
        await Child(child_requests, data_dir, overrides, [wall_upstream.url("/guarded")])
        .start()
        .result()
    )
    assert first == [("Blocked", "akamai", None)]

    # 父行程沒有看過這次封鎖；它必須從共用的狀態檔讀到冷卻，直接拒絕，不送出請求。
    parent = make_http_client(settings, RealClock())
    try:
        outcome = await asyncio.wait_for(attempt(parent, wall_upstream.url("/ping")), 60)
    finally:
        await parent.close()

    assert outcome == ("Blocked", "akamai", None)
    assert wall_upstream.count("/ping") == 0, "a request reached the host during its cooldown"
