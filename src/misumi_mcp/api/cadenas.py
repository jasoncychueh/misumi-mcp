"""MISUMI 自家 CADENAS（`cadSiteType` 1）的 HTTP 端點。

全部是匿名 GET：不送 Authorization、cookie、sessionId 或 userId。vars、`tblVars` 與零件字串
只出現在 query 中，這裡不記錄它們。
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from misumi_mcp.api import endpoints as ep
from misumi_mcp.api.client import HttpClient, HttpRequest, HttpResponse
from misumi_mcp.api.download_xml import CadOrder, fetch_download_xml
from misumi_mcp.api.endpoints import Host, HostTable
from misumi_mcp.api.errors import UpstreamError
from misumi_mcp.api.models import CadenasValidation, StaticFile
from misumi_mcp.api.parsing import host_of, json_object, resolve_redirect_target

_MAX_AGE = re.compile(r"max-age\s*=\s*(\d+)", re.IGNORECASE)
_REDIRECT = 302


class CadenasClient:
    """CADENAS 的規則靜態檔、`test.vbs`、`cgi2pview` 與 download.xml。不擁有 `http`。"""

    def __init__(self, http: HttpClient, hosts: HostTable):
        self._http = http
        self._hosts = hosts

    @property
    def host(self) -> str:
        """實際呼叫的主機（含埠），套用 `host_overrides` 之後。"""
        return urlsplit(self._hosts.url(Host.CADENAS, "/")).netloc.lower()

    async def fetch_static(self, path: str) -> StaticFile | None:
        """取規則靜態檔；404 回 None。`path` 以 `/` 開頭，可以帶網站的版本參數。"""
        resp = await self._http.request(HttpRequest("GET", self._hosts.url(Host.CADENAS, path)))
        if resp.status == 404:
            return None
        if resp.status != 200:
            raise UpstreamError(host_of(resp), resp.status, "unexpected status")
        return StaticFile(resp.text(), _max_age_seconds(resp.headers))

    async def validate_vars(self, prj: str, vars: Mapping[str, str]) -> CadenasValidation:
        """`test.vbs`：vars 轉成正規化的 `tblVars` 與 `LINA`。`prj` 不含開頭的 `/`。

        這裡只解析，不判斷 `prjOK` 與 `LINA` 的意義。
        """
        resp = await self._http.request(
            HttpRequest(
                "GET",
                self._hosts.url(Host.CADENAS, ep.CADENAS_VALIDATE_PATH),
                query=ep.cadenas_validate_query(prj, vars),
            )
        )
        if not 200 <= resp.status < 300:
            raise UpstreamError(host_of(resp), resp.status, "unexpected status")
        body = json_object(resp)
        if body is None:
            raise UpstreamError(host_of(resp), resp.status, "response is not a JSON object")
        prj_ok = _is_one(body.get("prjOK"))
        lina = body.get("LINA")
        return CadenasValidation(
            prj_ok=prj_ok,
            lina=lina if isinstance(lina, str) and lina else None,
            tbl_vars=_tbl_vars(resp, body) if prj_ok else {},
        )

    async def generate(self, part: str, format_code: str) -> str:
        """`cgi2pview` 產生 CAD；回傳 download.xml 的絕對網址（取自 302 `Location` 的 `xmlfile`）。"""
        resp = await self._http.request(
            HttpRequest(
                "GET",
                self._hosts.url(Host.CADENAS, ep.CADENAS_GENERATE_PATH),
                query=ep.cadenas_generate_query(part, format_code),
            )
        )
        if resp.status != _REDIRECT:
            raise UpstreamError(host_of(resp), resp.status, "generate did not redirect")
        return resolve_redirect_target(resp.location, "xmlfile", self._hosts, Host.CADENAS)

    async def download_xml(self, url: str) -> CadOrder:
        """取得並解析 download.xml；HTTP 200 的內容也可能是服務的錯誤（`message`）。"""
        return await fetch_download_xml(self._http, url)


def _max_age_seconds(headers: Mapping[str, str]) -> int | None:
    """`Cache-Control` 的 `max-age`；沒有、不是正整數，或同時有 `no-store`／`no-cache` 時 None。"""
    values = [value for name, value in headers.items() if name.lower() == "cache-control"]
    directives = [part.strip() for value in values for part in value.split(",")]
    if any(d.lower() in ("no-store", "no-cache") for d in directives):
        return None
    for directive in directives:
        match = _MAX_AGE.fullmatch(directive)
        if match and int(match.group(1)) > 0:
            return int(match.group(1))
    return None


def _is_one(value: object) -> bool:
    if isinstance(value, bool):
        return False
    return value == 1 or value == "1"


def _tbl_vars(resp: HttpResponse, body: dict[str, Any]) -> dict[str, str]:
    raw = body.get("tblVars")
    if not isinstance(raw, dict):
        raise UpstreamError(host_of(resp), resp.status, "tblVars is not an object")
    out: dict[str, str] = {}
    for key, value in raw.items():
        if isinstance(value, (list, dict)):
            raise UpstreamError(host_of(resp), resp.status, "tblVars holds a non-scalar value")
        out[key] = _js_string(value)
    return out


def _js_string(value: object) -> str:
    """與 JS 的 `String()` 相同的字串化：整數值不帶小數點，`null` 是空字串。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _js_float(value)
    return str(value)


def _js_float(value: float) -> str:
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    if value.is_integer() and abs(value) < 1e21:
        return str(int(value))
    text = repr(value)
    if "e" not in text:
        return text
    if 1e-6 <= abs(value) < 1e21:
        # Python 的 repr 較早改用指數，JS 在這個範圍仍寫成一般小數。
        return format(Decimal(text), "f")
    mantissa, _, exponent = text.partition("e")
    sign = "-" if int(exponent) < 0 else "+"
    return f"{mantissa.removesuffix('.0')}e{sign}{abs(int(exponent))}"
