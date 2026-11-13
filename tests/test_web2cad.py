"""Web2CadProvider（SMC）：製造商網址的判定、型號比對、download.xml 的重抓與證據。

替身：webassistants 角色的假服務（tests/fakes/webassistant.py），時鐘是受控時鐘（AutoClock：sleep 立即推進）。
所有斷言以替身收到的請求與 provider 的回傳值為準。
"""

from __future__ import annotations

import pytest

from fakes.archives import Entry, write_zip
from fakes.upstream import read_fixture
from fakes.webassistant import (
    CDM2_STEP_ENTRIES,
    CXSL_SW_ENTRIES,
    GENERATE_PATH,
    RESOLVE_PATH,
    XML_PATH,
    ZIP_NAME,
    ZIP_PATH,
    make_web_job,
    override_cad_download,
    serve_smc_catalog,
    sign_in,
    smc_cad_body,
    vendor_url_for,
    world_fixture,  # noqa: F401  (pytest fixture registered as "world")
)
from misumi_mcp.api.errors import DeadlineExceeded, UpstreamError
from misumi_mcp.api.models import CadInfo, CadSiteType
from misumi_mcp.auth.terms import TermId
from misumi_mcp.cad.models import (
    CadFormat,
    Downloaded,
    GeneratedCad,
    ManualReason,
    ManualVerdict,
    PartMismatch,
    Supported,
    part_dir_name,
)

WA_HOST = "webassistants.partcommunity.com"
SW_XML = "webassistant_download_cxsl6_10_solidworks_synthetic.xml"
NO_NB_XML = "webassistant_download_cxsl6_10_no_nb_synthetic.xml"
PENDING_XML = "webassistant_download_pending_synthetic.xml"
MESSAGE_XML = "webassistant_download_message_synthetic.xml"
STEP_XML = "webassistant_download_cdm2b32_100tz_step_synthetic.xml"


def cad_info(vendor_url: str | None, firm: str | None, *, has_3d: bool = True) -> CadInfo:
    """製造商網址與 firm 的 CadInfo（與 cad/download 的動態清單欄位相同）。"""
    parameter_map: dict[str, str] = {}
    if vendor_url:
        parameter_map["prj"] = vendor_url
    if firm:
        parameter_map["firm"] = firm
    return CadInfo(
        site_type=CadSiteType(2),
        prj=vendor_url,
        firm=firm,
        has_dynamic_3d=has_3d,
        vendor_url=vendor_url,
        parameter_map=parameter_map,
        format_versions={},
        fixed_3d_files=(),
    )


def smc_info(part: str) -> CadInfo:
    """SMC 的 CadInfo：製造商網址在 webassistants 主機上，query 的 info 是 part。"""
    return cad_info(vendor_url_for(WA_HOST, part=part), "smc_jp")


def _evidence(items) -> list[tuple[str, str]]:
    return [(item.source, item.part_number) for item in items]


# ---- T-79 ------------------------------------------------------------------


@pytest.mark.case("T-79")
@pytest.mark.asyncio
async def test_a_part_the_manufacturer_does_not_know_is_an_upstream_error_with_no_generation(world):
    part = "NOT-A-PART-99"
    job = await make_web_job(world, CadFormat.SOLIDWORKS, smc_info(part), part)

    with pytest.raises(UpstreamError):
        await world.web_provider.generate(job)

    assert world.wa.count(GENERATE_PATH) == 0
    assert world.wa.count(XML_PATH) == 0


