"""CAD 測試共用的替身與組裝：可自動前進的時鐘、測試用 CadProvider、CAD 流程的組裝與假服務路由。

測試用 provider 實作 CadProvider 的七個成員。generate 把 tests/fakes/archives.py 產生的 zip 放進
job.work_dir，並可用注入的 HttpClient 對 CAD 服務主機（site 角色）送出請求。
catalog 角色的 CAD 路由（cad/preview、cad/download）由這裡登記；回應本文取自 tests/fixtures/。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from fakes import Built, http_get, make_auth_stack, make_token_store, settings_for
from fakes.archives import PAYLOAD, Entry, write_zip
from fakes.catalog import (
    PART_NUMBER_PATH,
    SERIES_PATH,
    TYPE_SEARCH_PATH,
    fixture_json,
    query_is,
    serve,
)
from fakes.clock import FakeClock
from fakes.misumi_auth import JSON_HEADERS, misumi_hosts
from fakes.upstream import FakeUpstream, RecordedRequest, Reply, read_fixture

CAD_PREVIEW_PATH = "/api/v1/cad/preview"
CAD_DOWNLOAD_PATH = "/api/v1/cad/download"

SFJ6_PART = "SFJ6-100"
SFJ6_SERIES = "110302634310"
SFJ6_BRAND = "MSM1"
ACCEPTED_AT = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)

DEFAULT_ENTRIES = (Entry(f"{SFJ6_PART}.sldprt"), Entry("notes.txt", PAYLOAD))


class AutoClock(FakeClock):
    """sleep() 立即推進時間、不等待測試推進，給會在重試或節流中等待的流程使用。

    hook(n) 在第 n 次 sleep 生效之前被呼叫，讓測試可以在重試之間改變外部狀態。
    sleeps 記錄每一次 sleep 的秒數。
    """

    def __init__(self, hook: Callable[[int], None] | None = None) -> None:
        super().__init__()
        self.hook = hook
        self.sleeps: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if self.hook is not None:
            self.hook(len(self.sleeps))
        if seconds > 0:
            self.advance(seconds)


class ScriptedProvider:
    """CadProvider 的測試實作。

    supports:      assess 收到 CadInfo 時是否判定為支援；不支援時回 ManualVerdict(manual_reason)。
    terms:         required_terms 回傳的條款。
    entries:       generate 寫入工作目錄的 zip 項目（預設是 SFJ6-100.sldprt 與 notes.txt）。
    evidence_part: download.xml 的型號證據；未給時用要求的型號。
    site_urls:     generate 途中依序送出的 GET 請求（經注入的 HttpClient，角色是 site）。
    jobs:          每次 generate 收到的 CadJob。
    """

    logs_download = False
    log_section = "TEST"

    def __init__(
        self,
        name: str,
        *,
        supports: Callable[[Any], bool] = lambda info: True,
        manual_reason: str = "unsupported_vendor",
        terms: Sequence[Any] = (),
        http: Any = None,
        site_urls: Sequence[str] = (),
        entries: Sequence[Entry] | None = None,
        evidence_part: str | None = None,
        root_hint: str | None = None,
    ) -> None:
        self.name = name
        self.supports = supports
        self.manual_reason = manual_reason
        self.terms = tuple(terms)
        self.http = http
        self.site_urls = tuple(site_urls)
        self.entries = tuple(entries) if entries is not None else DEFAULT_ENTRIES
        self.evidence_part = evidence_part
        self.root_hint = root_hint
        self.jobs: list[Any] = []

    def assess(self, info: Any) -> Any:
        from misumi_mcp.cad.models import ManualReason, ManualVerdict, Supported, vendor_url_from

        if self.supports(info):
            return Supported(provider=self.name)
        return ManualVerdict(
            reason=ManualReason(self.manual_reason),
            message=f"{self.name}: manual",
            vendor_url=vendor_url_from(info) if info.vendor_url else None,
        )

    def required_terms(self, info: Any) -> frozenset[Any]:
        return frozenset(self.terms)

    async def generate(self, job: Any) -> Any:
        from misumi_mcp.cad.models import GeneratedCad, PartEvidence

        self.jobs.append(job)
        zip_path = write_zip(job.work_dir / "download.zip", self.entries)
        for url in self.site_urls:
            await self.http.request(http_get(url))
        evidence = PartEvidence(
            source="download.xml NB", part_number=self.evidence_part or job.ref.part_number
        )
        return GeneratedCad(zip_path=zip_path, evidence=(evidence,), root_hint=self.root_hint)

    def file_evidence(self, staged: Any) -> list[Any]:
        from misumi_mcp.cad.models import PartEvidence

        return [PartEvidence(source="main file", part_number=staged.main_file.stem)]

    def log_format_code(self, fmt: Any, info: Any = None) -> str:
        return "SW" if fmt.value == "solidworks" else "STEP_AP214"

    def log_prj_path(self, info: Any) -> str:
        return ""


@dataclass
class CadRig:
    """一組完整的 CAD 流程元件，共用同一份設定、同一個時鐘與同一個 HttpClient。"""

    stack: Any  # AuthStack（登入、條款、api、http）
    area: Any  # DownloadArea
    registry: Any  # ProviderRegistry
    cad: Any  # CadService
    settings: Any
    clock: Any
    upstream: FakeUpstream  # catalog 角色的假服務（型錄與 CAD 資訊）
    site: FakeUpstream  # site 角色的假服務（CAD 服務主機）


def build_rig(
    built: Built,
    data_dir: Any,
    upstream: FakeUpstream,
    site: FakeUpstream,
    clock: Any,
    providers: Mapping[int, Any],
    **overrides: object,
) -> CadRig:
    """依正式的組裝順序建立 CAD 流程。providers 以 CadSiteType 的整數值為鍵。"""
    from misumi_mcp.api.models import CadSiteType
    from misumi_mcp.cad.archive import DownloadArea
    from misumi_mcp.cad.registry import ProviderRegistry
    from misumi_mcp.cad.service import CadService

    settings = settings_for(
        data_dir,
        host_overrides=misumi_hosts(upstream.url(""), site=site.url("")),
        **overrides,
    )
    stack = make_auth_stack(built, settings, clock)
    area = DownloadArea(settings, clock)
    registry = ProviderRegistry(
        {CadSiteType(site_type): provider for site_type, provider in providers.items()}
    )
    cad = CadService(
        stack.api, stack.auth, stack.terms, registry, area, stack.http, settings, clock
    )
    return CadRig(
        stack=stack,
        area=area,
        registry=registry,
        cad=cad,
        settings=settings,
        clock=clock,
        upstream=upstream,
        site=site,
    )


async def sign_in(rig: CadRig, *, terms: Sequence[str] = ("misumi_cad",)) -> None:
    """以 seed_session 寫入一筆有效 session（使用者代碼取自 auth_check_ok.json），並記錄指定的條款。"""
    from fakes.misumi_auth import CHECK_A
    from fakes.price import seed_logged_in
    from misumi_mcp.auth.terms import TermId

    await seed_logged_in(rig.stack, rig.clock)
    if terms:
        await rig.stack.terms.accept(
            CHECK_A["userCode"], {TermId(value) for value in terms}, ACCEPTED_AT
        )


def serve_json(upstream: FakeUpstream, path: str, body: Any, *, when: Any = None) -> None:
    """登記一條 GET 路由，回應為 body 的 JSON。"""
    upstream.route(
        "GET",
        path,
        Reply(status=200, body=json.dumps(body, ensure_ascii=False).encode(), headers=JSON_HEADERS),
        when=when,
    )


def cad_body(
    fixture: str = "cad_download_lhfrw4_d1_synthetic.json", **changes: Any
) -> dict[str, Any]:
    """讀取 CAD 資訊的 synthetic fixture，並替換指定的頂層欄位。"""
    body = fixture_json(fixture)
    body.update(changes)
    return body


def serve_catalog_for_sfj6(
    upstream: FakeUpstream,
    *,
    part_search: str = "part_number_search_sfj6_100.json",
    type_search: str = "type_search_sfj6_100.json",
    cad_ids: Sequence[str] = ("D2",),
    download: Mapping[str, Any] | str = "cad_download_lhfrw4_d1_synthetic.json",
    preview: str = "cad_preview_sfj6_100_d2.json",
) -> None:
    """登記 SFJ6-100 的型錄與 CAD 路由。

    cadIdList 以 cad_ids 取代錄製值；download 是以 cadId 為鍵的 CAD 資訊本文（或 fixture 檔名），
    沒有列在 cad_ids 中的 cadId 不會有路由。
    """
    serve(upstream, TYPE_SEARCH_PATH, type_search, when=query_is("partNumber", SFJ6_PART))
    body = fixture_json(part_search)
    body["cadIdList"] = list(cad_ids)
    serve_json(upstream, PART_NUMBER_PATH, body, when=query_is("partNumber", SFJ6_PART))
    for cad_id in cad_ids:
        payload = fixture_json(download) if isinstance(download, str) else download
        serve_json(upstream, CAD_DOWNLOAD_PATH, payload, when=query_is("cadId", cad_id))
    serve(upstream, CAD_PREVIEW_PATH, preview, when=query_is("cadId", cad_ids[0]))


def serve_series_detail_for_sfj6(upstream: FakeUpstream) -> None:
    """登記 SFJ6-100 系列的明細（型號列不帶品牌代碼時，取得系列的品牌代碼用）。"""
    serve(upstream, SERIES_PATH, "series_detail_sfj.json", when=query_is("field", "@detail"))


def advancing_reply(
    clock: FakeClock, seconds: float, fixture: str
) -> Callable[[RecordedRequest], Reply]:
    """回應時先把時鐘推進 seconds，再回傳 fixture 的本文。"""

    def reply(_record: RecordedRequest) -> Reply:
        clock.advance(seconds)
        return Reply(status=200, body=read_fixture(fixture), headers=JSON_HEADERS)

    return reply


async def read_stored_session(data_dir: str) -> tuple[str, str]:
    """子行程：以新的 TokenStore 讀出資料目錄中的 session，回傳 (session_id, refresh_token_hash)。"""
    settings = settings_for(Path(data_dir))
    store = make_token_store(Built(), settings)
    stored = await store.snapshot()
    assert stored is not None, "no session was persisted in the shared data directory"
    return stored.session_id, stored.refresh_token_hash
