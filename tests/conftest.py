"""測試共用的 fixture 與 `--case` 選項。

`--case T-xx` 只執行帶有該 `case` 標記的測試。預設測試不連網：MISUMI 與 CAD 服務主機
由 fakes 套件的替身取代，測試以完整網址指向替身。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from fakes.clock import FakeClock
from fakes.upstream import FakeUpstream


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--case",
        action="store",
        default=None,
        metavar="T-xx",
        help="只執行帶有此 case 標記的測試。",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "case(id): 此測試對應的案例編號（格式 T-xx）。")
    config.addinivalue_line("markers", "live: 真的連到 MISUMI 的測試；預設不執行。")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    wanted = config.getoption("--case")
    if not wanted:
        return
    selected: list[pytest.Item] = []
    deselected: list[pytest.Item] = []
    for item in items:
        marker = item.get_closest_marker("case")
        if marker is not None and marker.args and marker.args[0] == wanted:
            selected.append(item)
        else:
            deselected.append(item)
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = selected


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """每個測試獨立的資料目錄（已建立 locks/）。"""
    path = tmp_path / "data"
    (path / "locks").mkdir(parents=True)
    return path


@pytest.fixture
def settings(data_dir: Path) -> Any:
    """指向本測試資料目錄的 Settings（經 load_settings 建立）。"""
    from fakes import settings_for

    return settings_for(data_dir)


@pytest.fixture
def clock() -> FakeClock:
    """受控時鐘；只有測試呼叫 advance() 時時間才會前進。"""
    return FakeClock()


@pytest_asyncio.fixture
async def upstream(clock: FakeClock):
    """替身伺服器，請求的時間戳取自受控時鐘。"""
    server = FakeUpstream(clock=clock)
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


@pytest_asyncio.fixture
async def wall_upstream():
    """替身伺服器，時間戳取自系統單調時鐘；給跨行程的案例使用。"""
    server = FakeUpstream()
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


@pytest_asyncio.fixture
async def make_client(data_dir: Path, clock: FakeClock):
    """工廠：依覆寫值建立 HttpClient，測試結束時全部關閉。"""
    from fakes import make_http_client, settings_for

    clients: list[Any] = []

    def factory(**overrides: object) -> Any:
        client = make_http_client(settings_for(data_dir, **overrides), clock)
        clients.append(client)
        return client

    yield factory
    for client in clients:
        await client.close()


@pytest_asyncio.fixture
async def built():
    """測試中建立的正式元件登記簿；測試結束時依建立的反序關閉。"""
    from fakes import Built

    registry = Built()
    try:
        yield registry
    finally:
        await registry.close()


@pytest_asyncio.fixture
async def misumi_auth(upstream: FakeUpstream):
    """登入端點的有狀態替身，接在受控時鐘的替身伺服器上。"""
    from fakes.misumi_auth import MisumiAuthFake

    return MisumiAuthFake(upstream)


@pytest_asyncio.fixture
async def wall_misumi_auth(wall_upstream: FakeUpstream):
    """登入端點的有狀態替身，接在系統時鐘的替身伺服器上（跨行程案例用）。"""
    from fakes.misumi_auth import MisumiAuthFake

    return MisumiAuthFake(wall_upstream)
