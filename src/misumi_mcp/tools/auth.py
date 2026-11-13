"""登入相關的 MCP 工具：login、logout、get_login_status。

agent 看不到密碼：`login` 只回傳本機登入頁的網址，帳密由真人在該頁輸入。也沒有任何工具
可以同意條款，條款只能由真人在登入頁勾選。
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from misumi_mcp.api.errors import MisumiMcpError
from misumi_mcp.auth import AuthSession, LoginPage, LoginPageUnavailable, LoginState, TermsStore
from misumi_mcp.config import StateBusy
from misumi_mcp.tools.errors import error_response

EXPIRED_UNCONFIRMED_MESSAGE = (
    "登入已過期，續期沒有完成（無法連到 MISUMI、逾時，或暫時被限速或封鎖），目前無法確認登入"
    "能否延續。可以稍後再呼叫 get_login_status，或請真人開啟 login_url 重新登入。"
)


def register_auth_tools(
    mcp: FastMCP, auth: AuthSession, terms: TermsStore, login_page: LoginPage
) -> None:
    """註冊 login、logout、get_login_status。

    條款的已同意與缺少清單由 `AuthSession.status()` 讀取 `terms`；工具本身不寫入條款。
    """

    @mcp.tool()
    async def login() -> dict:
        """取得 MISUMI 的登入頁網址，請真人開啟並登入。

        回傳本機登入頁的網址：請把網址交給真人，由真人在瀏覽器中輸入 MISUMI 的帳號與密碼，
        並視需要勾選 CAD 資料使用條款（下載 CAD 前需要）。這個工具不接受帳號或密碼，密碼
        不會經過你。已登入時，登入頁預設只顯示狀態，要補同意條款須按頁面上的「補同意條款」
        重新輸入帳密。真人登入成功後頁面可能會嘗試自動關閉，但瀏覽器不一定允許，是否登入
        成功請以 get_login_status 為準。
        """
        try:
            url = await login_page.ensure_started()
            status = await auth.status()
        except (MisumiMcpError, StateBusy) as exc:
            return error_response(exc)
        if status.logged_in:
            message = (
                "目前已經登入。如果要補同意 CAD 條款，請真人開啟這個網址，按頁面上的「補同意"
                "條款」，重新輸入 MISUMI 的帳號與密碼並勾選條款。完成後請呼叫 "
                "get_login_status 確認。"
            )
        else:
            message = (
                "請真人在瀏覽器開啟這個網址，輸入 MISUMI 的帳號與密碼登入；下載 CAD 前還需要"
                "勾選條款。登入成功後頁面可能會嘗試自動關閉，但不一定能關閉；請呼叫 "
                "get_login_status 確認是否已登入。"
            )
        return {"url": url, "message": message, "logged_in": status.logged_in}

    @mcp.tool()
    async def logout() -> dict:
        """登出 MISUMI：通知 MISUMI 並刪除本機保存的登入。

        之後的查詢以匿名身分進行（價格是定價，不是客戶價）。已同意的 CAD 條款會保留。
        """
        try:
            await auth.logout()
        except (MisumiMcpError, StateBusy) as exc:
            return error_response(exc)
        return {"logged_out": True}

    @mcp.tool()
    async def get_login_status() -> dict:
        """查看目前的登入狀態與 CAD 條款的同意情況。

        回傳是否已登入、登入的到期時間（ISO-8601 UTC）、已同意與尚未同意的條款（misumi_cad、
        cadenas、smc_eula）。登入到期或即將到期時，這個工具會先續期一次再回答，所以可能等待
        一次連線的時間。續期沒有完成（無法連到 MISUMI、逾時、暫時被限速或封鎖）而登入已過期
        時，logged_in 是 false，並有 reason（expired_unconfirmed）與 message 說明目前無法確認
        登入能否延續；可稍後再呼叫，或請真人開啟 login_url 重新登入。尚未登入或缺少條款時，
        login_url 是登入頁網址，請真人開啟並重新輸入帳號密碼、勾選缺少的條款；不需要時
        login_url 是 null。
        """
        try:
            status = await auth.status()
        except (MisumiMcpError, StateBusy) as exc:
            return error_response(exc)
        response: dict = {
            "logged_in": status.logged_in,
            "expires_at": status.expires_at.isoformat() if status.expires_at else None,
            "accepted_terms": sorted(t.value for t in status.accepted_terms),
            "missing_terms": sorted(t.value for t in status.missing_terms),
            "login_url": None,
        }
        if status.state is LoginState.EXPIRED_UNCONFIRMED:
            response["reason"] = "expired_unconfirmed"
            response["message"] = EXPIRED_UNCONFIRMED_MESSAGE
        if status.logged_in and not status.missing_terms:
            return response
        # 登入頁起不來時，狀態照樣回傳；錯誤只附在 message，不蓋掉狀態。
        try:
            response["login_url"] = await login_page.ensure_started()
        except LoginPageUnavailable as exc:
            response["message"] = response.get("message", "") + (
                f"本機登入頁無法啟動，所以沒有 login_url：{exc}。請確認 "
                "MISUMI_MCP_AUTH_BIND_PORT 指定的埠沒有被其他程式占用。"
            )
        return response