@pytest.mark.case("T-79")
@pytest.mark.asyncio
async def test_the_download_xml_is_fetched_again_every_second_until_a_zip_is_listed(world):
    world.wa.serve_order_sequence(
        [read_fixture(PENDING_XML), read_fixture(PENDING_XML), read_fixture(SW_XML)],
        CXSL_SW_ENTRIES,
    )
    job = await make_web_job(world, CadFormat.SOLIDWORKS, smc_info("CXSL6-10"), "CXSL6-10")

    generated = await world.web_provider.generate(job)

    times = [record.at for record in world.wa.requests(XML_PATH, "GET")]
    assert len(times) == 3
    assert [later - earlier for earlier, later in zip(times, times[1:])] == [1.0, 1.0]
    assert generated.zip_path.is_file()
    assert generated.zip_path.parent == job.work_dir
    assert generated.zip_path.name == ZIP_NAME
    assert world.wa.count(ZIP_PATH) == 1


@pytest.mark.case("T-79")
@pytest.mark.asyncio
async def test_a_zip_that_never_appears_ends_with_deadline_exceeded_before_the_last_wait_passes_it(
    world,
):
    world.wa.serve_order_sequence([read_fixture(PENDING_XML)], CXSL_SW_ENTRIES)
    start = world.clock.monotonic()
    deadline = start + 3.5
    job = await make_web_job(
        world, CadFormat.SOLIDWORKS, smc_info("CXSL6-10"), "CXSL6-10", deadline=deadline
    )

    with pytest.raises(DeadlineExceeded):
        await world.web_provider.generate(job)

    times = [record.at for record in world.wa.requests(XML_PATH, "GET")]
    assert times, "the download.xml must have been requested before the deadline was checked"
    assert [later - earlier for earlier, later in zip(times, times[1:])] == [1.0, 1.0, 1.0]
    assert len(times) == 4
    assert max(times) <= deadline
    assert world.clock.monotonic() <= deadline
    # The clock stopped where no further one-second wait would still finish before the deadline.
    assert world.clock.monotonic() + 1.0 > deadline
    assert world.wa.count(ZIP_PATH) == 0
    assert list(job.work_dir.glob("*.zip")) == []


@pytest.mark.case("T-79")
@pytest.mark.asyncio
async def test_a_message_while_waiting_is_an_upstream_error_with_no_further_fetch_or_zip(world):
    world.wa.serve_order_sequence(
        [read_fixture(PENDING_XML), read_fixture(MESSAGE_XML)], CXSL_SW_ENTRIES
    )
    job = await make_web_job(world, CadFormat.SOLIDWORKS, smc_info("CXSL6-10"), "CXSL6-10")

    with pytest.raises(UpstreamError):
        await world.web_provider.generate(job)

    assert world.wa.count(XML_PATH) == 2
    assert world.wa.count(ZIP_PATH) == 0


# ---- T-118 -----------------------------------------------------------------


@pytest.mark.case("T-118")
@pytest.mark.asyncio
async def test_smc_on_the_webassistant_host_is_supported(world):
    verdict = world.web_provider.assess(smc_info("CXSL6-10"))

    assert isinstance(verdict, Supported)
    assert verdict.provider == "smc"


@pytest.mark.case("T-118")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("host", "firm"),
    [
        ("thk-guest.partcommunity.com", "thk"),
        ("chelic2.partcommunity.com", "chelic"),
        ("service.web2cad.co.jp", "thk"),
    ],
)
async def test_a_cloudflare_entry_host_is_a_cloudflare_portal_verdict_without_identity_parameters(
    world, host, firm
):
    verdict = world.web_provider.assess(cad_info(vendor_url_for(host), firm))

    assert isinstance(verdict, ManualVerdict)
    assert verdict.reason == ManualReason.CLOUDFLARE_PORTAL
    assert verdict.vendor_url is not None
    assert verdict.vendor_url.startswith(f"https://{host}/")
    assert "vonaid" not in verdict.vendor_url.lower()
    assert "logid" not in verdict.vendor_url.lower()


@pytest.mark.case("T-118")
@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["www3.panasonic.biz", "industry.panasonic.com"])
async def test_a_panasonic_host_is_a_vendor_auth_required_verdict(world, host):
    verdict = world.web_provider.assess(cad_info(vendor_url_for(host), None))

    assert isinstance(verdict, ManualVerdict)
    assert verdict.reason == ManualReason.VENDOR_AUTH_REQUIRED


