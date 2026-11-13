"""WebAssistantClient：resolve_part、generate 與 download_xml 的請求形狀與回應解析（SMC 的 webassistant）。

替身：webassistants 角色的假服務（tests/fakes/webassistant.py）。回應本文取自錄下的 resolve_part HTML 與
synthetic 的 download.xml；所有請求都會被記錄，斷言以記錄下來的請求為準。
"""

from __future__ import annotations

from urllib.parse import quote, urlsplit, urlunsplit

import pytest

from fakes.upstream import Reply, read_fixture
from fakes.webassistant import (
    EVALXML_PATH,
    GENERATE_PATH,
    ORDER_DIR,
    RESOLVE_PATH,
    XML_PATH,
    ZIP_NAME,
    world_fixture,  # noqa: F401  (pytest fixture registered as "world")
)
from misumi_mcp.api.errors import UpstreamError
from misumi_mcp.api.models import WebAssistantEndpoint

ENDPOINT = WebAssistantEndpoint(
    firm="smc_jp",
    entry_script="$CADENAS_DATA/23d-libs/smc_jp_assistant/entry.vbb",
    cname="smc_jp",
    server_type="SUPPLIER_EXTERNAL_smc_jp",
)
HTML = {"Content-Type": "text/html; charset=utf-8"}
TEXT = {"Content-Type": "text/plain; charset=utf-8"}
XML_HEADERS = {"Content-Type": "application/xml; charset=utf-8"}

# 錄下的回應經 varset 解碼一次後的零件字串（與錄製時的 HTML 相同）。
RECORDED_PART_STRINGS = {
    "CXSL6-10": (
        "{$CADENAS_DATA/23d-libs/smc_jp/actuator/guide_cylinder/cxs/cxs_asmtab.prj},"
        "{BEAR=L},{BORE=6},{THREAD1=},{STROKE=10},{AUTOSWITCH=},{LEAD=},{NUMBER=},{OMSC=},{STOP=0}"
    ),
    "KQ2L01-34AP": (
        "{$CADENAS_DATA/23d-libs/smc_jp/fittings_and_tubing/fittings_for_general_purposes/"
        "kq2_new/kq2_8/kq2l_me_fs_inch.prj},{TUBE=01},{PORT=34},{MATERIAL=A}"
    ),
    "CDM2B32-100TZ": (
        "{$CADENAS_DATA/23d-libs/smc_jp/actuator/standard_air_cylinder/cm2/cm2_st_z_asmtab.prj},"
        "{MAGNET=D},{MOUNTX=B},{BORE=32},{THREADT=},{STROKE=100},{METHOD=T},{RODT=},{BRACKET=},"
        "{RODB=},{AUTOSW=},{LEAD=},{SWSIGN=},{OMSC=},{STOP=1}"
    ),
}


def _assert_no_credentials(record) -> None:
    assert "authorization" not in record.headers
    assert "cookie" not in record.headers


# ---- T-100 -----------------------------------------------------------------


@pytest.mark.case("T-100")
@pytest.mark.asyncio
async def test_resolve_part_posts_the_entry_script_and_the_part_number_without_credentials(world):
    await world.web_client.resolve_part(ENDPOINT, "CXSL6-10")

    posts = world.wa.requests(RESOLVE_PATH, "POST")
    assert len(posts) == 1
    form = world.wa.forms(RESOLVE_PATH)[0]
    assert form["script"] == ENDPOINT.entry_script
    assert form["cname"] == ENDPOINT.cname
    assert form["orderno"] == "CXSL6-10"
    _assert_no_credentials(posts[0])
    assert world.catalog.count() == 0, "resolve_part must not reach the MISUMI catalog host"


@pytest.mark.case("T-100")
@pytest.mark.asyncio
@pytest.mark.parametrize("part", sorted(RECORDED_PART_STRINGS))
async def test_resolve_part_returns_the_recorded_part_string_decoded_once(world, part):
    result = await world.web_client.resolve_part(ENDPOINT, part)

    assert result == RECORDED_PART_STRINGS[part]
    assert result.startswith("{$CADENAS_DATA/23d-libs/smc_jp/")


