"""HostTable：host_overrides 的角色名稱與值的檢查，以及覆寫與正式網址的關係。"""

from __future__ import annotations

import pytest

from fakes import settings_for
from misumi_mcp.api.endpoints import HostTable
from misumi_mcp.config import ConfigError


@pytest.mark.case("T-130")
@pytest.mark.parametrize(
    "overrides",
    [
        {"catalogue": "http://127.0.0.1:9"},
        {"misumi": "http://127.0.0.1:9"},
        {"catalog": "127.0.0.1:9"},
        {"catalog": "ftp://127.0.0.1:9"},
        {"catalog": "//127.0.0.1:9"},
        {"catalog": ""},
    ],
    ids=[
        "unknown-role-typo",
        "unknown-role-host-name",
        "value-without-scheme",
        "value-ftp-scheme",
        "value-protocol-relative",
        "value-empty",
    ],
)
def test_unknown_role_or_non_http_value_is_rejected_when_the_table_is_built(data_dir, overrides):
    settings = settings_for(data_dir, host_overrides=overrides)

    with pytest.raises(ConfigError):
        HostTable.from_settings(settings)


@pytest.mark.case("T-130")
def test_known_roles_with_http_or_https_values_are_accepted(data_dir):
    settings = settings_for(
        data_dir,
        host_overrides={"catalog": "http://127.0.0.1:9", "mauth": "https://relay.example.test"},
    )

    HostTable.from_settings(settings)


@pytest.mark.case("T-130")
def test_override_replaces_the_default_for_its_role_and_other_roles_keep_the_official_address(
    data_dir,
):
    base = "http://127.0.0.1:9"
    settings = settings_for(data_dir, host_overrides={"catalog": base})
    hosts = HostTable.from_settings(settings)

    assert hosts.url("catalog", "/probe").startswith(base + "/probe"), (
        "the override did not replace the default address of its role"
    )
    official = hosts.url("site", "/probe")
    assert official.startswith("https://"), (
        "a role without an override lost its official https address"
    )
    assert not official.startswith(base), (
        "a role without an override was sent to another role's address"
    )