@pytest.mark.case("T-118")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("host", "firm"),
    [
        pytest.param("vendor.example.invalid", "smc_jp", id="other-host-with-smc-firm"),
        pytest.param(WA_HOST, "acme_jp", id="webassistant-host-firm-not-in-table"),
        pytest.param(None, "smc_jp", id="no-manufacturer-url"),
    ],
)
async def test_other_hosts_and_unlisted_firms_are_an_unsupported_vendor_verdict(world, host, firm):
    url = vendor_url_for(host) if host is not None else None
    verdict = world.web_provider.assess(cad_info(url, firm))

    assert isinstance(verdict, ManualVerdict)
    assert verdict.reason == ManualReason.UNSUPPORTED_VENDOR


@pytest.mark.case("T-118")
@pytest.mark.asyncio
async def test_a_part_without_dynamic_3d_is_a_no_cad_verdict(world):
    verdict = world.web_provider.assess(cad_info(vendor_url_for(WA_HOST), "smc_jp", has_3d=False))

    assert isinstance(verdict, ManualVerdict)
    assert verdict.reason == ManualReason.NO_CAD


@pytest.mark.case("T-118")
@pytest.mark.asyncio
async def test_judging_makes_no_request_to_any_host(world):
    infos = [
        smc_info("CXSL6-10"),
        cad_info(vendor_url_for("chelic2.partcommunity.com"), "chelic"),
        cad_info(vendor_url_for("www3.panasonic.biz"), None),
        cad_info(None, "smc_jp"),
    ]

    for info in infos:
        world.web_provider.assess(info)

    assert world.cad_service_request_total() == 0
    assert world.catalog.count() == 0


# ---- T-158 -----------------------------------------------------------------


@pytest.mark.case("T-158")
@pytest.mark.asyncio
async def test_the_provider_is_named_smc_and_logs_downloads_as_web2cad(world):
    assert world.web_provider.name == "smc"
    assert world.web_provider.logs_download is True
    assert world.web_provider.log_section == "WEB2CAD"


@pytest.mark.case("T-158")
@pytest.mark.asyncio
async def test_smc_requires_the_misumi_cad_cadenas_and_smc_terms(world):
    required = world.web_provider.required_terms(smc_info("CXSL6-10"))

    assert frozenset(required) == frozenset({TermId.MISUMI_CAD, TermId.CADENAS, TermId.SMC_EULA})


@pytest.mark.case("T-158")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fmt", "code", "part", "xml", "entries"),
    [
        (CadFormat.SOLIDWORKS, "SOLIDWORKS", "CXSL6-10", SW_XML, CXSL_SW_ENTRIES),
        (CadFormat.STEP_AP214, "STEP-2.14a", "CDM2B32-100TZ", STEP_XML, CDM2_STEP_ENTRIES),
    ],
)
async def test_the_download_form_and_the_log_code_are_the_smc_format_codes(
    world, fmt, code, part, xml, entries
):
    assert world.web_provider.log_format_code(fmt) == code
    world.wa.serve_order(read_fixture(xml), entries)
    job = await make_web_job(world, fmt, smc_info(part), part)

    await world.web_provider.generate(job)

    forms = world.wa.forms(GENERATE_PATH)
    assert len(forms) == 1
    assert forms[0]["format"] == code


@pytest.mark.case("T-158")
@pytest.mark.asyncio
async def test_a_vendor_url_naming_another_part_is_a_part_mismatch_with_no_webassistant_request(
    world,
):
    job = await make_web_job(world, CadFormat.SOLIDWORKS, smc_info("CXSL6-20"), "CXSL6-10")

    with pytest.raises(PartMismatch) as caught:
        await world.web_provider.generate(job)

    assert caught.value.requested == "CXSL6-10"
    assert tuple(caught.value.observed) == ("CXSL6-20",)
    assert world.wa.count() == 0


