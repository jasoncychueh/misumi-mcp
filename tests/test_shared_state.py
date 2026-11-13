"""跨行程的共用狀態檔：鎖的互斥、單次鎖定的讀寫，以及檔案被占用時的處理。"""

from __future__ import annotations

import asyncio
import contextlib
import sys
import threading

import pytest

from fakes import make_state
from fakes.processes import (
    STATE_FILE,
    STATE_LOCK,
    Child,
    acquire_once,
    counter_increments,
    hold_lock,
    new_event,
    read_state_repeatedly,
    read_state_under_lock,
    wait_for_event,
)
from misumi_mcp.config import StateBusy

WINDOWS_ONLY = pytest.mark.skipif(
    sys.platform != "win32",
    reason="an open handle makes os.replace fail only on Windows",
)


@pytest.mark.case("T-104")
@pytest.mark.asyncio
async def test_two_processes_read_modify_write_loses_no_update(data_dir):
    # 兩個行程都就緒後才同時開始，確保它們真的在競爭同一把鎖。
    ready_a, ready_b, go = new_event(), new_event(), new_event()
    workers = [
        Child(counter_increments, data_dir, 25, 30.0, ready_a, go).start(),
        Child(counter_increments, data_dir, 25, 30.0, ready_b, go).start(),
    ]
    await wait_for_event(ready_a)
    await wait_for_event(ready_b)
    go.set()

    for worker in workers:
        assert await worker.result() == 25

    final = await make_state(data_dir, STATE_FILE, STATE_LOCK).read()
    assert final == {"n": 50}, "increments from two processes were lost"


@pytest.mark.case("T-104")
@pytest.mark.asyncio
async def test_unserializable_update_leaves_the_original_file_byte_for_byte(data_dir):
    state = make_state(data_dir, STATE_FILE, STATE_LOCK)
    await state.update(lambda _: {"n": 7})
    original = (data_dir / STATE_FILE).read_bytes()

    # 循環參照讓序列化在產生任何內容之前就失敗，所以這裡驗證的是：更新失敗之後原檔不變，
    # 讀回的仍是舊的內容。它不重現「已寫出部分內容之後才失敗」的情況；錯誤型別未固定，
    # 這裡只要求它被拋出。
    circular: dict = {}
    circular["self"] = circular
    payload = {"loop": circular}

    with pytest.raises(Exception):
        await state.update(lambda _: payload)

    assert (data_dir / STATE_FILE).read_bytes() == original
    assert await state.read() == {"n": 7}


@pytest.mark.case("T-104")
@pytest.mark.asyncio
async def test_lock_held_by_another_process_past_the_timeout_raises_state_busy(data_dir):
    ready, release = new_event(), new_event()
    holder = Child(hold_lock, data_dir, 60.0, ready, release).start()
    await wait_for_event(ready)

    impatient = make_state(data_dir, STATE_FILE, STATE_LOCK, timeout=0.3)
    try:
        with pytest.raises(StateBusy):
            await impatient.read()
    finally:
        release.set()

    assert await holder.result() == "released"


@pytest.mark.case("T-105")
@pytest.mark.asyncio
async def test_lock_held_across_awaits_is_released_for_another_process(data_dir):
    state = make_state(data_dir, STATE_FILE, STATE_LOCK, timeout=30.0)

    async def other_work() -> None:
        for _ in range(20):
            await asyncio.sleep(0)
            await asyncio.to_thread(lambda: None)

    async with state.locked() as txn:
        # 在鎖內啟動另一個行程：它必須等到這裡離開鎖才能取得。
        waiter = Child(read_state_under_lock, data_dir, 30.0).start()
        background = asyncio.create_task(other_work())
        await asyncio.to_thread(sum, range(10_000))  # 執行緒工作，同時鎖仍被持有
        await background
        await txn.write({"n": 1})

    assert await waiter.result() == {"n": 1}


