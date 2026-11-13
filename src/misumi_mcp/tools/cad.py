"""CAD 下載的 MCP 工具：download_cad。"""

from __future__ import annotations

from typing import Literal

from mcp.server.fastmcp import FastMCP

from misumi_mcp.api.errors import MisumiMcpError
from misumi_mcp.auth import LoginPage, LoginPageUnavailable
from misumi_mcp.cad.models import CadFormat, Downloaded, ManualResult, TermsMissing
from misumi_mcp.cad.service import CadService
from misumi_mcp.config import StateBusy
from misumi_mcp.tools.errors import error_response


def _downloaded_response(result: Downloaded) -> dict:
    return {
        "status": "downloaded",
        "provider": result.provider,
        "format": result.fmt.value,
        "main_file": str(result.main_file),
        "files": [str(path) for path in result.files],
        "zip_path": str(result.zip_path),
        "part_number": result.part_number,
    }


def _manual_response(result: ManualResult) -> dict:
    return {
        "status": "manual",
        "reason": result.reason.value,
        "message": result.message,
        "misumi_url": result.misumi_url,
        "vendor_url": result.vendor_url,
    }


def register_cad_tools(mcp: FastMCP, cad: CadService, login_page: LoginPage) -> None:
    """註冊 download_cad。"""

    async def terms_missing_response(exc: TermsMissing) -> dict:
        """條款缺少的錯誤加上登入頁網址；`error_response` 不能啟動登入頁，所以在這裡補。"""
        response = error_response(exc)
        try:
            response["login_url"] = await login_page.ensure_started()
        except LoginPageUnavailable as unavailable:
            response["error"] += (
                f" 另外，本機登入頁無法啟動（{unavailable}），所以沒有 login_url：請確認 "
                "MISUMI_MCP_AUTH_BIND_PORT 指定的埠沒有被其他程式占用，或不指定埠後重新啟動。"
            )
        return response

    @mcp.tool()
    async def download_cad(
        part_number: str,
        format: Literal["solidworks", "step_ap214"] = "solidworks",
        series_code: str | None = None,
    ) -> dict:
        """下載完整型號的 3D CAD 檔到本機，回傳檔案路徑。

        part_number 是完整型號（用 resolve_part_number 取得；不是完整型號時回
        part_incomplete）。format 是 solidworks（預設，SolidWorks 原生檔）或 step_ap214。
        型號屬於多個系列時回 ambiguous_series 與 series_candidates，請以 series_code 指定其中
        一個。需要先 login，並且真人已在登入頁勾選要用到的 CAD 條款，否則回錯誤與
        missing_terms、login_url。

        成功時 status 是 downloaded：main_file 是主檔（組合件是 .sldasm，否則是 .sldprt 或
        .stp）的絕對路徑，files 是所有解出的檔案，zip_path 是原始 zip，provider 是產生 CAD 的
        服務。路徑只在執行這個 server 的機器上有效。無法自動下載時 status 是 manual：reason
        是原因，message 說明，misumi_url 與 vendor_url（已知時）是給真人手動下載的網址，請轉
        告真人，不要嘗試其他方式取得。檔案被其他程式（例如 SolidWorks）開著時回 path 與請真人
        關閉的錯誤。
        """
        pn = part_number.strip()
        if not pn:
            return {"error": "part_number 不可以是空的。"}
        try:
            result = await cad.download(pn, CadFormat(format), (series_code or "").strip() or None)
        except TermsMissing as exc:
            return await terms_missing_response(exc)
        except (MisumiMcpError, StateBusy) as exc:
            return error_response(exc)
        if isinstance(result, ManualResult):
            return _manual_response(result)
        return _downloaded_response(result)
