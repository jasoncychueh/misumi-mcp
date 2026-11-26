"""設定載入：預設值、環境變數覆寫、只設定一個 auth 變數與鎖逾時下限的錯誤。"""

from __future__ import annotations

import sys

import pytest

from misumi_mcp.config import ConfigError, load_settings


@pytest.mark.case("T-56")
@pytest.mark.skipif(
    sys.platform != "win32",
    reason="the default data directory checked here is the Windows convention",
)
def test_default_data_dir_is_under_localappdata_on_windows(tmp_path):
    settings = load_settings({"LOCALAPPDATA": str(tmp_path)})

    assert settings.data_dir == tmp_path / "misumi-mcp"


@pytest.mark.case("T-56")
def test_default_timeouts_apply_when_no_environment_is_set(tmp_path):
    settings = load_settings({"MISUMI_MCP_DATA_DIR": str(tmp_path)})

    assert settings.http_connect_timeout_seconds == 10
    assert settings.http_total_timeout_seconds == 30
    assert settings.restore_timeout_seconds == 15
    assert settings.state_lock_timeout_seconds == 90
    assert settings.cad_timeout_seconds == 60
    # 沒有設定 auth 變數時，登入頁使用臨時埠與本機網址。
    assert settings.auth_bind_port is None
    assert settings.auth_base_url is None


@pytest.mark.case("T-56")
def test_environment_variables_override_the_matching_fields(tmp_path):
    env = {
        "MISUMI_MCP_DATA_DIR": str(tmp_path / "custom"),
        "MISUMI_MCP_HTTP_CONNECT_TIMEOUT_SECONDS": "3.5",
        "MISUMI_MCP_HOURLY_REQUEST_CAP": "42",
        "MISUMI_MCP_MIN_REQUEST_INTERVAL_SECONDS": "2",
        "MISUMI_MCP_AUTH_BIND_PORT": "8123",
        "MISUMI_MCP_AUTH_BASE_URL": "https://relay.example.test/misumi",
    }

    settings = load_settings(env)

    assert settings.data_dir == tmp_path / "custom"
    assert settings.http_connect_timeout_seconds == 3.5
    assert settings.hourly_request_cap == 42
    assert settings.min_request_interval_seconds == 2
    assert settings.auth_bind_port == 8123
    assert settings.auth_base_url == "https://relay.example.test/misumi"


@pytest.mark.case("T-56")
@pytest.mark.parametrize(
    "auth_env",
    [
        {"MISUMI_MCP_AUTH_BIND_PORT": "8123"},
        {"MISUMI_MCP_AUTH_BASE_URL": "https://relay.example.test"},
    ],
    ids=["bind-port-only", "base-url-only"],
)
def test_only_one_auth_variable_is_a_configuration_error(tmp_path, auth_env):
    with pytest.raises(ConfigError):
        load_settings({"MISUMI_MCP_DATA_DIR": str(tmp_path), **auth_env})


@pytest.mark.case("T-56")
def test_state_lock_timeout_must_exceed_two_request_budgets(tmp_path):
    # 下限是 2 × (http_total_timeout_seconds + min_request_interval_seconds) = 2 × (30 + 1) = 62。
    base = {
        "MISUMI_MCP_DATA_DIR": str(tmp_path),
        "MISUMI_MCP_MIN_REQUEST_INTERVAL_SECONDS": "1",
        "MISUMI_MCP_HTTP_TOTAL_TIMEOUT_SECONDS": "30",
    }

    with pytest.raises(ConfigError):
        load_settings({**base, "MISUMI_MCP_STATE_LOCK_TIMEOUT_SECONDS": "62"})

    accepted = load_settings({**base, "MISUMI_MCP_STATE_LOCK_TIMEOUT_SECONDS": "62.5"})
    assert accepted.state_lock_timeout_seconds == 62.5


@pytest.mark.case("T-152")
@pytest.mark.parametrize(
    "value",
    ["0", "-1", "1800.5", "1801"],
    ids=["zero", "negative", "just-over-maximum", "over-maximum"],
)
def test_cad_timeout_outside_the_allowed_range_is_a_configuration_error(tmp_path, value):
    with pytest.raises(ConfigError):
        load_settings(
            {"MISUMI_MCP_DATA_DIR": str(tmp_path), "MISUMI_MCP_CAD_TIMEOUT_SECONDS": value}
        )


@pytest.mark.case("T-152")
def test_cad_timeout_at_the_maximum_is_accepted(tmp_path):
    settings = load_settings(
        {"MISUMI_MCP_DATA_DIR": str(tmp_path), "MISUMI_MCP_CAD_TIMEOUT_SECONDS": "1800"}
    )

    assert settings.cad_timeout_seconds == 1800


# ---- MISUMI_MCP_DOWNLOADS_DIR ------------------------------------------------------


def test_downloads_stay_under_the_data_dir_when_no_downloads_dir_is_set(tmp_path):
    settings = load_settings({"MISUMI_MCP_DATA_DIR": str(tmp_path)})

    assert settings.downloads_dir == tmp_path / "downloads"


def test_downloads_dir_moves_only_the_downloads_and_keeps_the_state_in_the_data_dir(tmp_path):
    data, downloads = tmp_path / "data", tmp_path / "workspace" / "output" / "misumi"
    settings = load_settings(
        {"MISUMI_MCP_DATA_DIR": str(data), "MISUMI_MCP_DOWNLOADS_DIR": str(downloads)}
    )

    assert settings.downloads_dir == downloads
    assert settings.data_dir == data
    assert settings.session_path.parent == data
    assert settings.terms_path.parent == data
    assert settings.throttle_state_path.parent == data
    assert settings.locks_dir.parent == data


def test_a_relative_downloads_dir_is_made_absolute(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    settings = load_settings(
        {"MISUMI_MCP_DATA_DIR": str(tmp_path / "data"), "MISUMI_MCP_DOWNLOADS_DIR": "out"}
    )

    assert settings.downloads_dir.is_absolute()
    assert settings.downloads_dir == (tmp_path / "out").absolute()


def test_a_blank_downloads_dir_counts_as_unset(tmp_path):
    settings = load_settings(
        {"MISUMI_MCP_DATA_DIR": str(tmp_path), "MISUMI_MCP_DOWNLOADS_DIR": "   "}
    )

    assert settings.downloads_dir == tmp_path / "downloads"
