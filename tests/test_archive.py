"""DownloadArea：安全解壓、主檔選擇、原子就位、被鎖住的舊檔案、過期工作目錄的清理。

壓縮檔由 tests/fakes/archives.py 在 tmp_path 產生。鎖住舊檔案的方式有兩種：以 monkeypatch 讓 os.replace、
shutil.rmtree 對指定的路徑丟出 PermissionError（DownloadArea 的檔案操作接點），或在 Windows 上開著檔案 handle。
重試的等待由 AutoClock 立即完成，所以重試次數與結果都是確定的。
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

from fakes import settings_for
from fakes.archives import (
    Entry,
    child_stage_and_commit,
    fail_swaps,
    same_path,
    write_zip,
    write_zip_declaring_size,
)
from fakes.cad_provider import AutoClock
from fakes.processes import Child, new_event, wait_for_event
from misumi_mcp.cad.archive import DownloadArea
from misumi_mcp.cad.models import (
    ArchiveError,
    CadFormat,
    DownloadDirUnwritable,
    TargetInUse,
    part_dir_name,
)

WINDOWS_ONLY = pytest.mark.skipif(
    sys.platform != "win32",
    reason="an open handle makes rmtree and os.replace fail only on Windows",
)

PN = "SFJ6-100"
SW = CadFormat.SOLIDWORKS
STEP = CadFormat.STEP_AP214
OLD = b"OLD" * 1024
NEW = b"NEW" * 1024


@pytest.fixture
def clock() -> AutoClock:
    return AutoClock()


@pytest.fixture
def area(settings, clock) -> DownloadArea:
    return DownloadArea(settings, clock)


def final_dir(settings, part_number: str = PN, fmt: CadFormat = SW) -> Path:
    return settings.downloads_dir / part_dir_name(part_number) / fmt.value


async def download(area, entries, *, part_number=PN, fmt=SW, root_hint=None):
    """以與 provider 相同的方式放入 zip、stage、commit，回傳 Downloaded。"""
    zip_path = write_zip(area.work_dir() / "download.zip", entries)
    staged = await area.stage(part_number, fmt, zip_path, root_hint)
    return await area.commit(staged, provider="test")


def lock_rmtree_under(monkeypatch, parent: Path) -> None:
    """让每一次删除 parent 之下的目錄都丟出 PermissionError，模擬持續被鎖住；monkeypatch.undo() 之後恢復。"""
    real_rmtree = shutil.rmtree

    def rmtree(path, *args, **kwargs):
        if Path(os.fspath(path)).resolve().is_relative_to(parent.resolve()):
            raise PermissionError(32, "fixture: file in use", os.fspath(path))
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", rmtree)


def make_work_dir(area: DownloadArea, clock: AutoClock, age_seconds: float) -> Path:
    work = area.work_dir()
    work.mkdir(parents=True, exist_ok=True)
    (work / "partial.bin").write_bytes(b"x" * 16)
    stamp = clock.now().timestamp() - age_seconds
    os.utime(work, (stamp, stamp))
    return work


# ---- 依型號與格式分目錄、以新檔取代、失敗時不留下不完整的目錄 -------------------


@pytest.mark.case("T-40")
@pytest.mark.asyncio
async def test_each_part_and_format_gets_its_own_directory(settings, area):
    sw = await download(area, [Entry("SFJ6-100.sldprt", OLD)], fmt=SW)
    step = await download(area, [Entry("SFJ6-100.stp", NEW)], fmt=STEP)

    assert sw.main_file.parent == final_dir(settings, PN, SW)
    assert step.main_file.parent == final_dir(settings, PN, STEP)
    assert sw.zip_path.parent == final_dir(settings, PN, SW)
    assert sw.zip_path.name == "download.zip"
    assert sw.main_file.read_bytes() == OLD
    assert step.main_file.read_bytes() == NEW


@pytest.mark.case("T-40")
@pytest.mark.asyncio
async def test_downloading_again_replaces_the_previous_copy(settings, area):
    await download(area, [Entry("SFJ6-100.sldprt", OLD), Entry("old-only.txt", OLD)])

    new = await download(area, [Entry("SFJ6-100.sldprt", NEW)])

    assert sorted(p.name for p in final_dir(settings).iterdir()) == [
        "SFJ6-100.sldprt",
        "download.zip",
    ]
    assert new.main_file.read_bytes() == NEW


@pytest.mark.case("T-40")
@pytest.mark.asyncio
async def test_a_failed_download_keeps_the_complete_previous_copy(settings, area):
    await download(area, [Entry("SFJ6-100.sldprt", OLD)])

    with pytest.raises(ArchiveError):
        await download(area, [Entry("../escape.sldprt", NEW)])

    assert (final_dir(settings) / "SFJ6-100.sldprt").read_bytes() == OLD


@pytest.mark.case("T-40")
@pytest.mark.asyncio
async def test_a_failed_first_download_leaves_no_partial_directory(settings, area):
    with pytest.raises(ArchiveError):
        await download(area, [Entry("../escape.sldprt", NEW)], part_number="LHFRW4")

    assert not final_dir(settings, "LHFRW4").exists()


# ---- 拒絕不安全的項目、大小與檔案數上限、主檔選擇 ------------------------------


UNSAFE_ENTRIES = [
    pytest.param([Entry("../escape.sldprt")], id="parent-traversal"),
    pytest.param([Entry("/abs/escape.sldprt")], id="absolute-path"),
    pytest.param([Entry("C:/escape.sldprt")], id="drive-letter"),
    pytest.param([Entry("a:b.sldprt")], id="colon"),
    pytest.param([Entry("a\\b.sldprt")], id="backslash"),
    pytest.param([Entry("CON.sldprt")], id="reserved-name"),
    pytest.param([Entry("COM1.txt")], id="reserved-name-with-extension"),
    pytest.param([Entry("x.sldprt.")], id="trailing-dot"),
    pytest.param([Entry("x.sldprt ")], id="trailing-space"),
    pytest.param([Entry("A.sldprt"), Entry("a.sldprt")], id="case-only-duplicate"),
    pytest.param([Entry("link.sldprt", data=b"SFJ6-100.sldprt", symlink=True)], id="symlink"),
    pytest.param([Entry("CON .txt")], id="reserved-name-with-space-before-extension"),
    pytest.param([Entry("Straße.sldprt"), Entry("STRASSE.sldprt")], id="casefold-collision"),
]


@pytest.mark.case("T-74")
@pytest.mark.asyncio
@pytest.mark.parametrize("entries", UNSAFE_ENTRIES)
async def test_unsafe_archive_entries_are_rejected_as_a_whole(area, entries):
    zip_path = write_zip(area.work_dir() / "unsafe.zip", entries)

    with pytest.raises(ArchiveError):
        await area.stage(PN, SW, zip_path, None)


@pytest.mark.case("T-74")
@pytest.mark.asyncio
async def test_an_understated_size_in_the_headers_is_rejected_as_a_corrupt_archive(settings, clock):
    """本地與中央目錄標頭宣告 16 位元組，實際資料是 4096 位元組。標頭與資料不一致的壓縮檔視為損毀，拒絕為 ArchiveError。"""
    area = DownloadArea(settings, clock, max_total_bytes=1024, max_files=10)
    zip_path = write_zip_declaring_size(
        area.work_dir() / "understated.zip", "SFJ6-100.sldprt", b"x" * 4096, declared=16
    )

    with pytest.raises(ArchiveError):
        await area.stage(PN, SW, zip_path, None)


@pytest.mark.case("T-74")
@pytest.mark.asyncio
async def test_total_size_at_the_limit_is_accepted_and_one_byte_over_is_rejected(settings, clock):
    area = DownloadArea(settings, clock, max_total_bytes=4096, max_files=10)
    at_limit = write_zip(area.work_dir() / "at.zip", [Entry("SFJ6-100.sldprt", b"x" * 4096)])
    staged = await area.stage(PN, SW, at_limit, None)
    assert staged.main_file.stat().st_size == 4096

    over = write_zip(area.work_dir() / "over.zip", [Entry("SFJ6-100.sldprt", b"x" * 4097)])
    with pytest.raises(ArchiveError):
        await area.stage(PN, SW, over, None)


@pytest.mark.case("T-74")
@pytest.mark.asyncio
async def test_more_files_than_the_limit_are_rejected(settings, clock):
    area = DownloadArea(settings, clock, max_total_bytes=1 << 20, max_files=3)
    within = write_zip(
        area.work_dir() / "within.zip",
        [Entry("SFJ6-100.sldprt"), Entry("a.txt"), Entry("b.txt")],
    )
    staged = await area.stage(PN, SW, within, None)
    assert len(staged.files) == 3

    too_many = write_zip(
        area.work_dir() / "too-many.zip",
        [Entry("SFJ6-100.sldprt"), Entry("a.txt"), Entry("b.txt"), Entry("c.txt")],
    )
    with pytest.raises(ArchiveError):
        await area.stage(PN, SW, too_many, None)


@pytest.mark.case("T-74")
@pytest.mark.asyncio
async def test_directory_entries_count_toward_the_file_limit(settings, clock):
    area = DownloadArea(settings, clock, max_total_bytes=1 << 20, max_files=3)
    within = write_zip(
        area.work_dir() / "dirs-within.zip",
        [Entry("SFJ6-100.sldprt"), Entry("sub/", data=b""), Entry("b.txt")],
    )
    staged = await area.stage(PN, SW, within, None)
    assert staged.main_file.name == "SFJ6-100.sldprt"

    too_many = write_zip(
        area.work_dir() / "dirs-too-many.zip",
        [Entry("SFJ6-100.sldprt"), Entry("sub/", data=b""), Entry("b.txt"), Entry("c.txt")],
    )
    with pytest.raises(ArchiveError):
        await area.stage(PN, SW, too_many, None)


@pytest.mark.case("T-74")
@pytest.mark.asyncio
async def test_a_directory_as_the_last_item_counts_toward_the_file_limit(settings, clock):
    """上限為 3 個項目。三個檔案單獨時未超過上限；最後一個項目是目錄，加上它之後總數為 4，整個壓縮檔被拒絕。"""
    area = DownloadArea(settings, clock, max_total_bytes=1 << 20, max_files=3)
    within = write_zip(
        area.work_dir() / "three-files.zip",
        [Entry("SFJ6-100.sldprt"), Entry("a.txt"), Entry("b.txt")],
    )
    staged = await area.stage(PN, SW, within, None)
    assert len(staged.files) == 3

    too_many = write_zip(
        area.work_dir() / "files-then-dir.zip",
        [Entry("SFJ6-100.sldprt"), Entry("a.txt"), Entry("b.txt"), Entry("sub/", data=b"")],
    )
    with pytest.raises(ArchiveError):
        await area.stage(PN, SW, too_many, None)


@pytest.mark.case("T-74")
@pytest.mark.asyncio
@pytest.mark.filterwarnings("ignore:Duplicate name")
async def test_two_entries_with_the_same_name_are_rejected_as_a_whole(area):
    zip_path = write_zip(
        area.work_dir() / "same-name.zip",
        [Entry("SFJ6-100.sldprt"), Entry("SFJ6-100.sldprt")],
    )
    with pytest.raises(ArchiveError):
        await area.stage(PN, SW, zip_path, None)


ARCHIVE_NAME = "download.zip"


@pytest.mark.case("T-74")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "entry_name",
    [
        pytest.param(ARCHIVE_NAME, id="same-name-as-the-archive"),
        pytest.param(ARCHIVE_NAME.upper(), id="uppercase-spelling-of-the-archive-name"),
        pytest.param(f"{ARCHIVE_NAME}/a", id="directory-named-like-the-archive"),
    ],
)
async def test_an_entry_named_like_the_archive_itself_is_rejected_as_a_whole(area, entry_name):
    """解壓後壓縮檔本身會放進同一個內容目錄，並使用它的原檔名。與這個名稱相同（不分大小寫）的項目，
    或以它為名的目錄，都與壓縮檔衝突，整個 zip 視為 ArchiveError。"""
    zip_path = write_zip(
        area.work_dir() / ARCHIVE_NAME,
        [Entry("SFJ6-100.sldprt"), Entry(entry_name)],
    )
    with pytest.raises(ArchiveError):
        await area.stage(PN, SW, zip_path, None)


MAIN_FILE_CASES = [
    pytest.param(
        SW,
        ["SFJ6-100.sldasm", "a.sldprt", "b.sldprt"],
        None,
        "SFJ6-100.sldasm",
        id="unique-sldasm-beats-sldprt",
    ),
    pytest.param(SW, ["only.sldprt"], None, "only.sldprt", id="single-sldprt"),
    pytest.param(SW, ["UPPER.SLDPRT"], None, "UPPER.SLDPRT", id="uppercase-extension"),
    pytest.param(
        SW, ["a.sldasm", "b.sldasm", "c.sldprt"], None, None, id="two-sldasm-do-not-fall-back"
    ),
    pytest.param(SW, ["a.sldprt", "b.sldprt"], None, None, id="several-sldprt-without-sldasm"),
    pytest.param(SW, ["readme.txt"], None, None, id="no-main-extension"),
    pytest.param(SW, ["a.sldprt", "b.stp"], None, "a.sldprt", id="other-format-ignored"),
    pytest.param(
        SW,
        ["sub/asm.sldasm", "a.sldprt", "b.sldprt"],
        "SUB/ASM.SLDASM",
        "asm.sldasm",
        id="root-hint-relative-path",
    ),
    pytest.param(
        SW, ["p.sldasm", "q.sldasm"], "nothing.sldasm", None, id="root-hint-no-match-falls-through"
    ),
    pytest.param(
        SW, ["p.sldprt", "q.sldprt"], "q.sldprt", "q.sldprt", id="root-hint-picks-among-sldprt"
    ),
    pytest.param(
        SW,
        ["Root.sldasm", "other.sldasm"],
        "other.sldasm",
        "other.sldasm",
        id="root-hint-picks-among-sldasm",
    ),
    pytest.param(STEP, ["x.stp"], None, "x.stp", id="step-stp"),
    pytest.param(STEP, ["x.step"], None, "x.step", id="step-step"),
    pytest.param(STEP, ["x.stp", "y.step"], None, None, id="step-two-candidates"),
    pytest.param(STEP, ["x.sldprt"], None, None, id="step-ignores-solidworks-extension"),
]


@pytest.mark.case("T-74")
@pytest.mark.asyncio
@pytest.mark.parametrize("fmt, names, root_hint, expected", MAIN_FILE_CASES)
async def test_main_file_is_selected_by_root_hint_then_unique_extension(
    area, fmt, names, root_hint, expected
):
    zip_path = write_zip(area.work_dir() / "main.zip", [Entry(name) for name in names])

    if expected is None:
        with pytest.raises(ArchiveError):
            await area.stage(PN, fmt, zip_path, root_hint)
    else:
        staged = await area.stage(PN, fmt, zip_path, root_hint)
        assert staged.main_file.name == expected


# ---- 兩個行程並行 commit、discard 不影響既有目錄 -----------------------------------


@pytest.mark.case("T-75")
@pytest.mark.asyncio
async def test_concurrent_commits_from_two_processes_leave_exactly_one_complete_download(settings):
    readies = [new_event(), new_event()]
    go = new_event()
    children = [
        Child(
            child_stage_and_commit, str(settings.data_dir), PN, "solidworks", marker, ready, go
        ).start()
        for marker, ready in ((b"A", readies[0]), (b"B", readies[1]))
    ]
    for ready in readies:
        await wait_for_event(ready)
    go.set()

    results = [await child.result() for child in children]

    assert results == ["committed", "committed"]
    directory = final_dir(settings)
    sldprt = (directory / "SFJ6-100.sldprt").read_bytes()
    assert sldprt in (b"A" * 4096, b"B" * 4096)
    assert (directory / "notes.txt").read_bytes() == sldprt[:1] * 256
    assert sorted(p.name for p in directory.iterdir()) == [
        "SFJ6-100.sldprt",
        "download.zip",
        "notes.txt",
    ]


@pytest.mark.case("T-75")
@pytest.mark.asyncio
async def test_discarding_a_staged_download_leaves_the_existing_copy_untouched(settings, area):
    await download(area, [Entry("SFJ6-100.sldprt", OLD)])
    zip_path = write_zip(area.work_dir() / "download.zip", [Entry("SFJ6-100.sldprt", NEW)])
    staged = await area.stage(PN, SW, zip_path, None)

    await area.discard(staged)

    assert (final_dir(settings) / "SFJ6-100.sldprt").read_bytes() == OLD


# ---- 被鎖住的舊檔案 ---------------------------------------------------------


@pytest.mark.case("T-93")
@pytest.mark.asyncio
async def test_a_lock_released_within_the_retries_lets_the_download_succeed(
    settings, area, monkeypatch
):
    first = await download(area, [Entry("SFJ6-100.sldprt", OLD)])
    directory = final_dir(settings)
    fail_swaps(monkeypatch, lambda src, dst: same_path(src, directory), times=1)

    second = await download(area, [Entry("SFJ6-100.sldprt", NEW)])

    assert second.main_file.read_bytes() == NEW
    assert first.main_file.parent == directory


@pytest.mark.case("T-93")
@pytest.mark.asyncio
async def test_a_lock_that_persists_raises_target_in_use_and_keeps_the_old_copy(
    settings, area, monkeypatch
):
    await download(area, [Entry("SFJ6-100.sldprt", OLD)])
    directory = final_dir(settings)
    fail_swaps(monkeypatch, lambda src, dst: same_path(src, directory))

    with pytest.raises(TargetInUse) as caught:
        await download(area, [Entry("SFJ6-100.sldprt", NEW)])

    assert same_path(caught.value.path, directory)
    assert (directory / "SFJ6-100.sldprt").read_bytes() == OLD


@pytest.mark.case("T-93")
@pytest.mark.asyncio
async def test_a_lock_on_the_new_content_rolls_the_old_copy_back_into_place(
    settings, area, monkeypatch
):
    await download(area, [Entry("SFJ6-100.sldprt", OLD)])
    directory = final_dir(settings)
    zip_path = write_zip(area.work_dir() / "download.zip", [Entry("SFJ6-100.sldprt", NEW)])
    staged = await area.stage(PN, SW, zip_path, None)
    content = Path(staged.extract_dir)
    fail_swaps(monkeypatch, lambda src, dst: same_path(src, content))

    with pytest.raises(TargetInUse) as caught:
        await area.commit(staged, provider="test")

    assert same_path(caught.value.path, directory)
    assert (directory / "SFJ6-100.sldprt").read_bytes() == OLD
    orphaned = settings.downloads_dir / ".orphaned"
    assert not orphaned.exists() or not any(orphaned.iterdir())


# ---- 啟動時清理過期的工作目錄 -----------------------------------------------


@pytest.mark.case("T-102")
def test_sweep_removes_only_work_directories_older_than_an_hour(area, clock):
    stale = make_work_dir(area, clock, age_seconds=3700)
    fresh = make_work_dir(area, clock, age_seconds=600)

    area.sweep_stale_work()

    assert not stale.exists()
    assert fresh.exists()


@pytest.mark.case("T-102")
def test_a_work_directory_that_cannot_be_deleted_is_skipped_without_failing(
    area, clock, monkeypatch
):
    stale = make_work_dir(area, clock, age_seconds=3700)
    lock_rmtree_under(monkeypatch, stale)

    area.sweep_stale_work()

    assert stale.exists()


@WINDOWS_ONLY
@pytest.mark.case("T-102")
def test_a_work_directory_held_open_by_another_program_is_skipped_on_windows(area, clock):
    stale = make_work_dir(area, clock, age_seconds=3700)
    held = (stale / "partial.bin").open("rb")
    try:
        area.sweep_stale_work()
    finally:
        held.close()
    assert stale.exists()


# ---- 換名與換回都失敗時，舊版本留在 .orphaned/ 且清理不刪除它 ---------------


@pytest.mark.case("T-111")
@pytest.mark.asyncio
async def test_failed_swap_and_failed_rollback_leave_the_complete_old_copy_in_orphaned(
    settings, area, clock, monkeypatch
):
    await download(area, [Entry("SFJ6-100.sldprt", OLD)])
    zip_path = write_zip(area.work_dir() / "download.zip", [Entry("SFJ6-100.sldprt", NEW)])
    staged = await area.stage(PN, SW, zip_path, None)
    content = Path(staged.extract_dir)
    fail_swaps(
        monkeypatch,
        lambda src, dst: same_path(src, content) or Path(src).parent.name == ".orphaned",
    )

    with pytest.raises(TargetInUse) as caught:
        await area.commit(staged, provider="test")

    preserved = Path(os.fspath(caught.value.path))
    assert preserved.parent.name == ".orphaned"
    assert (preserved / "SFJ6-100.sldprt").read_bytes() == OLD

    monkeypatch.undo()
    clock.advance(3601)
    area.sweep_stale_work()
    assert (preserved / "SFJ6-100.sldprt").read_bytes() == OLD


# ---- 刪除舊目錄失敗後由清理程序回收；換回失敗的目錄不被刪除 ----------------------


@pytest.mark.case("T-117")
@pytest.mark.asyncio
async def test_superseded_copy_that_could_not_be_deleted_is_removed_by_a_later_sweep(
    settings, area, clock, monkeypatch
):
    await download(area, [Entry("SFJ6-100.sldprt", OLD)])
    orphaned = settings.downloads_dir / ".orphaned"
    lock_rmtree_under(monkeypatch, orphaned)

    fresh = await download(area, [Entry("SFJ6-100.sldprt", NEW)])

    assert fresh.main_file.read_bytes() == NEW
    leftover = [p for p in orphaned.iterdir() if p.is_dir()]
    assert len(leftover) == 1
    assert (leftover[0] / "SFJ6-100.sldprt").read_bytes() == OLD

    monkeypatch.undo()
    clock.advance(3601)
    area.sweep_stale_work()
    assert not any(p.is_dir() for p in orphaned.iterdir())


@pytest.mark.case("T-117")
@pytest.mark.asyncio
async def test_rollback_failed_copy_in_orphaned_is_kept_by_the_sweep(
    settings, area, clock, monkeypatch
):
    await download(area, [Entry("SFJ6-100.sldprt", OLD)])
    zip_path = write_zip(area.work_dir() / "download.zip", [Entry("SFJ6-100.sldprt", NEW)])
    staged = await area.stage(PN, SW, zip_path, None)
    content = Path(staged.extract_dir)
    fail_swaps(
        monkeypatch,
        lambda src, dst: same_path(src, content) or Path(src).parent.name == ".orphaned",
    )
    with pytest.raises(TargetInUse) as caught:
        await area.commit(staged, provider="test")
    preserved = Path(os.fspath(caught.value.path))

    monkeypatch.undo()
    clock.advance(7200)
    area.sweep_stale_work()

    assert (preserved / "SFJ6-100.sldprt").read_bytes() == OLD


# ---- MISUMI_MCP_DOWNLOADS_DIR：下載放在資料目錄以外 -----------------------------------


async def test_downloads_land_in_the_configured_downloads_dir_and_not_in_the_data_dir(
    data_dir, clock, tmp_path
):
    downloads = tmp_path / "workspace" / "output" / "misumi"
    settings = settings_for(data_dir, downloads_dir=str(downloads))
    area = DownloadArea(settings, clock)

    result = await download(area, [Entry("SFJ6-100.SLDPRT", NEW)])

    final = downloads / part_dir_name(PN) / SW.value
    assert result.main_file == final / "SFJ6-100.SLDPRT"
    assert result.main_file.read_bytes() == NEW
    assert result.zip_path.parent == final
    assert all(f.is_absolute() and final in f.parents for f in result.files)
    assert not (data_dir / "downloads").exists()


async def test_the_work_dir_is_inside_the_downloads_dir_so_the_final_move_stays_atomic(
    data_dir, clock, tmp_path
):
    downloads = tmp_path / "elsewhere"
    area = DownloadArea(settings_for(data_dir, downloads_dir=str(downloads)), clock)

    work = area.work_dir()

    assert downloads in work.parents


def test_an_unwritable_downloads_dir_fails_with_its_path(data_dir, clock, tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_bytes(b"x")
    downloads = blocker / "misumi"
    area = DownloadArea(settings_for(data_dir, downloads_dir=str(downloads)), clock)

    with pytest.raises(DownloadDirUnwritable) as info:
        area.work_dir()

    assert info.value.path == downloads
    assert info.value.reason


def test_a_missing_downloads_dir_is_created_on_the_first_download(data_dir, clock, tmp_path):
    downloads = tmp_path / "a" / "b" / "c"
    area = DownloadArea(settings_for(data_dir, downloads_dir=str(downloads)), clock)
    area.sweep_stale_work()  # 啟動時的清理不因目錄不存在而失敗

    area.work_dir()

    assert downloads.is_dir()