@pytest.mark.case("T-100")
@pytest.mark.asyncio
async def test_a_percent_escape_inside_the_value_is_decoded_only_once(world):
    body = (
        b'<html><body><form name="fts">'
        b'<input type="hidden" name="script" value="x">'
        b'<input type="hidden" name="varset" value="%257BX%257D+Y">'
        b"</form></body></html>"
    )
    world.wa.set_resolve("CXSL6-10", body)

    result = await world.web_client.resolve_part(ENDPOINT, "CXSL6-10")

    assert result == "%7BX%7D+Y"


@pytest.mark.case("T-100")
@pytest.mark.asyncio
async def test_a_zero_byte_body_means_the_part_is_unknown_and_is_none(world):
    assert read_fixture("webassistant_resolve_not_found.html") == b""

    result = await world.web_client.resolve_part(ENDPOINT, "CXSL6-99999X")

    assert result is None


@pytest.mark.case("T-100")
@pytest.mark.asyncio
async def test_a_whitespace_only_body_is_none(world):
    world.wa.answer_resolve(Reply(status=200, body=b" \r\n\t ", headers=TEXT))

    assert await world.web_client.resolve_part(ENDPOINT, "CXSL6-10") is None


@pytest.mark.case("T-100")
@pytest.mark.asyncio
async def test_a_non_empty_page_without_a_varset_input_is_an_upstream_error(world):
    world.wa.answer_resolve(
        Reply(status=200, body=b"<html><body><p>site changed</p></body></html>", headers=HTML)
    )

    with pytest.raises(UpstreamError):
        await world.web_client.resolve_part(ENDPOINT, "CXSL6-10")


@pytest.mark.case("T-100")
@pytest.mark.asyncio
async def test_a_non_200_response_is_an_upstream_error(world):
    world.wa.answer_resolve(Reply(status=500, body=b"server error", headers=TEXT))

    with pytest.raises(UpstreamError):
        await world.web_client.resolve_part(ENDPOINT, "CXSL6-10")


# ---- T-120 -----------------------------------------------------------------


@pytest.mark.case("T-120")
@pytest.mark.asyncio
async def test_download_xml_sends_a_get_for_the_given_url(world):
    world.wa.serve_order(read_fixture("webassistant_download_cxsl6_10_solidworks_synthetic.xml"))

    await world.web_client.download_xml(world.wa.xml_url())

    gets = world.wa.requests(XML_PATH, "GET")
    assert len(gets) == 1
    _assert_no_credentials(gets[0])


@pytest.mark.case("T-120")
@pytest.mark.asyncio
async def test_download_xml_reads_the_zip_beside_the_xml_and_each_part(world):
    world.wa.serve_order(read_fixture("webassistant_download_cxsl6_10_solidworks_synthetic.xml"))

    order = await world.web_client.download_xml(world.wa.xml_url())

    assert order.zip_url == world.wa.zip_url()
    assert world.wa.zip_url().endswith(f"{ORDER_DIR}/{ZIP_NAME}")
    assert order.message is None
    assert len(order.parts) == 1
    part = order.parts[0]
    assert part.nb == "CXSL6-10(0_0_0)"
    assert part.cad_format == "SOLIDWORKS"
    assert part.file_names == (
        "CXSL6-10(0_0_0).sldasm",
        "CXSL610-10(0_0)_BODY.sldprt",
        "CXSL610-10(0_0)_ROD.sldprt",
    )
    assert part.root_file == "CXSL6-10(0_0_0).sldasm"


@pytest.mark.case("T-120")
@pytest.mark.asyncio
async def test_a_download_xml_without_a_zip_yet_is_recognisable_as_not_finished(world):
    world.wa.serve_order(read_fixture("webassistant_download_pending_synthetic.xml"))

    order = await world.web_client.download_xml(world.wa.xml_url())

    assert order.zip_url is None
    assert order.message is None


@pytest.mark.case("T-120")
@pytest.mark.asyncio
async def test_a_download_xml_with_a_message_is_recognisable_as_a_failure(world):
    world.wa.serve_order(read_fixture("webassistant_download_message_synthetic.xml"))

    order = await world.web_client.download_xml(world.wa.xml_url())

    assert order.message == "Synthetic message: the requested format is not available."
    assert order.zip_url is None


