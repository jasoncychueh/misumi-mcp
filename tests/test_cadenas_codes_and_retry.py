"""CADENAS 的格式代碼與判定（T-178），以及 download.xml 與 zip 經共用的 404 重試（T-179）。

provider 與下載流程使用正式的 RuleEvaluator，規則 JS 在子行程中求值。時間經 AutoClock：sleep 立即推進，
重試的等待記錄在時鐘的 sleeps 中。CADENAS 主機是替身伺服器（tests/fakes/cadenas.py），以它收到的請求斷言。
"""

from __future__ import annotations

import logging
from urllib.parse import quote

import pytest
import pytest_asyncio

from fakes.cad_provider import AutoClock
from fakes.cadenas import (
    CONFIRM_PAGE,
    GENERATE_PATH,
    STEP_ENTRIES,
    SW_ENTRIES,
    XML_PATH,
    XML_STEP,
    XML_SW,
    ZIP_PATH,
    CadenasFake,
    build_cadenas,
    cadenas_info,
    make_job,
)
from fakes.upstream import FakeUpstream, Reply, read_fixture
from misumi_mcp.api.errors import Blocked, DeadlineExceeded, UpstreamError
from misumi_mcp.api.models import FormatOption
from misumi_mcp.auth.terms import TermId
from misumi_mcp.cad.models import (
    CadFormat,
    GeneratedCad,
    ManualReason,
    ManualVerdict,
    Supported,
)

SW = CadFormat.SOLIDWORKS
STEP = CadFormat.STEP_AP214
PRJ_TOO_SHORT = ["/metric/mgclf.prj", "metric/mgclf.prj", "mgclf.prj"]
PRJ_TOO_SHORT_IDS = ["two-directories-with-leading-slash", "two-directories", "file-name-only"]


@pytest.fixture
def auto_clock() -> AutoClock:
    """sleep 立即推進的受控時鐘；等待的秒數記錄在 sleeps 中。"""
    return AutoClock()


@pytest_asyncio.fixture
async def cadenas_server(auto_clock):
    server = FakeUpstream(clock=auto_clock)
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


@pytest.fixture
def cadenas(cadenas_server, tmp_path) -> CadenasFake:
    return CadenasFake(cadenas_server, tmp_path / "orders")


@pytest.fixture
def make_rig(built, data_dir, upstream, cadenas, auto_clock):
    def factory(**kwargs):
        return build_cadenas(built, data_dir, upstream, cadenas, auto_clock, **kwargs)

    return factory


def _waits(clock: AutoClock) -> list[float]:
    """實際等待的秒數（排除 0 秒的讓步）。"""
    return [seconds for seconds in clock.sleeps if seconds > 0]


async def _generate(rig, cadenas, fmt, info, *, deadline: float | None = None):
    job = await make_job(rig, fmt, info, deadline=deadline)
    return await rig.provider.generate(job)


# ---- T-178：名稱、條款、格式代碼、判定與引擎無法載入 ------------------------------


def test_the_provider_is_named_cadenas_needs_both_terms_and_records_the_download(make_rig):
    rig = make_rig()

    assert rig.provider.name == "cadenas"
    assert rig.provider.required_terms(cadenas_info()) == frozenset(
        {TermId.MISUMI_CAD, TermId.CADENAS}
    )
    assert rig.provider.logs_download is True
    assert rig.provider.log_section == "PT"


@pytest.mark.case("T-178")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fmt", "order", "entries", "code"),
    [(SW, XML_SW, SW_ENTRIES, "SOLIDWORKS-NATIVE"), (STEP, XML_STEP, STEP_ENTRIES, "STEP-AP214")],
    ids=["solidworks", "step-ap214"],
)
async def test_without_format_information_the_cadenas_code_is_sent_and_logged(
    make_rig, cadenas, fmt, order, entries, code
):
    cadenas.serve_order(order, entries)
    rig = make_rig()

    await _generate(rig, cadenas, fmt, cadenas_info())

    [request] = cadenas.requests(GENERATE_PATH, "GET")
    assert request.query["format"] == code
    assert rig.provider.log_format_code(fmt) == code


@pytest.mark.case("T-178")
@pytest.mark.asyncio
async def test_a_native_solidworks_option_in_the_catalog_sends_solidworks(make_rig, cadenas):
    info = cadenas_info(
        format_versions={"SolidWorks®": (FormatOption("(Native) >=2015", "SOLIDWORKS"),)}
    )
    rig = make_rig()

    await _generate(rig, cadenas, SW, info)

    [request] = cadenas.requests(GENERATE_PATH, "GET")
    assert request.query["format"] == "SOLIDWORKS"


