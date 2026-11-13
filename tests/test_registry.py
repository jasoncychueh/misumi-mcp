"""ProviderRegistry：依 CAD 服務類型分派、判定的傳遞，以及候選的選擇規則。

測試用 provider 是 tests/fakes/cad_provider.py 的 ScriptedProvider，註冊表只拿它的 assess 結果，
其餘成員在這些測試中不會被呼叫。
"""

from __future__ import annotations

import pytest

from fakes.cad_provider import ScriptedProvider
from misumi_mcp.api.models import CadInfo, CadSiteType
from misumi_mcp.cad.models import ManualReason, ManualVerdict, Supported
from misumi_mcp.cad.registry import Chosen, ProviderRegistry


def info(
    site_type: CadSiteType | None,
    *,
    dynamic: bool = True,
    fixed: tuple[str, ...] = (),
) -> CadInfo:
    return CadInfo(
        site_type=site_type,
        prj=None,
        firm=None,
        has_dynamic_3d=dynamic,
        vendor_url=None,
        parameter_map={},
        format_versions={},
        fixed_3d_files=fixed,
    )


@pytest.fixture
def cadenas() -> ScriptedProvider:
    return ScriptedProvider("cadenas-test", supports=lambda i: True)


@pytest.fixture
def rapiddesign() -> ScriptedProvider:
    return ScriptedProvider("rapiddesign-test", supports=lambda i: True)


@pytest.fixture
def registry(cadenas, rapiddesign) -> ProviderRegistry:
    return ProviderRegistry({CadSiteType.CADENAS: cadenas, CadSiteType.RAPIDDESIGN: rapiddesign})


@pytest.mark.case("T-68")
def test_registered_site_types_dispatch_to_their_provider(registry, cadenas, rapiddesign):
    for site_type, provider in (
        (CadSiteType.CADENAS, cadenas),
        (CadSiteType.RAPIDDESIGN, rapiddesign),
    ):
        result = registry.assess(info(site_type))
        assert isinstance(result, tuple)
        assert result[0] is provider
        assert result[1] == Supported(provider=provider.name)


@pytest.mark.case("T-68")
@pytest.mark.parametrize(
    "site_type",
    [
        CadSiteType.WEB2CAD,
        CadSiteType.SINUS,
        CadSiteType.CADENAS_TCR,
        CadSiteType.MEX,
        CadSiteType.CIMSOURCE,
    ],
)
def test_site_types_without_a_registered_provider_are_unsupported(registry, site_type):
    result = registry.assess(info(site_type))
    assert isinstance(result, ManualVerdict)
    assert result.reason is ManualReason.UNSUPPORTED_SITE_TYPE


@pytest.mark.case("T-68")
def test_no_cad_site_type_is_no_cad(registry):
    result = registry.assess(info(CadSiteType.NONE))
    assert isinstance(result, ManualVerdict)
    assert result.reason is ManualReason.NO_CAD


@pytest.mark.case("T-68")
def test_unknown_site_type_with_dynamic_3d_is_unsupported(registry):
    result = registry.assess(info(None, dynamic=True))
    assert isinstance(result, ManualVerdict)
    assert result.reason is ManualReason.UNSUPPORTED_SITE_TYPE


@pytest.mark.case("T-68")
def test_a_registered_site_type_without_dynamic_3d_is_no_cad(registry):
    result = registry.assess(info(CadSiteType.RAPIDDESIGN, dynamic=False))
    assert isinstance(result, ManualVerdict)
    assert result.reason is ManualReason.NO_CAD


@pytest.mark.case("T-68")
def test_a_registered_provider_verdict_is_returned_unchanged():
    refusing = ScriptedProvider(
        "cadenas-test", supports=lambda i: False, manual_reason="no_rule_file"
    )

    result = ProviderRegistry({CadSiteType.CADENAS: refusing}).assess(info(CadSiteType.CADENAS))

    assert isinstance(result, ManualVerdict)
    assert result.reason is ManualReason.NO_RULE_FILE


@pytest.mark.case("T-68")
def test_choose_takes_the_first_supported_candidate(registry, rapiddesign):
    candidates = [
        ("D1", info(CadSiteType.SINUS)),
        ("D2", info(CadSiteType.RAPIDDESIGN)),
        ("D3", info(CadSiteType.RAPIDDESIGN)),
    ]

    choice = registry.choose(candidates, has_3d=True)

    assert isinstance(choice, Chosen)
    assert choice.cad_id == "D2"
    assert choice.provider is rapiddesign


@pytest.mark.case("T-68")
def test_choose_returns_the_first_candidate_when_several_are_supported(registry, rapiddesign):
    candidates = [("D1", info(CadSiteType.RAPIDDESIGN)), ("D2", info(CadSiteType.RAPIDDESIGN))]

    choice = registry.choose(candidates, has_3d=True)

    assert isinstance(choice, Chosen)
    assert choice.cad_id == "D1"


@pytest.mark.case("T-68")
def test_choose_returns_the_first_dynamic_verdict_when_nothing_is_supported(registry):
    candidates = [
        ("D1", info(CadSiteType.WEB2CAD)),
        ("D2", info(CadSiteType.NONE, dynamic=False)),
    ]

    choice = registry.choose(candidates, has_3d=False)

    assert isinstance(choice, ManualVerdict)
    assert choice.reason is ManualReason.UNSUPPORTED_SITE_TYPE


@pytest.mark.case("T-68")
def test_choose_reports_fixed_reference_only_for_fixed_files_without_dynamic_info(registry):
    candidates = [("D1", info(CadSiteType.NONE, dynamic=False, fixed=("reference.stp",)))]

    choice = registry.choose(candidates, has_3d=False)

    assert isinstance(choice, ManualVerdict)
    assert choice.reason is ManualReason.FIXED_REFERENCE_ONLY


@pytest.mark.case("T-68")
def test_choose_reports_fixed_reference_only_when_has_3d_and_no_dynamic_candidate(registry):
    assert registry.choose([], has_3d=True).reason is ManualReason.FIXED_REFERENCE_ONLY
    candidates = [("D1", info(CadSiteType.NONE, dynamic=False))]
    assert registry.choose(candidates, has_3d=True).reason is ManualReason.FIXED_REFERENCE_ONLY


@pytest.mark.case("T-68")
def test_choose_reports_no_cad_when_nothing_is_known(registry):
    assert registry.choose([], has_3d=False).reason is ManualReason.NO_CAD
    candidates = [("D1", info(CadSiteType.NONE, dynamic=False))]
    assert registry.choose(candidates, has_3d=False).reason is ManualReason.NO_CAD
