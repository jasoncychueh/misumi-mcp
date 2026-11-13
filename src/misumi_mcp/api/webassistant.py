"""製造商 CAD 服務 webassistant（`cadSiteType` 2 的 SMC）的 HTTP 端點。

`resolve_part` 與 `generate` 是匿名的 form POST：不送 Authorization、cookie、sessionId 或
userId。零件字串與 HTML 本文只出現在 form body 與回應中，這裡不記錄它們。
"""

from __future__ import annotations

from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

from misumi_mcp.api import endpoints as ep
from misumi_mcp.api.client import HttpClient, HttpRequest
from misumi_mcp.api.download_xml import CadOrder, fetch_download_xml
from misumi_mcp.api.endpoints import Host, HostTable
from misumi_mcp.api.errors import UpstreamError
from misumi_mcp.api.models import WebAssistantEndpoint
from misumi_mcp.api.parsing import host_of, resolve_redirect_target

_REDIRECT = 302


class WebAssistantClient:
    """webassistant 的型號查詢、`cgi2pview` 與 download.xml。不擁有 `http`。"""

    def __init__(self, http: HttpClient, hosts: HostTable):
        self._http = http
        self._hosts = hosts

    @property
    def host(self) -> str:
        """實際呼叫的主機（含埠），套用 `host_overrides` 之後。"""
        return urlsplit(self._hosts.url(Host.WEBASSISTANTS, "/")).netloc.lower()

    async def resolve_part(self, endpoint: WebAssistantEndpoint, part_number: str) -> str | None:
        """型號換成零件字串（`varset` 解碼一次）；製造商不認得這個型號時回 None。

        client 不檢查零件字串的內容，型號的判斷在呼叫端。
        """
        resp = await self._http.request(
            HttpRequest(
                "POST",
                self._hosts.url(Host.WEBASSISTANTS, ep.WEBASSISTANT_RESOLVE_PATH),
                form=ep.webassistant_resolve_form(endpoint, part_number),
            )
        )
        if resp.status != 200:
            raise UpstreamError(host_of(resp), resp.status, "unexpected status")
        text = resp.text()
        if not text.strip():
            # 型號不存在時，伺服器回 HTTP 200 與空的本文。
            return None
        parser = _VarsetFinder()
        parser.feed(text)
        parser.close()
        # 只解碼一次：`+` 不是空白，解碼後的 `%` 序列也不再解第二次。
        part = unquote(parser.value) if parser.value else ""
        if not part:
            # 伺服器回了東西但不是預期的表單，是網站改版，不是型號不存在。
            raise UpstreamError(host_of(resp), resp.status, "webassistant response has no varset")
        return part

    async def generate(self, endpoint: WebAssistantEndpoint, part: str, format_code: str) -> str:
        """`cgi2pview` 產生 CAD；回傳 download.xml 的絕對網址（取自 302 `Location` 的 `xml`）。"""
        resp = await self._http.request(
            HttpRequest(
                "POST",
                self._hosts.url(Host.WEBASSISTANTS, ep.WEBASSISTANT_GENERATE_PATH),
                form=ep.webassistant_generate_form(endpoint, part, format_code),
            )
        )
        if resp.status != _REDIRECT:
            raise UpstreamError(host_of(resp), resp.status, "generate did not redirect")
        return resolve_redirect_target(resp.location, "xml", self._hosts, Host.WEBASSISTANTS)

    async def download_xml(self, url: str) -> CadOrder:
        """取得並解析 download.xml；HTTP 200 的內容也可能是服務的錯誤（`message`）或尚未完成。"""
        return await fetch_download_xml(self._http, url)


class _VarsetFinder(HTMLParser):
    """第一個 `name` 等於 `varset` 的 `<input>` 的 `value`（屬性值的 HTML 實體已還原）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._found = False
        self.value: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._found or tag != "input":
            return
        attributes = dict(attrs)
        if attributes.get("name") == "varset":
            self._found = True
            self.value = attributes.get("value")
