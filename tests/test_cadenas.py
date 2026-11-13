"""CADENAS 的 HTTP 端點、規則快取、provider 與下載流程。

端點與快取的請求由 cadenas 替身的紀錄斷言。provider 與下載流程使用正式的 RuleEvaluator，
規則 JS 真的在子行程中求值。靜態規則檔與 test.vbs 的回應取自錄下的 fixture；download.xml、
重新導向與 zip 是虛構的（見 fakes.cadenas）。
"""

from __future__ import annotations

import asyncio
import json
from urllib.parse import quote

import pytest
import pytest_asyncio

from fakes.cad_provider import sign_in
from fakes.cadenas import (
    CONFIRM_PAGE,
    DETAIL_URL,
    GENERATE_PATH,
    LOOKUP_M_PATH,
    OTHER_PART,
    OTHER_SW_ENTRIES,
    PART,
    PART_STRING,
    PRJ_BARE,
    SERVICE_PATH,
    STATIC_PREFIX,
    SW_ENTRIES,
    VALIDATE_ACCEPTED,
    VALIDATE_PARTIAL,
    VALIDATE_PATH,
    VALIDATE_PRJ_REJECTED,
    XML_HEADERS,
    XML_MESSAGE,
    XML_NO_ZIP,
    XML_OTHER,
    XML_PATH,
    XML_SW,
    ZIP_NAME,
    ZIP_PATH,
    CadenasFake,
    build_cadenas,
    cadenas_info,
    files_under,
    lookup_m_with,
    make_job,
    serve_catalog_for_mgclb,
    service_with_find_type,
)
from fakes.cadenas_assets import vona_path
from fakes.clock import settle_until
from fakes.upstream import FakeUpstream, Reply, read_fixture
from misumi_mcp.api.errors import UpstreamError
from misumi_mcp.cad.archive import download_file_name
from misumi_mcp.cad.models import (
    CadFormat,
    CadStepFailed,
    Downloaded,
    ManualReason,
    ManualVerdict,
    PartMismatch,
)

SW = CadFormat.SOLIDWORKS
STEP = CadFormat.STEP_AP214
ACCEPTED_VARS = {"TB": "12", "TS": "1", "TYS": "2", "ALT1": "", "ALT2": "", "STROKE": "10"}
NORMALIZED_PART_STRING = (
    "{$CADENAS_DATA/23d-libs/misumi/metric/34_cylinders/mgclf_asmtab.prj},"
    "{TB=12},{TS=1},{TYS=2},{ALT1=0},{ALT2=},{STROKE=10}"
)
NO_RULE_FILE_SCENARIOS = {
    "no_search_result": ("", None),
    "no_lookup_file": ("XQZ9", None),
    "type_missing_from_lookup": ("MZZZ9", None),
    "no_rule_file": ("MNPL9", ("MNPL9", "metric/33_pipe_fittings/mnpl.prj", "mnpl.prj")),
}
MALFORMED_ORDERS = [
    b'<?xml version="1.0"?><!DOCTYPE ORDER [<!ENTITY e "x">]>'
    b"<ORDER><SECTION><ZIPFILE>a.zip</ZIPFILE></SECTION></ORDER>",
    b"<ORDER><SECTION><ZIPFILE>a.zip</SECTION></ORDER>",
]


XML_MESSAGE_WITH_ZIP = "cadenas_download_message_with_zip_synthetic.xml"
DOWNLOAD_BASE = "https://downloads.example.test/dir/"


def order_xml(section: str) -> bytes:
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><ORDER><SECTION>{section}</SECTION></ORDER>'.encode(
            "utf-8"
        )
    )


@pytest_asyncio.fixture
async def cadenas_server(clock):
    server = FakeUpstream(clock=clock)
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


@pytest.fixture
def cadenas(cadenas_server, tmp_path) -> CadenasFake:
    return CadenasFake(cadenas_server, tmp_path / "orders")


@pytest_asyncio.fixture
async def other_server(clock):
    """另一台記錄請求的替身伺服器（同為 127.0.0.1、不同的埠），代表不是 CADENAS 的主機。"""
    server = FakeUpstream(clock=clock)
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


