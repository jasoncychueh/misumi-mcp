"""CAD 下載與可用性判斷的流程協調者。"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from misumi_mcp.api.client import HttpClient
from misumi_mcp.api.errors import ApiError, Blocked, MisumiMcpError, UpstreamError
from misumi_mcp.api.misumi import MisumiApi
from misumi_mcp.api.models import (
    CadInfo,
    CadLogEntry,
    CadRef,
    PartNumberQuery,
    PriceLine,
    SeriesSummary,
)
from misumi_mcp.auth import AuthSession, TermId, TermsStore
from misumi_mcp.cad.archive import DownloadArea
from misumi_mcp.cad.models import (
    AmbiguousSeries,
    CadAvailability,
    CadFormat,
    CadJob,
    CadStepFailed,
    Downloaded,
    ManualResult,
    ManualVerdict,
    PageLinkedError,
    PartIncomplete,
    PartMismatch,
    PartNotFound,
    StagedArchive,
    TermsMissing,
    ensure_same_part,
    manual_result,
    misumi_page_url,
)
from misumi_mcp.cad.registry import CadChoice, CadProvider, ProviderRegistry
from misumi_mcp.cad.steps import cad_step
from misumi_mcp.config import Clock, Settings, StateBusy

_log = logging.getLogger(__name__)

FetchInfo = Callable[[str], Awaitable[CadInfo]]


class CadService:
    """`download_cad` 與 CAD 可用性判斷的流程。

    `http` 只用來進入 `within(deadline)`；provider 自己持有它們需要的 client。
    """

    def __init__(
        self,
        api: MisumiApi,
        auth: AuthSession,
        terms: TermsStore,
        registry: ProviderRegistry,
        area: DownloadArea,
        http: HttpClient,
        settings: Settings,
        clock: Clock,
    ):
        self._api = api
        self._auth = auth
        self._terms = terms
        self._registry = registry
        self._area = area
        self._http = http
        self._timeout = settings.cad_timeout_seconds
        self._clock = clock

    # -- 下載 ------------------------------------------------------------------------

    async def download(
        self, part_number: str, fmt: CadFormat, series_code: str | None
    ) -> Downloaded | ManualResult:
        """下載完整型號的 CAD；無法自動下載時回 `ManualResult`。

        登入與 MISUMI 條款的檢查排在任何 CAD 服務請求之前。單一期限涵蓋解析型號到型號比對完成；
        `commit` 與下載紀錄不在期限內。
        """
        deadline = self._clock.monotonic() + self._timeout
        pn = part_number.strip()
        session = await self._auth.require_session()
        accepted = await self._terms.accepted(session.user_code)
        if TermId.MISUMI_CAD not in accepted:
            raise TermsMissing(frozenset({TermId.MISUMI_CAD}))

        async with self._http.within(deadline):
            series = await self._resolve_series(pn, series_code)
            cad_ids, has_3d = await self._resolve_part(pn, series)
            refs = {c: CadRef(pn, series.series_code, series.brand_code, c) for c in cad_ids}

            async def fetch(cad_id: str) -> CadInfo:
                return await self._auth.with_session(
                    lambda s: self._api.cad_download_info(refs[cad_id], s.token)
                )

            page_url = misumi_page_url(CadRef(pn, series.series_code, series.brand_code, ""))
            # 型號確定之後，對外的失敗附上商品頁網址，讓真人可以手動下載。
            with self._with_page_url(page_url):
                with cad_step(self._clock, "cad_info", None, pn):
                    choice = await self._choose(cad_ids, has_3d, fetch)
                if isinstance(choice, ManualVerdict):
                    _log.info("Manual verdict for %s: %s", pn, choice.reason.value)
                    return manual_result(
                        CadRef(
                            pn, series.series_code, series.brand_code, cad_ids[0] if cad_ids else ""
                        ),
                        choice,
                    )

                provider = choice.provider
                missing = provider.required_terms(choice.info) - accepted
                if missing:
                    raise TermsMissing(frozenset(missing))

                ref = refs[choice.cad_id]
                # 選擇期間 session 可能已經續期，job 要帶目前的 session，不是一開始取得的。
                current_session = await self._auth.require_session()
                work_dir = self._area.work_dir()
                try:
                    job = CadJob(ref, fmt, choice.info, current_session, work_dir, deadline)
                    with cad_step(self._clock, "generate", provider.name, pn):
                        generated = await provider.generate(job)
                    if isinstance(generated, ManualVerdict):
                        _log.info("Manual verdict for %s: %s", pn, generated.reason.value)
                        await self._area.discard(work_dir)
                        return manual_result(ref, generated)
                    staged = await self._stage(pn, fmt, generated.zip_path, generated.root_hint)
                    with cad_step(self._clock, "verify", provider.name, pn):
                        self._verify(pn, [*generated.evidence, *provider.file_evidence(staged)])
                except BaseException:
                    await self._area.discard(work_dir)
                    raise

        try:
            with cad_step(self._clock, "commit", provider.name, pn):
                downloaded = await self._area.commit(staged, provider=provider.name)
        except BaseException:
            await self._area.discard(staged)
            raise
        if provider.logs_download:
            await self._record_download(ref, series, fmt, choice.info, provider, downloaded)
        return downloaded

    @staticmethod
    @contextmanager
    def _with_page_url(page_url: str) -> Iterator[None]:
        try:
            yield
        except PageLinkedError as exc:
            # 產生者（provider、`DownloadArea`、型號比對）不知道型號頁，由這裡統一補上。
            if exc.misumi_url is None:
                exc.misumi_url = page_url
            raise
        except (Blocked, UpstreamError) as exc:
            raise CadStepFailed(exc, page_url) from exc

    async def _resolve_series(self, pn: str, series_code: str | None) -> SeriesSummary:
        candidates = await self._api.search_types(pn)
        if series_code:
            candidates = [s for s in candidates if s.series_code == series_code]
        if len(candidates) > 1:
            raise AmbiguousSeries(pn, tuple(candidates))
        if not candidates:
            raise PartNotFound(pn)
        return candidates[0]

    async def _resolve_part(self, pn: str, series: SeriesSummary) -> tuple[list[str], bool]:
        """完整型號的 `cadIdList` 與是否有 3D（匿名的型錄請求）。"""
        try:
            page = await self._api.search_part_numbers(
                PartNumberQuery(series.series_code, pn, {}), None
            )
        except ApiError as exc:
            if exc.code != "series_not_found":
                raise
            # 系列剛由型號搜尋找到，所以這個回應是「系列裡沒有這個型號」。
            raise PartNotFound(pn) from exc
        if not page.complete:
            raise PartIncomplete(pn, series.series_code)
        return list(page.cad_ids), any(p.has_3d for p in page.parts)

    async def _stage(
        self, pn: str, fmt: CadFormat, zip_path: Path, root_hint: str | None
    ) -> StagedArchive:
        with cad_step(self._clock, "stage", None, pn):
            return await self._area.stage(pn, fmt, zip_path, root_hint)

    @staticmethod
    def _verify(pn: str, evidence) -> None:
        try:
            ensure_same_part(pn, evidence)
        except PartMismatch:
            _log.warning("Part mismatch for %s", pn)
            raise

    async def _record_download(
        self,
        ref: CadRef,
        series: SeriesSummary,
        fmt: CadFormat,
        info: CadInfo,
        provider: CadProvider,
        downloaded: Downloaded,
    ) -> None:
        """寫入 MISUMI 的下載歷史。查價與寫入各自失敗只記 log，不影響下載結果。"""
        price, currency = None, ""
        try:
            line = PriceLine(ref.part_number, 1, ref.brand_code or None)
            quote = await self._auth.with_session(lambda s: self._api.check_price([line], s.token))
            price, currency = quote.lines[0], quote.currency
        except (MisumiMcpError, StateBusy) as exc:
            _log.warning("Could not look up the price for the download history: %s", exc)
        try:
            entry = CadLogEntry(
                ref=ref,
                series_name=series.series_name,
                brand_name=series.brand_name,
                image_url=series.image_url,
                section=provider.log_section,
                fmt_code=provider.log_format_code(fmt, info),
                prj_path=provider.log_prj_path(info),
                file_name=downloaded.zip_path.name,
                price=price,
                currency=currency,
            )
            await self._auth.with_session(lambda s: self._api.add_cad_log(entry, s.token))
        except (MisumiMcpError, StateBusy) as exc:
            _log.warning("Could not record the download history: %s", exc)

    # -- 可用性 ----------------------------------------------------------------------

    async def availability(self, refs: Sequence[CadRef], has_3d: bool) -> CadAvailability:
        """CAD 能否自動下載（預測）：與 `download` 同一個 `_choose`，用匿名的 `cad_preview`。

        不需要登入。`refs` 為空時不送請求，結果交給 `registry.choose` 的規則。CADENAS 的規則檔存
        不存在要到下載時才知道，所以下載時仍可能回 `no_rule_file`。
        """
        by_id = {ref.cad_id: ref for ref in refs}

        async def fetch(cad_id: str) -> CadInfo:
            return await self._api.cad_preview(by_id[cad_id])

        choice = await self._choose([ref.cad_id for ref in refs], has_3d, fetch)
        if isinstance(choice, ManualVerdict):
            return CadAvailability(False, None, choice.reason)
        return CadAvailability(True, choice.provider.name, None)

    # -- 共用的選擇流程 --------------------------------------------------------------

    async def _choose(self, cad_ids: Sequence[str], has_3d: bool, fetch: FetchInfo) -> CadChoice:
        """依 `cad_ids` 的順序取得 CAD 資訊，`registry.assess` 判定為支援時就停止，再交給 `choose`。

        提前停止不會改變結果：`choose` 取的是第一個支援的候選。沒有支援的候選時所有候選都已
        取得，`choose` 的其他規則看得到全部候選。
        """
        candidates: list[tuple[str, CadInfo]] = []
        for cad_id in cad_ids:
            info = await fetch(cad_id)
            candidates.append((cad_id, info))
            if not isinstance(self._registry.assess(info), ManualVerdict):
                break
        return self._registry.choose(candidates, has_3d)