@pytest.mark.case("T-120")
@pytest.mark.asyncio
async def test_a_download_xml_that_is_not_200_is_an_upstream_error(world):
    world.wa.server.route("GET", XML_PATH, Reply(status=500, body=b"oops", headers=XML_HEADERS))

    with pytest.raises(UpstreamError):
        await world.web_client.download_xml(world.wa.xml_url())


@pytest.mark.case("T-120")
@pytest.mark.asyncio
async def test_a_download_xml_with_a_doctype_is_not_parsed_and_is_an_upstream_error(world):
    doctype = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<!DOCTYPE ORDER [<!ENTITY x "expanded">]>\n'
        b"<ORDER><SECTION><MESSAGE>&x;</MESSAGE></SECTION></ORDER>\n"
    )
    world.wa.serve_order(doctype)

    with pytest.raises(UpstreamError):
        await world.web_client.download_xml(world.wa.xml_url())


# ---- T-157 -----------------------------------------------------------------

FORM_PART = "{$CADENAS_DATA/23d-libs/smc_jp/actuator/guide_cylinder/cxs/cxs_asmtab.prj},{BORE=6}"


@pytest.mark.case("T-157")
@pytest.mark.asyncio
async def test_generate_posts_the_download_form_and_returns_the_xml_named_by_the_redirect(world):
    result = await world.web_client.generate(ENDPOINT, FORM_PART, "SOLIDWORKS")

    posts = world.wa.requests(GENERATE_PATH, "POST")
    assert len(posts) == 1
    _assert_no_credentials(posts[0])
    form = world.wa.forms(GENERATE_PATH)[0]
    assert form["cgiaction"] == "download"
    assert form["firm"] == ENDPOINT.firm
    assert form["server_type"] == ENDPOINT.server_type
    assert form["format"] == "SOLIDWORKS"
    assert form["part"] == FORM_PART
    assert result == world.wa.xml_url()


@pytest.mark.case("T-157")
@pytest.mark.asyncio
async def test_a_root_relative_xml_is_completed_with_the_webassistant_host(world):
    location = f"{EVALXML_PATH}?xml={quote(ORDER_DIR + '/download.xml', safe='')}"
    world.wa.answer_generate(Reply(status=302, headers={"Location": location}))

    result = await world.web_client.generate(ENDPOINT, FORM_PART, "SOLIDWORKS")

    assert result == world.wa.xml_url()


@pytest.mark.case("T-157")
@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["localhost", "other-host.example.invalid"])
async def test_an_absolute_xml_on_another_host_is_an_upstream_error(world, host):
    other = world.wa.server.url(XML_PATH, host=host)
    location = f"{EVALXML_PATH}?xml={quote(other, safe='')}"
    world.wa.answer_generate(Reply(status=302, headers={"Location": location}))

    with pytest.raises(UpstreamError):
        await world.web_client.generate(ENDPOINT, FORM_PART, "SOLIDWORKS")


@pytest.mark.case("T-157")
@pytest.mark.asyncio
async def test_an_absolute_xml_with_the_same_host_and_port_but_another_scheme_is_an_upstream_error(
    world,
):
    parts = urlsplit(world.wa.xml_url())
    other = urlunsplit(parts._replace(scheme="https"))
    location = f"{EVALXML_PATH}?xml={quote(other, safe='')}"
    world.wa.answer_generate(Reply(status=302, headers={"Location": location}))

    with pytest.raises(UpstreamError):
        await world.web_client.generate(ENDPOINT, FORM_PART, "SOLIDWORKS")


@pytest.mark.case("T-157")
@pytest.mark.asyncio
async def test_a_non_redirect_answer_such_as_401_is_an_upstream_error(world):
    world.wa.answer_generate(Reply(status=401, body=b"", headers={}))

    with pytest.raises(UpstreamError):
        await world.web_client.generate(ENDPOINT, FORM_PART, "SOLIDWORKS")


@pytest.mark.case("T-157")
@pytest.mark.asyncio
@pytest.mark.parametrize("location", [EVALXML_PATH, f"{EVALXML_PATH}?xml="])
async def test_a_redirect_without_a_non_empty_xml_parameter_is_an_upstream_error(world, location):
    world.wa.answer_generate(Reply(status=302, headers={"Location": location}))

    with pytest.raises(UpstreamError):
        await world.web_client.generate(ENDPOINT, FORM_PART, "SOLIDWORKS")
