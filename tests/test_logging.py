"""stderr 的 log 在 DEBUG 等級下不含任何機密值；stdout 沒有任何 log。

測試在 capsys 生效之後才設定 log，所以 handler 綁在被擷取的 stderr 上。
測試結束時還原 root logger 的 handler 與等級，並清空遮蔽名單。
"""

from __future__ import annotations

import logging
from datetime import timedelta
from urllib.parse import urlsplit

import pytest
import pytest_asyncio

from fakes import seed_session
from fakes.archives import Entry
from fakes.cad_provider import ACCEPTED_AT, CAD_DOWNLOAD_PATH, AutoClock, sign_in
from fakes.misumi_auth import (
    ACCOUNT_A_ID,
    ACCOUNT_A_PASSWORD,
    CHECK_A,
    LOGIN_A,
    REFRESH_OK,
    REFRESH_PATH,
)
from fakes.rapiddesign import (
    CACHE_HIT,
    CACHE_MISS,
    INQUIRY_DONE,
    INQUIRY_PROCESSING,
    USER_CODE,
    build_rapiddesign,
    publish_zip,
    rd_json,
    serve_download_history,
    serve_sfj6_catalog,
)
from fakes.upstream import FakeUpstream
from misumi_mcp.api.errors import UpstreamError
from misumi_mcp.auth import LoggedIn
from misumi_mcp.auth.terms import TermId
from misumi_mcp.cad.models import CadFormat, CadStepFailed, Downloaded

SW = CadFormat.SOLIDWORKS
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


@pytest.fixture
def restore_logging():
    """測試前清空遮蔽名單；測試後還原 root logger 的 handler 與等級。"""
    from misumi_mcp.config import reset_redaction

    root = logging.getLogger()
    handlers = list(root.handlers)
    level = root.level
    reset_redaction()
    try:
        yield
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
        reset_redaction()


@pytest.mark.case("T-97")
@pytest.mark.asyncio
async def test_debug_stderr_omits_secrets_across_login_renewal_and_polled_download(
    capsys, restore_logging, built, data_dir, upstream, site, zip_host, clock, misumi_auth, tmp_path
):
    from misumi_mcp.config import configure_logging

    r = build_rapiddesign(built, data_dir, upstream, site, zip_host, clock, log_level="DEBUG")
    serve_sfj6_catalog(upstream)
    serve_download_history(upstream)
    url = publish_zip(
        zip_host, tmp_path, "SW", "SFJ6-100_SOLIDWORKS.zip", [Entry(f"{SFJ6_PART}.SLDPRT")]
    )
    r.routes.answer_download(rd_json(CACHE_MISS))
    r.routes.answer_inquiries(rd_json(INQUIRY_PROCESSING), rd_json(INQUIRY_DONE, url))

    configure_logging(r.rig.settings)
    outcome = await r.rig.stack.auth.login(ACCOUNT_A_ID, ACCOUNT_A_PASSWORD)
    assert isinstance(outcome, LoggedIn)
    await r.rig.stack.terms.accept(CHECK_A["userCode"], {TermId.MISUMI_CAD}, ACCEPTED_AT)
    # 到期時間在一分鐘後，所以下載時會先續期，之後才送出需要登入的請求。
    await seed_session(
        r.rig.stack.store,
        session_id=LOGIN_A["sessionId"],
        refresh_token_hash=LOGIN_A["refreshTokenHash"],
        expires_at=clock.now() + timedelta(seconds=60),
        user_code=USER_CODE,
    )

    result = await r.rig.cad.download(SFJ6_PART, SW, None)

    assert isinstance(result, Downloaded)
    assert upstream.count(REFRESH_PATH) >= 1
    renewed_session = upstream.requests(CAD_DOWNLOAD_PATH)[-1].query["sessionId"]
    assert renewed_session != LOGIN_A["sessionId"]

    captured = capsys.readouterr()
    secrets = {
        ACCOUNT_A_PASSWORD,
        LOGIN_A["sessionId"],
        LOGIN_A["refreshTokenHash"],
        REFRESH_OK["refresh_token_hash"],
        REFRESH_OK["access_token_key"],
        renewed_session,
        USER_CODE,
        rd_json(CACHE_MISS)["receptionCode"],
        url,
        urlsplit(url).path,
    }
    assert captured.out == ""
    assert "cadDownload" in captured.err, "the DEBUG request lines were not captured"
    leaked = sorted(secret for secret in secrets if secret in captured.err)
    assert leaked == []


@pytest.mark.case("T-97")
@pytest.mark.asyncio
async def test_default_level_stderr_omits_the_zip_location_when_the_zip_download_fails(
    capsys, restore_logging, built, data_dir, upstream, site, zip_host, clock, tmp_path
):
    from misumi_mcp.config import configure_logging

    r = build_rapiddesign(built, data_dir, upstream, site, zip_host, clock)
    serve_sfj6_catalog(upstream)
    serve_download_history(upstream)
    url = publish_zip(
        zip_host,
        tmp_path,
        "SW",
        "SFJ6-100_SOLIDWORKS.zip",
        [Entry(f"{SFJ6_PART}.SLDPRT")],
        status=500,
    )
    r.routes.answer_download(rd_json(CACHE_HIT, url))
    await sign_in(r.rig)

    configure_logging(r.rig.settings)
    with pytest.raises(CadStepFailed) as caught:
        await r.rig.cad.download(SFJ6_PART, SW, None)

    assert isinstance(caught.value.cause, UpstreamError)
    assert zip_host.count() == 1
    captured = capsys.readouterr()
    secrets = {
        url,
        urlsplit(url).path,
        USER_CODE,
        LOGIN_A["sessionId"],
        LOGIN_A["refreshTokenHash"],
    }
    assert captured.out == ""
    leaked = sorted(secret for secret in secrets if secret in captured.err)
    assert leaked == []
