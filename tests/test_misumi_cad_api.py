"""MisumiApi.cad_preview 與 cad_download_info：請求的形狀、CadInfo 的解析，以及 sessionId 錯誤的分類。

cad_preview 的回應是錄製的匿名樣本（cad_preview_lhfrw4_d1.json、cad_preview_mgclb12_10.json）。
cad_download_info 的回應是 synthetic 的衍生檔：形狀依 docs/misumi-site-facts.md（CAD 資訊的回應形狀），cadSiteType 與 parameterMap 與錄製的
cad_preview 一致，其餘值是虛構的，不含任何真實的使用者代碼或 token。
未知的 cadSiteType 與缺少的動態清單，是在測試內以錄製的 cad_preview 為底修改後回傳。
session 被拒的回應本文取自 docs/misumi-site-facts.md 記錄的 API000100 本文。
"""

from __future__ import annotations

import json

import pytest

from fakes.catalog import query_is, serve
from fakes.misumi_auth import JSON_HEADERS, LOGIN_A
from fakes.price import make_price_api
from fakes.upstream import Reply, read_fixture
from misumi_mcp.api.errors import AuthRejected
from misumi_mcp.api.models import CadRef, CadSiteType, FormatOption

CAD_PREVIEW_PATH = "/api/v1/cad/preview"
CAD_DOWNLOAD_PATH = "/api/v1/cad/download"

LHFRW4 = CadRef(part_number="LHFRW4", series_code="110300027150", brand_code="MSM1", cad_id="D1")
MGCLB = CadRef(part_number="MGCLB12-10", series_code="110300364370", brand_code="MSM1", cad_id="D1")
SESSION_REJECTED_BODY = (
    '{"errorList":[{"errorCode":"API000100","errorMessage":"須符合sessionId",'
    '"errorParameterList":["sessionId"],"fieldList":["sessionId"]}]}'
).encode("utf-8")


@pytest.mark.case("T-146")
@pytest.mark.asyncio
async def test_cad_preview_is_anonymous_and_parses_a_rapiddesign_sample(
    built, data_dir, upstream, clock
):
    serve(upstream, CAD_PREVIEW_PATH, "cad_preview_lhfrw4_d1.json", when=query_is("cadId", "D1"))
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_preview(LHFRW4)

    (request,) = upstream.requests(path=CAD_PREVIEW_PATH)
    assert request.method == "GET"
    assert request.query["seriesCode"] == "110300027150"
    assert request.query["partNumber"] == "LHFRW4"
    assert request.query["cadId"] == "D1"
    assert "sessionId" not in request.query
    assert "authorization" not in request.headers
    assert info.site_type is CadSiteType.RAPIDDESIGN
    assert info.has_dynamic_3d is True
    assert info.prj is None
    assert info.firm is None
    assert info.vendor_url is None
    assert dict(info.format_versions) == {}
    assert tuple(info.fixed_3d_files) == ()


@pytest.mark.case("T-146")
@pytest.mark.asyncio
async def test_cad_preview_of_a_cadenas_sample_carries_prj_and_firm(
    built, data_dir, upstream, clock
):
    serve(upstream, CAD_PREVIEW_PATH, "cad_preview_mgclb12_10.json", when=query_is("cadId", "D1"))
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_preview(MGCLB)

    assert info.site_type is CadSiteType.CADENAS
    assert info.prj == "/metric/34_cylinders/mgclf_asmtab.prj"
    assert info.firm == "misumi"
    assert info.has_dynamic_3d is True
    assert info.parameter_map["prj"] == info.prj
    assert info.vendor_url is None