@pytest.fixture
def make_rig(built, data_dir, upstream, cadenas, clock):
    def factory(**kwargs):
        return build_cadenas(built, data_dir, upstream, cadenas, clock, **kwargs)

    return factory


# ---- 靜態檔的取得 ---------------------------------------------------------------


@pytest.mark.case("T-155")
@pytest.mark.asyncio
async def test_a_static_file_returns_its_text_and_the_max_age_from_cache_control(make_rig, cadenas):
    rig = make_rig()

    result = await rig.client.fetch_static(SERVICE_PATH)

    served = vona_path("find_type/find_type_service.js").read_bytes().decode("utf-8")
    assert result.text == served
    assert result.max_age_seconds == 3600
    assert len(cadenas.requests(STATIC_PREFIX + "find_type/find_type_service.js", "GET")) == 1


@pytest.mark.case("T-155")
@pytest.mark.asyncio
@pytest.mark.parametrize("cache_control", [None, "public", "no-store", "max-age=3600, no-store"])
async def test_a_static_file_without_a_cacheable_max_age_has_no_max_age(
    make_rig, cadenas, cache_control
):
    cadenas.serve_static("lookup/m.js", b"var LOOKUP = {};", cache_control=cache_control)
    rig = make_rig()

    result = await rig.client.fetch_static(LOOKUP_M_PATH)

    assert result.text == "var LOOKUP = {};"
    assert result.max_age_seconds is None


@pytest.mark.case("T-155")
@pytest.mark.asyncio
async def test_a_missing_static_file_is_none(make_rig):
    rig = make_rig()

    assert await rig.client.fetch_static(STATIC_PREFIX + "lookup/zz.js") is None


@pytest.mark.case("T-155")
@pytest.mark.asyncio
async def test_a_server_error_for_a_static_file_is_an_upstream_error(make_rig, cadenas):
    cadenas.server.route("GET", LOOKUP_M_PATH, Reply(status=500, body=b"failed"))
    rig = make_rig()

    with pytest.raises(UpstreamError):
        await rig.client.fetch_static(LOOKUP_M_PATH)


# ---- download.xml 的解析 ----------------------------------------------------------


@pytest.mark.case("T-61")
@pytest.mark.asyncio
async def test_download_xml_lists_each_part_with_its_number_format_files_and_root_file(
    make_rig, cadenas
):
    cadenas.serve_order(XML_SW, None)
    rig = make_rig()

    order = await rig.client.download_xml(cadenas.server.url(XML_PATH))

    assert order.message is None
    assert order.zip_url == cadenas.server.url(ZIP_PATH)
    [part] = order.parts
    assert part.nb == PART
    assert part.cad_format == "SOLIDWORKS"
    assert part.file_names == ("MGCLB12-10.sldasm", "MGCLB12-10_b.sldprt", "MGCLB12-10_s.sldprt")
    assert part.root_file == "MGCLB12-10.sldasm"


@pytest.mark.case("T-61")
@pytest.mark.asyncio
async def test_download_xml_with_a_message_is_recognised_as_a_failure_with_no_zip(
    make_rig, cadenas
):
    cadenas.serve_order(XML_MESSAGE, None)
    rig = make_rig()

    order = await rig.client.download_xml(cadenas.server.url(XML_PATH))

    assert order.message == "Invalid format X selected!"
    assert order.zip_url is None


@pytest.mark.case("T-61")
@pytest.mark.asyncio
async def test_download_xml_with_neither_message_nor_zip_is_recognised_as_not_finished(
    make_rig, cadenas
):
    cadenas.serve_order(XML_NO_ZIP, None)
    rig = make_rig()

    order = await rig.client.download_xml(cadenas.server.url(XML_PATH))

    assert order.message is None
    assert order.zip_url is None


