"""製造商表的擴充：以注入的 firms 建立 Web2CadProvider 並登記後，ProviderRegistry 的判定。

只有新增的 firm 的判定會改變；既有的 smc_jp、THK、Panasonic 與只用預設表時相同。
"""

from __future__ import annotations

import pytest

from fakes.webassistant import vendor_url_for, world_fixture  # noqa: F401  (pytest fixture registered as "world")
from misumi_mcp.api.models import CadInfo, CadSiteType, WebAssistantEndpoint
from misumi_mcp.auth.terms import TermId
from misumi_mcp.cad.models import CadFormat, ManualReason, ManualVerdict, Supported
from misumi_mcp.cad.providers.web2cad import WEBASSISTANT_FIRMS, Web2CadProvider, WebAssistantFirm
from misumi_mcp.cad.registry import ProviderRegistry

WA_HOST = "webassistants.partcommunity.com"
ACME = WebAssistantFirm(
    endpoint=WebAssistantEndpoint(
        firm="acme_jp",
        entry_script="$CADENAS_DATA/23d-libs/acme_jp_assistant/entry.vbb",
        cname="acme_jp",
        server_type="SUPPLIER_EXTERNAL_acme_jp",
    ),
    vendor_host=WA_HOST,
    format_codes={CadFormat.SOLIDWORKS: "SOLIDWORKS", CadFormat.STEP_AP214: "STEP-2.14a"},
    terms=frozenset({TermId.MISUMI_CAD, TermId.CADENAS, TermId.SMC_EULA}),
)


def cad_info(vendor_url: str | None, firm: str | None) -> CadInfo:
    parameter_map: dict[str, str] = {}
    if vendor_url:
        parameter_map["prj"] = vendor_url
    if firm:
        parameter_map["firm"] = firm
    return CadInfo(
        site_type=CadSiteType(2),
        prj=vendor_url,
        firm=firm,
        has_dynamic_3d=True,
        vendor_url=vendor_url,
        parameter_map=parameter_map,
        format_versions={},
        fixed_3d_files=(),
    )


def registry_with(world, firms=None) -> ProviderRegistry:
    """登記成 WEB2CAD 的 Web2CadProvider；firms 未給時使用預設表。"""
    if firms is None:
        provider = Web2CadProvider(world.web_client, world.stack.http, world.clock)
    else:
        provider = Web2CadProvider(world.web_client, world.stack.http, world.clock, firms=firms)
    return ProviderRegistry({CadSiteType(2): provider})


def verdict_of(result):
    """registry.assess 的結果：支援時是 (provider, Supported)，其餘是 ManualVerdict。"""
    return result[1] if isinstance(result, tuple) else result


@pytest.mark.case("T-69")
@pytest.mark.asyncio
async def test_a_firm_added_to_the_table_on_the_webassistant_host_is_supported(world):
    registry = registry_with(world, {**WEBASSISTANT_FIRMS, "acme_jp": ACME})

    result = registry.assess(cad_info(vendor_url_for(WA_HOST, part="ACME-1"), "acme_jp"))

    assert isinstance(result, tuple)
    provider, verdict = result
    assert provider is not None
    assert isinstance(verdict, Supported)
    assert verdict.provider == "smc"


@pytest.mark.case("T-69")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("vendor_url", "firm"),
    [
        pytest.param(vendor_url_for(WA_HOST), "smc_jp", id="smc_jp"),
        pytest.param(vendor_url_for("thk-guest.partcommunity.com"), "thk", id="thk"),
        pytest.param(vendor_url_for("www3.panasonic.biz"), None, id="panasonic"),
    ],
)
async def test_the_existing_entries_are_judged_the_same_as_with_the_default_table(
    world, vendor_url, firm
):
    info = cad_info(vendor_url, firm)
    with_default = verdict_of(registry_with(world).assess(info))
    with_added_firm = verdict_of(
        registry_with(world, {**WEBASSISTANT_FIRMS, "acme_jp": ACME}).assess(info)
    )

    assert with_added_firm == with_default


@pytest.mark.case("T-69")
@pytest.mark.asyncio
async def test_the_new_firm_is_unsupported_only_when_it_is_not_in_the_table(world):
    info = cad_info(vendor_url_for(WA_HOST, part="ACME-1"), "acme_jp")

    verdict = registry_with(world).assess(info)

    assert isinstance(verdict, ManualVerdict)
    assert verdict.reason == ManualReason.UNSUPPORTED_VENDOR