@pytest.mark.case("T-146")
@pytest.mark.asyncio
async def test_cad_download_info_sends_the_session_and_parses_format_versions(
    built, data_dir, upstream, clock
):
    serve(
        upstream,
        CAD_DOWNLOAD_PATH,
        "cad_download_lhfrw4_d1_synthetic.json",
        when=query_is("cadId", "D1"),
    )
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_download_info(LHFRW4, LOGIN_A["sessionId"])

    (request,) = upstream.requests(path=CAD_DOWNLOAD_PATH)
    assert request.query["sessionId"] == LOGIN_A["sessionId"]
    assert request.query["seriesCode"] == "110300027150"
    assert request.query["partNumber"] == "LHFRW4"
    assert request.query["cadId"] == "D1"
    assert "authorization" not in request.headers
    assert info.site_type is CadSiteType.RAPIDDESIGN
    assert info.has_dynamic_3d is True
    assert dict(info.format_versions) == {
        "SolidWorks®": (FormatOption("SOLIDWORKS >= 2016", "SW"),),
        "STEP": (FormatOption("AP214", "STEP_AP214"),),
    }


@pytest.mark.case("T-146")
@pytest.mark.asyncio
async def test_cad_download_info_parses_a_fixed_reference_only_response(
    built, data_dir, upstream, clock
):
    serve(
        upstream,
        CAD_DOWNLOAD_PATH,
        "cad_download_fixed3d_only_synthetic.json",
        when=query_is("cadId", "D1"),
    )
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_download_info(LHFRW4, LOGIN_A["sessionId"])

    assert info.has_dynamic_3d is False
    assert tuple(info.fixed_3d_files) == ("FIXTURE-SERIES-REFERENCE.stp",)


@pytest.mark.case("T-146")
@pytest.mark.asyncio
async def test_cad_download_info_keeps_the_raw_vendor_url_and_firm_of_a_web2cad_response(
    built, data_dir, upstream, clock
):
    serve(
        upstream,
        CAD_DOWNLOAD_PATH,
        "cad_download_web2cad_synthetic.json",
        when=query_is("cadId", "D1"),
    )
    api = make_price_api(built, data_dir, upstream, clock)
    raw_vendor_url = json.loads(read_fixture("cad_download_web2cad_synthetic.json"))[
        "dynamic3DCadList"
    ][0]["parameterMap"]["web2cadUrl"]

    info = await api.cad_download_info(LHFRW4, LOGIN_A["sessionId"])

    assert info.site_type is CadSiteType.WEB2CAD
    assert info.firm == "smc_jp"
    assert info.vendor_url == raw_vendor_url


@pytest.mark.case("T-146")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "site_value",
    ["99", "", "x", "missing"],
    ids=["numeric-unknown", "empty", "non-integer", "absent"],
)
async def test_unknown_or_missing_site_type_maps_to_none(
    built, data_dir, upstream, clock, site_value
):
    body = json.loads(read_fixture("cad_preview_lhfrw4_d1.json"))
    if site_value == "missing":
        body.pop("cadSiteType")
    else:
        body["cadSiteType"] = site_value
    upstream.route(
        "GET",
        CAD_PREVIEW_PATH,
        Reply(status=200, body=json.dumps(body).encode("utf-8"), headers=JSON_HEADERS),
        when=query_is("cadId", "D1"),
    )
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_preview(LHFRW4)

    assert info.site_type is None


@pytest.mark.case("T-146")
@pytest.mark.asyncio
async def test_a_response_without_a_dynamic_list_is_not_an_error(built, data_dir, upstream, clock):
    serve(
        upstream,
        CAD_PREVIEW_PATH,
        "cad_preview_fixed_only_synthetic.json",
        when=query_is("cadId", "D1"),
    )
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_preview(LHFRW4)

    assert info.has_dynamic_3d is False
    assert info.site_type is CadSiteType.NONE


@pytest.mark.case("T-146")
@pytest.mark.asyncio
async def test_a_session_rejected_by_cad_download_raises_auth_rejected(
    built, data_dir, upstream, clock
):
    upstream.route(
        "GET",
        CAD_DOWNLOAD_PATH,
        Reply(status=400, body=SESSION_REJECTED_BODY, headers=JSON_HEADERS),
        when=query_is("cadId", "D1"),
    )
    api = make_price_api(built, data_dir, upstream, clock)

    with pytest.raises(AuthRejected):
        await api.cad_download_info(LHFRW4, LOGIN_A["sessionId"])