@pytest.mark.case("T-61")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "zip_name", ["dir/PARTserver900000001.zip", "..", "../PARTserver900000001.zip"]
)
async def test_download_xml_whose_zip_name_is_not_a_single_file_name_is_an_upstream_error(
    make_rig, cadenas, zip_name
):
    cadenas.serve_order_bytes(order_xml(f"<ZIPFILE>{zip_name}</ZIPFILE>"))
    rig = make_rig()

    with pytest.raises(UpstreamError):
        await rig.client.download_xml(cadenas.server.url(XML_PATH))


@pytest.mark.case("T-61")
@pytest.mark.asyncio
@pytest.mark.parametrize("malformed", MALFORMED_ORDERS, ids=["doctype", "not-xml"])
async def test_download_xml_with_a_doctype_or_that_is_not_xml_is_an_upstream_error(
    make_rig, cadenas, malformed
):
    cadenas.serve_order_bytes(malformed)
    rig = make_rig()

    with pytest.raises(UpstreamError):
        await rig.client.download_xml(cadenas.server.url(XML_PATH))


@pytest.mark.case("T-61")
@pytest.mark.asyncio
async def test_download_xml_that_is_not_200_is_an_upstream_error(make_rig, cadenas):
    cadenas.server.route("GET", XML_PATH, Reply(status=500, body=read_fixture(XML_SW)))
    rig = make_rig()

    with pytest.raises(UpstreamError):
        await rig.client.download_xml(cadenas.server.url(XML_PATH))


# ---- test.vbs 與產生的端點 ---------------------------------------------------------


@pytest.mark.case("T-99")
@pytest.mark.asyncio
async def test_validate_vars_sends_the_prj_and_one_parameter_per_variable_without_credentials(
    make_rig, cadenas
):
    rig = make_rig()

    await rig.client.validate_vars(PRJ_BARE, ACCEPTED_VARS)

    [request] = cadenas.requests(VALIDATE_PATH, "GET")
    assert request.query["prj"] == PRJ_BARE
    sent = {key: value for key, value in request.query.items() if key.startswith("vars[")}
    assert sent == {f"vars[{key}]": value for key, value in ACCEPTED_VARS.items()}
    assert "authorization" not in request.headers
    assert "cookie" not in request.headers


@pytest.mark.case("T-99")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fields", "expected"),
    [({"prjOK": 1}, True), ({"prjOK": "1"}, True), ({"prjOK": 0}, False), ({}, False)],
    ids=["number-one", "string-one", "zero", "missing"],
)
async def test_validate_vars_reads_prj_ok_as_true_only_for_one(make_rig, cadenas, fields, expected):
    cadenas.answer_validate({**fields, "LINA": PART, "tblVars": {}})
    rig = make_rig()

    result = await rig.client.validate_vars(PRJ_BARE, ACCEPTED_VARS)

    assert result.prj_ok is expected


@pytest.mark.case("T-99")
@pytest.mark.asyncio
async def test_validate_vars_reads_the_lina_and_the_variables_in_response_order(make_rig):
    rig = make_rig()

    result = await rig.client.validate_vars(PRJ_BARE, ACCEPTED_VARS)

    assert result.lina == PART
    assert dict(result.tbl_vars) == ACCEPTED_VARS
    assert list(result.tbl_vars) == list(ACCEPTED_VARS)


@pytest.mark.case("T-99")
@pytest.mark.asyncio
async def test_validate_vars_writes_integer_values_without_a_decimal_point_and_null_as_empty(
    make_rig, cadenas
):
    cadenas.answer_validate(
        {"prjOK": 1, "LINA": PART, "tblVars": {"B": 12.0, "A": "x", "C": None, "D": 12}}
    )
    rig = make_rig()

    result = await rig.client.validate_vars(PRJ_BARE, ACCEPTED_VARS)

    assert dict(result.tbl_vars) == {"B": "12", "A": "x", "C": "", "D": "12"}
    assert list(result.tbl_vars) == ["B", "A", "C", "D"]


