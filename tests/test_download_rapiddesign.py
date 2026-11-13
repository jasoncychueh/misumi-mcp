"""RapidDesign 型號經 download_cad 的下載行為：使用者代碼、STEP 的目錄、下載紀錄。

流程由正式的 CadService 與 DownloadArea 執行；型錄、CAD 資訊、查價與下載紀錄的回應由替身伺服器提供。
fixture 與 zip 都是虛構的，見 fakes.rapiddesign。
"""

from __future__ import annotations

import json

import pytest
import pytest_asyncio

from fakes.archives import Entry, same_path
from fakes.cad_provider import ACCEPTED_AT, CAD_DOWNLOAD_PATH, AutoClock, sign_in
from fakes.misumi_auth import ACCOUNT_A_ID, ACCOUNT_A_PASSWORD, CHECK_A
from fakes.rapiddesign import (
    CACHE_HIT,
    CACHE_MISS,
    CAD_LOG_PATH,
    INQUIRY_DONE,
    build_rapiddesign,
    publish_zip,
    rd_json,
    serve_download_history,
    serve_sfj6_catalog,
)
from fakes.upstream import FakeUpstream
from misumi_mcp.auth import LoggedIn, NotLoggedIn
from misumi_mcp.auth.terms import TermId
from misumi_mcp.cad.models import CadFormat, Downloaded, part_dir_name

SW = CadFormat.SOLIDWORKS
STEP = CadFormat.STEP_AP214
SFJ6_PART = "SFJ6-100"


@pytest.fixture
def clock() -> AutoClock:
    return AutoClock()


@pytest_asyncio.fixture
async def site(clock):
    server = FakeUpstream(clock=clock)
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


@pytest_asyncio.fixture
async def zip_host(clock):
    server = FakeUpstream(clock=clock)
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


# ---- 使用者代碼 -------------------------------------------------------------


@pytest.mark.case("T-12")
@pytest.mark.asyncio
async def test_rapiddesign_user_id_is_the_user_code_returned_by_the_session_check(
    built, data_dir, upstream, site, zip_host, clock, misumi_auth, tmp_path
):
    r = build_rapiddesign(built, data_dir, upstream, site, zip_host, clock)
    serve_sfj6_catalog(upstream)
    serve_download_history(upstream)
    url = publish_zip(
        zip_host, tmp_path, "SW", "SFJ6-100_SOLIDWORKS.zip", [Entry(f"{SFJ6_PART}.SLDPRT")]
    )
    r.routes.answer_download(rd_json(CACHE_HIT, url))
    outcome = await r.rig.stack.auth.login(ACCOUNT_A_ID, ACCOUNT_A_PASSWORD)
    assert isinstance(outcome, LoggedIn)
    await r.rig.stack.terms.accept(CHECK_A["userCode"], {TermId.MISUMI_CAD}, ACCEPTED_AT)

    result = await r.rig.cad.download(SFJ6_PART, SW, None)

    assert isinstance(result, Downloaded)
    (record,) = r.routes.download_requests()
    assert json.loads(record.body)["userId"] == CHECK_A["userCode"]


@pytest.mark.case("T-12")
@pytest.mark.asyncio
async def test_without_a_valid_session_no_cad_request_is_sent(
    built, data_dir, upstream, site, zip_host, clock, tmp_path
):
    r = build_rapiddesign(built, data_dir, upstream, site, zip_host, clock)
    serve_sfj6_catalog(upstream)
    serve_download_history(upstream)
    url = publish_zip(
        zip_host, tmp_path, "SW", "SFJ6-100_SOLIDWORKS.zip", [Entry(f"{SFJ6_PART}.SLDPRT")]
    )
    r.routes.answer_download(rd_json(CACHE_HIT, url))

    with pytest.raises(NotLoggedIn):
        await r.rig.cad.download(SFJ6_PART, SW, None)

    assert r.routes.download_requests() == []
    assert site.count() == 0
    assert zip_host.count() == 0
    assert upstream.count(CAD_DOWNLOAD_PATH) == 0


# ---- STEP 的主檔與格式目錄 ---------------------------------------------------


@pytest.mark.case("T-39")
@pytest.mark.asyncio
async def test_step_ap214_download_places_the_stp_main_file_in_the_step_format_directory(
    built, data_dir, upstream, site, zip_host, clock, tmp_path
):
    r = build_rapiddesign(built, data_dir, upstream, site, zip_host, clock)
    serve_sfj6_catalog(upstream)
    serve_download_history(upstream)
    url = publish_zip(zip_host, tmp_path, "STEP", "SFJ6-100_STEP.zip", [Entry(f"{SFJ6_PART}.stp")])
    r.routes.answer_download(rd_json(CACHE_MISS))
    r.routes.answer_inquiries(rd_json(INQUIRY_DONE, url))
    await sign_in(r.rig)

    result = await r.rig.cad.download(SFJ6_PART, STEP, None)

    assert isinstance(result, Downloaded)
    expected_dir = (
        r.rig.settings.downloads_dir / part_dir_name(SFJ6_PART) / CadFormat.STEP_AP214.value
    )
    assert result.main_file.name == f"{SFJ6_PART}.stp"
    assert same_path(result.main_file.parent, expected_dir)
    assert result.main_file.is_file()


# ---- 下載紀錄 ----------------------------------------------------------------


@pytest.mark.case("T-44")
@pytest.mark.asyncio
async def test_a_successful_rapiddesign_download_sends_one_download_history_record(
    built, data_dir, upstream, site, zip_host, clock, tmp_path
):
    r = build_rapiddesign(built, data_dir, upstream, site, zip_host, clock)
    serve_sfj6_catalog(upstream)
    serve_download_history(upstream)
    url = publish_zip(
        zip_host, tmp_path, "SW", "SFJ6-100_SOLIDWORKS.zip", [Entry(f"{SFJ6_PART}.SLDPRT")]
    )
    r.routes.answer_download(rd_json(CACHE_HIT, url))
    await sign_in(r.rig)

    result = await r.rig.cad.download(SFJ6_PART, SW, None)

    assert isinstance(result, Downloaded)
    (record,) = upstream.requests(CAD_LOG_PATH, "POST")
    assert json.loads(record.body)["partNumber"] == SFJ6_PART


@pytest.mark.case("T-44")
@pytest.mark.asyncio
async def test_a_failed_download_history_request_does_not_change_the_download_result(
    built, data_dir, upstream, site, zip_host, clock, tmp_path
):
    r = build_rapiddesign(built, data_dir, upstream, site, zip_host, clock)
    serve_sfj6_catalog(upstream)
    serve_download_history(upstream, cad_log_status=500)
    url = publish_zip(
        zip_host, tmp_path, "SW", "SFJ6-100_SOLIDWORKS.zip", [Entry(f"{SFJ6_PART}.SLDPRT")]
    )
    r.routes.answer_download(rd_json(CACHE_HIT, url))
    await sign_in(r.rig)

    result = await r.rig.cad.download(SFJ6_PART, SW, None)

    assert isinstance(result, Downloaded)
    assert result.main_file.is_file()
    assert len(upstream.requests(CAD_LOG_PATH, "POST")) == 1
