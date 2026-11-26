"""`downloads/` 的唯一寫入者：安全解壓、主檔選擇、原子就位。"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import stat
import uuid
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from misumi_mcp.api.errors import UpstreamError
from misumi_mcp.cad.models import (
    WINDOWS_RESERVED_NAMES,
    ArchiveError,
    CadFormat,
    DownloadDirUnwritable,
    Downloaded,
    StagedArchive,
    TargetInUse,
    part_dir_name,
)
from misumi_mcp.config import (
    ZIP_MAX_FILE_COUNT,
    ZIP_MAX_TOTAL_BYTES,
    Clock,
    ProcessLock,
    Settings,
)

_log = logging.getLogger(__name__)

# `PermissionError`（檔案被 SolidWorks 開著、被防毒軟體掃描中）時換名的重試等待（秒）。
RENAME_RETRY_DELAYS = (0.2, 0.4, 0.8, 1.6)
# `.work/` 中超過這麼久沒有修改的目錄一定屬於已結束的行程（單次下載有 `cad_timeout_seconds`）。
STALE_WORK_SECONDS = 3600
SUPERSEDED_SUFFIX = ".superseded"

_COPY_CHUNK_BYTES = 256 * 1024
_CONTENT_DIR = "content"
_WINDOWS_ILLEGAL_CHARS = frozenset('<>:"\\|?*')
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")
_SOLIDWORKS_ASSEMBLY = (".sldasm",)
_SOLIDWORKS_PART = (".sldprt",)
_STEP_SUFFIXES = (".stp", ".step")


class DownloadArea:
    """`downloads/` 的唯一寫入者。

    最終位置是 `downloads/<part_dir_name(型號)>/<fmt.value>/`，內含解出的檔案與原 zip。
    """

    def __init__(
        self,
        settings: Settings,
        clock: Clock,
        *,
        max_total_bytes: int = ZIP_MAX_TOTAL_BYTES,
        max_files: int = ZIP_MAX_FILE_COUNT,
    ):
        self._root = settings.downloads_dir.absolute()
        self._work_root = self._root / ".work"
        self._orphan_root = self._root / ".orphaned"
        self._locks_dir = settings.locks_dir
        self._lock_timeout = settings.state_lock_timeout_seconds
        self._clock = clock
        self._max_total_bytes = max_total_bytes
        self._max_files = max_files
        # 同一個目標的行程內排隊靠同一個 ProcessLock 物件的 asyncio lock，所以每個目標只建一個。
        self._target_locks: dict[str, ProcessLock] = {}

    # -- 工作目錄 ------------------------------------------------------------------

    def work_dir(self) -> Path:
        """新的工作目錄 `downloads/.work/<pid>-<uuid>/`，provider 把 zip 放在這裡。"""
        path = self._work_root / f"{os.getpid()}-{uuid.uuid4().hex}"
        try:
            path.mkdir(parents=True)
        except OSError as exc:
            _log.warning("Download directory %s is not writable: %s", self._root, exc)
            raise DownloadDirUnwritable(self._root, exc.strerror or type(exc).__name__) from exc
        return path

    async def discard(self, staged_or_work: StagedArchive | Path) -> None:
        """丟棄工作目錄；不影響既有的最終目錄。只刪除 `.work/` 之內的目錄，已不存在也不是錯誤。"""
        target = (
            staged_or_work.work_dir
            if isinstance(staged_or_work, StagedArchive)
            else Path(staged_or_work)
        )
        work = self._work_dir_of(target)
        if work is None:
            _log.warning("Refusing to discard a directory outside the work area")
            return
        await self._remove_quietly(work)

    def sweep_stale_work(self) -> None:
        """啟動時清理。

        `.work/` 只刪除最後修改超過 1 小時的目錄，絕不清空整個 `.work/`（較新的可能屬於另一個
        行程）。`.orphaned/` 只刪除旁邊有 `.superseded` 標記檔的目錄，刪完再刪標記檔；沒有標記
        的目錄是換回失敗時保留的完整舊版本，一律不碰。刪除失敗（被鎖住）就跳過。
        """
        self._sweep_work()
        self._sweep_orphaned()

    # -- stage -----------------------------------------------------------------------

    async def stage(
        self, part_number: str, fmt: CadFormat, zip_path: Path, root_hint: str | None
    ) -> StagedArchive:
        """在工作目錄解壓並選出主檔；壓縮檔不安全或選不出主檔時 `ArchiveError`。

        原 zip 解壓後移進內容目錄，之後 `commit` 把整個內容目錄換成最終目錄。
        """
        zip_path = Path(zip_path).absolute()
        work = self._work_dir_of(zip_path)
        if work is None:
            raise ValueError("the zip must be inside the directory returned by work_dir()")
        extract_dir = work / _CONTENT_DIR
        files = await asyncio.to_thread(self._extract, zip_path, extract_dir)
        main = _select_main_file(files, extract_dir, fmt, root_hint)
        final_zip = extract_dir / zip_path.name
        os.replace(zip_path, final_zip)
        return StagedArchive(
            part_number=part_number,
            fmt=fmt,
            work_dir=work,
            zip_path=final_zip,
            extract_dir=extract_dir,
            main_file=main,
            files=tuple(extract_dir / rel for rel in files),
        )

    def _extract(self, zip_path: Path, extract_dir: Path) -> list[Path]:
        """安全解壓，回傳解出的檔案（相對路徑，已排序）。名稱先全部檢查過才寫入第一個位元組。"""
        if extract_dir.exists():
            shutil.rmtree(extract_dir)
        try:
            with zipfile.ZipFile(zip_path) as archive:
                entries = archive.infolist()
                names = self._validated_entries(entries, zip_path.name)
                extract_dir.mkdir(parents=True)
                return self._write_entries(archive, names, extract_dir)
        except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError) as exc:
            raise ArchiveError(f"壓縮檔損毀、加密或使用不支援的壓縮方式：{exc}") from exc
        except OSError as exc:
            raise ArchiveError(f"壓縮檔無法在本機解出：{exc}") from exc

    def _validated_entries(
        self, entries: list[zipfile.ZipInfo], zip_name: str
    ) -> list[tuple[zipfile.ZipInfo, PurePosixPath, bool]]:
        """檢查每個項目的名稱與數量；回傳 (項目, 路徑, 是否為目錄)。"""
        validated: list[tuple[zipfile.ZipInfo, PurePosixPath, bool]] = []
        # zip 本身就佔著頂層的這個名稱：同名（或只差大小寫）的項目會蓋掉它。
        seen: dict[str, tuple[str, bool]] = {zip_name.casefold(): (zip_name, False)}
        for count, info in enumerate(entries, start=1):
            # 目錄項目也計入上限：它們同樣要在磁碟上建立。
            if count > self._max_files:
                raise ArchiveError(f"壓縮檔的項目數超過上限 {self._max_files}。")
            is_dir = info.is_dir()
            path = _safe_path(info, is_dir)
            _register_path(seen, path, is_dir)
            validated.append((info, path, is_dir))
        return validated

    def _write_entries(
        self,
        archive: zipfile.ZipFile,
        entries: list[tuple[zipfile.ZipInfo, PurePosixPath, bool]],
        extract_dir: Path,
    ) -> list[Path]:
        written = 0
        files: list[Path] = []
        for info, path, is_dir in entries:
            dest = extract_dir.joinpath(*path.parts)
            if is_dir:
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, open(dest, "wb") as sink:
                # 不信任標頭宣告的大小：以實際寫出的位元組計算，超過上限就立即停止。
                while chunk := source.read(_COPY_CHUNK_BYTES):
                    written += len(chunk)
                    if written > self._max_total_bytes:
                        raise ArchiveError(
                            f"壓縮檔解出的總大小超過上限 {self._max_total_bytes} 位元組。"
                        )
                    sink.write(chunk)
            files.append(Path(*path.parts))
        return sorted(files, key=_path_order)

    # -- commit ----------------------------------------------------------------------

    async def commit(self, staged: StagedArchive, *, provider: str) -> Downloaded:
        """把暫存的新內容換到最終位置，最終目錄不會出現半成品。

        同一個（型號, 格式）一次只有一個 commit（跨行程），換名重試期間一直持鎖。舊的最終目錄
        先換名到 `.orphaned/`，新內容再換名成最終目錄；失敗時舊的完整版本保持或換回原位。
        """
        dir_name = part_dir_name(staged.part_number)
        target = self._root / dir_name / staged.fmt.value
        rel_files = sorted(
            (f.relative_to(staged.extract_dir) for f in staged.files), key=_path_order
        )
        async with self._target_lock(dir_name, staged.fmt).held():
            await self._swap_in(staged, target)
        await self._remove_quietly(staged.work_dir)
        return Downloaded(
            part_number=staged.part_number,
            fmt=staged.fmt,
            provider=provider,
            main_file=target / staged.main_file.relative_to(staged.extract_dir),
            files=tuple(target / rel for rel in rel_files),
            zip_path=target / staged.zip_path.name,
        )

    async def _swap_in(self, staged: StagedArchive, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            orphan = await self._move_old_aside(target)
        except PermissionError as exc:
            # 舊目錄原封不動，新內容丟棄。
            await self._remove_quietly(staged.work_dir)
            raise TargetInUse(target) from exc
        try:
            await self._rename(staged.extract_dir, target)
        except PermissionError as exc:
            kept_at = await self._restore_old(orphan, target)
            await self._remove_quietly(staged.work_dir)
            raise TargetInUse(kept_at) from exc
        except BaseException:
            await self._restore_old(orphan, target)
            raise
        if orphan is not None:
            await self._delete_superseded(orphan)

    async def _move_old_aside(self, target: Path) -> Path | None:
        """舊的最終目錄換名到 `.orphaned/`；沒有舊目錄時回 None。

        直接換名到這裡，而不是之後再搬：換回失敗通常是因為檔案被其他程式開著，那時再換名一次
        也會因為同樣的原因失敗。
        """
        if not target.exists():
            return None
        self._orphan_root.mkdir(parents=True, exist_ok=True)
        orphan = self._orphan_root / f"{os.getpid()}-{uuid.uuid4().hex}"
        try:
            await self._rename(target, orphan)
        except FileNotFoundError:
            return None
        return orphan

    async def _restore_old(self, orphan: Path | None, target: Path) -> Path:
        """把舊目錄換回原位；回傳舊的完整版本現在的位置（換回失敗時是 `.orphaned/` 中的目錄）。"""
        if orphan is None:
            return target
        try:
            await self._rename(orphan, target)
        except OSError:
            _log.warning("Could not move the previous download back; it is kept in .orphaned")
            return orphan
        return target

    async def _delete_superseded(self, orphan: Path) -> None:
        """新內容就位後，標記並刪除被取代的舊目錄。

        標記檔在新內容就位之後才建立，所以換回失敗時保留的舊目錄永遠沒有標記，清理程序不會刪它。
        標記檔放在舊目錄旁邊而不是裡面，因為舊目錄中的檔案可能仍被其他程式開著。刪除失敗只記
        log，標記檔留給 `sweep_stale_work`。
        """
        marker = orphan.with_name(orphan.name + SUPERSEDED_SUFFIX)
        try:
            marker.touch()
            await asyncio.to_thread(_remove_tree, orphan)
            marker.unlink(missing_ok=True)
        except OSError as exc:
            _log.warning("Could not delete the superseded download yet: %s", exc)

    async def _rename(self, src: Path, dst: Path) -> None:
        """換名；`PermissionError`（檔案被 SolidWorks 開著、被防毒軟體掃描中）有限重試，仍失敗就 raise。

        等待經過 `Clock`；呼叫端持有目標的鎖，所以重試期間不會有第二個 commit 插進來。
        """
        for delay in (*RENAME_RETRY_DELAYS, None):
            try:
                os.replace(src, dst)
                return
            except PermissionError:
                if delay is None:
                    raise
                await self._clock.sleep(delay)

    def _target_lock(self, dir_name: str, fmt: CadFormat) -> ProcessLock:
        key = f"download-{dir_name}-{fmt.value}"
        lock = self._target_locks.get(key)
        if lock is None:
            lock = ProcessLock(
                self._locks_dir / f"{key}.lock", self._lock_timeout, ephemeral_executor=True
            )
            self._target_locks[key] = lock
        return lock

    # -- 清理 ------------------------------------------------------------------------

    def _work_dir_of(self, path: Path) -> Path | None:
        """`path` 所在的 `.work/<id>/` 工作目錄；不在工作區之內時 None。"""
        path = path.absolute()
        for ancestor in (path, *path.parents):
            if ancestor.parent == self._work_root:
                return ancestor
        return None

    async def _remove_quietly(self, path: Path) -> None:
        try:
            await asyncio.to_thread(_remove_tree, path)
        except OSError as exc:
            _log.warning("Could not remove %s yet: %s", path.name, exc)

    def _sweep_work(self) -> None:
        now = self._clock.now().timestamp()
        for entry in _listdir(self._work_root):
            try:
                if not entry.is_dir() or now - entry.stat().st_mtime <= STALE_WORK_SECONDS:
                    continue
                _remove_tree(entry)
            except OSError as exc:
                _log.warning("Could not sweep %s: %s", entry.name, exc)

    def _sweep_orphaned(self) -> None:
        for marker in _listdir(self._orphan_root):
            if not marker.name.endswith(SUPERSEDED_SUFFIX):
                continue
            old = marker.with_name(marker.name[: -len(SUPERSEDED_SUFFIX)])
            try:
                if old.exists():
                    _remove_tree(old)
                marker.unlink(missing_ok=True)
            except OSError as exc:
                _log.warning("Could not sweep %s: %s", old.name, exc)


# -- 壓縮檔項目的檢查 ------------------------------------------------------------------


def _safe_path(info: zipfile.ZipInfo, is_dir: bool) -> PurePosixPath:
    """項目名稱轉成相對路徑；絕對路徑、`..`、磁碟代號、符號連結與 Windows 不合法的名稱都拒絕。

    這些在 Windows 上會寫到錯誤的位置或互相覆蓋，所以整個 zip 視為 `ArchiveError`，不修正名稱。
    """
    # zipfile 讀入時把 "\\" 換成 "/"，所以檢查要看原始的名稱。
    name = info.orig_filename
    if stat.S_ISLNK(info.external_attr >> 16):
        raise ArchiveError(f"壓縮檔含符號連結：{name!r}。")
    if name.startswith("/") or _DRIVE_PREFIX.match(name):
        raise ArchiveError(f"壓縮檔含絕對路徑：{name!r}。")
    parts = name[:-1].split("/") if is_dir else name.split("/")
    for part in parts:
        _check_component(part, name)
    return PurePosixPath(*parts)


def _component_problem(part: str) -> str | None:
    """路徑的一個元件不能當 Windows 檔名時，回問題的說明；可以用時 None。

    壓縮檔的項目與下載網址的檔名共用這一組規則。
    """
    if part in ("", ".", "..") or "/" in part:
        return "不安全的路徑"
    if any(ch in _WINDOWS_ILLEGAL_CHARS or ord(ch) < 32 for ch in part):
        return "Windows 不合法的名稱"
    if part.endswith((".", " ")):
        return "結尾是點或空白的名稱"
    # Windows 忽略保留名稱主檔名結尾的空白與點（"CON .txt" 也是 CON）。
    if part.split(".", 1)[0].rstrip(" .").upper() in WINDOWS_RESERVED_NAMES:
        return "Windows 保留名稱"
    return None


def _check_component(part: str, full_name: str) -> None:
    problem = _component_problem(part)
    if problem is not None:
        raise ArchiveError(f"壓縮檔含{problem}：{full_name!r}。")


def download_file_name(url: str) -> str:
    """下載網址路徑的最後一段（URL 解碼一次）當本機檔名；不能用時 raise `UpstreamError`。

    檔名的規則與解壓縮時檢查項目名稱的相同。
    """
    parts = urlsplit(url)
    name = unquote(parts.path.rsplit("/", 1)[-1])
    if _component_problem(name) is not None:
        raise UpstreamError(parts.netloc.lower(), None, "download URL has no usable file name")
    return name


def _register_path(seen: dict[str, tuple[str, bool]], path: PurePosixPath, is_dir: bool) -> None:
    """路徑只差大小寫、重複的檔案，或同名卻一個是檔案一個是目錄，都會在 Windows 互相覆蓋。"""
    for depth in range(1, len(path.parts) + 1):
        prefix = PurePosixPath(*path.parts[:depth])
        leaf_is_dir = is_dir or depth < len(path.parts)
        previous = seen.get(str(prefix).casefold())
        if previous is None:
            seen[str(prefix).casefold()] = (str(prefix), leaf_is_dir)
            continue
        original, previous_is_dir = previous
        if original != str(prefix) or previous_is_dir != leaf_is_dir or not leaf_is_dir:
            raise ArchiveError(f"壓縮檔含重複或只差大小寫的項目：{str(path)!r}。")


# -- 主檔選擇 --------------------------------------------------------------------------


def _select_main_file(
    files: list[Path], extract_dir: Path, fmt: CadFormat, root_hint: str | None
) -> Path:
    """根檔提示不可靠不是錯誤；依格式的副檔名選不出唯一的主檔才是 `ArchiveError`。"""
    if root_hint:
        hint = root_hint.strip().replace("\\", "/").lower()
        matched = [f for f in files if f.as_posix().lower() == hint or f.name.lower() == hint]
        if len(matched) == 1:
            return extract_dir / matched[0]
    candidates = _by_format(files, fmt)
    if len(candidates) == 1:
        return extract_dir / candidates[0]
    raise ArchiveError(
        f"壓縮檔中選不出唯一的主檔（符合 {fmt.value} 的檔案有 {len(candidates)} 個）。"
    )


def _by_format(files: list[Path], fmt: CadFormat) -> list[Path]:
    def with_suffix(suffixes: tuple[str, ...]) -> list[Path]:
        return [f for f in files if f.suffix.lower() in suffixes]

    if fmt is CadFormat.STEP_AP214:
        return with_suffix(_STEP_SUFFIXES)
    assemblies = with_suffix(_SOLIDWORKS_ASSEMBLY)
    # 有兩個以上組合件時不改看零件：主檔是哪個組合件需要真人判斷。
    return assemblies if assemblies else with_suffix(_SOLIDWORKS_PART)


def _path_order(rel: Path) -> tuple[str, str]:
    """相對路徑的排序鍵：`/` 分隔的字串先不分大小寫、再分大小寫。與平台的路徑比較規則無關。"""
    posix = rel.as_posix()
    return (posix.casefold(), posix)


# -- 檔案系統小工具 --------------------------------------------------------------------


def _listdir(path: Path) -> list[Path]:
    try:
        return list(path.iterdir())
    except OSError:
        return []


def _remove_tree(path: Path) -> None:
    """刪除目錄樹（一律經 `shutil.rmtree`）。不存在不是錯誤。

    失敗是因為有唯讀檔時，取消唯讀後重試一次；其他失敗（檔案被其他程式開著）raise OSError，由
    呼叫端決定跳過或記 log。
    """
    if not path.exists():
        return
    try:
        shutil.rmtree(path)
    except PermissionError:
        if not _clear_readonly(path):
            raise
        shutil.rmtree(path)


def _clear_readonly(path: Path) -> bool:
    """取消目錄樹中檔案的唯讀屬性；回傳有沒有改到任何檔案。"""
    changed = False
    for root, _dirs, files in os.walk(path):
        for name in files:
            file_path = os.path.join(root, name)
            try:
                if os.stat(file_path).st_mode & stat.S_IWRITE:
                    continue
                os.chmod(file_path, stat.S_IWRITE | stat.S_IREAD)
                changed = True
            except OSError:
                pass
    return changed