@pytest.mark.case("T-99")
@pytest.mark.asyncio
@pytest.mark.parametrize("value", [["12"], {"nested": "12"}], ids=["array", "object"])
async def test_validate_vars_with_a_list_or_object_variable_value_is_an_upstream_error(
    make_rig, cadenas, value
):
    """prjOK 為真、但 tblVars 的某個值是陣列或物件時，回應無法化為純量字串，是上游錯誤。"""
    cadenas.answer_validate({"prjOK": 1, "LINA": PART, "tblVars": {"TB": value}})
    rig = make_rig()

    with pytest.raises(UpstreamError):
        await rig.client.validate_vars(PRJ_BARE, ACCEPTED_VARS)


@pytest.mark.case("T-99")
@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [b"[1, 2]", b"<html>not a json object</html>"])
async def test_validate_vars_whose_answer_is_not_a_json_object_is_an_upstream_error(
    make_rig, cadenas, answer
):
    cadenas.answer_validate(answer)
    rig = make_rig()

    with pytest.raises(UpstreamError):
        await rig.client.validate_vars(PRJ_BARE, ACCEPTED_VARS)


@pytest.mark.case("T-99")
@pytest.mark.asyncio
async def test_generate_returns_the_download_xml_address_named_by_the_redirect(make_rig, cadenas):
    rig = make_rig()

    url = await rig.client.generate(PART_STRING, "SOLIDWORKS-NATIVE")

    assert url == cadenas.server.url(XML_PATH)
    [request] = cadenas.requests(GENERATE_PATH, "GET")
    assert request.query["cgiaction"] == "download"
    assert request.query["format"] == "SOLIDWORKS-NATIVE"
    assert request.query["part"] == PART_STRING


@pytest.mark.case("T-99")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        Reply(status=200, body=b"<html>ok</html>"),
        Reply(status=302, headers={"Location": CONFIRM_PAGE}),
    ],
    ids=["not-a-redirect", "redirect-without-xmlfile"],
)
async def test_generate_without_a_redirect_or_without_xmlfile_is_an_upstream_error(
    make_rig, cadenas, reply
):
    cadenas.answer_generate(reply)
    rig = make_rig()

    with pytest.raises(UpstreamError):
        await rig.client.generate(PART_STRING, "SOLIDWORKS-NATIVE")


@pytest.mark.case("T-99")
@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["another-port", "another-host-name"])
async def test_a_redirect_naming_a_download_xml_on_another_host_or_port_is_an_upstream_error(
    make_rig, cadenas, other_server, target
):
    """重新導向的 xmlfile 指向 CADENAS 以外的主機或埠時是上游錯誤，而且那個主機不會收到請求。

    另一個埠的主機上有可以成功回應的 download.xml，所以錯誤只能來自主機檢查。
    """
    xml_url = (
        other_server.url(XML_PATH)
        if target == "another-port"
        else cadenas.server.url(XML_PATH, host="localhost")
    )
    other_server.route(
        "GET", XML_PATH, Reply(status=200, body=read_fixture(XML_SW), headers=XML_HEADERS)
    )
    location = f"{CONFIRM_PAGE}?xmlfile={quote(xml_url, safe='')}"
    cadenas.answer_generate(Reply(status=302, headers={"Location": location}))
    rig = make_rig()

    with pytest.raises(UpstreamError):
        await rig.client.generate(PART_STRING, "SOLIDWORKS-NATIVE")

    assert other_server.requests() == []
    assert cadenas.count(XML_PATH) == 0


# ---- 規則靜態檔的快取 -------------------------------------------------------------


@pytest.mark.case("T-73")
@pytest.mark.asyncio
async def test_a_repeat_within_max_age_is_served_without_a_request(make_rig, cadenas):
    rig = make_rig()

    first = await rig.cache.get(LOOKUP_M_PATH)
    second = await rig.cache.get(LOOKUP_M_PATH)

    assert first is not None
    assert second == first
    assert cadenas.count(LOOKUP_M_PATH) == 1


@pytest.mark.case("T-73")
@pytest.mark.asyncio
async def test_an_entry_is_fetched_again_once_its_max_age_has_passed(make_rig, cadenas, clock):
    rig = make_rig()
    await rig.cache.get(LOOKUP_M_PATH)

    clock.advance(3599)
    await rig.cache.get(LOOKUP_M_PATH)
    assert cadenas.count(LOOKUP_M_PATH) == 1

    clock.advance(2)
    await rig.cache.get(LOOKUP_M_PATH)
    assert cadenas.count(LOOKUP_M_PATH) == 2


