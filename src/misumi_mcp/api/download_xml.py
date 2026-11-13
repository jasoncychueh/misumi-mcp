"""CAD 服務 download.xml 的解析（CADENAS 與製造商 webassistant 共用）。"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar
from urllib.parse import quote, urlsplit, urlunsplit

from misumi_mcp.api.client import HttpClient, HttpRequest
from misumi_mcp.api.errors import UpstreamError
from misumi_mcp.api.parsing import host_of
from misumi_mcp.config import Clock

_log = logging.getLogger(__name__)

T = TypeVar("T")

# CAD 服務在產生請求（302）剛回來時，download.xml 與 zip 偶爾短暫回 404。
NOT_FOUND_ATTEMPTS = 3
NOT_FOUND_RETRY_SECONDS = 1.0


@dataclass(frozen=True)
class OrderPart:
    """download.xml 中的一個 `PART`。"""

    nb: str | None
    cad_format: str | None
    file_names: tuple[str, ...]
    root_file: str | None  # 第一個 `ROOT="1"` 的檔名


@dataclass(frozen=True)
class CadOrder:
    """download.xml 的解析結果。

    `message` 存在表示服務回報失敗；`message` 與 `zip_url` 都是 None 表示尚未完成。
    """

    zip_url: str | None
    message: str | None
    parts: tuple[OrderPart, ...]


class _RejectDoctype(ET.TreeBuilder):
    """含 DOCTYPE 的文件不解析：不處理實體宣告與展開。"""

    def doctype(self, name, pubid, system):
        raise ValueError("download.xml declares a DOCTYPE")


def parse_download_xml(body: bytes, xml_url: str) -> CadOrder:
    """解析 download.xml；zip 與 download.xml 在同一個目錄。

    文件不合法、含 DOCTYPE，或 `ZIPFILE` 不是單一檔名時 raise ValueError（訊息不含文件內容）。
    """
    parser = ET.XMLParser(target=_RejectDoctype())
    try:
        parser.feed(body)
        root = parser.close()
    except ET.ParseError as exc:
        raise ValueError("download.xml is not well-formed XML") from exc
    return CadOrder(
        zip_url=_zip_url(root, xml_url),
        message=_message(root),
        parts=tuple(_part(element) for element in root.iter("PART")),
    )


def _text(element: ET.Element | None) -> str | None:
    if element is None or element.text is None:
        return None
    return element.text.strip() or None


def _message(root: ET.Element) -> str | None:
    for element in root.iter("MESSAGE"):
        text = _text(element)
        if text is not None:
            return text
    return None


def _zip_url(root: ET.Element, xml_url: str) -> str | None:
    for element in root.iter("ZIPFILE"):
        name = _text(element)
        if name is None:
            continue
        if (
            name in (".", "..")
            or "/" in name
            or "\\" in name
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
        ):
            raise ValueError("ZIPFILE is not a single file name")
        parts = urlsplit(xml_url)
        directory = parts.path.rsplit("/", 1)[0]
        return urlunsplit(
            (parts.scheme, parts.netloc, f"{directory}/{quote(name, safe='')}", "", "")
        )
    return None


def _part(part: ET.Element) -> OrderPart:
    file_names: list[str] = []
    root_file: str | None = None
    for element in part.iter("FILENAME"):
        name = _text(element)
        if name is None:
            continue
        file_names.append(name)
        if root_file is None and element.get("ROOT") == "1":
            root_file = name
    return OrderPart(
        nb=_text(part.find(".//NB")),
        cad_format=_text(part.find(".//CADFORMAT")),
        file_names=tuple(file_names),
        root_file=root_file,
    )


async def fetch_download_xml(http: HttpClient, url: str) -> CadOrder:
    """GET `url` 並解析 download.xml；非 200 或不能解析時 `UpstreamError`。"""
    resp = await http.request(HttpRequest("GET", url))
    if resp.status != 200:
        raise UpstreamError(host_of(resp), resp.status, "unexpected status")
    try:
        return parse_download_xml(resp.body, url)
    except ValueError as exc:
        raise UpstreamError(host_of(resp), resp.status, f"unusable download.xml: {exc}") from exc


async def retry_not_found(
    clock: Clock,
    url: str,
    fetch: Callable[[], Awaitable[T]],
    *,
    deadline: float | None,
) -> T:
    """執行 `fetch`；只在 `UpstreamError` 的狀態是 404 時重試，其他例外照舊立即傳出。

    最多 `NOT_FOUND_ATTEMPTS` 次，每次重試前等 `NOT_FOUND_RETRY_SECONDS`。`deadline`（`Clock.monotonic`
    的時刻）不是 None 且下一次等待會超過它時不等待，直接 raise 這次的 404。`url` 只用於 log。
    """
    parts = urlsplit(url)
    retries = NOT_FOUND_ATTEMPTS - 1
    attempt = 0
    while True:
        try:
            return await fetch()
        except UpstreamError as exc:
            if exc.status != 404 or attempt >= retries:
                raise
            if deadline is not None and clock.monotonic() + NOT_FOUND_RETRY_SECONDS > deadline:
                raise
            attempt += 1
            _log.warning(
                "%s returned 404 for %s, retry %d of %d",
                parts.netloc,
                parts.path,
                attempt,
                retries,
            )
            await clock.sleep(NOT_FOUND_RETRY_SECONDS)
