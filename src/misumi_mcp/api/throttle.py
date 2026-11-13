"""用戶端節流：兩次請求之間的最小間隔，加上滾動一小時的請求上限。

狀態存在 `throttle_state.json`，由所有共用同一個資料目錄的行程一起計算。
"""

from __future__ import annotations

from datetime import datetime, timezone

from misumi_mcp.api.errors import RateLimited
from misumi_mcp.config import Clock, SharedState

_WINDOW_SECONDS = 3600.0


class Throttle:
    """所有主機共用的節流。"""

    def __init__(self, state: SharedState, min_interval: float, hourly_cap: int, clock: Clock):
        self._state = state
        self._min_interval = min_interval
        self._hourly_cap = hourly_cap
        self._clock = clock

    async def acquire(self) -> None:
        """在鎖內保留下一個時段後等到該時段。

        滾動一小時已達上限時 raise RateLimited(retry_at)，不等待。
        """
        slot = await self.reserve()
        await self.wait_until(slot)

    async def reserve(self) -> float:
        """保留下一個時段並回傳它的時間（epoch 秒），不等待。

        以一次 `SharedState.update` 讀取最後保留的時段，算出自己的時段
        `max(now, last + min_interval)` 並寫回，所以並行的呼叫（同一行程或不同行程）都拿到
        彼此相隔至少 `min_interval` 的時段。
        """
        reserved: list[float] = []

        def reserve_slot(data: dict | None) -> dict:
            state = dict(data or {})
            now = self._clock.now().timestamp()
            recent = [t for t in state.get("recent", []) if t > now - _WINDOW_SECONDS]
            if len(recent) >= self._hourly_cap:
                retry_at = datetime.fromtimestamp(min(recent) + _WINDOW_SECONDS, timezone.utc)
                raise RateLimited(retry_at)
            slot = max(now, float(state.get("last_slot", 0.0)) + self._min_interval)
            recent.append(slot)
            state["last_slot"] = slot
            state["recent"] = recent
            reserved.append(slot)
            return state

        await self._state.update(reserve_slot)
        return reserved[-1]

    async def wait_until(self, slot: float) -> None:
        """經 Clock 等到 `slot`；時段已過時不等待。"""
        delay = slot - self._clock.now().timestamp()
        if delay > 0:
            await self._clock.sleep(delay)