@pytest.mark.case("T-158")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("entry", "fmt", "part", "expected"),
    [
        ("SOLIDWORKS/CXSL6-10(0_0_0).sldasm", CadFormat.SOLIDWORKS, "CXSL6-10", "CXSL6-10"),
        ("KQ2L01-34AP.sldprt", CadFormat.SOLIDWORKS, "KQ2L01-34AP", "KQ2L01-34AP"),
        ("CDM2B32-100TZ(0_0).stp", CadFormat.STEP_AP214, "CDM2B32-100TZ", "CDM2B32-100TZ"),
        ("SOLIDWORKS/ABC(X)(0_0).sldasm", CadFormat.SOLIDWORKS, "ABC", "ABC(X)"),
    ],
)
async def test_the_main_file_stem_without_one_bracket_suffix_is_the_file_evidence(
    world, entry, fmt, part, expected
):
    job = await make_web_job(world, fmt, smc_info(part), part)
    zip_path = write_zip(job.work_dir / "download.zip", [Entry(entry)])
    staged = await world.area.stage(part, fmt, zip_path, None)

    evidence = world.web_provider.file_evidence(staged)

    assert _evidence(evidence) == [("main file", expected)]


@pytest.mark.case("T-158")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        pytest.param("vonaid=FAKE-VONA", id="no-info-parameter"),
        pytest.param("info=&vonaid=FAKE-VONA", id="empty-info-parameter"),
    ],
)
async def test_a_vendor_url_without_a_part_in_its_info_parameter_skips_the_part_check(world, query):
    """製造商網址沒有可用的 info 值（參數不存在，或存在但為空）時，不做型號比對，下載照常進行，
    結果的證據仍是 download.xml 的 NB。"""
    info = cad_info(f"https://{WA_HOST}/23d-libs/index.html?{query}", "smc_jp")
    job = await make_web_job(world, CadFormat.SOLIDWORKS, info, "CXSL6-10")
    world.wa.serve_order(read_fixture(SW_XML), CXSL_SW_ENTRIES)

    generated = await world.web_provider.generate(job)

    assert isinstance(generated, GeneratedCad)
    assert world.wa.count(RESOLVE_PATH) == 1
    assert generated.zip_path.is_file()
    assert _evidence(generated.evidence) == [("download.xml NB", "CXSL6-10")]


@pytest.mark.case("T-158")
@pytest.mark.asyncio
async def test_generate_evidence_is_the_nb_of_each_part_and_the_root_hint_is_the_root_file(world):
    world.wa.serve_order(read_fixture(SW_XML), CXSL_SW_ENTRIES)
    job = await make_web_job(world, CadFormat.SOLIDWORKS, smc_info("CXSL6-10"), "CXSL6-10")

    generated = await world.web_provider.generate(job)

    assert _evidence(generated.evidence) == [("download.xml NB", "CXSL6-10")]
    assert generated.root_hint == "CXSL6-10(0_0_0).sldasm"


@pytest.mark.case("T-158")
@pytest.mark.asyncio
async def test_a_download_xml_without_nb_gives_no_order_evidence_and_keeps_the_root_hint(world):
    world.wa.serve_order(read_fixture(NO_NB_XML), CXSL_SW_ENTRIES)
    job = await make_web_job(world, CadFormat.SOLIDWORKS, smc_info("CXSL6-10"), "CXSL6-10")

    generated = await world.web_provider.generate(job)

    assert list(generated.evidence) == []
    assert generated.root_hint == "CXSL6-10(0_0_0).sldasm"


