"""時鐘：所有等待與到期判斷的唯一時間來源。"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Protocol


class Clock(Protocol):
    """所有等待與到期判斷的唯一時間來源；測試注入受控時鐘。"""

    def now(self) -> datetime:
        """目前時間（UTC，帶時區）。"""
        ...

    def monotonic(self) -> float: ...

    async def sleep(self, seconds: float) -> None: ...


class SystemClock:
    """正式執行用的系統時鐘。"""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def monotonic(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
