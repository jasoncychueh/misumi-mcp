"""登入後 cad/download 的實際形狀：製造商代碼與網址（T-175）、格式清單（T-176），以及 SMC 型號在登入後的下載（T-177）。

API 形狀的案例以替身伺服器回傳的本文檢驗 MisumiApi 的解析：本文取自 tests/fixtures/ 的 synthetic 衍生檔，
或在測試內以它為底修改（只改形狀相關的鍵）。SMC 的下載案例使用 webassistant 的完整替身世界。
"""

from __future__ import annotations

import copy

import pytest

from fakes.cad_provider import CAD_DOWNLOAD_PATH, CAD_PREVIEW_PATH, serve_json
from fakes.catalog import fixture_json, query_is
from fakes.misumi_auth import LOGIN_A
from fakes.price import make_price_api
from fakes.webassistant import (  # noqa: F401  (world is a pytest fixture registered by import)
    serve_smc_catalog,
    sign_in,
    world_fixture,
)
from misumi_mcp.api.models import CadRef, CadSiteType, FormatOption
from misumi_mcp.cad.models import CadFormat, Downloaded

CXSL = CadRef(part_number="CXSL6-10", series_code="110300900101", brand_code="MSM1", cad_id="D1")
MGCLB = CadRef(part_number="MGCLB12-10", series_code="110300364370", brand_code="MSM1", cad_id="D1")
SMC_URL = (
    "https://webassistants.partcommunity.com/23d-libs/smc_jp_assistant/index.html"
    "?info=CXSL6-10&operation=cns_f&language=english&from=VONA_web&vonaid=FAKE-VONA&id=FAKE-ID"
)
SMC_TERMS = ("misumi_cad", "cadenas", "smc_eula")


def _smc_download_body() -> dict:
    """登入後的 SMC 形狀（cad_download_cxsl6_10_synthetic.json）。"""
    return copy.deepcopy(fixture_json("cad_download_cxsl6_10_synthetic.json"))


def _parameters(body: dict) -> dict:
    return body["dynamic3DCadList"][0]["parameterMap"]


def _with_format_file_type_list(file_type_list: list) -> dict:
    """MGCLB12-10 的登入後 cad/download，fileTypeList 換成指定的內容。"""
    body = copy.deepcopy(fixture_json("cad_download_mgclb12_10_synthetic.json"))
    body["fileTypeList"] = file_type_list
    return body


def _serve_download(upstream, body) -> None:
    serve_json(upstream, CAD_DOWNLOAD_PATH, body, when=query_is("cadId", "D1"))


def _serve_preview(upstream, body) -> None:
    serve_json(upstream, CAD_PREVIEW_PATH, body, when=query_is("cadId", "D1"))


# ---- T-175：製造商代碼與網址 ----------------------------------------------------


@pytest.mark.case("T-175")
@pytest.mark.asyncio
async def test_the_logged_in_smc_shape_takes_the_firm_from_firm_id_and_the_raw_web2cad_url(
    built, data_dir, upstream, clock
):
    body = _smc_download_body()
    _serve_download(upstream, body)
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_download_info(CXSL, LOGIN_A["sessionId"])

    assert info.site_type is CadSiteType.WEB2CAD
    assert info.firm == _parameters(body)["firmId"]
    assert info.vendor_url == _parameters(body)["web2cadUrl"]


@pytest.mark.case("T-175")
@pytest.mark.asyncio
async def test_an_anonymous_preview_takes_the_vendor_url_from_a_url_shaped_prj(
    built, data_dir, upstream, clock
):
    anonymous = {
        "fixed2DCadList": [],
        "fixed3DCadList": [],
        "cadSiteType": "2",
        "dynamic3DCadPreviewList": [{"parameterMap": {"firm": "smc_jp", "prj": SMC_URL}}],
    }
    _serve_preview(upstream, anonymous)
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_preview(CXSL)

    assert info.firm == "smc_jp"
    assert info.prj == SMC_URL
    assert info.vendor_url == SMC_URL


@pytest.mark.case("T-175")
@pytest.mark.asyncio
async def test_when_both_firm_and_firm_id_are_present_the_firm_wins(
    built, data_dir, upstream, clock
):
    body = _smc_download_body()
    _parameters(body)["firm"] = "smc_jp"
    _parameters(body)["firmId"] = "fixture-other-firm"
    _serve_download(upstream, body)
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_download_info(CXSL, LOGIN_A["sessionId"])

    assert info.firm == "smc_jp"


@pytest.mark.case("T-175")
@pytest.mark.asyncio
async def test_a_web2cad_url_outside_the_parameter_map_is_not_adopted(
    built, data_dir, upstream, clock
):
    body = _smc_download_body()
    _parameters(body).pop("web2cadUrl")
    body["web2cadUrl"] = SMC_URL
    _serve_download(upstream, body)
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_download_info(CXSL, LOGIN_A["sessionId"])

    assert info.vendor_url is None, "a top-level web2cadUrl was adopted as the manufacturer URL"
    assert info.firm == "smc_jp"


