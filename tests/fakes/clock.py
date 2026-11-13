"""時鐘替身。

FakeClock 的時間只在測試呼叫 advance() 時前進；sleep() 要等時間被推進到目標後才返回。
RealClock 只用在必須跨行程的案例，那裡無法共用同一個受控時鐘。
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone

_START_UTC = datetime(2026, 1, 1, tzinfo=timezone.utc)


class FakeClock:
    """由測試手動推進的時鐘，介面與正式的 Clock 相同。"""

    def __init__(self) -> None:
        self._monotonic = 1000.0
        self._now = _START_UTC
        self._waiters: list[tuple[float, asyncio.Future[None]]] = []

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return self._monotonic

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            return
        target = self._monotonic + seconds
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiters.append((target, future))
        await future

    def advance(self, seconds: float) -> None:
        """推進時間，並喚醒所有目標時間已到的 sleep()。"""
        self._monotonic += seconds
        self._now += timedelta(seconds=seconds)
        remaining: list[tuple[float, asyncio.Future[None]]] = []
        for target, future in self._waiters:
            if future.done():
                continue
            if self._monotonic >= target:
                future.set_result(None)
            else:
                remaining.append((target, future))
        self._waiters = remaining

    def waiting(self) -> int:
        """目前有幾個 sleep() 還在等待。"""
        return sum(1 for _, future in self._waiters if not future.done())

    async def until_waiting(self, count: int = 1, *, timeout: float = 5.0) -> None:
        """讓出事件迴圈，直到至少 count 個工作在等待這個時鐘。

        上限以牆鐘時間計算，不以迴圈次數計算：負載高時，真實的 I/O 需要更多輪次才會完成。
        等不到時 raise，讓測試以清楚的訊息失敗，而不是卡住。
        """
        deadline = time.monotonic() + timeout
        while self.waiting() < count:
            if time.monotonic() >= deadline:
                raise AssertionError(
                    f"expected {count} task(s) to wait on the injected clock; "
                    f"{self.waiting()} did within {timeout}s"
                )
            await asyncio.sleep(0.001)


async def settle_until(predicate, *, timeout: float = 5.0) -> None:
    """讓出事件迴圈，直到 predicate() 為真；上限以牆鐘時間計算。

    用來等待真實 I/O（例如替身伺服器收到請求）產生的狀態，不是用來等待時鐘。
    """
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError(f"condition was not reached within {timeout}s")
        await asyncio.sleep(0.001)


class RealClock:
    """系統時鐘，只用在跨行程的案例。"""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def monotonic(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))