@pytest.mark.case("T-158")
@pytest.mark.asyncio
async def test_an_unsupported_info_gets_the_same_verdict_from_generate_without_any_request(world):
    info = cad_info(vendor_url_for("thk-guest.partcommunity.com"), "thk")
    expected = world.web_provider.assess(info)
    assert isinstance(expected, ManualVerdict)
    job = await make_web_job(world, CadFormat.SOLIDWORKS, info, "CXSL6-10")

    result = await world.web_provider.generate(job)

    assert result == expected
    assert world.wa.count() == 0


@pytest.mark.case("T-158")
@pytest.mark.asyncio
async def test_a_bracket_suffixed_nb_matching_the_part_is_accepted_and_delivered(world):
    """download.xml 的 NB 是 CXSL6-10(0_0_0)，去掉結尾的括號字尾後等於要求的 CXSL6-10：下載被接受並交付。"""
    await sign_in(world, ["misumi_cad", "cadenas", "smc_eula"])
    serve_smc_catalog(world.catalog, "CXSL6-10")

    result = await world.cad.download("CXSL6-10", CadFormat.SOLIDWORKS, None)

    assert isinstance(result, Downloaded)
    assert result.provider == "smc"
    assert result.main_file.name == "CXSL6-10(0_0_0).sldasm"


@pytest.mark.case("T-158")
@pytest.mark.asyncio
async def test_a_bracket_suffixed_nb_naming_another_part_is_a_part_mismatch_with_no_model_left(
    world,
):
    """NB 是 CXSL6-20(0_0_0)（去掉字尾後是另一個型號）：PartMismatch，最終目錄不留下模型。"""
    await sign_in(world, ["misumi_cad", "cadenas", "smc_eula"])
    serve_smc_catalog(world.catalog, "CXSL6-10")
    other_nb = read_fixture(SW_XML).replace(
        b"<NB>CXSL6-10(0_0_0)</NB>", b"<NB>CXSL6-20(0_0_0)</NB>"
    )
    assert other_nb != read_fixture(SW_XML), (
        "the fixture no longer carries the NB this test rewrites"
    )
    world.wa.serve_order(other_nb, CXSL_SW_ENTRIES)

    with pytest.raises(PartMismatch) as caught:
        await world.cad.download("CXSL6-10", CadFormat.SOLIDWORKS, None)

    assert caught.value.requested == "CXSL6-10"
    assert "CXSL6-20" in tuple(caught.value.observed)
    assert not (world.settings.downloads_dir / part_dir_name("CXSL6-10")).exists()


@pytest.mark.case("T-158")
@pytest.mark.asyncio
async def test_without_an_info_part_the_main_file_stem_still_has_to_name_the_requested_part(world):
    """製造商網址沒有 info（只有 vonaid）：不做網址的型號比對，下載照常進行；主檔 stem 是 CXSL6-20，仍是 PartMismatch。"""
    await sign_in(world, ["misumi_cad", "cadenas", "smc_eula"])
    serve_smc_catalog(world.catalog, "CXSL6-10")
    url = f"https://{WA_HOST}/23d-libs/index.html?vonaid=FAKE-VONA"
    override_cad_download(world.catalog, "CXSL6-10", smc_cad_body("CXSL6-10", vendor_url=url))
    world.wa.serve_order(
        read_fixture(SW_XML),
        [
            Entry("SOLIDWORKS/CXSL6-20(0_0_0).sldasm"),
            Entry("SOLIDWORKS/CXSL620-20(0_0)_BODY.sldprt"),
            Entry("readme-and-terms-of-use-3d-cad-models.txt"),
        ],
    )

    with pytest.raises(PartMismatch) as caught:
        await world.cad.download("CXSL6-10", CadFormat.SOLIDWORKS, None)

    assert caught.value.requested == "CXSL6-10"
    assert "CXSL6-20" in tuple(caught.value.observed)
    assert world.wa.count(RESOLVE_PATH) == 1
    assert world.wa.count(ZIP_PATH) == 1
    assert not (world.settings.downloads_dir / part_dir_name("CXSL6-10")).exists()
