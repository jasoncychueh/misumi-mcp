"""CAD 下載每一步的 INFO log：CAD 流程的各個元件共用同一個格式。"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from misumi_mcp.config import Clock

_log = logging.getLogger(__name__)


@contextmanager
def cad_step(clock: Clock, name: str, provider: str | None, part_number: str) -> Iterator[None]:
    """每一步一則 INFO：步驟、provider、型號、耗時與結果。"""
    started = clock.monotonic()
    result = "ok"
    try:
        yield
    except BaseException:
        result = "failed"
        raise
    finally:
        _log.info(
            "CAD step=%s provider=%s part=%s elapsed=%.2fs result=%s",
            name,
            provider or "-",
            part_number,
            clock.monotonic() - started,
            result,
        )
