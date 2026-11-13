"""webassistants 角色的替身，與 SMC（WEB2CAD）的完整組裝。

假服務提供：resolve_part 的表單回應（依 orderno 回錄下的 HTML；未知型號回 0 位元組）、
cgi2pview 的 302（Location 的 xml 參數指向假服務上的 download.xml）、download.xml 與 zip。
所有請求都會被記錄。CAD 流程的完整組裝（RapidDesign、CADENAS、SMC 三個 provider 共用一份
設定與一個 CadService）也放在這裡，因為 8.5 的下載案例同時需要三者。
正式類別都在函式內才匯入，與其他 fakes 模組相同。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import parse_qs, quote

import pytest_asyncio

from fakes import Built, make_auth_stack, settings_for
from fakes.archives import Entry, write_zip
from fakes.cad_provider import ACCEPTED_AT, CAD_DOWNLOAD_PATH, AutoClock, serve_json
from fakes.cadenas import CadenasFake
from fakes.catalog import PART_NUMBER_PATH, TYPE_SEARCH_PATH, fixture_json, query_is, serve
from fakes.misumi_auth import CHECK_A, misumi_hosts
from fakes.price import seed_logged_in
from fakes.rapiddesign import RapidDesignRoutes
from fakes.upstream import FakeUpstream, RecordedRequest, Reply, read_fixture

RESOLVE_PATH = "/cgi-bin/vbshtmlcgi.exe"
GENERATE_PATH = "/cgi-bin/cgi2pview.exe"
EVALXML_PATH = "/23d-libs/smc_jp_assistant/webassistant/evalxml.html"
ORDER_NO = "900000002"
ORDER_DIR = f"/partserver/preview/{ORDER_NO}"
XML_PATH = ORDER_DIR + "/download.xml"
ZIP_NAME = f"PARTserver{ORDER_NO}.zip"
ZIP_PATH = f"{ORDER_DIR}/{ZIP_NAME}"
HTML_HEADERS = {"Content-Type": "text/html; charset=utf-8"}
TEXT_HEADERS = {"Content-Type": "text/plain; charset=utf-8"}
XML_HEADERS = {"Content-Type": "application/xml; charset=utf-8"}
ZIP_HEADERS = {"Content-Type": "application/zip"}

SMC_CONTRACT_SCRIPT = "$CADENAS_DATA/23d-libs/smc_jp_assistant/entry.vbb"
SMC_CNAME = "smc_jp"
SMC_SERVER_TYPE = "SUPPLIER_EXTERNAL_smc_jp"
SMC_SOLIDWORKS = "SOLIDWORKS"
SMC_STEP = "STEP-2.14a"

# 三個錄下的 resolve_part 回應對應的型號（facts §5.6.7 的樣本）。
RECORDED_RESOLVE = {
    "CXSL6-10": "webassistant_resolve_cxsl6_10.html",
    "KQ2L01-34AP": "webassistant_resolve_kq2l01_34ap.html",
    "CDM2B32-100TZ": "webassistant_resolve_cdm2b32_100tz.html",
}
NOT_FOUND_RESOLVE = "webassistant_resolve_not_found.html"

CXSL_SW_ENTRIES = (
    Entry("SOLIDWORKS/CXSL6-10(0_0_0).sldasm"),
    Entry("SOLIDWORKS/CXSL610-10(0_0)_BODY.sldprt"),
    Entry("SOLIDWORKS/CXSL610-10(0_0)_ROD.sldprt"),
    Entry("readme-and-terms-of-use-3d-cad-models.txt"),
)
KQ2_SW_ENTRIES = (
    Entry("SOLIDWORKS/KQ2L01-34AP.sldprt"),
    Entry("readme-and-terms-of-use-3d-cad-models.txt"),
)
CDM2_STEP_ENTRIES = (
    Entry("STEP-2.14a/CDM2B32-100TZ(0_0).stp"),
    Entry("readme-and-terms-of-use-3d-cad-models.txt"),
)
SERIES_BY_PART = {"CXSL6-10": "110300900101", "KQ2L01-34AP": "110300900102"}
KEY_BY_PART = {"CXSL6-10": "cxsl6_10", "KQ2L01-34AP": "kq2l01_34ap"}


def evalxml_location(xml_url: str) -> str:
    """cgi2pview 的 302 Location：相對網址，xml 參數是 download.xml 的網址（已 URL 編碼）。"""
    return f"{EVALXML_PATH}?xml={quote(xml_url, safe='')}"


class WebAssistantFake:
    """webassistants 角色的替身路由。後登記的路由先被比對，所以測試可以覆寫任何一條。"""

    def __init__(self, server: FakeUpstream, scratch: Path) -> None:
        self.server = server
        self._scratch = scratch
        self._orders = 0
        self.resolve_bodies: dict[str, bytes] = {
            part: read_fixture(name) for part, name in RECORDED_RESOLVE.items()
        }
        self.not_found = read_fixture(NOT_FOUND_RESOLVE)
        server.route_fn("POST", RESOLVE_PATH, self._resolve)
        server.route(
            "POST",
            GENERATE_PATH,
            Reply(status=302, headers={"Location": evalxml_location(server.url(XML_PATH))}),
        )
        self.serve_order_sequence(
            [read_fixture("webassistant_download_cxsl6_10_solidworks_synthetic.xml")],
            CXSL_SW_ENTRIES,
        )

    def _resolve(self, record: RecordedRequest) -> Reply:
        orderno = parse_qs(record.body.decode("utf-8"), keep_blank_values=True).get(
            "orderno", [""]
        )[0]
        body = self.resolve_bodies.get(orderno)
        if body is None:
            return Reply(status=200, body=self.not_found, headers=TEXT_HEADERS)
        return Reply(status=200, body=body, headers=HTML_HEADERS)

    def set_resolve(self, part: str, body: bytes) -> None:
        self.resolve_bodies[part] = body

    def answer_resolve(self, reply: Reply) -> None:
        """resolve_part 的所有回應都改成 reply（例如 500 或沒有 varset 的 HTML）。"""
        self.server.route("POST", RESOLVE_PATH, reply)

    def answer_generate(self, reply: Reply) -> None:
        self.server.route("POST", GENERATE_PATH, reply)

    def not_found_first(self, path: str, count: int) -> None:
        """path（download.xml 或 zip）的前 count 次 GET 回 404，之後回到原本登記的回應。

        後登記的路由先被比對；謂詞計數，用完後回 False，替身改用原本的路由。
        """
        remaining = [count]

        def first_attempts(_record: RecordedRequest) -> bool:
            if remaining[0] > 0:
                remaining[0] -= 1
                return True
            return False

        self.server.route(
            "GET",
            path,
            Reply(status=404, body=b"<html>not found</html>", headers=HTML_HEADERS),
            when=first_attempts,
        )

    def serve_order_sequence(
        self, bodies: Sequence[bytes], zip_entries: Sequence[Entry] | None = None
    ) -> None:
        """download.xml 依序回傳 bodies（最後一個重複）；zip_entries 不為 None 時同時提供 zip。"""
        queue = list(bodies)

        def reply(_record: RecordedRequest) -> Reply:
            body = queue.pop(0) if len(queue) > 1 else queue[0]
            return Reply(status=200, body=body, headers=XML_HEADERS)

        self.server.route_fn("GET", XML_PATH, reply)
        if zip_entries is None:
            return
        self._orders += 1
        zip_file = write_zip(self._scratch / f"order-{self._orders}" / ZIP_NAME, zip_entries)
        self.server.route(
            "GET",
            ZIP_PATH,
            Reply(status=200, body=zip_file.read_bytes(), headers=ZIP_HEADERS),
        )

    def serve_order(self, xml: bytes, zip_entries: Sequence[Entry] | None = None) -> None:
        self.serve_order_sequence([xml], zip_entries)

    def xml_url(self) -> str:
        return self.server.url(XML_PATH)

    def zip_url(self) -> str:
        return self.server.url(ZIP_PATH)

    def requests(self, path: str | None = None, method: str | None = None) -> list[RecordedRequest]:
        return self.server.requests(path, method)

    def count(self, path: str | None = None) -> int:
        return self.server.count(path)

    def forms(self, path: str) -> list[dict[str, str]]:
        """送到 path 的 form 請求，每筆解析成 {欄位: 值}（同名欄位取第一個值）。"""
        return [
            {
                key: values[0]
                for key, values in parse_qs(
                    record.body.decode("utf-8"), keep_blank_values=True
                ).items()
            }
            for record in self.server.requests(path, "POST")
        ]


@dataclass
class CadWorld:
    """CAD 流程的完整組裝：假服務（目錄、CAD 服務主機、CADENAS、webassistants、zip 主機）與正式元件。"""

    built: Built
    data_dir: Path
    clock: AutoClock
    scratch: Path
    catalog: FakeUpstream
    site: FakeUpstream
    zip_host: FakeUpstream
    cadenas_server: FakeUpstream
    cadenas: CadenasFake
    wa_server: FakeUpstream
    wa: WebAssistantFake
    rd_routes: RapidDesignRoutes
    settings: Any
    stack: Any
    area: Any
    rules: Any
    rd_provider: Any
    cadenas_provider: Any
    web_client: Any
    web_provider: Any
    cad: Any
    servers: list[FakeUpstream] = field(default_factory=list, repr=False)

    def cad_service_hosts(self) -> dict[str, FakeUpstream]:
        """CAD 服務主機的替身（不含型錄）；「沒有收到請求」的斷言以這些為準。"""
        return {"site": self.site, "cadenas": self.cadenas_server, "webassistants": self.wa_server}

    def cad_service_request_total(self) -> int:
        return sum(server.count() for server in self.cad_service_hosts().values())


async def open_world(
    built: Built,
    data_dir: Path,
    scratch: Path,
    *,
    engine_module: str | None = None,
    **overrides: object,
) -> CadWorld:
    """啟動所有替身伺服器並組裝 CAD 流程。engine_module 不為 None 時 RuleEvaluator 以不存在的引擎模組建立。"""
    from misumi_mcp.api.cadenas import CadenasClient
    from misumi_mcp.api.endpoints import HostTable
    from misumi_mcp.api.models import CadSiteType
    from misumi_mcp.api.rapiddesign import RapidDesignClient
    from misumi_mcp.api.webassistant import WebAssistantClient
    from misumi_mcp.cad.archive import DownloadArea
    from misumi_mcp.cad.providers.cadenas import CadenasProvider, CadenasRuleCache
    from misumi_mcp.cad.providers.rapiddesign import RapidDesignProvider
    from misumi_mcp.cad.providers.web2cad import Web2CadProvider
    from misumi_mcp.cad.registry import ProviderRegistry
    from misumi_mcp.cad.rules import RuleEvaluator
    from misumi_mcp.cad.service import CadService

    clock = AutoClock()
    names = ("catalog", "site", "zip_host", "cadenas_server", "wa_server")
    servers = {name: FakeUpstream(clock=clock) for name in names}
    for server in servers.values():
        await server.start()
    try:
        catalog = servers["catalog"]
        site = servers["site"]
        cadenas_server = servers["cadenas_server"]
        wa_server = servers["wa_server"]
        settings = settings_for(
            data_dir,
            host_overrides=misumi_hosts(
                catalog.url(""),
                site=site.url(""),
                cadenas=cadenas_server.url(""),
                webassistants=wa_server.url(""),
            ),
            **overrides,
        )
        stack = make_auth_stack(built, settings, clock)
        hosts = HostTable.from_settings(settings)
        cadenas_fake = CadenasFake(cadenas_server, scratch / "cadenas")
        wa_fake = WebAssistantFake(wa_server, scratch / "webassistant")
        rd_routes = RapidDesignRoutes(site)
        rd_provider = RapidDesignProvider(
            RapidDesignClient(http=stack.http, hosts=hosts), stack.http, clock
        )
        cad_client = CadenasClient(http=stack.http, hosts=hosts)
        rules = (
            RuleEvaluator(settings)
            if engine_module is None
            else RuleEvaluator(settings, engine_module=engine_module)
        )
        cadenas_provider_obj = CadenasProvider(
            cad_client, CadenasRuleCache(cad_client, clock), rules, stack.http, clock
        )
        web_client = WebAssistantClient(http=stack.http, hosts=hosts)
        web_provider = Web2CadProvider(web_client, stack.http, clock)
        area = DownloadArea(settings, clock)
        registry = ProviderRegistry(
            {
                CadSiteType(7): rd_provider,
                CadSiteType(1): cadenas_provider_obj,
                CadSiteType(2): web_provider,
            }
        )
        cad = CadService(
            stack.api, stack.auth, stack.terms, registry, area, stack.http, settings, clock
        )
    except Exception:
        for server in servers.values():
            await server.stop()
        raise
    return CadWorld(
        built=built,
        data_dir=data_dir,
        clock=clock,
        scratch=scratch,
        catalog=catalog,
        site=site,
        zip_host=servers["zip_host"],
        cadenas_server=cadenas_server,
        cadenas=cadenas_fake,
        wa_server=wa_server,
        wa=wa_fake,
        rd_routes=rd_routes,
        settings=settings,
        stack=stack,
        area=area,
        rules=rules,
        rd_provider=rd_provider,
        cadenas_provider=cadenas_provider_obj,
        web_client=web_client,
        web_provider=web_provider,
        cad=cad,
        servers=list(servers.values()),
    )


async def close_world(world: CadWorld) -> None:
    for server in world.servers:
        await server.stop()


async def sign_in(world: CadWorld, terms: Sequence[Any] = ()) -> None:
    """寫入一筆有效 session；terms 給的條款以同一個使用者代碼記錄為已同意。"""
    from misumi_mcp.auth.terms import TermId

    await seed_logged_in(world.stack, world.clock)
    if terms:
        await world.stack.terms.accept(
            CHECK_A["userCode"], {TermId(term) for term in terms}, ACCEPTED_AT
        )


def serve_smc_catalog(catalog: FakeUpstream, part: str) -> None:
    """SMC 型號的型錄與 CAD 資訊路由（型號與系列由 fixture 衍生，系列代碼是虛構的）。"""
    key = KEY_BY_PART[part]
    serve(
        catalog,
        TYPE_SEARCH_PATH,
        f"type_search_{key}_synthetic.json",
        when=query_is("partNumber", part),
    )
    serve(
        catalog,
        PART_NUMBER_PATH,
        f"part_number_search_{key}_synthetic.json",
        when=query_is("partNumber", part),
    )
    serve_json(
        catalog,
        CAD_DOWNLOAD_PATH,
        fixture_json(f"cad_download_{key}_synthetic.json"),
        when=lambda record: record.query.get("partNumber") == part,
    )


def override_cad_download(catalog: FakeUpstream, part: str, body: dict[str, Any]) -> None:
    """同一個型號的 cad/download 改成 body（後登記的路由先被比對）。"""
    serve_json(
        catalog,
        CAD_DOWNLOAD_PATH,
        body,
        when=lambda record: record.query.get("partNumber") == part,
    )


def smc_cad_body(
    part: str, *, vendor_url: str | None = None, firm: str = "smc_jp"
) -> dict[str, Any]:
    """cad/download 的 SMC 本文（登入後的實際形狀）。

    預設由 cad_download_<型號>_synthetic.json 取得：parameterMap 帶 firmId 與 web2cadUrl，不帶 firm 與 prj，
    頂層沒有 web2cadUrl。可替換 vendor_url（parameterMap 的 web2cadUrl）與 firm（parameterMap 的 firmId）。
    """
    body = copy.deepcopy(fixture_json(f"cad_download_{KEY_BY_PART[part]}_synthetic.json"))
    for info in body["dynamic3DCadList"]:
        parameters = info["parameterMap"]
        if vendor_url is not None:
            parameters["web2cadUrl"] = vendor_url
        parameters["firmId"] = firm
        parameters.pop("firm", None)
        parameters.pop("prj", None)
    return body


def vendor_url_for(host: str, *, part: str = "CXSL6-10") -> str:
    """製造商網址：指定主機，query 的 info 是型號（允許清單內的參數與 vonaid、LogID 之類的身分參數並存）。"""
    return f"https://{host}/23d-libs/index.html?info={quote(part, safe='')}&vonaid=FAKE-VONA&LogID=FAKE-LOG"


async def make_web_job(
    world: CadWorld, fmt: Any, info: Any, part: str, *, deadline: float | None = None
) -> Any:
    """以有效的 session 建立 CadJob，直接交給 Web2CadProvider 使用（不經 CadService）。

    deadline 未給時為受控時鐘之後 1000 秒。
    """
    from misumi_mcp.api.models import CadRef
    from misumi_mcp.cad.models import CadJob

    await seed_logged_in(world.stack, world.clock)
    session = await world.stack.auth.require_session()
    work_dir = world.area.work_dir()
    work_dir.mkdir(parents=True, exist_ok=True)
    limit = deadline if deadline is not None else world.clock.monotonic() + 1000.0
    return CadJob(
        ref=CadRef(
            part_number=part,
            series_code=SERIES_BY_PART.get(part, "110300900199"),
            brand_code="MSM1",
            cad_id="D1",
        ),
        fmt=fmt,
        info=info,
        session=session,
        work_dir=work_dir,
        deadline=limit,
    )


@pytest_asyncio.fixture(name="world")
async def world_fixture(built: Built, data_dir: Path, tmp_path: Path):
    """CAD 流程的完整替身世界（fixture 名稱是 world）；測試結束時停止所有替身伺服器。測試模組以 import 取得它。"""
    current = await open_world(built, data_dir, tmp_path / "scratch")
    try:
        yield current
    finally:
        await close_world(current)
