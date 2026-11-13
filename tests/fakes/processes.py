"""跨行程案例的輔助工具。

子行程以 spawn 方式啟動（Windows 上唯一的方式），所以各平台執行的是同一套程式。
子行程的入口是模組層級的函式；需要的正式程式碼都在函式內才匯入，匯入失敗時
由子行程回報錯誤，不會讓啟動它的測試模組無法收集。
"""

from __future__ import annotations

import asyncio
import inspect
import multiprocessing
import queue as queue_module
from pathlib import Path
from typing import Any

_CTX = multiprocessing.get_context("spawn")
STATE_FILE = "state.json"
STATE_LOCK = "state.lock"


def new_event() -> Any:
    """跨行程的事件（spawn 方式的 multiprocessing.Event）。"""
    return _CTX.Event()


async def wait_for_event(event: Any, timeout: float = 60.0) -> None:
    """在執行緒池中等待跨行程事件，不阻塞事件迴圈（替身伺服器仍要能回應）。"""
    loop = asyncio.get_running_loop()
    reached = await loop.run_in_executor(None, event.wait, timeout)
    assert reached, "child process did not reach its checkpoint in time"


def _child_entry(out_queue: Any, target: Any, args: tuple, kwargs: dict) -> None:
    try:
        value = target(*args, **kwargs)
        if inspect.iscoroutine(value):
            value = asyncio.run(value)
        out_queue.put(("ok", value))
    except BaseException as exc:  # 錯誤原樣回報給父行程
        out_queue.put(("error", f"{type(exc).__name__}: {exc}"))


class Child:
    """在子行程中執行 target(*args, **kwargs)；target 可以是 async 函式。"""

    def __init__(self, target: Any, *args: Any, **kwargs: Any) -> None:
        self._queue = _CTX.Queue()
        self._process = _CTX.Process(
            target=_child_entry,
            args=(self._queue, target, args, kwargs),
            daemon=True,
        )

    def start(self) -> Child:
        self._process.start()
        return self

    async def result(self, timeout: float = 120.0) -> Any:
        loop = asyncio.get_running_loop()
        try:
            kind, value = await loop.run_in_executor(None, self._queue.get, True, timeout)
        except queue_module.Empty:
            raise AssertionError("child process did not report a result in time") from None
        await loop.run_in_executor(None, self._process.join, 10.0)
        if kind == "error":
            raise AssertionError(f"child process failed: {value}")
        return value


# ---- 子行程的入口 -------------------------------------------------------------


async def counter_increments(
    data_dir: Path,
    times: int,
    timeout: float,
    ready: Any = None,
    go: Any = None,
) -> int:
    """每次在鎖內讀出計數、加一、寫回。

    ready／go 成對使用時，子行程先回報已就緒，等父行程放行後才開始，讓多個行程真的同時競爭鎖。
    """
    from fakes import make_state

    state = make_state(Path(data_dir), STATE_FILE, STATE_LOCK, timeout)
    if ready is not None:
        ready.set()
        await wait_for_event(go)
    for _ in range(times):
        async with state.locked() as txn:
            current = (txn.data or {}).get("n", 0)
            await txn.write({"n": current + 1})
    return times


async def hold_lock(data_dir: Path, timeout: float, ready: Any, release: Any) -> str:
    """取得狀態檔的鎖並持有，直到父行程設定 release。"""
    from fakes import make_state

    state = make_state(Path(data_dir), STATE_FILE, STATE_LOCK, timeout)
    async with state.locked():
        ready.set()
        await wait_for_event(release, timeout)
    return "released"


async def acquire_once(data_dir: Path, timeout: float) -> str:
    """嘗試取得一次鎖；逾時回傳 StateBusy 的類別名稱。"""
    from fakes import make_state
    from misumi_mcp.config import StateBusy

    state = make_state(Path(data_dir), STATE_FILE, STATE_LOCK, timeout)
    try:
        async with state.locked():
            return "acquired"
    except StateBusy:
        return "StateBusy"


async def read_state_under_lock(data_dir: Path, timeout: float) -> Any:
    """在鎖內讀出狀態檔的內容。"""
    from fakes import make_state

    state = make_state(Path(data_dir), STATE_FILE, STATE_LOCK, timeout)
    async with state.locked() as txn:
        return txn.data


async def read_state_repeatedly(
    data_dir: Path,
    timeout: float,
    times: int,
    ready: Any = None,
    go: Any = None,
) -> list[Any]:
    """反覆讀取狀態檔，每次都回傳讀到的完整內容。ready／go 的用法同 counter_increments。"""
    from fakes import make_state

    state = make_state(Path(data_dir), STATE_FILE, STATE_LOCK, timeout)
    if ready is not None:
        ready.set()
        await wait_for_event(go)
    seen: list[Any] = []
    for _ in range(times):
        seen.append(await state.read())
    return seen


async def child_requests(
    data_dir: Path,
    overrides: dict[str, Any],
    urls: list[str],
    ready: Any = None,
    go: Any = None,
) -> list[tuple[str, Any, Any]]:
    """用與父行程共用的資料目錄建立一個 HttpClient，依序送出 urls 中的 GET。

    ready／go 成對使用時，子行程先回報已就緒，等父行程放行後才開始送出請求，
    讓兩個行程的請求確實在同一段時間內進行。
    """
    from fakes import attempt, make_http_client, settings_for
    from fakes.clock import RealClock

    settings = settings_for(Path(data_dir), **overrides)
    client = make_http_client(settings, RealClock())
    try:
        if ready is not None:
            ready.set()
            await wait_for_event(go)
        outcomes: list[tuple[str, Any, Any]] = []
        for url in urls:
            outcomes.append(await attempt(client, url))
        return outcomes
    finally:
        await client.close()