@pytest.mark.case("T-73")
@pytest.mark.asyncio
@pytest.mark.parametrize("cache_control", [None, "no-store"], ids=["no-header", "no-store"])
async def test_a_response_without_a_max_age_or_with_no_store_is_fetched_every_time(
    make_rig, cadenas, cache_control
):
    cadenas.serve_static("lookup/m.js", b"var LOOKUP = {};", cache_control=cache_control)
    rig = make_rig()

    assert await rig.cache.get(LOOKUP_M_PATH) == "var LOOKUP = {};"
    assert await rig.cache.get(LOOKUP_M_PATH) == "var LOOKUP = {};"
    assert cadenas.count(LOOKUP_M_PATH) == 2


@pytest.mark.case("T-73")
@pytest.mark.asyncio
async def test_a_missing_file_is_none_and_is_requested_again(make_rig, cadenas):
    path = STATIC_PREFIX + "lookup/zz.js"
    rig = make_rig()

    assert await rig.cache.get(path) is None
    assert await rig.cache.get(path) is None
    assert cadenas.count(path) == 2


@pytest.mark.case("T-73")
@pytest.mark.asyncio
async def test_concurrent_misses_on_one_path_send_a_single_request(make_rig, cadenas):
    gate = asyncio.Event()
    cadenas.serve_static("lookup/m.js", b"var LOOKUP = {};", gate=gate)
    rig = make_rig()

    waiters = [asyncio.ensure_future(rig.cache.get(LOOKUP_M_PATH)) for _ in range(4)]
    await settle_until(lambda: cadenas.count(LOOKUP_M_PATH) >= 1)
    for _ in range(10):
        await asyncio.sleep(0)
    gate.set()
    results = await asyncio.gather(*waiters)

    assert results == ["var LOOKUP = {};"] * 4
    assert cadenas.count(LOOKUP_M_PATH) == 1


@pytest.mark.case("T-73")
@pytest.mark.asyncio
async def test_a_path_whose_max_age_has_passed_is_fetched_again_after_another_path_is_stored(
    make_rig, cadenas, clock
):
    """另一個路徑寫入快取之後，已過期的路徑再被取得時會重新送出請求。"""
    other_path = STATIC_PREFIX + "lookup/c.js"
    rig = make_rig()
    await rig.cache.get(LOOKUP_M_PATH)

    clock.advance(3601)
    await rig.cache.get(other_path)
    await rig.cache.get(LOOKUP_M_PATH)

    assert cadenas.count(LOOKUP_M_PATH) == 2
    assert cadenas.count(other_path) == 1


# ---- provider：規則、驗證、產生與證據 ---------------------------------------------


@pytest.mark.case("T-87")
@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", sorted(NO_RULE_FILE_SCENARIOS))
async def test_a_part_without_a_rule_file_is_manual_and_cadenas_gets_no_validation_or_generation(
    make_rig, cadenas, scenario
):
    found, lookup_entry = NO_RULE_FILE_SCENARIOS[scenario]
    cadenas.serve_static("find_type/find_type_service.js", service_with_find_type(found))
    info = cadenas_info()
    if lookup_entry is not None:
        key, prj, rule_name = lookup_entry
        cadenas.serve_static("lookup/m.js", lookup_m_with(key, prj, rule_name))
        info = cadenas_info(prj=prj)
    rig = make_rig()
    job = await make_job(rig, SW, info)

    verdict = await rig.provider.generate(job)

    assert isinstance(verdict, ManualVerdict)
    assert verdict.reason is ManualReason.NO_RULE_FILE
    assert cadenas.count(VALIDATE_PATH) == 0
    assert cadenas.count(GENERATE_PATH) == 0


