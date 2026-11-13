"""主進入點：只設定一個 auth 環境變數時，以非零狀態結束並說明兩個變數要一起設定。"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

AUTH_VARIABLES = ("MISUMI_MCP_AUTH_BIND_PORT", "MISUMI_MCP_AUTH_BASE_URL")
RUN_SNIPPET = "from misumi_mcp.main import run; run()"


@pytest.mark.case("T-101")
@pytest.mark.parametrize("only_set", AUTH_VARIABLES, ids=["bind-port-only", "base-url-only"])
def test_only_one_auth_variable_exits_nonzero_and_names_both(tmp_path, only_set):
    # 去掉繼承來的 MISUMI_MCP_* 設定，只保留這個測試要的那一個。
    env = {key: value for key, value in os.environ.items() if not key.startswith("MISUMI_MCP_")}
    env["MISUMI_MCP_DATA_DIR"] = str(tmp_path / "data")
    env[only_set] = "8123" if only_set == AUTH_VARIABLES[0] else "https://relay.example.test"

    completed = subprocess.run(
        [sys.executable, "-c", RUN_SNIPPET],
        env=env,
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,  # 萬一設定檢查失敗後仍進入 stdio，會立即讀到 EOF，不會卡住
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )

    assert completed.returncode != 0, f"expected a non-zero exit; stderr was: {completed.stderr}"
    for name in AUTH_VARIABLES:
        assert name in completed.stderr, f"stderr does not name {name}: {completed.stderr}"