@pytest.mark.case("T-178")
@pytest.mark.asyncio
async def test_a_native_solidworks_code_with_the_solidworks_prefix_is_sent_as_written(
    make_rig, cadenas
):
    info = cadenas_info(
        format_versions={"SolidWorks®": (FormatOption("(Native) >=2015", "SOLIDWORKS-NATIVE2015"),)}
    )
    rig = make_rig()

    await _generate(rig, cadenas, SW, info)

    [request] = cadenas.requests(GENERATE_PATH, "GET")
    assert request.query["format"] == "SOLIDWORKS-NATIVE2015"


@pytest.mark.case("T-178")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "format_versions",
    [
        pytest.param({"STEP": (FormatOption("AP214", "STEP-2.14"),)}, id="no-solidworks-group"),
        pytest.param(
            {"SolidWorks®": (FormatOption("(Macro) >=2001+", "SW_MAC"),)},
            id="group-without-a-native-option",
        ),
        pytest.param(
            {"SolidWorks®": (FormatOption("(Native) >=2015", "DWG3D-2013"),)},
            id="native-option-with-a-non-solidworks-code",
        ),
    ],
)
async def test_without_a_usable_native_option_the_default_solidworks_code_is_sent(
    make_rig, cadenas, format_versions
):
    rig = make_rig()

    await _generate(rig, cadenas, SW, cadenas_info(format_versions=format_versions))

    [request] = cadenas.requests(GENERATE_PATH, "GET")
    assert request.query["format"] == "SOLIDWORKS-NATIVE"


@pytest.mark.case("T-178")
@pytest.mark.asyncio
async def test_step_ap214_always_sends_the_step_code_whatever_the_catalog_lists(make_rig, cadenas):
    cadenas.serve_order(XML_STEP, STEP_ENTRIES)
    info = cadenas_info(
        format_versions={
            "STEP": (FormatOption("AP214", "STEP-2.14"),),
            "SolidWorks®": (FormatOption("(Native) >=2015", "SOLIDWORKS"),),
        }
    )
    rig = make_rig()

    await _generate(rig, cadenas, STEP, info)

    [request] = cadenas.requests(GENERATE_PATH, "GET")
    assert request.query["format"] == "STEP-AP214"


@pytest.mark.case("T-178")
def test_assess_is_supported_for_a_dynamic_3d_entry_with_a_prj(make_rig):
    rig = make_rig()

    verdict = rig.provider.assess(cadenas_info())

    assert isinstance(verdict, Supported)
    assert verdict.provider == "cadenas"


@pytest.mark.case("T-178")
def test_assess_is_no_rule_file_for_an_entry_without_a_prj(make_rig):
    rig = make_rig()

    verdict = rig.provider.assess(cadenas_info(prj=None))

    assert isinstance(verdict, ManualVerdict)
    assert verdict.reason is ManualReason.NO_RULE_FILE


@pytest.mark.case("T-178")
@pytest.mark.asyncio
async def test_without_a_js_engine_the_verdict_is_manual_and_cadenas_gets_no_request(
    make_rig, cadenas
):
    rig = make_rig(engine_module="misumi_mcp_no_such_js_engine_module")

    verdict = await _generate(rig, cadenas, SW, cadenas_info())

    assert isinstance(verdict, ManualVerdict)
    assert verdict.reason is ManualReason.JS_ENGINE_UNAVAILABLE
    assert cadenas.requests() == []


@pytest.mark.case("T-178")
@pytest.mark.parametrize("prj", PRJ_TOO_SHORT, ids=PRJ_TOO_SHORT_IDS)
def test_assess_is_no_rule_file_for_a_prj_with_fewer_than_three_segments(make_rig, prj):
    rig = make_rig()

    verdict = rig.provider.assess(cadenas_info(prj=prj))

    assert isinstance(verdict, ManualVerdict)
    assert verdict.reason is ManualReason.NO_RULE_FILE


@pytest.mark.case("T-178")
@pytest.mark.asyncio
@pytest.mark.parametrize("prj", PRJ_TOO_SHORT, ids=PRJ_TOO_SHORT_IDS)
async def test_generate_is_no_rule_file_for_a_prj_with_fewer_than_three_segments(
    make_rig, cadenas, prj
):
    rig = make_rig()

    verdict = await _generate(rig, cadenas, SW, cadenas_info(prj=prj))

    assert isinstance(verdict, ManualVerdict)
    assert verdict.reason is ManualReason.NO_RULE_FILE
    assert cadenas.requests() == []


# ---- T-179：download.xml 與 zip 的共用 404 重試 -----------------------------------


@pytest.mark.case("T-179")
@pytest.mark.asyncio
async def test_download_xml_404_once_then_200_is_fetched_again_after_one_second(
    make_rig, cadenas, auto_clock
):
    cadenas.not_found_first(XML_PATH, 1)
    rig = make_rig()

    generated = await _generate(rig, cadenas, SW, cadenas_info())

    assert isinstance(generated, GeneratedCad)
    assert cadenas.count(XML_PATH) == 2
    assert _waits(auto_clock) == [1.0]
    assert generated.zip_path.read_bytes() == cadenas.zip_bytes