@pytest.mark.case("T-105")
@pytest.mark.asyncio
async def test_two_tasks_in_one_process_never_overlap_inside_the_lock(data_dir):
    state = make_state(data_dir, STATE_FILE, STATE_LOCK, timeout=30.0)
    log: list[tuple[str, str]] = []

    async def worker(tag: str) -> None:
        for _ in range(3):
            async with state.locked():
                log.append(("enter", tag))
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                log.append(("exit", tag))

    await asyncio.wait_for(asyncio.gather(worker("a"), worker("b")), 60)

    assert len(log) == 12
    for index in range(0, len(log), 2):
        enter, exit_ = log[index], log[index + 1]
        assert enter[0] == "enter" and exit_ == ("exit", enter[1]), (
            f"two tasks were inside the lock at once: {log}"
        )


@pytest.mark.case("T-105")
@pytest.mark.asyncio
async def test_cancelled_acquisition_does_not_leave_the_lock_stuck(data_dir):
    ready, release = new_event(), new_event()
    holder = Child(hold_lock, data_dir, 60.0, ready, release).start()
    await wait_for_event(ready)

    state = make_state(data_dir, STATE_FILE, STATE_LOCK, timeout=60.0)

    async def enter_and_exit() -> None:
        async with state.locked():
            pass

    # 讓這個呼叫在另一個行程持有鎖時等待取得，然後取消它。
    # 被取消的呼叫不會立刻結束：它要等執行緒上的取得完成、釋放鎖之後才返回，
    # 所以必須先放開持有者，再等待被取消的呼叫結束。
    pending = asyncio.create_task(enter_and_exit())
    for _ in range(10):
        await asyncio.sleep(0)
    pending.cancel()

    release.set()
    assert await holder.result() == "released"
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.wait_for(pending, 30)

    # 被取消的取得之後，鎖必須仍能被另一個行程取得。
    survivor = Child(acquire_once, data_dir, 20.0).start()
    assert await survivor.result() == "acquired"


@pytest.mark.case("T-106")
@pytest.mark.asyncio
async def test_repeated_reads_in_another_process_always_see_complete_content(data_dir):
    state = make_state(data_dir, STATE_FILE, STATE_LOCK)
    await state.update(lambda _: {"a": 0, "b": 0, "pad": "x" * 8192})

    # 讀取的行程就緒後才開始寫入，兩邊的存取在時間上重疊。
    ready, go = new_event(), new_event()
    reader = Child(read_state_repeatedly, data_dir, 30.0, 150, ready, go).start()
    await wait_for_event(ready)
    go.set()
    for value in range(1, 151):
        await state.update(lambda _, value=value: {"a": value, "b": value, "pad": "x" * 8192})

    seen = await reader.result()
    assert len(seen) == 150
    for document in seen:
        assert document is not None, "reader saw no state file"
        assert document["a"] == document["b"], "reader saw a partially written state file"


@WINDOWS_ONLY
@pytest.mark.case("T-106")
@pytest.mark.asyncio
async def test_write_succeeds_when_an_external_program_closes_the_file_within_the_retry_window(
    data_dir,
):
    state = make_state(data_dir, STATE_FILE, STATE_LOCK)
    await state.update(lambda _: {"n": 1})

    # 模擬防毒軟體或其他程式短暫開著狀態檔；0.2 秒後關閉，仍在有限重試的時間內。
    external = (data_dir / STATE_FILE).open("rb")
    closer = threading.Timer(0.2, external.close)
    closer.start()
    try:
        result = await state.update(lambda current: {"n": current["n"] + 1})
    finally:
        closer.cancel()
        external.close()

    assert result == {"n": 2}
    assert await state.read() == {"n": 2}


@WINDOWS_ONLY
@pytest.mark.case("T-106")
@pytest.mark.asyncio
async def test_write_gives_state_busy_when_the_file_stays_open_and_keeps_the_original(data_dir):
    state = make_state(data_dir, STATE_FILE, STATE_LOCK)
    await state.update(lambda _: {"n": 1})
    original = (data_dir / STATE_FILE).read_bytes()
    names_before = sorted(path.name for path in data_dir.iterdir())

    external = (data_dir / STATE_FILE).open("rb")
    try:
        with pytest.raises(StateBusy):
            await state.update(lambda current: {"n": current["n"] + 1})
    finally:
        external.close()

    assert (data_dir / STATE_FILE).read_bytes() == original
    assert sorted(path.name for path in data_dir.iterdir()) == names_before, (
        "a temporary file was left behind after the write gave up"
    )
