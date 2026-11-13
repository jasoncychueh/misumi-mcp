"""MISUMI 與 CAD 服務主機的替身：一個本機 aiohttp 伺服器，記錄每一個收到的請求。

路由依 method 與 path 比對，可再以 when 篩選記錄下來的請求；後登記的路由優先。
每個抵達伺服器的請求都會被記錄，所以測試可以斷言「送出了幾次」以及「一次都沒有送出」。
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from aiohttp import web
from aiohttp.test_utils import TestServer

from fakes.clock import FakeClock

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures"
HTML_HEADERS = {"Content-Type": "text/html; charset=utf-8"}
_CHUNK_SIZE = 16 * 1024  # chunked 回應每一段的大小


def read_fixture(name: str) -> bytes:
    """讀取 tests/fixtures/ 下的檔案內容。"""
    return (FIXTURE_DIR / name).read_bytes()


@dataclass(frozen=True)
class Reply:
    """替身伺服器對一條路由的回應。

    stall=True 時永遠不回應，由呼叫端自己放棄。
    gate 是一個 asyncio.Event：設定之前，伺服器已記錄請求但不回應，讓測試能安排回應的先後。
    chunked=True 時以分段傳送本文，且不附 Content-Length，用來測試只能靠串流讀完的情況。
    """

    status: int = 200
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)
    stall: bool = False
    gate: asyncio.Event | None = None
    chunked: bool = False


@dataclass(frozen=True)
class RecordedRequest:
    method: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]  # 標頭名稱一律小寫
    body: bytes
    at: float  # 請求抵達時的時鐘讀數（受控時鐘，或沒有時鐘時的 time.monotonic）

    @property
    def host(self) -> str:
        return self.headers.get("host", "")


ReplyFn = Callable[[RecordedRequest], Reply]


@dataclass(frozen=True)
class _Route:
    method: str
    path: str
    reply: Reply | ReplyFn  # 函式形式：依收到的請求即時決定回應（有狀態的替身用）
    when: Callable[[RecordedRequest], bool] | None


class FakeUpstream:
    """扮演外部服務主機的 aiohttp 伺服器。只綁定 127.0.0.1。"""

    def __init__(self, clock: FakeClock | None = None) -> None:
        self._clock = clock
        self._routes: list[_Route] = []
        self._requests: list[RecordedRequest] = []
        self._release: asyncio.Event | None = None
        self._server: TestServer | None = None

    @property
    def port(self) -> int:
        assert self._server is not None, "fake upstream is not started"
        return self._server.port

    def url(self, path: str, *, host: str = "127.0.0.1") -> str:
        """組出指向這個替身的完整網址。host 可以換成 localhost，用來模擬另一個主機。"""
        return f"http://{host}:{self.port}{path}"

    def utc_now(self) -> datetime:
        """回傳這個替身的時鐘當下的 UTC 時間（帶時區）；沒有時鐘時回真實時間。替身產生 Date 與時間戳都用它。"""
        if self._clock is not None:
            return self._clock.now()
        return datetime.now(timezone.utc)

    def route(
        self,
        method: str,
        path: str,
        reply: Reply,
        *,
        when: Callable[[RecordedRequest], bool] | None = None,
    ) -> None:
        self._routes.append(_Route(method, path, reply, when))

    def route_fn(self, method: str, path: str, fn: ReplyFn) -> None:
        """登記一條由函式決定回應的路由；函式每次收到請求時被呼叫，可讀取測試內的狀態。"""
        self._routes.append(_Route(method, path, fn, None))

    def requests(self, path: str | None = None, method: str | None = None) -> list[RecordedRequest]:
        return [
            record
            for record in self._requests
            if (path is None or record.path == path) and (method is None or record.method == method)
        ]

    def count(self, path: str | None = None) -> int:
        return len(self.requests(path))

    async def start(self) -> None:
        self._release = asyncio.Event()
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self._handle)
        self._server = TestServer(app, host="127.0.0.1")
        await self._server.start_server()

    async def stop(self) -> None:
        # 先放開所有停住的回應，讓伺服器關閉時不必等待它們。
        if self._release is not None:
            self._release.set()
        if self._server is not None:
            await self._server.close()

    def _now(self) -> float:
        return self._clock.monotonic() if self._clock is not None else time.monotonic()

    def _match(self, record: RecordedRequest) -> Reply | None:
        for route in reversed(self._routes):
            if route.method != record.method or route.path != record.path:
                continue
            if route.when is None or route.when(record):
                if callable(route.reply):
                    return route.reply(record)
                return route.reply
        return None

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        body = await request.read()
        record = RecordedRequest(
            method=request.method,
            path=request.path,
            query=dict(request.query),
            headers={name.lower(): value for name, value in request.headers.items()},
            body=body,
            at=self._now(),
        )
        self._requests.append(record)
        reply = self._match(record)
        if reply is None:
            return web.Response(status=404, text="no fake route registered for this request")
        if reply.stall:
            assert self._release is not None
            await self._release.wait()
            return web.Response(status=503)
        if reply.gate is not None:
            await self._pass_gate(reply.gate)
        if reply.chunked:
            return await self._stream_chunked(request, reply)
        return web.Response(status=reply.status, body=reply.body, headers=reply.headers)

    async def _stream_chunked(self, request: web.Request, reply: Reply) -> web.StreamResponse:
        """分段傳送本文且不附 Content-Length；用戶端超過上限而中斷時，寫入失敗是預期的。"""
        response = web.StreamResponse(status=reply.status, headers=reply.headers)
        response.enable_chunked_encoding()
        await response.prepare(request)
        try:
            for start in range(0, len(reply.body), _CHUNK_SIZE):
                await response.write(reply.body[start : start + _CHUNK_SIZE])
            await response.write_eof()
        except ConnectionError:
            pass
        return response

    async def _pass_gate(self, gate: asyncio.Event) -> None:
        """等待 gate 被設定；伺服器停止時也放行，避免關閉時卡住。"""
        assert self._release is not None
        waiters = {asyncio.ensure_future(gate.wait()), asyncio.ensure_future(self._release.wait())}
        _, pending = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