@pytest.mark.case("T-87")
@pytest.mark.asyncio
async def test_a_lookup_prj_that_differs_from_the_misumi_prj_is_an_upstream_error_before_any_rule_fetch(
    make_rig, cadenas
):
    rig = make_rig()
    job = await make_job(rig, SW, cadenas_info(prj="/metric/29_springs/c_um.prj"))

    with pytest.raises(UpstreamError):
        await rig.provider.generate(job)

    assert [r for r in cadenas.requests() if r.path.startswith(STATIC_PREFIX + "rules/")] == []
    assert cadenas.count(VALIDATE_PATH) == 0
    assert cadenas.count(GENERATE_PATH) == 0


@pytest.mark.case("T-87")
@pytest.mark.asyncio
async def test_a_validation_that_rejects_the_prj_is_an_upstream_error_and_no_generation(
    make_rig, cadenas
):
    cadenas.answer_validate(read_fixture(VALIDATE_PRJ_REJECTED))
    rig = make_rig()
    job = await make_job(rig, SW, cadenas_info())

    with pytest.raises(UpstreamError):
        await rig.provider.generate(job)

    assert cadenas.count(GENERATE_PATH) == 0


@pytest.mark.case("T-87")
@pytest.mark.asyncio
async def test_a_validated_lina_naming_another_part_is_a_part_mismatch_and_no_generation(
    make_rig, cadenas
):
    cadenas.answer_validate(read_fixture(VALIDATE_PARTIAL))
    rig = make_rig()
    job = await make_job(rig, SW, cadenas_info())

    with pytest.raises(PartMismatch) as info:
        await rig.provider.generate(job)

    assert info.value.requested == PART
    assert info.value.observed == (OTHER_PART,)
    assert cadenas.count(GENERATE_PATH) == 0


@pytest.mark.case("T-87")
@pytest.mark.asyncio
async def test_a_download_xml_with_a_message_is_an_upstream_error_and_no_zip_is_fetched(
    make_rig, cadenas
):
    cadenas.serve_order(XML_MESSAGE, SW_ENTRIES)
    rig = make_rig()
    job = await make_job(rig, SW, cadenas_info())

    with pytest.raises(UpstreamError):
        await rig.provider.generate(job)

    assert cadenas.count(ZIP_PATH) == 0


@pytest.mark.case("T-87")
@pytest.mark.asyncio
async def test_a_download_xml_without_a_zip_is_an_upstream_error_and_no_zip_is_fetched(
    make_rig, cadenas
):
    cadenas.serve_order(XML_NO_ZIP, SW_ENTRIES)
    rig = make_rig()
    job = await make_job(rig, SW, cadenas_info())

    with pytest.raises(UpstreamError):
        await rig.provider.generate(job)

    assert cadenas.count(ZIP_PATH) == 0


@pytest.mark.case("T-87")
@pytest.mark.asyncio
async def test_a_missing_find_type_service_is_an_upstream_error_and_cadenas_gets_no_lookup_or_validation(
    make_rig, cadenas
):
    """find_type_service.js 回 404 是網站結構改變，不是型號的問題：上游錯誤，之後的查詢與驗證都不送出。"""
    service_path = STATIC_PREFIX + "find_type/find_type_service.js"
    cadenas.server.route("GET", service_path, Reply(status=404))
    rig = make_rig()
    job = await make_job(rig, SW, cadenas_info())

    with pytest.raises(UpstreamError):
        await rig.provider.generate(job)

    assert [record.path for record in cadenas.static_requests()] == [service_path]
    assert cadenas.count(VALIDATE_PATH) == 0
    assert cadenas.count(GENERATE_PATH) == 0


@pytest.mark.case("T-87")
@pytest.mark.asyncio
async def test_a_download_xml_with_both_a_message_and_a_zip_is_an_upstream_error_and_no_zip_is_fetched(
    make_rig, cadenas
):
    """download.xml 同時有 MESSAGE 與 ZIPFILE 時，MESSAGE 優先：上游錯誤，zip 不下載。"""
    cadenas.serve_order(XML_MESSAGE_WITH_ZIP, SW_ENTRIES)
    rig = make_rig()
    job = await make_job(rig, SW, cadenas_info())

    with pytest.raises(UpstreamError):
        await rig.provider.generate(job)

    assert cadenas.count(ZIP_PATH) == 0