# ---- T-176：格式清單 -------------------------------------------------------------


@pytest.mark.case("T-176")
@pytest.mark.asyncio
async def test_each_version_with_a_format_becomes_one_option_in_the_original_order(
    built, data_dir, upstream, clock
):
    _serve_download(upstream, fixture_json("cad_download_mgclb12_10_synthetic.json"))
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_download_info(MGCLB, LOGIN_A["sessionId"])

    assert dict(info.format_versions) == {
        "SolidWorks®": (
            FormatOption("(Macro) >=2001+", "SW_MAC"),
            FormatOption("(Native) >=2015", "SOLIDWORKS"),
        ),
        "STEP": (FormatOption("AP203", "STEP-2.03"), FormatOption("AP214", "STEP-2.14")),
    }


@pytest.mark.case("T-176")
@pytest.mark.asyncio
async def test_an_empty_version_list_on_a_group_with_a_format_is_one_option_named_by_the_group(
    built, data_dir, upstream, clock
):
    body = _with_format_file_type_list(
        [{"type": "3D", "formatList": [{"label": "IGES", "format": "IGES", "versionList": []}]}]
    )
    _serve_download(upstream, body)
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_download_info(MGCLB, LOGIN_A["sessionId"])

    assert dict(info.format_versions) == {"IGES": (FormatOption("IGES", "IGES"),)}


@pytest.mark.case("T-176")
@pytest.mark.asyncio
async def test_a_group_without_a_label_or_without_any_option_is_not_listed(
    built, data_dir, upstream, clock
):
    body = _with_format_file_type_list(
        [
            {
                "type": "3D",
                "formatList": [
                    {"format": "UNLABELED", "versionList": [{"label": "x", "format": "X1"}]},
                    {"label": "Empty", "versionList": []},
                ],
            }
        ]
    )
    _serve_download(upstream, body)
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_download_info(MGCLB, LOGIN_A["sessionId"])

    assert dict(info.format_versions) == {}


@pytest.mark.case("T-176")
@pytest.mark.asyncio
async def test_a_version_without_a_format_is_skipped_and_one_without_a_label_has_an_empty_label(
    built, data_dir, upstream, clock
):
    body = _with_format_file_type_list(
        [
            {
                "type": "3D",
                "formatList": [
                    {
                        "label": "SolidWorks®",
                        "versionList": [{"label": "no format here"}, {"format": "SW_X"}],
                    }
                ],
            }
        ]
    )
    _serve_download(upstream, body)
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_download_info(MGCLB, LOGIN_A["sessionId"])

    assert dict(info.format_versions) == {"SolidWorks®": (FormatOption("", "SW_X"),)}


@pytest.mark.case("T-176")
@pytest.mark.asyncio
async def test_other_file_type_list_is_not_read_for_formats(built, data_dir, upstream, clock):
    body = _with_format_file_type_list(
        [
            {
                "type": "3D",
                "formatList": [
                    {"label": "STEP", "versionList": [{"label": "AP214", "format": "STEP-2.14"}]}
                ],
            }
        ]
    )
    body["otherFileTypeList"] = [
        {
            "type": "3D",
            "formatList": [
                {"label": "Other", "versionList": [{"label": "Other v1", "format": "OTHER1"}]}
            ],
        }
    ]
    _serve_download(upstream, body)
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_download_info(MGCLB, LOGIN_A["sessionId"])

    assert dict(info.format_versions) == {"STEP": (FormatOption("AP214", "STEP-2.14"),)}


@pytest.mark.case("T-176")
@pytest.mark.asyncio
async def test_cad_preview_carries_no_format_versions(built, data_dir, upstream, clock):
    _serve_preview(upstream, fixture_json("cad_preview_mgclb12_10.json"))
    api = make_price_api(built, data_dir, upstream, clock)

    info = await api.cad_preview(MGCLB)

    assert dict(info.format_versions) == {}


# ---- T-177：SMC 型號在登入後能被判定為支援並下載 ----------------------------------


@pytest.mark.case("T-177")
@pytest.mark.asyncio
async def test_an_smc_model_with_the_logged_in_shape_downloads_solidworks_through_smc(world):
    serve_smc_catalog(world.catalog, "CXSL6-10")
    # 匿名 preview 的形狀（firm 與網址形狀的 prj）：可用性判斷可能會經過它，與登入後的形狀分開。
    serve_json(
        world.catalog,
        CAD_PREVIEW_PATH,
        {
            "fixed2DCadList": [],
            "fixed3DCadList": [],
            "cadSiteType": "2",
            "dynamic3DCadPreviewList": [{"parameterMap": {"firm": "smc_jp", "prj": SMC_URL}}],
        },
        when=query_is("cadId", "D1"),
    )
    await sign_in(world, terms=SMC_TERMS)

    result = await world.cad.download("CXSL6-10", CadFormat.SOLIDWORKS, None)

    assert isinstance(result, Downloaded)
    assert result.provider == "smc", (
        "the logged-in SMC shape was not recognised as a supported WEB2CAD vendor"
    )
