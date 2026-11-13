"""CAD 服務 download.xml 與 zip 的共用 404 重試：retry_not_found 的規則（T-189），以及 SMC 經它的行為（T-188）。

T-189 直接以 AutoClock（sleep 立即推進，等待記錄在 sleeps）與腳本化的 fetch 呼叫函式。
T-188 經 webassistants 的完整替身世界，由 Web2CadProvider.generate 觸發；替身的 404 由 not_found_first 提供。
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import pytest

from fakes.cad_provider import AutoClock
from fakes.upstream import read_fixture
from fakes.webassistant import (
    CXSL_SW_ENTRIES,
    XML_PATH,
    ZIP_PATH,
    make_web_job,
    vendor_url_for,
    world_fixture,  # noqa: F401  (pytest fixture registered as "world")
)
from misumi_mcp.api.download_xml import retry_not_found
from misumi_mcp.api.errors import Blocked, BlockKind, DeadlineExceeded, UpstreamError
from misumi_mcp.api.models import CadInfo, CadSiteType
from misumi_mcp.cad.models import CadFormat, GeneratedCad

SW = CadFormat.SOLIDWORKS
URL = "https://webassistants.example.test/partserver/preview/900000002/download.xml"
PENDING_XML = "webassistant_download_pending_synthetic.xml"
SW_XML = "webassistant_download_cxsl6_10_solidworks_synthetic.xml"
WA_HOST = "webassistants.partcommunity.com"
BLOCK_UNTIL = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Scripted:
    """依序回應的 fetch：每次呼叫取下一個項目；項目是例外就 raise，否則回傳它。最後一個項目重複。"""

    def __init__(self, *outcomes: object) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0

    async def __call__(self) -> object:
        self.calls += 1
        item = self._outcomes.pop(0) if len(self._outcomes) > 1 else self._outcomes[0]
        if isinstance(item, BaseException):
            raise item
        return item


def _not_found(host: str = "webassistants.example.test") -> UpstreamError:
    return UpstreamError(host, 404, "fixture not found")


def _waited(clock: AutoClock, start: float) -> float:
    return clock.monotonic() - start


# ---- T-189：retry_not_found 的規則 ---------------------------------------------


@pytest.mark.case("T-189")
@pytest.mark.asyncio
async def test_a_404_is_retried_with_one_second_waits_until_the_fetch_succeeds():
    clock = AutoClock()
    fetch = Scripted(_not_found(), _not_found(), "FIXTURE-BODY")
    start = clock.monotonic()

    result = await retry_not_found(clock, URL, fetch, deadline=None)

    assert result == "FIXTURE-BODY"
    assert fetch.calls == 3
    assert _waited(clock, start) == pytest.approx(2.0)


@pytest.mark.case("T-189")
@pytest.mark.asyncio
@pytest.mark.parametrize("deadline_given", [False, True], ids=["no-deadline", "far-deadline"])
async def test_three_404s_raise_the_last_404_after_exactly_three_attempts(deadline_given):
    clock = AutoClock()
    fetch = Scripted(_not_found(), _not_found(), _not_found())
    deadline = clock.monotonic() + 1000.0 if deadline_given else None

    with pytest.raises(UpstreamError) as info:
        await retry_not_found(clock, URL, fetch, deadline=deadline)

    assert info.value.status == 404
    assert fetch.calls == 3


@pytest.mark.case("T-189")
@pytest.mark.asyncio
async def test_a_wait_that_would_pass_the_deadline_is_not_taken_and_the_404_is_raised_at_once():
    clock = AutoClock()
    fetch = Scripted(_not_found(), "FIXTURE-BODY")
    start = clock.monotonic()

    with pytest.raises(UpstreamError) as info:
        await retry_not_found(clock, URL, fetch, deadline=clock.monotonic() + 0.5)

    assert info.value.status == 404
    assert fetch.calls == 1
    assert _waited(clock, start) == 0.0


@pytest.mark.case("T-189")
@pytest.mark.asyncio
async def test_a_wait_that_ends_exactly_at_the_deadline_is_taken():
    clock = AutoClock()
    fetch = Scripted(_not_found(), _not_found(), "FIXTURE-BODY")
    start = clock.monotonic()

    result = await retry_not_found(clock, URL, fetch, deadline=clock.monotonic() + 2.0)

    assert result == "FIXTURE-BODY"
    assert fetch.calls == 3
    assert _waited(clock, start) == pytest.approx(2.0)


@pytest.mark.case("T-189")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome",
    [
        pytest.param(UpstreamError("webassistants.example.test", 500, "fixture"), id="status-500"),
        pytest.param(
            UpstreamError("webassistants.example.test", None, "fixture connection failure"),
            id="connection-failure",
        ),
        pytest.param(
            Blocked("webassistants.example.test", BlockKind.AKAMAI, BLOCK_UNTIL),
            id="blocked",
        ),
        pytest.param(DeadlineExceeded(), id="deadline-exceeded"),
    ],
)
async def test_any_other_error_is_raised_at_once_and_only_404_is_retried(outcome):
    clock = AutoClock()
    fetch = Scripted(outcome, "FIXTURE-BODY")

    with pytest.raises(type(outcome)):
        await retry_not_found(clock, URL, fetch, deadline=None)

    assert fetch.calls == 1
    assert [seconds for seconds in clock.sleeps if seconds > 0] == []


@pytest.mark.case("T-189")
@pytest.mark.asyncio
async def test_each_retry_logs_one_warning_with_host_and_path_and_never_the_query(caplog):
    caplog.set_level(logging.WARNING)
    clock = AutoClock()
    fetch = Scripted(_not_found(), _not_found(), "FIXTURE-BODY")
    url_with_query = URL + "?sig=FAKE-SIG-QUERY"

    await retry_not_found(clock, url_with_query, fetch, deadline=None)

    messages = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING and "download.xml" in record.getMessage()
    ]
    assert len(messages) == 2, f"expected one warning per retry, got {messages!r}"
    for message in messages:
        assert "webassistants.example.test" in message
        assert "/partserver/preview/900000002/download.xml" in message
        assert "FAKE-SIG-QUERY" not in message


# ---- T-188：SMC 的 download.xml 與 zip 經共用的 404 重試 -------------------------


def _smc_info(part: str) -> CadInfo:
    """SMC 的 CadInfo：製造商網址在 webassistants 主機上，query 的 info 是 part。"""
    url = vendor_url_for(WA_HOST, part=part)
    return CadInfo(
        site_type=CadSiteType(2),
        prj=url,
        firm="smc_jp",
        has_dynamic_3d=True,
        vendor_url=url,
        parameter_map={"prj": url, "firm": "smc_jp"},
        format_versions={},
        fixed_3d_files=(),
    )


@pytest.mark.case("T-188")
@pytest.mark.asyncio
async def test_smc_download_xml_404_once_then_the_zip_is_downloaded_after_one_second(world):
    world.wa.not_found_first(XML_PATH, 1)
    job = await make_web_job(world, SW, _smc_info("CXSL6-10"), "CXSL6-10")

    generated = await world.web_provider.generate(job)

    assert isinstance(generated, GeneratedCad)
    assert world.wa.count(XML_PATH) == 2
    assert [seconds for seconds in world.clock.sleeps if seconds > 0] == [1.0]
    assert generated.zip_path.is_file()


@pytest.mark.case("T-188")
@pytest.mark.asyncio
async def test_smc_zip_404_twice_then_200_is_downloaded_after_the_retries(world):
    world.wa.not_found_first(ZIP_PATH, 2)
    job = await make_web_job(world, SW, _smc_info("CXSL6-10"), "CXSL6-10")

    generated = await world.web_provider.generate(job)

    assert isinstance(generated, GeneratedCad)
    assert world.wa.count(ZIP_PATH) == 3
    assert [seconds for seconds in world.clock.sleeps if seconds > 0] == [1.0, 1.0]


@pytest.mark.case("T-188")
@pytest.mark.asyncio
async def test_smc_three_404s_on_download_xml_raise_the_404_after_exactly_three_requests(world):
    world.wa.not_found_first(XML_PATH, 10)
    job = await make_web_job(world, SW, _smc_info("CXSL6-10"), "CXSL6-10")

    with pytest.raises(UpstreamError) as info:
        await world.web_provider.generate(job)

    assert info.value.status == 404
    assert world.wa.count(XML_PATH) == 3


@pytest.mark.case("T-188")
@pytest.mark.asyncio
async def test_smc_a_deadline_the_next_wait_would_pass_raises_the_404_without_waiting(world):
    world.wa.not_found_first(XML_PATH, 1)
    job = await make_web_job(
        world,
        SW,
        _smc_info("CXSL6-10"),
        "CXSL6-10",
        deadline=world.clock.monotonic() + 0.5,
    )

    with pytest.raises(UpstreamError) as info:
        await world.web_provider.generate(job)

    assert info.value.status == 404
    assert world.wa.count(XML_PATH) == 1
    assert [seconds for seconds in world.clock.sleeps if seconds > 0] == []


@pytest.mark.case("T-188")
@pytest.mark.asyncio
async def test_smc_pending_200_while_the_zip_is_not_listed_is_polling_not_a_404_retry(world):
    pending = read_fixture(PENDING_XML)
    sw_order = read_fixture(SW_XML)
    world.wa.serve_order_sequence([pending, pending, pending, pending, sw_order], CXSL_SW_ENTRIES)
    job = await make_web_job(world, SW, _smc_info("CXSL6-10"), "CXSL6-10")

    generated = await world.web_provider.generate(job)

    assert isinstance(generated, GeneratedCad)
    assert world.wa.count(XML_PATH) == 5
    assert [seconds for seconds in world.clock.sleeps if seconds > 0] == [1.0, 1.0, 1.0, 1.0]


@pytest.mark.case("T-188")
@pytest.mark.asyncio
async def test_smc_a_404_during_polling_is_retried_too(world):
    pending = read_fixture(PENDING_XML)
    sw_order = read_fixture(SW_XML)
    world.wa.serve_order_sequence([pending, sw_order], CXSL_SW_ENTRIES)
    world.wa.not_found_first(XML_PATH, 1)
    job = await make_web_job(world, SW, _smc_info("CXSL6-10"), "CXSL6-10")

    generated = await world.web_provider.generate(job)

    assert isinstance(generated, GeneratedCad)
    assert world.wa.count(XML_PATH) == 3
    assert [seconds for seconds in world.clock.sleeps if seconds > 0] == [1.0, 1.0]
