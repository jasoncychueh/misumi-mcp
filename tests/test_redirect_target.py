"""resolve_redirect_target：從 Location 的指定 query 參數決定下載目標的網址（api 層的純函式，不發出請求）。

設定主機的基底網址由 settings_for 的 host_overrides 注入，與其他測試相同。
"""

from __future__ import annotations

from urllib.parse import quote

import pytest

from fakes import settings_for
from misumi_mcp.api.endpoints import Host, HostTable
from misumi_mcp.api.errors import UpstreamError
from misumi_mcp.api.parsing import resolve_redirect_target

BASE = "https://webassistants.partcommunity.com"
EVALXML = "/23d-libs/smc_jp_assistant/webassistant/evalxml.html"
TARGET = "/partserver/preview/900000002/download.xml"


def _location(name: str, value: str) -> str:
    """Location 的相對網址，指定參數的值經 URL 編碼（一次）。"""
    return f"{EVALXML}?{name}={quote(value, safe='')}"


@pytest.fixture(name="hosts")
def hosts_fixture(tmp_path) -> HostTable:
    """webassistants 角色的基底網址是 BASE；其他角色使用正式網址。"""
    settings = settings_for(tmp_path, host_overrides={"webassistants": BASE})
    return HostTable.from_settings(settings)


@pytest.mark.case("T-159")
@pytest.mark.parametrize("name", ["xml", "xmlfile"])
def test_an_absolute_address_on_the_configured_host_is_returned_as_given(hosts, name):
    location = _location(name, BASE + TARGET)

    assert resolve_redirect_target(location, name, hosts, Host.WEBASSISTANTS) == BASE + TARGET


@pytest.mark.case("T-159")
@pytest.mark.parametrize("name", ["xml", "xmlfile"])
def test_a_root_relative_address_is_completed_with_the_configured_host(hosts, name):
    location = _location(name, TARGET)

    assert resolve_redirect_target(location, name, hosts, Host.WEBASSISTANTS) == BASE + TARGET


@pytest.mark.case("T-159")
def test_the_named_parameter_is_read_even_when_other_parameters_come_first(hosts):
    location = f"{EVALXML}?lang=english&xml={quote(BASE + TARGET, safe='')}"

    assert resolve_redirect_target(location, "xml", hosts, Host.WEBASSISTANTS) == BASE + TARGET


@pytest.mark.case("T-159")
@pytest.mark.parametrize(
    "location",
    [
        pytest.param(_location("xml", "foo.xml"), id="other-relative-path"),
        pytest.param(_location("xml", "//other.example.invalid/x.xml"), id="network-path"),
        pytest.param(_location("xml", "https://other.example.invalid" + TARGET), id="other-host"),
        pytest.param(
            _location("xml", "https://webassistants.partcommunity.com:8443" + TARGET),
            id="other-port",
        ),
        pytest.param(
            _location("xml", "http://webassistants.partcommunity.com" + TARGET), id="other-scheme"
        ),
        pytest.param(EVALXML, id="parameter-missing-no-query"),
        pytest.param(f"{EVALXML}?other=1", id="parameter-missing-other-query"),
        pytest.param(f"{EVALXML}?xml=", id="parameter-empty"),
        pytest.param(None, id="no-location"),
    ],
)
def test_a_target_off_the_configured_host_or_without_a_usable_parameter_is_an_upstream_error(
    hosts, location
):
    with pytest.raises(UpstreamError):
        resolve_redirect_target(location, "xml", hosts, Host.WEBASSISTANTS)
