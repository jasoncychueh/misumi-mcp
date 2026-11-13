"""壓縮檔替身：在測試時以 zipfile 產生 zip，不提交任何 .zip 檔、也不使用真實的 CAD 檔。

項目內容是幾個位元組的假資料，只有檔名與副檔名有意義。這裡的 zip 模擬 CAD 服務回傳的壓縮檔：
不安全的項目名稱、符號連結、宣告大小與實際大小不符、超出數量上限的檔案。
子行程的入口也放在這裡，讓多行程的案例可以在子行程內解壓與 commit 同一個目標。
"""

from __future__ import annotations

import os
import stat
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

PAYLOAD = b"fixture payload\n"
_DATE = (2026, 1, 1, 0, 0, 0)


@dataclass(frozen=True)
class Entry:
    """zip 中的一個項目。name 原樣寫入；symlink 為真時寫成符號連結，data 是連結目標的文字。"""

    name: str
    data: bytes = PAYLOAD
    symlink: bool = False


def _info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo("placeholder", date_time=_DATE)
    # ZipInfo() 會把 os.sep 換成 "/"，所以名稱在建立之後才設定，才能保留反斜線等原始字元。
    info.filename = name
    info.compress_type = zipfile.ZIP_STORED
    return info


def write_zip(path: Path, entries: Sequence[Entry]) -> Path:
    """在 path 寫出一個 zip（父目錄不存在時一併建立），回傳 path。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for entry in entries:
            info = _info(entry.name)
            if entry.symlink:
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, entry.data)
    return path


def write_zip_declaring_size(path: Path, name: str, actual: bytes, declared: int) -> Path:
    """寫出只含一個 STORED 項目的 zip，其 local header 與 central directory 宣告的大小被改成 declared。

    實際寫入的位元組是 actual，所以標頭宣告的大小與內容不一致。
    """
    write_zip(path, [Entry(name, actual)])
    blob = bytearray(path.read_bytes())
    local = 0  # 唯一的 local file header 位於檔案開頭
    struct.pack_into("<I", blob, local + 18, declared)  # compressed size
    struct.pack_into("<I", blob, local + 22, declared)  # uncompressed size
    central = blob.rfind(b"PK\x01\x02")  # central directory header 的簽章
    struct.pack_into("<I", blob, central + 20, declared)  # compressed size
    struct.pack_into("<I", blob, central + 24, declared)  # uncompressed size
    path.write_bytes(bytes(blob))
    return path


async def child_stage_and_commit(
    data_dir: str, part_number: str, fmt_value: str, marker: bytes, ready: Any, go: Any
) -> str:
    """子行程：在自己的工作目錄解壓一個 zip，回報就緒後等待 go，再 commit 到同一個最終目錄。

    marker 決定檔案的內容（每個檔案都是 marker 重複而成），讓父行程能判斷最終目錄是哪一次完整的下載。
    """
    from pathlib import Path as _Path

    from fakes import settings_for
    from fakes.clock import RealClock
    from fakes.processes import wait_for_event
    from misumi_mcp.cad.archive import DownloadArea
    from misumi_mcp.cad.models import CadFormat

    settings = settings_for(_Path(data_dir))
    area = DownloadArea(settings, RealClock())
    zip_path = write_zip(
        area.work_dir() / "download.zip",
        [Entry(f"{part_number}.sldprt", marker * 4096), Entry("notes.txt", marker * 256)],
    )
    staged = await area.stage(part_number, CadFormat(fmt_value), zip_path, None)
    ready.set()
    await wait_for_event(go)
    await area.commit(staged, provider="child")
    return "committed"


def same_path(a: Any, b: Any) -> bool:
    """兩個路徑指向同一個位置（絕對路徑與大小寫正規化後比較）。"""
    return os.path.normcase(os.path.abspath(os.fspath(a))) == os.path.normcase(
        os.path.abspath(os.fspath(b))
    )


def fail_swaps(
    monkeypatch: Any, should_fail: Callable[[str, str], bool], *, times: int | None = None
) -> None:
    """讓 os.replace 對滿足 should_fail(src, dst) 的換名丟出 PermissionError，模擬被其他程式開著的檔案。

    times 限制失敗的次數；未給時每一次符合的換名都失敗。
    """
    real_replace = os.replace
    remaining = {"n": times}

    def replace(src, dst, *args, **kwargs):
        if should_fail(os.fspath(src), os.fspath(dst)):
            if remaining["n"] is None or remaining["n"] > 0:
                if remaining["n"] is not None:
                    remaining["n"] -= 1
                raise PermissionError(32, "fixture: file in use", os.fspath(src))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