@pytest.mark.case("T-87")
@pytest.mark.asyncio
async def test_the_part_string_is_built_from_the_variables_the_server_returned(make_rig, cadenas):
    normalized = json.loads(read_fixture(VALIDATE_ACCEPTED))
    normalized["tblVars"]["ALT1"] = "0"
    cadenas.answer_validate(normalized)
    rig = make_rig()
    job = await make_job(rig, SW, cadenas_info())

    await rig.provider.generate(job)

    [request] = cadenas.requests(GENERATE_PATH, "GET")
    assert request.query["part"] == NORMALIZED_PART_STRING


@pytest.mark.case("T-87")
@pytest.mark.asyncio
async def test_a_generated_zip_reports_the_order_part_numbers_and_the_root_file_hint(
    make_rig, cadenas
):
    rig = make_rig()
    job = await make_job(rig, SW, cadenas_info())

    generated = await rig.provider.generate(job)

    assert [(e.source, e.part_number) for e in generated.evidence] == [("download.xml NB", PART)]
    assert generated.root_hint == "MGCLB12-10.sldasm"
    assert generated.zip_path.name == ZIP_NAME
    assert generated.zip_path.is_relative_to(job.work_dir)
    assert generated.zip_path.read_bytes() == cadenas.zip_bytes


# ---- 下載流程：比對、失敗與快取 ---------------------------------------------------


@pytest.mark.case("T-45")
@pytest.mark.asyncio
async def test_a_download_xml_naming_another_part_is_a_part_mismatch_and_keeps_no_model(
    make_rig, cadenas, upstream
):
    cadenas.serve_order(XML_OTHER, OTHER_SW_ENTRIES)
    serve_catalog_for_mgclb(upstream)
    rig = make_rig()
    await sign_in(rig, terms=("misumi_cad", "cadenas"))

    with pytest.raises(PartMismatch) as info:
        await rig.cad.download(PART, SW, None)

    assert info.value.requested == PART
    assert info.value.observed == (OTHER_PART,)
    assert info.value.misumi_url == DETAIL_URL
    assert files_under(rig.settings.downloads_dir) == []


@pytest.mark.case("T-45")
@pytest.mark.asyncio
async def test_a_validated_lina_naming_another_part_stops_before_generation_and_keeps_no_model(
    make_rig, cadenas, upstream
):
    cadenas.answer_validate(read_fixture(VALIDATE_PARTIAL))
    serve_catalog_for_mgclb(upstream)
    rig = make_rig()
    await sign_in(rig, terms=("misumi_cad", "cadenas"))

    with pytest.raises(PartMismatch) as info:
        await rig.cad.download(PART, SW, None)

    assert info.value.misumi_url == DETAIL_URL
    assert cadenas.count(GENERATE_PATH) == 0
    assert files_under(rig.settings.downloads_dir) == []


@pytest.mark.case("T-47")
@pytest.mark.asyncio
async def test_a_message_on_a_200_download_xml_is_a_step_failure_and_keeps_no_model(
    make_rig, cadenas, upstream
):
    cadenas.serve_order(XML_MESSAGE, SW_ENTRIES)
    serve_catalog_for_mgclb(upstream)
    rig = make_rig()
    await sign_in(rig, terms=("misumi_cad", "cadenas"))

    with pytest.raises(CadStepFailed) as info:
        await rig.cad.download(PART, SW, None)

    assert isinstance(info.value.cause, UpstreamError)
    assert info.value.misumi_url == DETAIL_URL
    assert cadenas.count(ZIP_PATH) == 0
    assert files_under(rig.settings.downloads_dir) == []