@pytest.mark.case("T-179")
@pytest.mark.asyncio
async def test_zip_404_twice_then_200_is_downloaded_after_the_retries(
    make_rig, cadenas, auto_clock
):
    cadenas.not_found_first(ZIP_PATH, 2)
    rig = make_rig()

    generated = await _generate(rig, cadenas, SW, cadenas_info())

    assert isinstance(generated, GeneratedCad)
    assert cadenas.count(ZIP_PATH) == 3
    assert _waits(auto_clock) == [1.0, 1.0]
    assert generated.zip_path.read_bytes() == cadenas.zip_bytes


@pytest.mark.case("T-179")
@pytest.mark.asyncio
async def test_three_404s_on_download_xml_raise_the_404_after_exactly_three_requests(
    make_rig, cadenas, auto_clock
):
    cadenas.not_found_first(XML_PATH, 10)
    rig = make_rig()

    with pytest.raises(UpstreamError) as info:
        await _generate(rig, cadenas, SW, cadenas_info())

    assert info.value.status == 404
    assert cadenas.count(XML_PATH) == 3
    assert _waits(auto_clock) == [1.0, 1.0]


@pytest.mark.case("T-179")
@pytest.mark.asyncio
async def test_three_404s_on_the_zip_raise_the_404_after_exactly_three_requests(
    make_rig, cadenas, auto_clock
):
    cadenas.not_found_first(ZIP_PATH, 10)
    rig = make_rig()

    with pytest.raises(UpstreamError) as info:
        await _generate(rig, cadenas, SW, cadenas_info())

    assert info.value.status == 404
    assert cadenas.count(ZIP_PATH) == 3
    assert _waits(auto_clock) == [1.0, 1.0]


@pytest.mark.case("T-179")
@pytest.mark.asyncio
async def test_a_deadline_the_next_wait_would_pass_raises_the_404_at_once_not_deadline_exceeded(
    make_rig, cadenas, auto_clock
):
    cadenas.not_found_first(XML_PATH, 1)
    rig = make_rig()

    with pytest.raises(UpstreamError) as info:
        await _generate(rig, cadenas, SW, cadenas_info(), deadline=auto_clock.monotonic() + 0.5)

    assert not isinstance(info.value, DeadlineExceeded)
    assert info.value.status == 404
    assert cadenas.count(XML_PATH) == 1
    assert _waits(auto_clock) == []


@pytest.mark.case("T-179")
@pytest.mark.asyncio
async def test_a_403_html_from_download_xml_is_blocked_and_sent_only_once(
    make_rig, cadenas, cadenas_server
):
    cadenas_server.route(
        "GET",
        XML_PATH,
        Reply(
            status=403,
            body=read_fixture("blocked_akamai.html"),
            headers={"Content-Type": "text/html; charset=utf-8"},
        ),
    )
    rig = make_rig()

    with pytest.raises(Blocked):
        await _generate(rig, cadenas, SW, cadenas_info())

    assert cadenas.count(XML_PATH) == 1


@pytest.mark.case("T-179")
@pytest.mark.asyncio
async def test_a_500_from_the_zip_is_an_upstream_error_sent_only_once(
    make_rig, cadenas, cadenas_server
):
    cadenas_server.route(
        "GET",
        ZIP_PATH,
        Reply(status=500, body=b"fixture upstream failure", headers={"Content-Type": "text/plain"}),
    )
    rig = make_rig()

    with pytest.raises(UpstreamError) as info:
        await _generate(rig, cadenas, SW, cadenas_info())

    assert info.value.status == 500
    assert cadenas.count(ZIP_PATH) == 1


@pytest.mark.case("T-179")
@pytest.mark.asyncio
async def test_each_retry_logs_one_warning_with_host_and_path_and_never_the_query(
    make_rig, cadenas, cadenas_server, caplog
):
    caplog.set_level(logging.WARNING)
    # 302 指向的 download.xml 網址帶有一個查詢參數；它不得出現在警告中。
    xml_with_query = cadenas_server.url(XML_PATH + "?sig=FAKE-SIG-QUERY")
    cadenas.answer_generate(
        Reply(
            status=302,
            headers={"Location": f"{CONFIRM_PAGE}?xmlfile={quote(xml_with_query, safe='')}"},
        )
    )
    cadenas.not_found_first(XML_PATH, 1)
    rig = make_rig()

    await _generate(rig, cadenas, SW, cadenas_info())

    messages = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING and XML_PATH in record.getMessage()
    ]
    assert len(messages) == 1, f"expected one retry warning, got {messages!r}"
    assert "127.0.0.1" in messages[0], "the warning does not name the host"
    assert "FAKE-SIG-QUERY" not in messages[0], "the query string was logged"