@pytest.mark.case("T-55")
@pytest.mark.asyncio
async def test_a_second_download_within_the_cache_lifetime_fetches_no_rule_files_again(
    make_rig, cadenas, upstream
):
    serve_catalog_for_mgclb(upstream)
    rig = make_rig()
    await sign_in(rig, terms=("misumi_cad", "cadenas"))

    first = await rig.cad.download(PART, SW, None)
    fetched_by_first = len(cadenas.static_requests())
    second = await rig.cad.download(PART, SW, None)

    assert isinstance(first, Downloaded)
    assert isinstance(second, Downloaded)
    assert fetched_by_first > 0
    assert len(cadenas.static_requests()) == fetched_by_first
    assert cadenas.count(GENERATE_PATH) == 2


# ---- 下載檔名：網址最後一段的本機檔名規則 ---------------------------------------------


@pytest.mark.case("T-156")
@pytest.mark.parametrize(
    ("last_segment", "expected"),
    [
        ("LHFRW4_SOLIDWORKS.zip", "LHFRW4_SOLIDWORKS.zip"),
        ("PARTserver%31.zip", "PARTserver1.zip"),
        ("PARTserver%2531.zip", "PARTserver%31.zip"),
        ("PART%20server.zip", "PART server.zip"),
        ("LHFRW4.zip?token=1", "LHFRW4.zip"),
        ("CONSOLE.zip", "CONSOLE.zip"),
        ("nul2.zip", "nul2.zip"),
    ],
)
def test_the_last_path_segment_is_the_file_name_decoded_exactly_once(last_segment, expected):
    """網址路徑的最後一段解碼一次就是檔名；查詢字串不屬於路徑，保留字的前綴不算保留名稱。"""
    assert download_file_name(DOWNLOAD_BASE + last_segment) == expected


@pytest.mark.case("T-156")
@pytest.mark.parametrize(
    "url",
    [
        pytest.param(DOWNLOAD_BASE, id="empty-last-segment"),
        pytest.param(DOWNLOAD_BASE + ".", id="dot"),
        pytest.param(DOWNLOAD_BASE + "..", id="dot-dot"),
        pytest.param(DOWNLOAD_BASE + "a%2Fb.zip", id="decoded-slash"),
        pytest.param(DOWNLOAD_BASE + "a%5Cb.zip", id="decoded-backslash"),
        pytest.param(DOWNLOAD_BASE + "a%0Ab.zip", id="line-feed"),
        pytest.param(DOWNLOAD_BASE + "a%09b.zip", id="tab"),
        pytest.param(DOWNLOAD_BASE + "a%00b.zip", id="nul-character"),
        pytest.param(DOWNLOAD_BASE + "a%3Cb.zip", id="less-than"),
        pytest.param(DOWNLOAD_BASE + "a%3Eb.zip", id="greater-than"),
        pytest.param(DOWNLOAD_BASE + "a%3Ab.zip", id="colon"),
        pytest.param(DOWNLOAD_BASE + "a%22b.zip", id="double-quote"),
        pytest.param(DOWNLOAD_BASE + "a%7Cb.zip", id="pipe"),
        pytest.param(DOWNLOAD_BASE + "a%3Fb.zip", id="question-mark"),
        pytest.param(DOWNLOAD_BASE + "a%2Ab.zip", id="asterisk"),
        pytest.param(DOWNLOAD_BASE + "x.zip.", id="trailing-dot"),
        pytest.param(DOWNLOAD_BASE + "x.zip%20", id="trailing-space"),
        pytest.param(DOWNLOAD_BASE + "CON.zip", id="reserved-con"),
        pytest.param(DOWNLOAD_BASE + "nul.zip", id="reserved-nul-lowercase"),
        pytest.param(DOWNLOAD_BASE + "com1.zip", id="reserved-com1"),
        pytest.param(DOWNLOAD_BASE + "CON", id="reserved-without-extension"),
        pytest.param(DOWNLOAD_BASE + "CON.tar.zip", id="reserved-stem-before-first-dot"),
        pytest.param(DOWNLOAD_BASE + "CON%20.zip", id="reserved-with-space-before-extension"),
    ],
)
def test_a_last_segment_that_is_not_a_usable_file_name_is_an_upstream_error(url):
    """名稱來自 CAD 服務的回應，不能作為本機檔名時是上游錯誤。"""
    with pytest.raises(UpstreamError):
        download_file_name(url)
